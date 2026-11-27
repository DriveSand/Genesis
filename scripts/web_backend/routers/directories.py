"""目录浏览: 分页内容 (文件夹/文件分组顺序可配置) 与变更事件 (SSE) 。"""
import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from exceptions import InputDataError
from scripts.config_manager import SORT_BY_VALUES, SORT_ORDER_VALUES
from scripts.web_backend.helpers import (
    decode_cursor,
    dir_fingerprint,
    encode_cursor,
    file_object,
    rel_of,
    resolve_dir_uuid,
)

router = APIRouter(prefix="/api/v1/directories", tags=["directories"])


def _resume(items: list[dict], cursor: dict, same) -> int:
    """游标对象在列表中的下一位下标; 找不到时从头开始。"""
    for i, item in enumerate(items):
        if same(item):
            return i + 1
    return 0


def _sort_values(request: Request, sort_by: str | None,
                 sort_order: str | None) -> tuple[str, str]:
    """排序参数缺省时取配置值; 非法值直接拒绝。"""
    state = request.app.state.genesis
    by = sort_by or str(state.config.get_config("SortBy"))
    order = sort_order or str(state.config.get_config("SortOrder"))
    if by not in SORT_BY_VALUES:
        raise InputDataError(f"Invalid sort field: {by}")
    if order not in SORT_ORDER_VALUES:
        raise InputDataError(f"Invalid sort order: {order}")
    return by, order


def _folders_first(request: Request, value: bool | None) -> bool:
    """文件夹是否始终排在文件之前; 显式参数优先, 否则取配置。"""
    if value is not None:
        return bool(value)
    return bool(request.app.state.genesis.config.get_config("FoldersFirst"))


def _sort_entries(folders: list[dict], files: list[dict],
                  sort_by: str, sort_order: str) -> None:
    """文件夹按名称排序, 文件按所选字段排序。

    文件先按名称升序排序, 再按数值字段稳定排序: 这样反序时数值倒序,
    同值时仍保持名称升序。
    """
    reverse = sort_order == "desc"
    folders.sort(key=lambda c: c["name"].lower(), reverse=reverse)
    files.sort(key=lambda f: f["name"].lower())
    if sort_by == "name":
        files.sort(key=lambda f: f["name"].lower(), reverse=reverse)
    elif sort_by == "add_time":
        files.sort(key=lambda f: int(f.get("add_time") or 0),
                   reverse=reverse)
    elif sort_by == "file_size":
        files.sort(key=lambda f: int(f.get("file_size") or 0),
                   reverse=reverse)


@router.get("/contents")
def contents(request: Request, path: str = "/", max_quantity: int = 50,
             cursor: str | None = None,
             sort_by: str | None = None,
             sort_order: str | None = None,
             folders_first: bool | None = None) -> dict:
    """返回目录内容 (游标分页) 。

    max_quantity 限制本次 folders + files 的总数 (最小 10) ;
    排序与文件夹分组顺序参数缺省时使用配置中的
    SortBy / SortOrder / FoldersFirst。
    """
    state = request.app.state.genesis
    quantity = max(10, min(int(max_quantity or 50), 500))
    sort_by, sort_order = _sort_values(request, sort_by, sort_order)
    folders_first = _folders_first(request, folders_first)
    cur = decode_cursor(cursor)

    dir_uuid, dir_full = resolve_dir_uuid(state, path)
    parent_rel = rel_of(dir_full)
    folders = state.db.list_paths(dir_uuid)
    info_cache: dict[int, dict] = {}
    files = [file_object(state, r, info_cache)
             for r in state.db.list_files_by_path(dir_uuid)]
    _sort_entries(folders, files, sort_by, sort_order)

    if cur is None:
        start_folder, start_file = 0, 0
    elif cur.get("is_file"):
        start_file = _resume(
            files, cur,
            lambda f: (f["name"] == cur.get("name")
                       and f["sha256"] == cur.get("sha256")
                       and f["path"] == cur.get("path")))
        # 文件夹在前时文件游标表示文件夹已全部返回; 反之文件夹从 0 开始
        start_folder = len(folders) if folders_first else 0
    else:
        start_folder = _resume(
            folders, cur,
            lambda c: (c["uuid"] == cur.get("uuid")
                       or c["name"] == cur.get("name")))
        # 文件夹在前时文件从 0 开始; 反之文件已全部返回
        start_file = 0 if folders_first else len(files)

    remaining = quantity
    picked_folders: list[dict] = []
    picked_files: list[dict] = []
    if folders_first:
        picked_folders = folders[start_folder:start_folder + remaining]
        remaining -= len(picked_folders)
        picked_files = files[start_file:start_file + remaining]
    else:
        picked_files = files[start_file:start_file + remaining]
        remaining -= len(picked_files)
        picked_folders = folders[start_folder:start_folder + remaining]

    folder_objs = []
    for child in picked_folders:
        st = state.fm.entry_stat(dir_full, child["name"])
        folder_objs.append({
            "name": child["name"],
            "uuid": child["uuid"],
            "created_time": int(st["created_time"]) if st else 0,
            "edit_time": int(st["edit_time"]) if st else 0,
            "path": parent_rel,
            "scanned_path": bool(st and st["is_dir"]),
        })

    # 游标指向本页按分组顺序的最后一个条目
    if folders_first:
        last_file = picked_files[-1] if picked_files else None
        last_folder = picked_folders[-1] if not picked_files and picked_folders else None
    else:
        last_folder = picked_folders[-1] if picked_folders else None
        last_file = picked_files[-1] if not picked_folders and picked_files else None

    if last_file is not None:
        next_cursor = encode_cursor({
            "is_file": True, "name": last_file["name"],
            "sha256": last_file["sha256"], "path": last_file["path"]})
    elif last_folder is not None:
        next_cursor = encode_cursor({
            "is_file": False, "name": last_folder["name"],
            "uuid": last_folder["uuid"], "path": parent_rel})
    else:
        next_cursor = cursor or ""

    return {"folders": folder_objs, "files": picked_files,
            "current_cursor": next_cursor, "uuid": dir_uuid}


@router.get("/scan")
async def scan(request: Request, name: str, uuid: str) -> StreamingResponse:
    """目录变更事件流 (text/event-stream) 。

    目录内容 (子目录数/文件数/时间戳) 发生变化时推送:
        event: change
        data: true
    """
    state = request.app.state.genesis

    async def event_stream():
        last: tuple | None = None
        tick = 0
        while not state.shutdown_event.is_set():
            if await request.is_disconnected():
                break
            try:
                current = await asyncio.to_thread(dir_fingerprint, state, uuid)
            except Exception:  # noqa: BLE001 目录记录被删除等: 结束事件流
                yield "event: error\ndata: false\n\n"
                break
            if last is not None and current != last:
                yield "event: change\ndata: true\n\n"
            elif tick % 5 == 0:
                yield ": keepalive\n\n"
            last = current
            tick += 1
            # 轮询间隔 2 秒, 但分片等待以便停机时在 0.2 秒内结束连接
            for _ in range(10):
                if state.shutdown_event.is_set():
                    return
                await asyncio.sleep(0.2)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )

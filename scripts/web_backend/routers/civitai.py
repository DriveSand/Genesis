"""Civitai 收藏集浏览与下载任务。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request

from exceptions import (
    CivitaiError,
    CivitaiHTTPError,
    ExternalServiceError,
    InputDataError,
    ReadOnlyError,
    RequestKeyNotFound,
)
from scripts import civitai_api
from scripts.logger import log
from scripts.web_backend.helpers import resolve_dir_uuid
from scripts.web_backend.schemas import CivitaiDownloadRequest

router = APIRouter(prefix="/api/v1/civitai", tags=["civitai"])


def _external_error(exc: Exception) -> Exception:
    log.warning(f"Civitai request failed: {exc}")
    if isinstance(exc, CivitaiHTTPError) and exc.status in (401, 403):
        return InputDataError(
            "Civitai API key is invalid or lacks permission")
    return ExternalServiceError(str(exc))


def _decode_cursor(value: str | None) -> Any:
    if value is None or value == "":
        return None
    if value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    if value.isdigit():
        try:
            return int(value)
        except ValueError:
            return value
    return value


def _encode_cursor(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _public_item(item: dict[str, Any]) -> dict[str, Any] | None:
    info = civitai_api.download_info(item)
    if info is None and item.get("id") is not None:
        details = civitai_api.get_image_details(item.get("id"))
        if details is not None:
            info = civitai_api.download_info(details)
    if info is None:
        return None
    return {
        "id": info.get("id"),
        "name": info.get("filename"),
        "originalName": item.get("name"),
        "type": info.get("type"),
        "mime": info.get("mime"),
        "width": info.get("width"),
        "height": info.get("height"),
        "nsfwLevel": info.get("nsfw_level"),
        "rating": civitai_api.rating_of(item),
    }


def _require_api_key() -> None:
    if not civitai_api.api_key():
        raise InputDataError("Civitai API key is not configured")


@router.get("/collections")
def collections(request: Request) -> dict:
    """列出当前 API-KEY 用户的收藏集。"""
    _require_api_key()
    try:
        items = civitai_api.get_user_collections()
    except CivitaiError as exc:
        raise _external_error(exc) from exc
    return {"collections": items}


def _parse_ratings(value: str | None) -> list[int]:
    """解析逗号分隔的分级列表 (0..4); 缺省为全部。"""
    if not value:
        return [0, 1, 2, 3, 4]
    result: list[int] = []
    for part in value.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            rating = int(text)
        except ValueError as exc:
            raise InputDataError("ratings must contain 0-4") from exc
        if rating not in (0, 1, 2, 3, 4):
            raise InputDataError("ratings must contain 0-4")
        if rating not in result:
            result.append(rating)
    return result


@router.get("/collections/{collection_id}/items")
def collection_items(request: Request, collection_id: int,
                     cursor: str | None = None,
                     types: str | None = None,
                     ratings: str | None = None) -> dict:
    """分页列出收藏集媒体 (供下载清单预览)。"""
    if collection_id < 1:
        raise InputDataError("collection_id must be positive")
    _require_api_key()
    allowed = {part.strip().lower() for part in (types or "").split(",")
               if part.strip()}
    if allowed - {"image", "video", "audio"}:
        raise InputDataError("types must contain image/video/audio")
    allowed_ratings = set(_parse_ratings(ratings))
    try:
        page, next_cursor = civitai_api.get_collection_items(
            collection_id, _decode_cursor(cursor),
            civitai_api.browsing_level(sorted(allowed_ratings)))
    except CivitaiError as exc:
        raise _external_error(exc) from exc
    items = []
    for item in page:
        entry = _public_item(item)
        if entry is None:
            continue
        if allowed and entry["type"] not in allowed:
            continue
        if entry["rating"] not in allowed_ratings:
            continue
        items.append(entry)
    return {"items": items, "nextCursor": _encode_cursor(next_cursor)}


@router.post("/download")
def start_download(request: Request, body: CivitaiDownloadRequest) -> dict:
    """创建收藏集下载任务 (后台执行)。"""
    state = request.app.state.genesis
    if state.read_only:
        raise ReadOnlyError("Program-level read-only mode is enabled")
    _require_api_key()
    target = body.target if body.target.startswith("/") else "/" + body.target
    resolve_dir_uuid(state, target)  # 目标目录必须存在
    manager = getattr(state, "civitai_downloads", None)
    if manager is None:
        raise ExternalServiceError("Civitai download manager is unavailable")
    media_types = list(dict.fromkeys(body.media_types or []))
    job = manager.start(
        collection_id=body.collection_id,
        collection_name=body.collection_name,
        target=target,
        destination="mount",
        file_policy=body.file_policy,
        metadata_policy=body.metadata_policy,
        media_types=media_types,
        ratings=list(body.ratings),
    )
    return {"job": job}


@router.get("/download/{job_id}")
def download_status(request: Request, job_id: str) -> dict:
    state = request.app.state.genesis
    manager = getattr(state, "civitai_downloads", None)
    job = manager.snapshot(job_id) if manager is not None else None
    if job is None:
        raise RequestKeyNotFound(f"Unknown download job: {job_id}")
    return {"job": job}


@router.post("/download/{job_id}/cancel")
def cancel_download(request: Request, job_id: str) -> dict:
    state = request.app.state.genesis
    manager = getattr(state, "civitai_downloads", None)
    job = manager.cancel(job_id) if manager is not None else None
    if job is None:
        raise RequestKeyNotFound(f"Unknown download job: {job_id}")
    return {"job": job}

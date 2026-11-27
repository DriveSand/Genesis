"""全局配置与缩略图缓存管理。"""
import threading
from typing import Any

from fastapi import APIRouter, Request

from exceptions import FileNotFoundError as FMFileNotFound
from exceptions import InputDataError, NameConflictError
from scripts import civitai_api
from scripts.config_manager import SORT_BY_VALUES, SORT_ORDER_VALUES
from scripts.logger import log
from scripts.web_backend.helpers import iter_gallery_tree
from scripts.web_backend.schemas import (
    CivitaiApiKeyRequest,
    ProxyTestRequest,
    SettingsUpdateRequest,
)

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])

_SIZES = ("ThumbnailShortSideSize", "GridCellSize")
_FLAGS = ("EnableThumbnail", "AutoRefresh", "SafeBrowsingMode",
          "FoldersFirst", "ProxyEnabled")
_RATING_KEYS = ("NewlyAddedImageLevel",)
_PROXY_TYPES = ("http", "socks5")
_CIVITAI_DOMAINS = ("civitai.com", "civitai.red")
_SECRET_KEYS = ("CivitaiApiKey", "ProxyPassword")
_DOWNLOAD_INT_RANGES = {
    "DownloadMaxConcurrent": (1, 16),
    "DownloadMaxConnections": (1, 16),
    "DownloadMaxRetries": (0, 10000),
    "DownloadRetryInterval": (5, 60),
    "DownloadInterval": (0, 60),
}


def _public_settings(config) -> dict[str, Any]:
    """配置副本: API-KEY 与代理密码只返回掩码文本。"""
    data = dict(config.config)
    for key in _SECRET_KEYS:
        data[key] = civitai_api.mask_secret(data.get(key))
    return data


def _strip_unchanged_secrets(change: dict[str, Any], config) -> dict[str, Any]:
    """前端把掩码原样回传时视为"未修改", 不写入配置。"""
    cleaned = dict(change)
    for key in _SECRET_KEYS:
        if key in cleaned and civitai_api.is_masked_secret(
                cleaned[key], config.get_config(key)):
            cleaned.pop(key)
    return cleaned


def _validate_change(change: dict[str, Any]) -> None:
    for key in _SIZES:
        if key in change:
            value = change[key]
            if isinstance(value, bool) or not isinstance(value, int) \
                    or not 64 <= value <= 1024:
                raise InputDataError(f"{key} must be an integer in [64, 1024]")
    for key in _FLAGS:
        if key in change and not isinstance(change[key], bool):
            raise InputDataError(f"{key} must be a boolean")
    for key in _RATING_KEYS:
        if key in change:
            value = change[key]
            if isinstance(value, bool) or value not in (0, 1, 2, 3, 4):
                raise InputDataError(f"{key} must be an integer in [0, 4]")
    if "BlurLevel" in change:
        value = change["BlurLevel"]
        # -1 = None (不模糊任何等级)
        if isinstance(value, bool) or value not in (-1, 0, 1, 2, 3, 4):
            raise InputDataError("BlurLevel must be an integer in [-1, 4]")
    if "DatabaseIdleCheckpointMinutes" in change:
        value = change["DatabaseIdleCheckpointMinutes"]
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 0 <= value <= 1440:
            raise InputDataError(
                "DatabaseIdleCheckpointMinutes must be an integer in [0, 1440]")
    if "ShowLevel" in change:
        levels = change["ShowLevel"]
        if (not isinstance(levels, list)
                or any(isinstance(v, bool) or v not in (0, 1, 2, 3, 4)
                       for v in levels)):
            raise InputDataError("ShowLevel must be a list of levels 0-4")
    if "SortBy" in change and change["SortBy"] not in SORT_BY_VALUES:
        raise InputDataError(
            f"SortBy must be one of: {', '.join(SORT_BY_VALUES)}")
    if "SortOrder" in change and change["SortOrder"] not in SORT_ORDER_VALUES:
        raise InputDataError(
            f"SortOrder must be one of: {', '.join(SORT_ORDER_VALUES)}")

    # ---- 外部服务 / 代理 / 下载 ----
    for key in _SECRET_KEYS:
        if key in change and not isinstance(change[key], str):
            raise InputDataError(f"{key} must be a string")
    if "ProxyType" in change and change["ProxyType"] not in _PROXY_TYPES:
        raise InputDataError(
            f"ProxyType must be one of: {', '.join(_PROXY_TYPES)}")
    if "CivitaiSiteDomain" in change \
            and change["CivitaiSiteDomain"] not in _CIVITAI_DOMAINS:
        raise InputDataError(
            "CivitaiSiteDomain must be one of: "
            + ", ".join(_CIVITAI_DOMAINS))
    for key in ("ProxyHost", "ProxyUsername"):
        if key in change and not isinstance(change[key], str):
            raise InputDataError(f"{key} must be a string")
    if "ProxyPort" in change:
        value = change["ProxyPort"]
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 0 <= value <= 65535:
            raise InputDataError("ProxyPort must be an integer in [0, 65535]")
    if change.get("ProxyEnabled") and (
            "ProxyHost" in change or "ProxyPort" in change):
        if not str(change.get("ProxyHost", "")).strip():
            raise InputDataError("ProxyHost is required when proxy is enabled")
        port = change.get("ProxyPort", 0)
        if not 1 <= int(port) <= 65535:
            raise InputDataError(
                "ProxyPort must be in [1, 65535] when proxy is enabled")
    for key, (minimum, maximum) in _DOWNLOAD_INT_RANGES.items():
        if key not in change:
            continue
        value = change[key]
        if isinstance(value, bool) or not isinstance(value, int) \
                or not minimum <= value <= maximum:
            raise InputDataError(
                f"{key} must be an integer in [{minimum}, {maximum}]")


@router.get("")
def get_settings(request: Request) -> dict:
    """获取全部配置 (机密字段以掩码返回) 。"""
    state = request.app.state.genesis
    return {"settings": _public_settings(state.config)}


@router.post("/update")
def update_settings(request: Request, body: SettingsUpdateRequest) -> dict:
    """更新配置 (只发送发生改变的字段) 。"""
    state = request.app.state.genesis
    change = _strip_unchanged_secrets(dict(body.change), state.config)
    _validate_change(change)
    if change:
        state.config.update_configs(change)
    return {"ok": True, "settings": _public_settings(state.config)}


@router.post("/civitai-key")
def set_civitai_key(request: Request, body: CivitaiApiKeyRequest) -> dict:
    """校验并保存 Civitai API-KEY; 校验失败时不写入配置。"""
    state = request.app.state.genesis
    key = body.api_key.strip()
    if not key:
        state.config.update_config("CivitaiApiKey", "")
        return {"ok": True, "valid": False, "cleared": True,
                "masked": civitai_api.mask_secret("")}
    result = civitai_api.validate_api_key(key)
    if result.get("valid"):
        state.config.update_config("CivitaiApiKey", key)
        return {
            "ok": True,
            "valid": True,
            "id": result.get("id"),
            "username": result.get("username"),
            "masked": civitai_api.mask_secret(key),
        }
    return {
        "ok": False,
        "valid": False,
        "error": result.get("error") or "API key validation failed",
        "status": result.get("status"),
    }


@router.get("/proxy/system")
def system_proxy() -> dict:
    """读取系统代理配置 (密码以掩码返回) 。"""
    detected = civitai_api.detect_system_proxy()
    if detected.get("found"):
        detected["ProxyPassword"] = civitai_api.mask_secret(
            detected.get("ProxyPassword"))
    return detected


@router.post("/proxy/test")
def test_proxy(request: Request, body: ProxyTestRequest) -> dict:
    """测试前端草稿中的代理配置 (不写入配置文件) 。"""
    state = request.app.state.genesis
    source = body.model_dump()
    source["ProxyEnabled"] = True
    current_password = state.config.get_config("ProxyPassword")
    password = source.get("ProxyPassword")
    if isinstance(password, str) and (
            "*****" in password
            or civitai_api.is_masked_secret(password, current_password)):
        source["ProxyPassword"] = current_password
    if not source.get("ProxyHost") or not source.get("ProxyPort"):
        raise InputDataError("Proxy host and port are required")
    return civitai_api.test_proxy(source)


@router.get("/thumbnail-cache")
def thumbnail_cache(request: Request) -> dict:
    """缩略图缓存占用统计。"""
    state = request.app.state.genesis
    stats = state.fm.folder_stats("/cache/image")
    return {"files": stats["files"], "bytes": stats["bytes"],
            "short_side": int(state.config.get_config(
                "ThumbnailShortSideSize"))}


@router.post("/thumbnail-cache/clear")
def clear_thumbnail_cache(request: Request) -> dict:
    """清空缩略图缓存 (目录随后重建为空) 。"""
    state = request.app.state.genesis
    try:
        state.fm.delete_folder("/cache", "image", confirm=True)
    except FMFileNotFound:
        pass
    try:
        state.fm.create_folder("/cache", "image")
    except NameConflictError:
        pass
    return {"ok": True, "files": 0, "bytes": 0}


def _collect_unique_shas(state) -> list[str]:
    """遍历路径表收集去重后的 SHA256 列表。"""
    seen: set[str] = set()
    result: list[str] = []
    for uuid, _rel in iter_gallery_tree(state):
        for row in state.db.list_files_by_path(uuid):
            info = state.db.get_info(int(row["info_id"])) or {}
            sha = info.get("sha256")
            if sha and sha not in seen:
                seen.add(sha)
                result.append(sha)
    return result


@router.post("/regenerate-thumbnails")
def regenerate_thumbnails(request: Request) -> dict:
    """重新生成全部缩略图 (后台异步执行, 立即返回任务数) 。"""
    state = request.app.state.genesis
    shas = _collect_unique_shas(state)

    def _run() -> None:
        submitted = 0
        for sha in shas:
            try:
                if state.thumb.submit_by_sha(sha, overwrite=True):
                    submitted += 1
            except Exception as exc:  # noqa: BLE001 单个失败不影响其余任务
                log.warning(f"Thumbnail regeneration failed for {sha}: {exc}")
        log.info(f"Thumbnail regeneration submitted: {submitted} tasks")

    threading.Thread(target=_run, name="thumb-regenerate", daemon=True).start()
    return {"ok": True, "files": len(shas)}

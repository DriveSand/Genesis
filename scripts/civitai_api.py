"""civitai_api.py —— Civitai / CivArchive 第三方服务客户端。

职责边界 (硬性) :
- 只发起网络请求, 不读写本地文件、不访问数据库;
- 统一读取 ConfigManager 中的 API-KEY 与代理配置 (由 main.py 注入);
- 站点域名取配置 CivitaiSiteDomain (civitai.com / civitai.red),
  连接失败时回退到另一个域名。

AIR URN 解析与收藏集查询适配自 CivitAI-Collection-Downloader (MIT),
见 THIRD_PARTY_LICENSES/CivitAI-Collection-Downloader/LICENSE。
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
from typing import Any
from urllib.parse import quote, urlparse

import requests

from exceptions import CivitaiError, CivitaiHTTPError
from scripts.logger import log

# ---- 站点常量 ----
CIVITAI_DOMAINS = ("civitai.com", "civitai.red")
CIVARCHIVE_BASE = "https://civarchive.com/api/v1"
CDN_BASE = "https://image.civitai.com"
# Civitai 图片 CDN 的公共路径段 (可从任意公开图片 URL 中提取;
# 固定值作为离线/首请求失败时的回退)
CDN_KEY = "xG1nkqKTMzGDvpLrqFT7WA"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0.0.0 Safari/537.36 Genesis/1.0")

REQUEST_TIMEOUT = 15
MEDIA_CONNECT_TIMEOUT = 15
MEDIA_READ_TIMEOUT = 60

_AIR_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_AIR_CACHE_LOCK = threading.Lock()
_AIR_TTL = 24 * 3600
_AIR_ERROR_TTL = 10 * 60

_config: Any = None


# ---------------------------------------------------------------------- #
# 配置注入
# ---------------------------------------------------------------------- #

def configure(config: Any) -> None:
    """注入 ConfigManager (只保存引用; 每次请求实时读取最新配置)。"""
    global _config
    _config = config


def _cfg(key: str, default: Any = None) -> Any:
    if _config is None:
        return default
    try:
        return _config.get_config(key)
    except Exception:  # noqa: BLE001 未初始化/缺键时使用默认值
        return default


def api_key() -> str:
    return str(_cfg("CivitaiApiKey", "") or "").strip()


def mask_secret(value: Any) -> str:
    """API-KEY / 密码的展示文本: 前 4 位 + 5 个 * + 后 4 位。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}*****{text[-4:]}"


def is_masked_secret(value: Any, current: Any) -> bool:
    """前端回传的展示文本是否等于当前值的掩码 (表示"未修改")。"""
    return (isinstance(value, str) and "*" in value
            and value == mask_secret(current))


# ---------------------------------------------------------------------- #
# 代理
# ---------------------------------------------------------------------- #

def _proxy_values(source: dict[str, Any] | None = None) -> dict[str, Any]:
    if source is not None:
        return source
    return {
        "ProxyEnabled": bool(_cfg("ProxyEnabled", False)),
        "ProxyType": str(_cfg("ProxyType", "http") or "http"),
        "ProxyHost": str(_cfg("ProxyHost", "") or ""),
        "ProxyPort": _cfg("ProxyPort", 0),
        "ProxyUsername": str(_cfg("ProxyUsername", "") or ""),
        "ProxyPassword": str(_cfg("ProxyPassword", "") or ""),
    }


def build_proxies(source: dict[str, Any] | None = None
                  ) -> dict[str, str] | None:
    """按配置构造 requests 的 proxies 参数; 未启用代理返回 None。"""
    cfg = _proxy_values(source)
    if not cfg.get("ProxyEnabled"):
        return None
    host = str(cfg.get("ProxyHost") or "").strip()
    try:
        port = int(cfg.get("ProxyPort") or 0)
    except (TypeError, ValueError):
        return None
    if not host or not 1 <= port <= 65535:
        return None

    proxy_type = str(cfg.get("ProxyType") or "http").lower()
    protocol = "socks5h" if proxy_type == "socks5" else "http"
    auth = ""
    username = str(cfg.get("ProxyUsername") or "")
    if username:
        password = str(cfg.get("ProxyPassword") or "")
        auth = f"{quote(username, safe='')}:{quote(password, safe='')}@"
    url = f"{protocol}://{auth}{host}:{port}"
    return {"http": url, "https": url}


def _request_proxies(source: dict[str, Any] | None = None
                     ) -> dict[str, str | None]:
    """requests 的 proxies 参数。

    未启用代理时返回显式 None 字典, 以屏蔽 HTTP(S)_PROXY 环境变量:
    代理是否启用必须完全由本程序配置决定。
    """
    proxies = build_proxies(source)
    if proxies is None:
        return {"http": None, "https": None}
    return proxies


def detect_system_proxy() -> dict[str, Any]:
    """读取系统代理 (Windows 注册表 / 环境变量)。"""
    from urllib.request import getproxies

    try:
        proxies = getproxies()
    except Exception as exc:  # noqa: BLE001
        log.warning(f"System proxy detection failed: {exc}")
        return {"found": False}
    if not proxies:
        return {"found": False}

    # 优先级: socks5 / socks / https / http
    for key in ("socks5", "socks", "https", "http"):
        raw = proxies.get(key)
        if not raw:
            continue
        text = str(raw).strip()
        if "://" not in text:
            text = "http://" + text
        try:
            parsed = urlparse(text)
            host = parsed.hostname or ""
            port = parsed.port or (1080 if key.startswith("socks") else 8080)
        except ValueError:
            continue
        if not host:
            continue
        proxy_type = "socks5" if key.startswith("socks") else "http"
        return {
            "found": True,
            "ProxyType": proxy_type,
            "ProxyHost": host,
            "ProxyPort": port,
            "ProxyUsername": parsed.username or "",
            "ProxyPassword": parsed.password or "",
        }
    return {"found": False}


def test_proxy(source: dict[str, Any] | None = None) -> dict[str, Any]:
    """测试代理主机可访问性与代理可用性。

    source 为空时使用已保存配置; 否则使用前端草稿 (不影响配置文件)。
    """
    cfg = _proxy_values(source)
    if source is not None and not cfg.get("ProxyEnabled"):
        cfg = dict(cfg, ProxyEnabled=True)
    host = str(cfg.get("ProxyHost") or "").strip()
    try:
        port = int(cfg.get("ProxyPort") or 0)
    except (TypeError, ValueError):
        port = 0
    steps: list[dict[str, Any]] = []

    if not host or not 1 <= port <= 65535:
        return {"ok": False, "steps": [{
            "name": "代理配置", "ok": False,
            "message": "Host or port is empty or invalid", "ms": 0,
        }]}

    started = time.time()
    try:
        with socket.create_connection((host, port), timeout=6):
            pass
        steps.append({
            "name": "代理主机可访问性", "ok": True,
            "message": f"{host}:{port} reachable",
            "ms": int((time.time() - started) * 1000),
        })
    except OSError as exc:
        steps.append({
            "name": "代理主机可访问性", "ok": False,
            "message": f"{host}:{port} unreachable: {exc}",
            "ms": int((time.time() - started) * 1000),
        })
        return {"ok": False, "steps": steps}

    proxies = _request_proxies(dict(cfg, ProxyEnabled=True))
    started = time.time()
    try:
        resp = requests.get(
            site_base_url() + "/api/v1/models",
            params={"limit": 1}, headers={"User-Agent": USER_AGENT},
            proxies=proxies, timeout=15)
        # 收到 HTTP 响应即说明代理链路可用; 4xx 可能是站点限制而非代理故障
        ok = resp.status_code < 500
        steps.append({
            "name": "代理可用性", "ok": ok,
            "message": f"HTTP {resp.status_code}",
            "ms": int((time.time() - started) * 1000),
        })
    except requests.RequestException as exc:
        message = str(exc)
        password = str(cfg.get("ProxyPassword") or "")
        if password:
            message = message.replace(password, "*****")
        steps.append({
            "name": "代理可用性", "ok": False,
            "message": message,
            "ms": int((time.time() - started) * 1000),
        })
    return {"ok": all(step["ok"] for step in steps), "steps": steps}


# ---------------------------------------------------------------------- #
# 站点请求
# ---------------------------------------------------------------------- #

def _headers(api_key_value: str | None = None) -> dict[str, str]:
    key = api_key_value if api_key_value is not None else api_key()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    return headers


def site_domain() -> str:
    """当前选择的 Civitai 站点域名 (配置值非法时回退 civitai.com)。"""
    value = str(_cfg("CivitaiSiteDomain", "civitai.com") or "").strip().lower()
    return value if value in CIVITAI_DOMAINS else "civitai.com"


def site_base_url() -> str:
    return f"https://{site_domain()}"


def _candidate_domains() -> list[str]:
    first = site_domain()
    return [first] + [domain for domain in CIVITAI_DOMAINS if domain != first]


def civitai_request(method: str, path: str,
                    api_key_value: str | None = None,
                    params: dict[str, Any] | None = None,
                    json_body: Any = None,
                    timeout: int = REQUEST_TIMEOUT,
                    stream: bool = False) -> requests.Response:
    """向 Civitai 站点 API 发请求; 连接失败时自动切换镜像域名。"""
    errors: list[str] = []
    for domain in _candidate_domains():
        url = f"https://{domain}{path}"
        try:
            resp = requests.request(
                method, url, params=params, json=json_body,
                headers=_headers(api_key_value), proxies=_request_proxies(),
                timeout=timeout, stream=stream)
        except requests.RequestException as exc:
            errors.append(f"{domain}: {exc}")
            continue
        if resp.status_code >= 400:
            text = ""
            try:
                text = resp.text[:300]
            except Exception:  # noqa: BLE001
                pass
            raise CivitaiHTTPError(
                resp.status_code,
                f"Civitai {method} {path} failed: HTTP {resp.status_code} "
                f"{text}")
        return resp
    raise CivitaiError(
        f"Civitai request failed on all domains: {'; '.join(errors)}")


def civitai_json(method: str, path: str, **kwargs: Any) -> Any:
    resp = civitai_request(method, path, **kwargs)
    try:
        return resp.json()
    except ValueError as exc:
        raise CivitaiError(f"Invalid Civitai JSON response: {exc}") from exc


def media_request(url: str, *, range_header: str | None = None,
                  stream: bool = True, timeout: tuple[int, int] | None = None
                  ) -> requests.Response:
    """请求媒体 CDN (图片/视频/音频); 统一携带代理。

    仅向 Civitai 域名发送 API-KEY, 避免收藏集内的外部 URL 造成凭据泄露。
    """
    host = (urlparse(url).hostname or "").lower()
    is_civitai = host.endswith("civitai.com") or host.endswith("civitai.red")
    headers = _headers() if is_civitai else _headers("")
    headers["Accept-Encoding"] = "identity"
    if range_header:
        headers["Range"] = range_header
    return requests.get(
        url, headers=headers, proxies=_request_proxies(),
        timeout=timeout or (MEDIA_CONNECT_TIMEOUT, MEDIA_READ_TIMEOUT),
        stream=stream, allow_redirects=True)


# ---------------------------------------------------------------------- #
# API-KEY 校验
# ---------------------------------------------------------------------- #

def validate_api_key(api_key_value: str) -> dict[str, Any]:
    """访问 /api/v1/me 校验 API-KEY; 返回 {valid, id, username, error}。"""
    key = str(api_key_value or "").strip()
    if not key:
        return {"valid": False, "error": "API key is empty"}
    try:
        data = civitai_json("GET", "/api/v1/me", api_key_value=key)
    except CivitaiHTTPError as exc:
        return {"valid": False, "status": exc.status, "error": str(exc)}
    except CivitaiError as exc:
        return {"valid": False, "error": str(exc)}
    if not isinstance(data, dict):
        return {"valid": False, "error": "Unexpected /me response"}
    return {
        "valid": True,
        "id": data.get("id"),
        "username": data.get("username"),
        "tier": data.get("tier"),
    }


# ---------------------------------------------------------------------- #
# AIR URN
# ---------------------------------------------------------------------- #

_AIR_PREFIX_RE = re.compile(r"^(?:urn:air:|air:)", re.I)


def parse_air(air: str) -> dict[str, Any] | None:
    """解析 AIR URN。

    格式: urn:air:{ecosystem}:{type}:{source}:{id}[@{version}]
          [+{fileId}][.{format}]
    """
    text = str(air or "").strip()
    if not text:
        return None
    text = _AIR_PREFIX_RE.sub("", text)
    parts = text.split(":", 3)
    if len(parts) < 4:
        return None
    ecosystem, model_type, source, rest = parts
    file_id = None
    file_format = None
    if "." in rest:
        rest, file_format = rest.rsplit(".", 1)
    if "+" in rest:
        rest, file_id = rest.split("+", 1)
    if "@" in rest:
        model_id, version_id = rest.split("@", 1)
    else:
        model_id, version_id = rest, None
    if not model_id:
        return None
    return {
        "raw": str(air).strip(),
        "ecosystem": ecosystem,
        "type": model_type,
        "source": source.lower(),
        "model_id": model_id,
        "version_id": version_id,
        "file_id": file_id,
        "file_format": file_format,
    }


def _cache_get(key: str) -> dict[str, Any] | None:
    with _AIR_CACHE_LOCK:
        item = _AIR_CACHE.get(key)
    if item is None:
        return None
    saved, value = item
    ttl = _AIR_TTL if not value.get("error") else _AIR_ERROR_TTL
    if time.time() - saved > ttl:
        with _AIR_CACHE_LOCK:
            _AIR_CACHE.pop(key, None)
        return None
    return dict(value)


def _cache_put(key: str, value: dict[str, Any]) -> None:
    with _AIR_CACHE_LOCK:
        _AIR_CACHE[key] = (time.time(), dict(value))


def _normalize_civitai_version(data: dict[str, Any],
                               parsed: dict[str, Any]) -> dict[str, Any]:
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    model_id = data.get("modelId") or parsed.get("model_id")
    version_id = data.get("id") or parsed.get("version_id")
    page_url = (f"{site_base_url()}/models/{model_id}"
                f"?modelVersionId={version_id}")
    return {
        "air": data.get("air") or parsed.get("raw") or "",
        "source": "civitai",
        "model_id": model_id,
        "version_id": version_id,
        "model_name": model.get("name") or "",
        "version_name": data.get("name") or "",
        "type": model.get("type") or parsed.get("type") or "",
        "base_model": data.get("baseModel") or "",
        "download_url": data.get("downloadUrl") or "",
        "page_url": page_url,
        "error": "",
    }


def _normalize_civarchive(data: dict[str, Any],
                          parsed: dict[str, Any]) -> dict[str, Any]:
    version = data.get("version") if isinstance(data.get("version"), dict) else {}
    model_id = data.get("id") or parsed.get("model_id")
    version_id = version.get("id") or parsed.get("version_id")
    model_name = str(data.get("name") or "")
    version_name = str(version.get("name") or "")
    # CivArchive 的模型名常带 " - {版本名}" 后缀; 去掉以保持与 Civitai 一致
    if model_name and version_name:
        suffix = " - " + version_name
        if model_name.endswith(suffix):
            model_name = model_name[:-len(suffix)].strip()
    return {
        "air": parsed.get("raw") or "",
        "source": "civarchive",
        "model_id": model_id,
        "version_id": version_id,
        "model_name": model_name,
        "version_name": version_name,
        "type": data.get("type") or parsed.get("type") or "",
        "base_model": version.get("base_model") or "",
        "download_url": version.get("download_url") or "",
        "page_url": (f"https://civarchive.com/civitai/models/{model_id}"
                     if model_id else ""),
        "error": "",
    }


def _civarchive_lookup(parsed: dict[str, Any]) -> dict[str, Any] | None:
    model_id = parsed.get("model_id")
    version_id = parsed.get("version_id")
    if not model_id:
        return None
    if version_id:
        path = f"/civitai/models/{model_id}/versions/{version_id}"
    else:
        path = f"/civitai/models/{model_id}"
    try:
        resp = requests.get(CIVARCHIVE_BASE + path,
                            headers={"User-Agent": USER_AGENT,
                                     "Accept": "application/json"},
                            proxies=_request_proxies(),
                            timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        log.debug(f"CivArchive lookup failed: {exc}")
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return _normalize_civarchive(data, parsed)


def resolve_air(air: str) -> dict[str, Any]:
    """把 AIR 解析为模型名/版本名。

    优先 Civitai /model-versions/{id}; 失败时回退 CivArchive。
    任何失败都返回带 error 字段的结构, 永不抛异常 (解析器可安全调用)。
    """
    parsed = parse_air(air)
    if parsed is None:
        return {"air": str(air or ""), "model_name": str(air or ""),
                "version_name": "", "error": "Invalid AIR"}
    source = parsed.get("source") or ""
    if source not in ("civitai", "civitai-r2"):
        return {**parsed, "model_name": str(air), "version_name": "",
                "error": f"Unsupported AIR source: {source}"}

    cache_key = (f"{parsed.get('model_id')}@{parsed.get('version_id')}"
                 if parsed.get("version_id") else
                 f"{parsed.get('model_id')}")
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    result: dict[str, Any] | None = None
    version_id = parsed.get("version_id")
    model_id = parsed.get("model_id")
    try:
        if version_id:
            data = civitai_json(
                "GET", f"/api/v1/model-versions/{version_id}",
                api_key_value=api_key())
            if isinstance(data, dict):
                result = _normalize_civitai_version(data, parsed)
        elif model_id:
            data = civitai_json(
                "GET", f"/api/v1/models/{model_id}",
                api_key_value=api_key())
            if isinstance(data, dict):
                versions = data.get("modelVersions") or []
                latest = versions[0] if versions else {}
                result = {
                    "air": parsed.get("raw") or "",
                    "source": "civitai",
                    "model_id": data.get("id") or model_id,
                    "version_id": latest.get("id"),
                    "model_name": data.get("name") or "",
                    "version_name": latest.get("name") or "",
                    "type": data.get("type") or parsed.get("type") or "",
                    "base_model": latest.get("baseModel") or "",
                    "download_url": latest.get("downloadUrl") or "",
                    "page_url": f"{site_base_url()}/models/{model_id}",
                    "error": "",
                }
    except CivitaiHTTPError as exc:
        log.debug(f"Civitai AIR lookup failed ({exc.status}): {air}")
    except CivitaiError as exc:
        log.debug(f"Civitai AIR lookup failed: {air} ({exc})")

    if result is None:
        result = _civarchive_lookup(parsed)

    if result is None:
        result = {
            "air": parsed.get("raw") or str(air),
            "source": "",
            "model_id": parsed.get("model_id"),
            "version_id": parsed.get("version_id"),
            "model_name": str(air),
            "version_name": "",
            "type": parsed.get("type") or "",
            "base_model": "",
            "download_url": "",
            "page_url": "",
            "error": "AIR not found on Civitai or CivArchive",
        }
    _cache_put(cache_key, result)
    return result


# ---------------------------------------------------------------------- #
# 远程生成元数据 (下载时优先使用)
# ---------------------------------------------------------------------- #

_RESOURCE_KINDS = {
    "checkpoint": "checkpoints",
    "model": "checkpoints",
    "lora": "loras",
    "lycoris": "loras",
    "embedding": "embeddings",
    "textualinversion": "embeddings",
    "vae": "vaes",
    "upscaler": "upscales",
    "upscale": "upscales",
}


def _resource_kind(value: Any) -> str | None:
    text = str(value or "").strip().lower().replace(" ", "").replace("_", "")
    return _RESOURCE_KINDS.get(text)


def resolve_version(version_id: Any,
                    model_id_hint: Any = None) -> dict[str, Any]:
    """按模型版本 id 解析模型名/版本名 (带缓存)。"""
    if version_id is None:
        return {}
    key = f"version:{version_id}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    parsed = {
        "raw": "",
        "model_id": model_id_hint,
        "version_id": str(version_id),
        "type": "",
    }
    result: dict[str, Any] | None = None
    try:
        data = civitai_json(
            "GET", f"/api/v1/model-versions/{version_id}",
            api_key_value=api_key())
        if isinstance(data, dict):
            result = _normalize_civitai_version(data, parsed)
    except CivitaiHTTPError as exc:
        log.debug(f"Civitai version lookup failed ({exc.status}): "
                  f"{version_id}")
    except CivitaiError as exc:
        log.debug(f"Civitai version lookup failed: {version_id} ({exc})")
    if result is None and model_id_hint:
        parsed["model_id"] = model_id_hint
        result = _civarchive_lookup(parsed)
    if result is None:
        result = {
            "model_id": model_id_hint,
            "version_id": version_id,
            "model_name": "",
            "version_name": "",
            "type": "",
            "page_url": "",
            "error": "Model version not found",
        }
    _cache_put(key, result)
    return result


def _meta_dict(item: dict[str, Any]) -> dict[str, Any] | None:
    meta = item.get("meta")
    if not isinstance(meta, dict):
        return None
    inner = meta.get("meta")
    return inner if isinstance(inner, dict) else meta


def extract_generation_metadata(item: dict[str, Any]
                                ) -> dict[str, Any] | None:
    """从 Civitai 媒体条目的 meta 中提取生成参数与模型。"""
    meta = _meta_dict(item)
    if not meta:
        return None

    def text(value: Any) -> str:
        return str(value).strip() if isinstance(value, str) else ""

    def number(value: Any) -> int | float | None:
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value) if float(value).is_integer() else float(value)
        except (TypeError, ValueError):
            return None

    result: dict[str, Any] = {}
    prompt = text(meta.get("prompt"))
    negative = text(meta.get("negativePrompt"))
    sampler = text(meta.get("sampler"))
    scheduler = text(meta.get("scheduler")) or text(meta.get("Schedule type"))
    if prompt:
        result["positive_prompt"] = prompt
    if negative:
        result["negative_prompt"] = negative
    if sampler:
        result["sampler"] = sampler
    if scheduler:
        result["scheduler"] = scheduler
    for source_key, target_key in (("seed", "seed"), ("steps", "steps"),
                                   ("cfgScale", "cfg"), ("cfg", "cfg")):
        if target_key in result:
            continue
        value = number(meta.get(source_key))
        if value is not None:
            result[target_key] = value
    result["tool"] = "Civitai"

    resources = (meta.get("civitaiResources") or meta.get("resources")
                 or item.get("civitaiResources") or item.get("resources")
                 or [])
    if not isinstance(resources, list):
        resources = []
    models: dict[str, list[dict[str, Any]]] = {
        "checkpoints": [], "loras": [], "embeddings": [],
        "vaes": [], "upscales": [],
    }
    seen: set[tuple] = set()
    for resource in resources:
        if not isinstance(resource, dict):
            continue
        kind = _resource_kind(resource.get("type"))
        version_id = (resource.get("modelVersionId")
                      or resource.get("modelVersionID")
                      or resource.get("versionId"))
        model_hint = (resource.get("modelId")
                      or resource.get("modelID"))
        name = str(resource.get("modelName")
                   or resource.get("name") or "").strip()
        version = str(resource.get("modelVersionName")
                      or resource.get("version") or "").strip()
        url = str(resource.get("url") or "").strip()
        if (not kind or not name or not version or not url) and version_id:
            resolved = resolve_version(version_id, model_hint)
            kind = kind or _resource_kind(resolved.get("type"))
            name = name or str(resolved.get("model_name") or "").strip()
            version = version or str(
                resolved.get("version_name") or "").strip()
            url = url or str(resolved.get("page_url") or "").strip()
        if not kind or not name:
            continue
        identity = (kind, name, version)
        if identity in seen:
            continue
        seen.add(identity)
        entry: dict[str, Any] = {
            "name": name,
            "version": version,
            "url": url,
        }
        if kind == "loras":
            try:
                weight = float(resource.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = 1.0
            resource_type = str(resource.get("type") or "").strip().lower()
            entry["weight"] = weight
            entry["model_type"] = 1 if resource_type == "lycoris" else 0
        models[kind].append(entry)
    if any(models.values()):
        result["models"] = models
    return result or None


def fetch_generation_metadata(item: dict[str, Any]
                              ) -> dict[str, Any] | None:
    """获取条目完整的远程生成元数据。

    列表项已含提示词与模型时直接使用; 否则请求 image.getGenerationData。
    """
    fields = extract_generation_metadata(item)
    has_prompt = bool(fields and fields.get("positive_prompt"))
    has_models = bool(fields and fields.get("models"))
    if has_prompt and has_models:
        return fields
    item_id = item.get("id")
    if item_id is None:
        return fields
    gen_data = get_image_generation_data(item_id)
    if not gen_data:
        return fields
    detailed = extract_generation_metadata(gen_data)
    if not detailed:
        return fields
    if not fields:
        return detailed
    merged = dict(fields)
    merged.update({key: value for key, value in detailed.items() if value})
    return merged


# ---------------------------------------------------------------------- #
# 用户收藏集 (Civitai tRPC, 非公开授权接口)
# ---------------------------------------------------------------------- #

def _decode_devalue(root: Any) -> Any:
    """解码 superjson/devalue 序列化数组 (image.getInfinite 的返回格式)。"""
    if not isinstance(root, list) or not root:
        return None

    def resolve(index: int) -> Any:
        if index == -1:
            return None
        value = root[index]
        if isinstance(value, dict):
            return {key: resolve(val) for key, val in value.items()}
        if isinstance(value, list):
            if not value:
                return []
            if isinstance(value[0], str):
                # 类型标记: ["Date", "..."] 等, 取载荷
                return value[1] if len(value) >= 2 else None
            return [resolve(item) for item in value]
        return value

    return resolve(0)


def _trpc_get(method: str, payload: dict[str, Any],
              api_key_value: str | None = None) -> Any:
    # 由 requests 对 input 参数编码一次; 此处不能再手动 quote,
    # 否则百分号会被二次编码 (tRPC 无法解析)。
    data = civitai_json(
        "GET", f"/api/trpc/{method}",
        params={"input": json.dumps(payload, separators=(",", ":"))},
        api_key_value=api_key_value)
    if not isinstance(data, dict):
        raise CivitaiError(f"Unexpected tRPC response for {method}")
    result = data.get("result") or {}
    if isinstance(result, dict) and result.get("error"):
        raise CivitaiError(f"tRPC {method} error: {result.get('error')}")
    body = (result.get("data") or {}) if isinstance(result, dict) else {}
    if isinstance(body, dict):
        return body.get("json")
    if isinstance(body, str):
        try:
            return _decode_devalue(json.loads(body))
        except (ValueError, TypeError, IndexError) as exc:
            raise CivitaiError(
                f"Failed to decode tRPC {method} response: {exc}") from exc
    return body or None


def get_user_collections() -> list[dict[str, Any]]:
    """获取当前 API-KEY 用户的全部收藏集。"""
    key = api_key()
    if not key:
        raise CivitaiError("Civitai API key is not configured")
    data = _trpc_get("collection.getAllUser", {"json": {}}, key)
    if not isinstance(data, list):
        return []
    result: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        count = item.get("itemCount")
        if count is None and isinstance(item.get("_count"), dict):
            count = item["_count"].get("collectionItems")
        cover = (item.get("coverImageUrl") or item.get("image")
                 or item.get("cover"))
        if isinstance(cover, dict):
            cover = cover.get("url")
        result.append({
            "id": item.get("id"),
            "name": item.get("name") or f"Collection {item.get('id')}",
            "type": item.get("type") or "Collection",
            "nsfw": bool(item.get("nsfw")),
            "itemCount": int(count) if isinstance(count, (int, float)) else None,
            "cover": cover,
            "description": item.get("description") or "",
        })
    return result


def get_image_details(image_id: Any) -> dict[str, Any] | None:
    """获取单个图片/视频的完整字段 (列表项缺少下载 URL 时使用)。"""
    if image_id is None:
        return None
    key = api_key()
    if not key:
        return None
    try:
        data = _trpc_get(
            "image.get", {"json": {"id": int(image_id), "authed": True}}, key)
    except (CivitaiError, TypeError, ValueError) as exc:
        log.debug(f"Civitai image detail failed: {image_id} ({exc})")
        return None
    return data if isinstance(data, dict) else None


def get_image_generation_data(image_id: Any) -> dict[str, Any] | None:
    """获取单张图片的生成数据 (提示词、生成参数与模型资源)。"""
    if image_id is None:
        return None
    key = api_key()
    if not key:
        return None
    try:
        data = _trpc_get(
            "image.getGenerationData",
            {"json": {"id": int(image_id), "authed": True}}, key)
    except (CivitaiError, TypeError, ValueError) as exc:
        log.debug(f"Civitai generation data failed: {image_id} ({exc})")
        return None
    return data if isinstance(data, dict) else None


RATING_NAMES = ("G", "PG-13", "R", "X", "XXX")
_RATING_STRINGS = {
    "none": 0, "g": 0,
    "soft": 1, "pg-13": 1, "pg13": 1,
    "mature": 2, "r": 2,
    "x": 3,
    "xxx": 4,
}


def rating_of(item: dict[str, Any]) -> int:
    """把 Civitai 条目分级转换为 0..4 (G / PG-13 / R / X / XXX)。

    Civitai browsingLevel 位掩码: 1,2,4,8,16 分别对应上述五级;
    字符串 nsfwLevel 为 None / Soft / Mature / X。
    """
    value = item.get("nsfwLevel")
    if value is None:
        value = item.get("browsingLevel")
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        if value <= 0:
            return 0
        for level in range(4, -1, -1):
            if value & (1 << level):
                return level
        return 0
    if isinstance(value, str):
        return _RATING_STRINGS.get(value.strip().lower(), 0)
    return 0


def browsing_level(ratings: list[int]) -> int:
    """把前端选择的 0..4 分级列表转换为 Civitai browsingLevel 位掩码。"""
    mask = 0
    for rating in ratings:
        if isinstance(rating, int) and not isinstance(rating, bool) \
                and 0 <= rating <= 4:
            mask |= 1 << rating
    return mask


def get_collection_items(collection_id: int, cursor: Any = None,
                         browsing_level_mask: int = 31
                         ) -> tuple[list[dict[str, Any]], Any]:
    """获取收藏集的一页媒体条目; 返回 (items, next_cursor)。"""
    key = api_key()
    if not key:
        raise CivitaiError("Civitai API key is not configured")
    request_data: dict[str, Any] = {
        "json": {
            "collectionId": int(collection_id),
            "period": "AllTime",
            "sort": "Newest",
            # 1(G)+2(PG-13)+4(R)+8(X)+16(XXX)
            "browsingLevel": int(browsing_level_mask) or 31,
            "include": ["cosmetics"],
            "cursor": cursor,
            "authed": True,
        }
    }
    if cursor is None:
        # Civitai tRPC 查询缓存要求首帧显式携带 undefined 游标
        request_data["meta"] = {"values": {"cursor": ["undefined"]}}
    data = _trpc_get("image.getInfinite", request_data, key)
    if not isinstance(data, dict):
        return [], None
    items = data.get("items")
    if not isinstance(items, list):
        items = []
    return [item for item in items if isinstance(item, dict)], data.get("nextCursor")


# ---------------------------------------------------------------------- #
# 媒体条目规范化与下载 URL
# ---------------------------------------------------------------------- #

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
    "audio/mp4": ".m4a",
}


def sanitize_filename(name: str, fallback: str) -> str:
    text = _INVALID_FILENAME_RE.sub("_", str(name or "")).strip()
    text = text.replace(" ", "_")
    if not text:
        text = fallback
    if len(text) > 200:
        stem, dot, ext = text.rpartition(".")
        if dot and len(ext) <= 10:
            text = stem[:200 - len(ext) - 1] + "." + ext
        else:
            text = text[:200]
    return text


def _extension_for(mime: str, url: str, media_type: str) -> str:
    mime = (mime or "").lower().split(";", 1)[0].strip()
    if mime in _MIME_EXTENSIONS:
        return _MIME_EXTENSIONS[mime]
    path = urlparse(url).path
    if "." in path.rsplit("/", 1)[-1]:
        ext = "." + path.rsplit(".", 1)[-1].lower()
        if 2 <= len(ext) <= 10:
            return ext
    if media_type == "video":
        return ".mp4"
    if media_type == "audio":
        return ".mp3"
    return ".jpg"


def media_type_of(item: dict[str, Any]) -> str:
    value = str(item.get("type") or "").lower()
    if value in ("image", "video", "audio"):
        return value
    mime = str(item.get("mimeType") or item.get("mime_type") or "").lower()
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    return "image"


def download_info(item: dict[str, Any]) -> dict[str, Any] | None:
    """把 tRPC 媒体条目转换为可直接下载的 {url, filename, mime, type}。"""
    media_type = media_type_of(item)
    mime = str(item.get("mimeType") or item.get("mime_type") or "")
    if not mime:
        mime = {"image": "image/jpeg", "video": "video/mp4",
                "audio": "audio/mpeg"}[media_type]
    url = item.get("videoUrl") if media_type == "video" else None
    if not url:
        url = item.get("url")
    if not isinstance(url, str) or not url.strip():
        return None
    url = url.strip()

    metadata = item.get("metadata")
    width = item.get("width")
    if width is None and isinstance(metadata, dict):
        width = metadata.get("width")
    if not url.lower().startswith(("http://", "https://")):
        path = url.lstrip("/")
        if path.startswith(CDN_KEY + "/"):
            url = f"{CDN_BASE}/{path}"
        else:
            url = f"{CDN_BASE}/{CDN_KEY}/{path}"
        lowered = url.lower()
        if not any(token in lowered for token in
                   ("original=true", "width=", "transcode=", "format=")):
            if media_type == "video" and width:
                url = f"{url}/width={width}"
            else:
                url = f"{url}/original=true"
    elif media_type == "video":
        lowered = url.lower()
        if not any(token in lowered for token in
                   ("width=", "transcode=", "format=", "original=true")):
            if "image.civitai.com" in lowered:
                url = url.rstrip("/") + "/original=true"
            else:
                url += ("&" if "?" in url else "?") + "original=true"

    media_id = item.get("id")
    fallback = f"civitai-{media_id}" if media_id is not None else "civitai-media"
    base_name = sanitize_filename(str(item.get("name") or ""), fallback)
    # 统一以 MIME 对应的扩展名为准 (原文件名可能带错误扩展名)
    stem, dot, _ext = base_name.rpartition(".")
    if dot and len(_ext) <= 10:
        base_name = stem
    extension = _extension_for(mime, url, media_type)
    filename = sanitize_filename(base_name + extension, fallback + extension)
    return {
        "id": media_id,
        "url": url,
        "filename": filename,
        "mime": mime,
        "type": media_type,
        "width": width,
        "height": item.get("height"),
        "nsfw_level": item.get("nsfwLevel"),
        "rating": rating_of(item),
        "hash": item.get("hash"),
    }

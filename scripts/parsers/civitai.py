"""civitai.py —— Civitai 在线生成 / 在线高清修复解析器。

Civitai 在线工作流把 ComfyUI API 节点图写入 JPEG/WEBP 的 EXIF
UserComment (JSON), 节点图中的模型引用使用 AIR URN
(urn:air:sdxl:checkpoint:civitai:{modelId}@{versionId})。

本解析器复用 ComfyUI 的工作流解析逻辑, 再把 AIR URN 解析为
Civitai 模型名与版本名 (带缓存; 失败时保留 AIR 原文)。

硬性约束: 无文件 I/O、无 SQL。AIR 解析只发网络请求。
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from scripts import civitai_api
from scripts.logger import log
from scripts.parsers import comfyui

if TYPE_CHECKING:
    from scripts.parsers import RawMetadata

TOOL_NAME = "Civitai"

_MODEL_KEYS = ("checkpoints", "loras", "embeddings", "vaes", "upscales")


def can_parse(raw: "RawMetadata") -> bool:
    """UserComment 是否为 Civitai 写入的 JSON 工作流。"""
    text = (raw.user_comment or "").strip()
    if not text.startswith("{"):
        return False
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    if "extraMetadata" in data or "resource-stack" in data:
        return True
    return "urn:air:" in text.lower()


def parse(raw: "RawMetadata") -> dict[str, Any]:
    """解析 Civitai JSON 工作流并解析 AIR 引用。"""
    try:
        data = json.loads(raw.user_comment or "{}")
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid Civitai UserComment JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Civitai UserComment is not a JSON object")

    nodes = {
        str(key): value
        for key, value in data.items()
        if isinstance(value, dict)
        and isinstance(value.get("class_type"), str)
    }
    result = comfyui.parse_nodes(nodes, raw)
    if not result:
        result = _fallback_from_extra(data)
    if not result:
        return {}
    _resolve_models(result)
    return result


def _fallback_from_extra(data: dict[str, Any]) -> dict[str, Any]:
    """节点图缺失时, 尝试从 extraMetadata JSON 恢复基础参数。"""
    extra = data.get("extraMetadata")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except (ValueError, TypeError):
            extra = None
    if not isinstance(extra, dict):
        return {}
    positive = str(extra.get("prompt") or "")
    negative = str(extra.get("negativePrompt") or "")
    if not (positive or negative):
        return {}
    def as_int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def as_float(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    return {
        "positive_prompt": positive.strip(),
        "negative_prompt": negative.strip(),
        "seed": as_int(extra.get("seed")),
        "steps": as_int(extra.get("steps")),
        "cfg": as_float(extra.get("cfgScale")),
        "sampler": str(extra.get("sampler") or ""),
        "scheduler": str(extra.get("scheduler") or ""),
        "note": "",
        "models": {
            "checkpoints": [],
            "loras": [],
            "embeddings": [],
            "vaes": [],
            "upscales": [],
        },
    }


def _resolve_models(result: dict[str, Any]) -> None:
    """把模型条目中的 AIR URN 替换为模型名与版本名。"""
    models = result.get("models")
    if not isinstance(models, dict):
        return
    for kind in _MODEL_KEYS:
        entries = models.get(kind)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name or civitai_api.parse_air(name) is None:
                continue
            info = civitai_api.resolve_air(name)
            resolved_name = str(info.get("model_name") or "").strip()
            resolved_version = str(info.get("version_name") or "").strip()
            if not resolved_name or resolved_name == name:
                # 解析失败: 保留 AIR 原文, 避免写入空模型名
                log.debug(f"AIR resolution failed, keeping raw value: {name}")
                continue
            entry["name"] = resolved_name
            entry["version"] = resolved_version
            page_url = str(info.get("page_url") or "").strip()
            if page_url and not entry.get("url"):
                entry["url"] = page_url

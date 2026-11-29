"""下载流程: cache/download 临时文件 -> 目标目录 -> 入库 / 元数据合并。

网络下载由 web 层的 Civitai 服务完成; 本模块只负责:
- 在 data/cache/download 创建/清理临时文件;
- 校验 SHA256、按文件名冲突策略移动到 /gallery;
- 写 file/info 记录, 并按策略合并解析出的元数据。
"""
from __future__ import annotations

import io
import os
import threading
import uuid as uuid_lib
from typing import TYPE_CHECKING, Any, Literal

from exceptions import (
    CrossRootError,
    FileManagerError,
    InvalidPathError,
    SHA256Error,
)
from scripts.file_manager.db_helpers import META_UPDATABLE_FIELDS
from scripts.file_manager.disk_utils import copy_verified, unique_name
from scripts.file_manager.path_utils import guess_mime, split_logical_path
from scripts.file_manager.whitelist import OpType
from scripts.image_probe import probe_image_size
from scripts.logger import log
from scripts.sha256 import EMPTY_SHA256

if TYPE_CHECKING:
    from scripts.file_manager.manager import FileManager

FilePolicy = Literal["skip", "overwrite", "rename"]
MetadataPolicy = Literal["overwrite", "keep", "merge"]

_EMPTY_VALUES = (None, "", 0, 0.0)


class DownloadService:
    """下载临时文件与最终入库流程。"""

    def __init__(self, manager: "FileManager") -> None:
        self._mgr = manager
        self._folder = os.path.join(manager.cache_root, "download")
        os.makedirs(self._folder, exist_ok=True)
        self._map: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()
        # 同一目录下多个文件并发入库时串行化"检查名称 -> 移动"过程
        self._import_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # 临时文件
    # ------------------------------------------------------------------ #

    def open_download_file(
            self, original_filename: str) -> tuple[str, io.BufferedWriter]:
        """创建下载临时文件并返回 (临时名, 可写流)。"""
        if (not original_filename or "/" in original_filename
                or "\\" in original_filename or ".." in original_filename):
            raise InvalidPathError(
                f"Invalid download filename: {original_filename!r}")
        os.makedirs(self._folder, exist_ok=True)
        temp_name = str(uuid_lib.uuid4())
        with self._lock:
            self._map[temp_name] = {"original_name": original_filename}
        stream = open(os.path.join(self._folder, temp_name), "wb")
        return temp_name, stream

    def discard_download(self, temp_name: str) -> None:
        """删除下载临时文件。"""
        if (not temp_name or "/" in temp_name
                or "\\" in temp_name or ".." in temp_name):
            raise InvalidPathError(
                f"Invalid download temp file name: {temp_name!r}")
        with self._lock:
            self._map.pop(temp_name, None)
        try:
            os.remove(os.path.join(self._folder, temp_name))
        except OSError:
            pass

    def shutdown(self) -> None:
        with self._lock:
            names = list(self._map)
            self._map.clear()
        for name in names:
            try:
                os.remove(os.path.join(self._folder, name))
            except OSError:
                pass

    # ------------------------------------------------------------------ #
    # 入库
    # ------------------------------------------------------------------ #

    def import_download(
            self, temp_name: str, target_parent: str,
            file_policy: FilePolicy = "rename",
            destination: Literal["mount", "local"] | None = None,
            metadata_policy: MetadataPolicy = "merge",
            rating: int | None = None,
            remote_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把下载临时文件移动到目标目录并入库。

        file_policy 仅按文件名判断: skip / overwrite / rename。
        相同 SHA256 不视为文件冲突: info 记录复用, 文件照常新增。
        """
        mgr = self._mgr
        with self._lock:
            entry = self._map.get(temp_name)
        if entry is None:
            raise FileManagerError(
                f"Download record not found: {temp_name}")
        original_name = entry["original_name"]
        kind, segments = split_logical_path(target_parent)
        if kind != "gallery":
            raise CrossRootError(
                f"Download target must be under /gallery: {target_parent}")
        mgr.readonly.check(segments, destination)

        temp_path = os.path.join(self._folder, temp_name)
        if not os.path.isfile(temp_path):
            raise FileManagerError(
                f"Download temp file is missing: {temp_name}")
        digest, hash_err = mgr.sha.compute(temp_path)
        if digest is None:
            raise SHA256Error(
                f"Failed to compute SHA256 of downloaded file: {hash_err}")
        if digest == EMPTY_SHA256:
            raise FileManagerError("Downloaded file is empty")

        with self._import_lock:
            phys_dir, parent_uuid, parent_lp = mgr.resolve_parent(
                "gallery", segments, destination)
            os.makedirs(phys_dir, exist_ok=True)

            with mgr.db_lock:
                db_row = mgr.db_helper.get_file_row(parent_uuid, original_name)
            physical_exists = os.path.isfile(
                os.path.join(phys_dir, original_name))
            if db_row is not None and not physical_exists:
                # 数据库记录对应的文件已不存在: 清理过期记录后继续
                with mgr.db_lock:
                    mgr.db.delete_file(parent_uuid, original_name)
                db_row = None
            exists = db_row is not None or physical_exists

            if exists and file_policy == "skip":
                self.discard_download(temp_name)
                log.info(f"Download skipped (name exists): "
                         f"{parent_lp}/{original_name}")
                return {
                    "skipped": True,
                    "reason": "name_exists",
                    "filename": original_name,
                    "sha256": digest,
                    "path": None,
                }

            if exists and file_policy == "overwrite":
                target = os.path.join(phys_dir, original_name)
                try:
                    if os.path.isfile(target):
                        mgr.operations.delete_file(
                            parent_lp, original_name, destination)
                    elif db_row is not None:
                        with mgr.db_lock:
                            mgr.db.delete_file(parent_uuid, original_name)
                except Exception as exc:  # noqa: BLE001 删除失败则不覆盖
                    log.warning(f"Download overwrite failed for "
                                f"{parent_lp}/{original_name}: {exc}")
                    raise

            final_name = unique_name(phys_dir, original_name)
            dst = os.path.join(phys_dir, final_name)
            mgr.whitelist.mark(dst, OpType.CREATE_FILE)
            try:
                os.replace(temp_path, dst)
            except OSError:
                # 跨文件系统: 校验复制
                copy_verified(temp_path, dst, digest, mgr.sha)
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

            width, height = probe_image_size(dst)
            with mgr.db_lock:
                existing_info = mgr.db.get_info_by_sha256(digest)
                info_id = mgr.db_helper.get_or_create_info(digest)
                info_existed = bool(
                    existing_info is not None
                    and mgr.db.get_files_by_info(info_id))
                mgr.db.add_file(
                    info_id, parent_uuid, final_name, guess_mime(final_name),
                    width=width, height=height,
                    file_size=os.path.getsize(dst))
                # 新记录使用远程分级; overwrite 策略下同步覆盖已有分级。
                # keep / merge 不主动修改用户已有的分级。
                if isinstance(rating, int) and not isinstance(rating, bool) \
                        and 0 <= rating <= 4 \
                        and (not info_existed
                             or metadata_policy == "overwrite"):
                    mgr.db.update_info(info_id, rating=rating)
            with self._lock:
                self._map.pop(temp_name, None)
            self._apply_metadata(
                parent_uuid, final_name, info_id, dst,
                info_existed=info_existed, policy=metadata_policy,
                remote_meta=remote_meta)

            new_lp = parent_lp + "/" + final_name
            log.info(f"Download imported: {original_name} -> {new_lp}")
            return {
                "skipped": False,
                "filename": final_name,
                "path": new_lp,
                "sha256": digest,
                "info_id": info_id,
            }

    # ------------------------------------------------------------------ #
    # 元数据合并
    # ------------------------------------------------------------------ #

    @staticmethod
    def _merge_metadata(remote: dict[str, Any] | None,
                        parsed: dict[str, Any] | None) -> dict[str, Any]:
        """远程元数据优先; 缺失字段/模型由解析器补齐。"""
        result: dict[str, Any] = {}
        sources = [source for source in (remote, parsed) if source]
        for key in META_UPDATABLE_FIELDS:
            if key == "sha256":
                continue
            for source in sources:
                value = source.get(key)
                if value not in _EMPTY_VALUES:
                    result[key] = value
                    break
        models: dict[str, list[dict[str, Any]]] = {}
        for kind in ("checkpoints", "loras", "embeddings", "vaes",
                     "upscales"):
            rows: list[dict[str, Any]] = []
            for source in sources:
                source_models = source.get("models")
                if not isinstance(source_models, dict):
                    continue
                candidate = source_models.get(kind)
                if isinstance(candidate, list) and candidate:
                    rows = candidate
                    break
            models[kind] = rows
        if any(models.values()):
            result["models"] = models
        return result

    def _apply_metadata(self, parent_uuid: str, filename: str, info_id: int,
                        physical: str, *, info_existed: bool,
                        policy: MetadataPolicy,
                        remote_meta: dict[str, Any] | None = None) -> None:
        mgr = self._mgr
        if info_existed and policy == "keep":
            return
        parsed: dict[str, Any] | None = None
        if mgr.parse_metadata is not None:
            try:
                parsed = mgr.parse_metadata(physical)
            except Exception as exc:  # noqa: BLE001 解析失败不影响入库
                log.warning(f"Downloaded metadata parse failed: "
                            f"{physical} ({exc})")
        meta = self._merge_metadata(remote_meta, parsed)
        if not meta:
            return

        if info_existed and policy == "merge":
            mgr.db_helper.merge_metadata(
                parent_uuid, filename, info_id, meta, physical)
            return
        try:
            mgr.db_helper.apply_metadata(
                parent_uuid, filename, info_id, meta, physical)
        except Exception as exc:  # noqa: BLE001
            log.warning(f"Downloaded metadata write failed: "
                        f"{physical} ({exc})")


__all__ = ["DownloadService", "FilePolicy", "MetadataPolicy"]

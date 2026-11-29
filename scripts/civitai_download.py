"""civitai_download.py —— Civitai 收藏集下载任务。

任务流程: 枚举收藏集媒体 -> 下载到 cache/download -> FileManager 入库。
网络逻辑全部委托 scripts.civitai_api; 文件写入全部委托 FileManager。

下载并发/重试/间隔来自配置:
DownloadMaxConcurrent / DownloadMaxConnections / DownloadMaxRetries /
DownloadRetryInterval / DownloadInterval。
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any

from exceptions import (
    CivitaiDownloadCancelled,
    CivitaiPermanentDownloadError,
    CivitaiRangeRejected,
)
from scripts import civitai_api
from scripts.logger import log
from scripts.web_backend.helpers import gallery_full

_CHUNK_SIZE = 1024 * 1024
_CONTENT_RANGE_RE = re.compile(r"/(\d+)\s*$")


class CivitaiDownloadManager:
    """进程内下载任务注册表 (由 AppState 持有)。"""

    def __init__(self, state: Any) -> None:
        self.state = state
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # 对外接口
    # ------------------------------------------------------------------ #

    def start(self, *, collection_id: int, collection_name: str,
              target: str, destination: str,
              file_policy: str, metadata_policy: str,
              media_types: list[str], ratings: list[int]) -> dict[str, Any]:
        self._purge()
        job_id = "cvtk-" + str(uuid.uuid4())
        cancel = threading.Event()
        job: dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "collection_id": int(collection_id),
            "collection_name": collection_name,
            "target": target,
            "file_policy": file_policy,
            "metadata_policy": metadata_policy,
            "media_types": list(media_types),
            "ratings": list(ratings),
            "total": 0,
            "completed": 0,
            "skipped": 0,
            "failed": 0,
            "downloaded_bytes": 0,
            "current": 0,
            "results": [],
            "errors": [],
            "skipped_items": [],
            "error": "",
            "cancel": cancel,
            "started_at": int(time.time()),
            "finished_at": None,
        }
        with self._lock:
            self._jobs[job_id] = job
        threading.Thread(
            target=self._run, args=(job_id,), daemon=True,
            name=f"civitai-download-{job_id[-8:]}").start()
        return self.snapshot(job_id)

    def snapshot(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            data = {key: value for key, value in job.items()
                    if key != "cancel"}
            data["results"] = list(job["results"])
            data["errors"] = list(job["errors"])
            data["skipped_items"] = list(job["skipped_items"])
            return data

    def shutdown(self) -> None:
        """程序退出时通知全部任务停止 (尽力而为)。"""
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            job["cancel"].set()

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return None
        job["cancel"].set()
        if job["status"] == "running":
            job["status"] = "cancelling"
        return self.snapshot(job_id)

    # ------------------------------------------------------------------ #
    # 任务执行
    # ------------------------------------------------------------------ #

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return
        cancel: threading.Event = job["cancel"]
        cfg = self._download_config(job)
        try:
            items = self._collect_items(job["collection_id"],
                                        set(job["media_types"]),
                                        set(job["ratings"]), cancel)
            job["total"] = len(items)
            if not items:
                job["status"] = "done"
                job["finished_at"] = int(time.time())
                return
            pending = deque(items)
            interval = cfg["interval"]
            with ThreadPoolExecutor(
                    max_workers=cfg["concurrent"],
                    thread_name_prefix="civitai-dl") as pool:
                futures = set()

                def start_next() -> None:
                    info = pending.popleft()
                    futures.add(pool.submit(self._process_item, job, info, cfg))

                # 开始时直接顶满并发上限, 后续每完成一个再按间隔补一个
                for _ in range(min(cfg["concurrent"], len(pending))):
                    start_next()
                while futures:
                    done, futures = wait(futures,
                                         return_when=FIRST_COMPLETED)
                    for future in done:
                        try:
                            future.result()
                        except Exception as exc:  # noqa: BLE001
                            log.warning(
                                f"Civitai download item failed: {exc}")
                        if not pending or cancel.is_set():
                            continue
                        if interval > 0 and cancel.wait(interval):
                            break
                        if pending and not cancel.is_set():
                            start_next()
            job["status"] = "cancelled" if cancel.is_set() else "done"
        except CivitaiDownloadCancelled:
            job["status"] = "cancelled"
        except Exception as exc:  # noqa: BLE001
            log.error(f"Civitai download job failed: {exc}", exc_info=True)
            job["status"] = "error"
            job["error"] = str(exc)
        finally:
            job["finished_at"] = int(time.time())
            job["current"] = 0

    def _download_config(self, job: dict[str, Any]) -> dict[str, Any]:
        config = self.state.config
        try:
            concurrent = int(config.get_config("DownloadMaxConcurrent"))
        except Exception:  # noqa: BLE001
            concurrent = 2
        try:
            connections = int(config.get_config("DownloadMaxConnections"))
        except Exception:  # noqa: BLE001
            connections = 2
        try:
            max_retries = int(config.get_config("DownloadMaxRetries"))
        except Exception:  # noqa: BLE001
            max_retries = 16
        try:
            retry_interval = float(config.get_config("DownloadRetryInterval"))
        except Exception:  # noqa: BLE001
            retry_interval = 10.0
        try:
            interval = float(config.get_config("DownloadInterval"))
        except Exception:  # noqa: BLE001
            interval = 2.0
        return {
            "concurrent": max(1, min(16, concurrent)),
            "connections": max(1, min(16, connections)),
            "max_retries": max(0, max_retries),
            "retry_interval": max(1.0, min(120.0, retry_interval)),
            "interval": max(0.0, min(120.0, interval)),
            "cancel": job["cancel"],
        }

    def _collect_items(self, collection_id: int, allowed: set[str],
                       allowed_ratings: set[int],
                       cancel: threading.Event) -> list[dict[str, Any]]:
        raw_items: list[dict[str, Any]] = []
        cursor: Any = None
        seen_cursors: set[str] = set()
        mask = civitai_api.browsing_level(sorted(allowed_ratings))
        while True:
            if cancel.is_set():
                raise CivitaiDownloadCancelled()
            page, next_cursor = civitai_api.get_collection_items(
                collection_id, cursor, mask)
            raw_items.extend(page)
            if not next_cursor:
                break
            marker = json.dumps(next_cursor, sort_keys=True,
                                ensure_ascii=False, default=str)
            if marker in seen_cursors:
                log.warning("Civitai collection cursor repeated, stopping")
                break
            seen_cursors.add(marker)
            cursor = next_cursor

        result: list[dict[str, Any]] = []
        seen_ids: set[Any] = set()
        for item in raw_items:
            media_type = civitai_api.media_type_of(item)
            if allowed and media_type not in allowed:
                continue
            if allowed_ratings and civitai_api.rating_of(item) \
                    not in allowed_ratings:
                continue
            info = civitai_api.download_info(item)
            if info is None and item.get("id") is not None:
                details = civitai_api.get_image_details(item.get("id"))
                if details is not None:
                    info = civitai_api.download_info(details)
            if info is None:
                continue
            item_id = info.get("id")
            if item_id is not None:
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
            info["media_type"] = media_type
            info["source_item"] = item
            result.append(info)
        return result

    def _process_item(self, job: dict[str, Any], info: dict[str, Any],
                      cfg: dict[str, Any]) -> None:
        cancel: threading.Event = cfg["cancel"]
        if cancel.is_set():
            return
        state = self.state
        target_full = gallery_full(job["target"])
        filename = info["filename"]
        with self._lock:
            job["current"] += 1
        temp_name: str | None = None
        try:
            if job["file_policy"] == "skip":
                try:
                    exists = state.fm.file_exists(target_full, filename)
                except Exception:  # noqa: BLE001
                    exists = False
                if exists:
                    self._record(job, info, "skipped",
                                 error="name_exists")
                    return
            temp_name, stream = state.fm.open_download_file(filename)
            try:
                self._download(info, stream, job, cfg)
            finally:
                try:
                    stream.close()
                except OSError:
                    pass
            if cancel.is_set():
                state.fm.discard_download(temp_name)
                self._record(job, info, "skipped", error="cancelled")
                return
            # 优先记录远程提示词/模型; 缺失部分由入库解析器补齐
            remote_meta = civitai_api.fetch_generation_metadata(
                info.get("source_item") or {"id": info.get("id")})
            result = state.fm.import_download(
                temp_name, target_full, job["file_policy"],
                destination="mount",
                metadata_policy=job["metadata_policy"],
                rating=info.get("rating"),
                remote_meta=remote_meta)
            if result.get("skipped"):
                self._record(job, info, "skipped",
                             error=result.get("reason") or "skipped")
            else:
                self._record(job, info, "success", path=result.get("path"))
        except CivitaiDownloadCancelled:
            self._record(job, info, "skipped", error="cancelled")
        except Exception as exc:  # noqa: BLE001
            log.warning(f"Civitai download failed: {filename} ({exc})")
            if temp_name is not None:
                state.fm.discard_download(temp_name)
            self._record(job, info, "failed", error=str(exc))
        finally:
            with self._lock:
                job["current"] = max(0, job["current"] - 1)

    def _record(self, job: dict[str, Any], info: dict[str, Any],
                status: str, *, path: str | None = None,
                error: str = "") -> None:
        entry = {
            "id": info.get("id"),
            "name": info.get("filename"),
            "type": info.get("media_type") or info.get("type"),
            "status": status,
            "path": path,
            "error": error,
        }
        with self._lock:
            job["results"].append(entry)
            # 实时列表只保留最近 50 条; 错误/跳过另外完整保存供结果页使用
            if len(job["results"]) > 50:
                del job["results"][:-50]
            if status == "failed":
                job["errors"].append(entry)
            elif status == "skipped":
                job["skipped_items"].append(entry)
            if status == "success":
                job["completed"] += 1
            elif status == "skipped":
                job["skipped"] += 1
            else:
                job["failed"] += 1

    # ------------------------------------------------------------------ #
    # 单文件下载
    # ------------------------------------------------------------------ #

    def _download(self, info: dict[str, Any], stream: Any,
                  job: dict[str, Any], cfg: dict[str, Any]) -> None:
        url = info["url"]
        cancel: threading.Event = cfg["cancel"]
        total = self._probe_total(url, cancel)
        if (cfg["connections"] > 1 and total is not None
                and total > 1024 * 1024):
            try:
                self._download_ranges(url, stream, total, job, cfg)
                return
            except CivitaiRangeRejected:
                stream.seek(0)
                stream.truncate()
            except CivitaiDownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 分片失败时回退单连接
                log.warning(f"Range download failed, falling back to "
                            f"single connection: {exc}")
                stream.seek(0)
                stream.truncate()
        self._download_single(url, stream, total, job, cfg)

    def _probe_total(self, url: str,
                     cancel: threading.Event) -> int | None:
        if cancel.is_set():
            raise CivitaiDownloadCancelled()
        try:
            resp = civitai_api.media_request(
                url, range_header="bytes=0-0", stream=True,
                timeout=(15, 30))
        except Exception:  # noqa: BLE001 探测失败按未知大小处理
            return None
        try:
            if resp.status_code != 206:
                return None
            content_range = resp.headers.get("Content-Range", "")
            match = _CONTENT_RANGE_RE.search(content_range)
            if match:
                return int(match.group(1))
            size = resp.headers.get("Content-Length")
            return int(size) if size and size.isdigit() else None
        finally:
            resp.close()

    def _sleep_retry(self, cfg: dict[str, Any], attempts: int,
                     cancel: threading.Event) -> None:
        if cfg["max_retries"] and attempts > cfg["max_retries"]:
            raise RuntimeError(f"Download retries exhausted ({attempts})")
        if cancel.wait(cfg["retry_interval"]):
            raise CivitaiDownloadCancelled()

    def _add_bytes(self, job: dict[str, Any], count: int) -> None:
        with self._lock:
            job["downloaded_bytes"] += count

    def _download_single(self, url: str, stream: Any, total: int | None,
                         job: dict[str, Any], cfg: dict[str, Any]) -> None:
        cancel: threading.Event = cfg["cancel"]
        attempts = 0
        offset = 0
        while True:
            if cancel.is_set():
                raise CivitaiDownloadCancelled()
            try:
                header = f"bytes={offset}-" if offset > 0 else None
                resp = civitai_api.media_request(
                    url, range_header=header, stream=True)
            except Exception as exc:  # noqa: BLE001
                attempts += 1
                log.warning(f"Download request failed (attempt {attempts}): "
                            f"{exc}")
                self._sleep_retry(cfg, attempts, cancel)
                continue
            try:
                if resp.status_code in (401, 403, 404):
                    raise CivitaiPermanentDownloadError(
                        f"HTTP {resp.status_code}")
                if resp.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {resp.status_code}")
                if offset > 0 and resp.status_code == 200:
                    # 服务器忽略 Range: 从头重写
                    stream.seek(0)
                    stream.truncate()
                    offset = 0
                written = 0
                for chunk in resp.iter_content(_CHUNK_SIZE):
                    if cancel.is_set():
                        raise CivitaiDownloadCancelled()
                    if not chunk:
                        continue
                    stream.write(chunk)
                    written += len(chunk)
                    offset += len(chunk)
                    self._add_bytes(job, len(chunk))
                if total is not None and offset < total:
                    raise RuntimeError(
                        f"Incomplete download: {offset}/{total} bytes")
                return
            except (CivitaiDownloadCancelled, CivitaiPermanentDownloadError):
                raise
            except Exception as exc:  # noqa: BLE001
                attempts += 1
                log.warning(f"Download failed (attempt {attempts}): "
                            f"{url} ({exc})")
                self._sleep_retry(cfg, attempts, cancel)
            finally:
                resp.close()

    def _download_ranges(self, url: str, stream: Any, total: int,
                         job: dict[str, Any],
                         cfg: dict[str, Any]) -> None:
        cancel: threading.Event = cfg["cancel"]
        file_cancel = threading.Event()
        lock = threading.Lock()
        errors: list[str] = []
        connections = min(cfg["connections"], max(1, total // 65536))
        chunk = total // connections
        ranges: list[tuple[int, int]] = []
        start = 0
        for index in range(connections):
            end = total - 1 if index == connections - 1 else start + chunk - 1
            ranges.append((start, end))
            start = end + 1

        # 预分配文件大小, 各线程按偏移写入
        stream.seek(total - 1)
        stream.write(b"\0")
        stream.seek(0)

        def worker(start_byte: int, end_byte: int) -> None:
            attempts = 0
            current = start_byte
            while current <= end_byte:
                if cancel.is_set() or file_cancel.is_set():
                    raise CivitaiDownloadCancelled()
                try:
                    resp = civitai_api.media_request(
                        url, range_header=f"bytes={current}-{end_byte}",
                        stream=True)
                except Exception as exc:  # noqa: BLE001
                    attempts += 1
                    log.warning(f"Range request failed (attempt {attempts}): "
                                f"{exc}")
                    self._sleep_retry(cfg, attempts, cancel)
                    continue
                try:
                    if resp.status_code == 200:
                        raise CivitaiRangeRejected()
                    if resp.status_code != 206:
                        raise RuntimeError(f"HTTP {resp.status_code}")
                    for data in resp.iter_content(_CHUNK_SIZE):
                        if cancel.is_set() or file_cancel.is_set():
                            raise CivitaiDownloadCancelled()
                        if not data:
                            continue
                        with lock:
                            stream.seek(current)
                            stream.write(data)
                        current += len(data)
                        self._add_bytes(job, len(data))
                        if current > end_byte + 1:
                            raise RuntimeError("Range overrun")
                except CivitaiDownloadCancelled:
                    raise
                except CivitaiRangeRejected:
                    raise
                except Exception as exc:  # noqa: BLE001
                    attempts += 1
                    log.warning(f"Range download failed (attempt {attempts}): "
                                f"{url} ({exc})")
                    self._sleep_retry(cfg, attempts, cancel)
                finally:
                    resp.close()
            if current != end_byte + 1:
                raise RuntimeError(f"Incomplete range: {current}/{end_byte + 1}")

        threads = [threading.Thread(target=self._range_worker, args=(
            worker, start_byte, end_byte, errors, file_cancel),
            daemon=True) for start_byte, end_byte in ranges]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if cancel.is_set():
            raise CivitaiDownloadCancelled()
        if errors:
            if errors[0] == "__range_rejected__":
                raise CivitaiRangeRejected()
            raise RuntimeError(errors[0])

    @staticmethod
    def _range_worker(fn, start: int, end: int,
                      errors: list[str],
                      file_cancel: threading.Event) -> None:
        try:
            fn(start, end)
        except CivitaiDownloadCancelled:
            pass
        except CivitaiRangeRejected as exc:
            errors.append("__range_rejected__")
            file_cancel.set()
            _ = exc
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            file_cancel.set()

    # ------------------------------------------------------------------ #
    # 清理
    # ------------------------------------------------------------------ #

    def _purge(self) -> None:
        deadline = int(time.time()) - 24 * 3600
        with self._lock:
            stale = [job_id for job_id, job in self._jobs.items()
                     if job["status"] not in ("running", "cancelling")
                     and (job.get("finished_at") or 0) < deadline]
            for job_id in stale:
                self._jobs.pop(job_id, None)

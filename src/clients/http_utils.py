"""只读 JSON/文本查询快照底座。

核心特性（支撑论文 1 审稿防线 3 · API 冻结快照）：
  1. 快照按规范化请求内容（SHA-256）寻址，默认复用，显式 refresh 才刷新；
  2. 支持通过构造参数或环境变量切换严格离线冻结快照模式：
     - ENDOSAFE_OFFLINE_SNAPSHOT=1：严禁任何网络请求，缓存缺失即抛 SnapshotMissError；
     - ENDOSAFE_CACHE_DIR=/path/to/snapshot：动态重定向模块级默认客户端的快照目录；
     - ENDOSAFE_SEED_CACHE_DIR=/path/to/cache：仅在非离线构建快照时按需从已有缓存迁移命中项，
       避免重复拉取并保留原始 fetched_at 时间戳；
  3. 支持按需缓存预期非 200 响应（如 openFDA 未上市药物返回 HTTP 404），实现 100% 离线确定性复现。
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any

import requests

from ..paths import DATA

OFFLINE_SNAPSHOT_ENV = "ENDOSAFE_OFFLINE_SNAPSHOT"
CACHE_DIR_ENV = "ENDOSAFE_CACHE_DIR"
SEED_CACHE_DIR_ENV = "ENDOSAFE_SEED_CACHE_DIR"

_TRUTHY = {"1", "true", "yes", "on"}
_SENSITIVE_PARAM_KEYS = {"api_key", "apikey", "token"}


class SnapshotMissError(RuntimeError):
    """严格离线冻结快照模式下缓存未命中（或尝试联网刷新）时抛出的明确异常。

    继承自 RuntimeError（而非 OSError/ValueError/RequestException），确保不会被 5 大客户端的
    网络容错分支静默吞掉，从工程底层保障离线复现的严格可信性。
    """

    def __init__(
        self,
        message: str,
        *,
        method: str = "",
        url: str = "",
        cache_path: Path | None = None,
        cache_key: str = "",
    ) -> None:
        super().__init__(message)
        self.method = method
        self.url = url
        self.cache_path = cache_path
        self.cache_key = cache_key


def is_offline_snapshot_env() -> bool:
    """检查环境变量 ENDOSAFE_OFFLINE_SNAPSHOT 是否启用严格离线模式。"""
    return (os.environ.get(OFFLINE_SNAPSHOT_ENV) or "").strip().lower() in _TRUTHY


def resolve_default_cache_dir() -> Path:
    """解析默认快照缓存目录：优先读取 ENDOSAFE_CACHE_DIR，否则回退 data/cache。"""
    env_dir = (os.environ.get(CACHE_DIR_ENV) or "").strip()
    if env_dir:
        return Path(env_dir)
    return DATA / "cache"


def _resolve_seed_cache_dir() -> Path | None:
    env_dir = (os.environ.get(SEED_CACHE_DIR_ENV) or "").strip()
    return Path(env_dir) if env_dir else None


def _sanitize_params_for_key(params: Any) -> Any:
    """生成缓存哈希键时剔除敏感认证参数（如 NCBI api_key），使快照与凭据解耦。"""
    if isinstance(params, dict):
        return {
            k: v
            for k, v in params.items()
            if str(k).strip().lower() not in _SENSITIVE_PARAM_KEYS
        }
    return params


class SnapshotClient:
    """一个实例共享 Session、限速时钟和命中计数。仅用于公开只读接口。"""

    def __init__(
        self,
        cache_dir: Path | str | None = None,
        min_interval_sec: float = 0.35,
        timeout: float = 20,
        retries: int = 3,
        offline_only: bool | None = None,
    ) -> None:
        # 显式传入 cache_dir/offline_only 时锁定该配置；留空时动态响应环境变量，
        # 以便模块级客户端（HTTP = SnapshotClient()）在 import 后也能即时切入离线冻结快照。
        self._explicit_cache_dir: Path | None = Path(cache_dir) if cache_dir is not None else None
        self._explicit_offline_only: bool | None = (
            bool(offline_only) if offline_only is not None else None
        )
        self.session = requests.Session()
        self.timeout = timeout
        self.retries = retries
        self.min_interval_sec = min_interval_sec
        self.hits = 0
        self.attempts = 0
        self.network_requests = 0
        self._last: float | None = None
        self._lock = threading.Lock()

    @property
    def cache_dir(self) -> Path:
        """当前生效的快照缓存目录（显式配置优先，其次 ENDOSAFE_CACHE_DIR，默认 data/cache）。"""
        if self._explicit_cache_dir is not None:
            return self._explicit_cache_dir
        return resolve_default_cache_dir()

    @cache_dir.setter
    def cache_dir(self, value: Path | str | None) -> None:
        self._explicit_cache_dir = Path(value) if value is not None else None

    @property
    def offline_only(self) -> bool:
        """当前是否处于严格离线冻结快照模式。"""
        if self._explicit_offline_only is not None:
            return self._explicit_offline_only
        return is_offline_snapshot_env()

    @offline_only.setter
    def offline_only(self, value: bool | None) -> None:
        self._explicit_offline_only = bool(value) if value is not None else None

    def request_json(
        self,
        method: str,
        url: str,
        *,
        params=None,
        body=None,
        refresh: bool = False,
        validate=None,
        cache_statuses: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        """返回包含 fetched_at、source、payload（及可选 status_code）的快照。"""
        method = method.upper()
        spec = dict(
            method=method,
            url=url,
            params=_sanitize_params_for_key(params),
            body=body,
        )
        return self._request_cached(
            method,
            url,
            spec,
            params=params,
            body=body,
            refresh=refresh,
            validate=validate,
            as_json=True,
            cache_statuses=tuple(int(s) for s in cache_statuses),
        )

    def request_text(
        self,
        method: str,
        url: str,
        *,
        params=None,
        body=None,
        refresh: bool = False,
        validate=None,
        cache_statuses: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        """返回纯文本/XML 响应的冻结快照，结构与 request_json 一致。"""
        method = method.upper()
        spec = dict(
            method=method,
            url=url,
            params=_sanitize_params_for_key(params),
            body=body,
            response_format="text",
        )
        return self._request_cached(
            method,
            url,
            spec,
            params=params,
            body=body,
            refresh=refresh,
            validate=validate,
            as_json=False,
            cache_statuses=tuple(int(s) for s in cache_statuses),
        )

    def _try_load_record(
        self,
        path: Path,
        *,
        url: str,
        validate,
        cache_statuses: tuple[int, ...],
    ) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["source"] != url or not record["fetched_at"] or "payload" not in record:
                return None
            status_code = int(record.get("status_code", 200))
            if status_code >= 400 and status_code not in cache_statuses:
                return None
            if validate and status_code < 400:
                validate(record["payload"])
            return record
        except (KeyError, TypeError, ValueError, OSError):
            return None

    def _request_cached(
        self,
        method: str,
        url: str,
        spec: dict[str, Any],
        *,
        params,
        body,
        refresh: bool,
        validate,
        as_json: bool,
        cache_statuses: tuple[int, ...],
    ) -> dict[str, Any]:
        key = hashlib.sha256(
            json.dumps(spec, sort_keys=True, allow_nan=False).encode("utf-8")
        ).hexdigest()
        active_cache_dir = self.cache_dir
        offline = self.offline_only
        path = active_cache_dir / f"{key}.json"

        with self._lock:
            if offline and refresh:
                raise SnapshotMissError(
                    f"严格离线快照模式下禁止 refresh=True 联网请求: {method} {url}",
                    method=method,
                    url=url,
                    cache_path=path,
                    cache_key=key,
                )

            if not refresh:
                record = self._try_load_record(
                    path, url=url, validate=validate, cache_statuses=cache_statuses
                )
                if record is not None:
                    self.hits += 1
                    return record

            if offline:
                raise SnapshotMissError(
                    f"离线冻结快照未命中: {method} {url} (期望文件: {path})",
                    method=method,
                    url=url,
                    cache_path=path,
                    cache_key=key,
                )

            # 构建冻结快照时，若设置了 ENDOSAFE_SEED_CACHE_DIR 且旧缓存已存在有效条目，直接零联网迁移
            if not refresh:
                seed_dir = _resolve_seed_cache_dir()
                if seed_dir is not None and seed_dir.resolve() != active_cache_dir.resolve():
                    seed_path = seed_dir / f"{key}.json"
                    seed_record = self._try_load_record(
                        seed_path, url=url, validate=validate, cache_statuses=cache_statuses
                    )
                    if seed_record is not None:
                        active_cache_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(seed_path, path)
                        self.hits += 1
                        return seed_record

            payload, status_code = self._fetch(
                method,
                url,
                params,
                body,
                as_json=as_json,
                cache_statuses=cache_statuses,
            )
            if validate and status_code < 400:
                validate(payload)

            record: dict[str, Any] = {
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "source": url,
                "payload": payload,
            }
            if status_code != 200:
                record["status_code"] = status_code

            content = json.dumps(record, ensure_ascii=False, allow_nan=False)
            active_cache_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=active_cache_dir, delete=False, mode="w", encoding="utf-8"
            ) as f:
                f.write(content)
            os.replace(f.name, path)
            return record

    def _fetch(
        self,
        method: str,
        url: str,
        params,
        body,
        *,
        as_json: bool = True,
        cache_statuses: tuple[int, ...] = (),
    ) -> tuple[Any, int]:
        if self.offline_only:
            raise SnapshotMissError(
                f"严格离线快照模式下拦截到非法网络请求: {method} {url}",
                method=method,
                url=url,
            )

        for i in range(self.retries + 1):
            if self._last is not None:
                time.sleep(max(0, self.min_interval_sec - (time.monotonic() - self._last)))
            self._last = time.monotonic()
            self.attempts += 1
            self.network_requests += 1
            delay = 2 ** i
            try:
                response = self.session.request(
                    method, url, params=params, json=body, timeout=self.timeout
                )
            except (requests.Timeout, requests.ConnectionError):
                if i == self.retries:
                    raise
            else:
                status_code = int(response.status_code)
                if status_code in cache_statuses:
                    if as_json:
                        try:
                            return response.json(), status_code
                        except ValueError:
                            return {"status_code": status_code, "text": response.text}, status_code
                    return response.text, status_code
                if status_code != 429 and not 500 <= status_code < 600:
                    response.raise_for_status()
                    return (response.json() if as_json else response.text), status_code
                if i == self.retries:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, int(retry_after))
            time.sleep(delay)
        raise ValueError("retries must be nonnegative")

"""只读 JSON 查询。快照按请求内容寻址，默认复用，显式 refresh 才更新。"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time

import requests

from ..paths import DATA


class SnapshotClient:
    """一个实例共享 Session、限速时钟和命中计数。仅用于公开只读接口。"""

    def __init__(self, cache_dir=DATA / "cache", min_interval_sec=0.35,
                 timeout=20, retries=3):
        self.cache_dir = Path(cache_dir)
        self.session = requests.Session()
        self.timeout = timeout
        self.retries = retries
        self.min_interval_sec = min_interval_sec
        self.hits = self.attempts = 0
        self._last = None
        self._lock = threading.Lock()

    def request_json(self, method, url, *, params=None, body=None, refresh=False,
                     validate=None):
        """返回包含 fetched_at、source、payload 的快照。验证失败或错误响应不写缓存。"""
        method = method.upper()
        spec = dict(method=method, url=url, params=params, body=body)
        return self._request_cached(method, url, spec, params=params, body=body,
                                    refresh=refresh, validate=validate, as_json=True)

    def request_text(self, method, url, *, params=None, body=None, refresh=False,
                     validate=None):
        """返回纯文本/XML 响应的冻结快照，结构与 request_json 一致。"""
        method = method.upper()
        spec = dict(method=method, url=url, params=params, body=body, response_format="text")
        return self._request_cached(method, url, spec, params=params, body=body,
                                    refresh=refresh, validate=validate, as_json=False)

    def _request_cached(self, method, url, spec, *, params, body, refresh, validate, as_json):
        key = hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest()
        path = self.cache_dir / (key + ".json")
        with self._lock:
            if not refresh and path.is_file():
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if record["source"] == url and record["fetched_at"] and "payload" in record:
                        if validate:
                            validate(record["payload"])
                        self.hits += 1
                        return record
                except (KeyError, TypeError, ValueError):
                    pass
            payload = self._fetch(method, url, params, body, as_json=as_json)
            if validate:
                validate(payload)
            record = dict(fetched_at=datetime.now(timezone.utc).isoformat(),
                          source=url, payload=payload)
            content = json.dumps(record, ensure_ascii=False, allow_nan=False)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False,
                                             mode="w", encoding="utf-8") as f:
                f.write(content)
            os.replace(f.name, path)
            return record

    def _fetch(self, method, url, params, body, as_json=True):
        for i in range(self.retries + 1):
            if self._last is not None:
                time.sleep(max(0, self.min_interval_sec - (time.monotonic() - self._last)))
            self._last = time.monotonic()
            self.attempts += 1
            delay = 2 ** i
            try:
                response = self.session.request(method, url, params=params, json=body,
                                                timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError):
                if i == self.retries:
                    raise
            else:
                if response.status_code != 429 and not 500 <= response.status_code < 600:
                    response.raise_for_status()
                    return response.json() if as_json else response.text
                if i == self.retries:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, int(retry_after))
            time.sleep(delay)
        raise ValueError("retries must be nonnegative")

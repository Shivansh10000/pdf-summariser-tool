"""Resumable, per-key cache.

Every expensive result (a vision description, a chunk summary, a reduce step)
is keyed and written to disk as it completes. If a run dies or hits the daily
quota, re-running with the same inputs resumes instantly from the cache. The
cache directory is removed on a clean finish (caller decides), satisfying the
"no memory after the session" requirement while still protecting a long run.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from typing import Any, Dict, Optional

from . import config


def make_run_key(path: str, mode: str, level: str, custom_prompt: str, vision: bool) -> str:
    """Stable key for a (file + options) combination.

    Includes file size + mtime so editing the source invalidates old cache.
    """
    h = hashlib.sha1()
    try:
        st = os.stat(path)
        sig = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        sig = os.path.abspath(path)
    h.update(sig.encode("utf-8"))
    h.update(f"|{mode}|{level}|{int(vision)}|{custom_prompt}".encode("utf-8"))
    return h.hexdigest()[:16]


class Checkpoint:
    def __init__(self, base_dir: str, run_key: str, enabled: bool = True) -> None:
        self.enabled = enabled
        self.dir = os.path.join(base_dir, config.CHECKPOINT_DIRNAME, run_key)
        self._mem: Dict[str, Any] = {}
        if self.enabled:
            os.makedirs(self.dir, exist_ok=True)

    def _path(self, key: str) -> str:
        safe = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return os.path.join(self.dir, safe + ".json")

    def get(self, key: str) -> Optional[Any]:
        if not self.enabled:
            return None
        if key in self._mem:
            return self._mem[key]
        path = self._path(key)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    value = json.load(fh)["value"]
                self._mem[key] = value
                return value
            except Exception:  # noqa: BLE001 - corrupt entry -> treat as miss
                return None
        return None

    def set(self, key: str, value: Any) -> None:
        if not self.enabled:
            return
        self._mem[key] = value
        path = self._path(key)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"key": key, "value": value}, fh)
        os.replace(tmp, path)  # atomic write

    def clear(self) -> None:
        """Delete the cache directory for this run."""
        if os.path.isdir(self.dir):
            shutil.rmtree(self.dir, ignore_errors=True)
        self._mem.clear()

    def count(self) -> int:
        if not (self.enabled and os.path.isdir(self.dir)):
            return 0
        return sum(1 for f in os.listdir(self.dir) if f.endswith(".json"))

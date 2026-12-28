"""Deterministic Redis-free pytest suite for rq-intermediate-001."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path


def _load_intermediate_queue_module():
    # Stub redis and rq.utils.now so we can test rq/intermediate_queue.py without Redis installed.
    redis_mod = types.ModuleType("redis")
    redis_mod.Redis = object
    sys.modules.setdefault("redis", redis_mod)

    rq_pkg = types.ModuleType("rq")
    rq_pkg.__path__ = [str(Path.cwd() / "rq")]
    sys.modules["rq"] = rq_pkg

    from datetime import datetime, timezone

    utils_mod = types.ModuleType("rq.utils")
    utils_mod.now = lambda: datetime.now(timezone.utc)
    sys.modules["rq.utils"] = utils_mod

    mod_path = Path.cwd() / "rq" / "intermediate_queue.py"
    spec = importlib.util.spec_from_file_location("rq.intermediate_queue", mod_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["rq.intermediate_queue"] = module
    spec.loader.exec_module(module)
    return module


class _FakeRedis:
    def __init__(self) -> None:
        self.lists: dict[str, list[bytes]] = {}
        self.kv: dict[str, str] = {}
        self.deleted: list[str] = []

    def lrange(self, key: str, start: int, end: int) -> list[bytes]:
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    def lrem(self, key: str, count: int, value: str) -> int:
        items = self.lists.get(key, [])
        target = value.encode()
        removed = 0
        new_items: list[bytes] = []
        for item in items:
            if item == target and (count == 0 or removed < abs(count)):
                removed += 1
            else:
                new_items.append(item)
        self.lists[key] = new_items
        return removed

    def set(self, key: str, value: float, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = str(value)
        return True

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def delete(self, *keys: str) -> int:
        count = 0
        for key in keys:
            self.deleted.append(key)
            if key in self.kv:
                del self.kv[key]
                count += 1
        return count


def test_remove_deletes_first_seen_metadata() -> None:
    mod = _load_intermediate_queue_module()
    conn = _FakeRedis()
    iq = mod.IntermediateQueue("rq:queue:default", conn)
    conn.lists[iq.key] = [b"job-1", b"job-2"]
    assert iq.set_first_seen("job-1") is True
    assert iq.get_first_seen("job-1") is not None

    iq.remove("job-1")

    assert iq.get_job_ids() == ["job-2"]
    assert iq.get_first_seen("job-1") is None
    assert iq.get_first_seen_key("job-1") in conn.deleted


def test_remove_preserves_other_job_first_seen() -> None:
    mod = _load_intermediate_queue_module()
    conn = _FakeRedis()
    iq = mod.IntermediateQueue("rq:queue:default", conn)
    conn.lists[iq.key] = [b"job-1", b"job-2"]
    assert iq.set_first_seen("job-1") is True
    assert iq.set_first_seen("job-2") is True

    iq.remove("job-1")

    assert iq.get_first_seen("job-1") is None
    assert iq.get_first_seen("job-2") is not None

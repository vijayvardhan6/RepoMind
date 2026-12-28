"""Deterministic Redis-free regression pytest suite for rq-intermediate-001."""

from __future__ import annotations

import importlib.util
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _load_intermediate_queue_module(now_ref: list[datetime]):
    redis_mod = types.ModuleType("redis")
    redis_mod.Redis = object
    sys.modules.setdefault("redis", redis_mod)

    rq_pkg = types.ModuleType("rq")
    rq_pkg.__path__ = [str(Path.cwd() / "rq")]
    sys.modules["rq"] = rq_pkg

    utils_mod = types.ModuleType("rq.utils")
    utils_mod.now = lambda: now_ref[0]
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

    def lrange(self, key: str, start: int, end: int) -> list[bytes]:
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    def set(self, key: str, value: float, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = str(value)
        return True

    def get(self, key: str) -> str | None:
        return self.kv.get(key)


def test_intermediate_queue_keys_and_cleanup_timing() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    now_ref = [t0]
    mod = _load_intermediate_queue_module(now_ref)
    conn = _FakeRedis()
    iq = mod.IntermediateQueue("rq:queue:default", conn)

    assert iq.key == "rq:queue:default:intermediate"
    assert iq.get_first_seen_key("j1") == "rq:queue:default:intermediate:first_seen:j1"
    assert iq.set_first_seen("j1") is True
    assert iq.set_first_seen("j1") is False
    assert iq.should_be_cleaned_up("j1") is False

    now_ref[0] = t0 + timedelta(seconds=61)
    assert iq.should_be_cleaned_up("j1") is True

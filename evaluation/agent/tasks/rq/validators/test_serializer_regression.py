"""Deterministic Redis-free regression pytest suite for rq-serializer-001."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest


def _load_serializers_module():
    rq_pkg = types.ModuleType("rq")
    rq_pkg.__path__ = [str(Path.cwd() / "rq")]
    sys.modules["rq"] = rq_pkg

    utils_mod = types.ModuleType("rq.utils")

    def _import_attr(name: str):
        mod_name, attr_name = name.rsplit(".", 1)
        return getattr(importlib.import_module(mod_name), attr_name)

    utils_mod.import_attribute = _import_attr
    sys.modules["rq.utils"] = utils_mod

    mod_path = Path.cwd() / "rq" / "serializers.py"
    spec = importlib.util.spec_from_file_location("rq.serializers", mod_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["rq.serializers"] = module
    spec.loader.exec_module(module)
    return module


def test_resolve_serializer_roundtrip_and_invalid() -> None:
    mod = _load_serializers_module()
    json_ser = mod.resolve_serializer("json")
    assert json_ser is mod.JSONSerializer
    assert json_ser.loads(json_ser.dumps({"a": 1})) == {"a": 1}

    pickle_ser = mod.resolve_serializer(None)
    assert pickle_ser is mod.PickleSerializer
    assert pickle_ser.loads(pickle_ser.dumps((1, 2))) == (1, 2)

    with pytest.raises(NotImplementedError):
        mod.resolve_serializer(object())

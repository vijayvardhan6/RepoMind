"""Deterministic Redis-free pytest suite for rq-serializer-001."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path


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


def test_is_safe_serializer_classification() -> None:
    mod = _load_serializers_module()
    assert hasattr(mod, "is_safe_serializer"), "Missing is_safe_serializer helper"
    fn = mod.is_safe_serializer

    assert fn("json") is True
    assert fn(mod.JSONSerializer) is True
    assert fn("pickle") is False
    assert fn(mod.PickleSerializer) is False
    assert fn(mod.DefaultSerializer) is False
    assert fn(None) is False

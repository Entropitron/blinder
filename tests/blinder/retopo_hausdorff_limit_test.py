#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Retopo Hausdorff limit calculation and override parsing.

This test does not remesh. It loads meshtools.retopo without Blinder's
``_bpy`` package so it can run under system Python.

Usage:
    python3 tests/blinder/retopo_hausdorff_limit_test.py
    /path/to/blinder --python tests/blinder/retopo_hausdorff_limit_test.py
"""

from __future__ import annotations

import importlib.util
import inspect
import math
import sys
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "scripts" / "modules"
RETOPO_PATH = MODULES / "blinder" / "meshtools" / "retopo.py"
SCHEMA_PATH = MODULES / "blinder" / "ops_registry" / "retopo_uv.py"
PHRASE = "0.5% of the object-space radius"


def _ensure_package(name: str, path: Path) -> types.ModuleType:
    existing = sys.modules.get(name)
    if existing is not None and getattr(existing, "__path__", None):
        return existing
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    module.__package__ = name
    sys.modules[name] = module
    return module


def _load_module(fullname: str, path: Path):
    spec = importlib.util.spec_from_file_location(fullname, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[fullname] = module
    spec.loader.exec_module(module)
    return module


def load_retopo():
    """Import retopo helpers without executing blinder/__init__.py."""
    try:
        module = importlib.import_module("blinder.meshtools.retopo")
        if inspect.ismodule(module) and hasattr(module, "_hausdorff_limit"):
            return module
    except Exception:
        pass
    _ensure_package("blinder", MODULES / "blinder")
    meshtools = _ensure_package("blinder.meshtools", MODULES / "blinder" / "meshtools")
    errors = _load_module(
        "blinder.meshtools.quadriflow_errors",
        MODULES / "blinder" / "meshtools" / "quadriflow_errors.py",
    )
    meshtools.quadriflow_errors = errors
    return _load_module("blinder.meshtools.retopo", RETOPO_PATH)


def _invalid(retopo, value, path: str) -> None:
    try:
        retopo._positive_hausdorff(value, path)
    except retopo.RetopoError as exc:
        assert exc.code == "INVALID_PARAM", exc.code
        assert exc.path == path, exc.path
        return
    raise AssertionError(f"{path}={value!r} should be INVALID_PARAM")


def test_limit_calculation(retopo) -> None:
    radius = 2.0
    default = 0.005 * radius
    assert retopo._HAUSDORFF_OF_RADIUS == 0.005
    assert retopo._hausdorff_limit(radius) == default
    assert retopo._hausdorff_limit(radius, None, None) == default

    assert retopo._hausdorff_limit(radius, 0.02, None) == 0.02
    assert retopo._hausdorff_limit(radius, 0.001, None) == 0.001

    assert retopo._hausdorff_limit(radius, None, 0.005) == default
    assert retopo._hausdorff_limit(radius, None, 0.01) == 0.02
    assert retopo._hausdorff_limit(radius, None, 0.002) == 0.004

    # Both set: stricter (smaller) meter limit.
    assert retopo._hausdorff_limit(radius, 0.02, 0.005) == default
    assert retopo._hausdorff_limit(radius, 0.003, 0.005) == 0.003
    assert retopo._hausdorff_limit(radius, 0.02, 0.002) == 0.004


def test_invalid_overrides(retopo) -> None:
    assert retopo._positive_hausdorff(None, "max_hausdorff_m") is None
    assert retopo._positive_hausdorff(0.01, "max_hausdorff_m") == 0.01
    assert retopo._positive_hausdorff(1, "max_hausdorff_rel") == 1.0
    for path in ("max_hausdorff_m", "max_hausdorff_rel"):
        for value in (0, 0.0, -0.1, -1, True, False, "0.005", math.nan, math.inf, -math.inf, [], {}):
            _invalid(retopo, value, path)


def test_gate_message_uses_applied_limit(retopo) -> None:
    message = retopo._gate_message([{
        "hausdorff_m": 0.02,
        "hausdorff_limit_m": 0.0125,
        "quad_frac": 0.99,
        "manifold": True,
        "poles_per_1k_faces": 1.0,
    }])
    assert "limit 0.0125" in message, message
    assert "0.005" not in message, message


def test_params_are_not_swallowed(retopo) -> None:
    signature = inspect.signature(retopo.retopo)
    assert "max_hausdorff_m" in signature.parameters
    assert "max_hausdorff_rel" in signature.parameters
    assert "max_hausdorff_m" in retopo._TOP_KEYS
    assert "max_hausdorff_rel" in retopo._TOP_KEYS
    source = RETOPO_PATH.read_text(encoding="utf-8")
    assert "max_hausdorff_m=max_hausdorff_m" in source
    assert "max_hausdorff_rel=max_hausdorff_rel" in source
    assert "Unknown key" in source


def test_schema_wording() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    description = load_retopo().DESCRIPTION
    assert PHRASE in schema, "schema must keep the default-gate phrase"
    assert PHRASE in description, "DESCRIPTION must keep the default-gate phrase"
    assert '"max_hausdorff_m"' in schema
    assert '"max_hausdorff_rel"' in schema
    assert "stricter (smaller) meter limit" in schema
    assert "guards" not in schema.split("blinder_retopo", 1)[1].split("blinder_hero_transfer", 1)[0]


def _runtime_retopo():
    """Return the live retopo module when this process is a current Blinder."""
    try:
        import _bpy  # noqa: F401
        module = importlib.import_module("blinder.meshtools.retopo")
    except Exception:
        return None
    if not inspect.ismodule(module) or not hasattr(module, "_hausdorff_limit"):
        return None
    if not hasattr(module, "retopo"):
        return None
    return module


def test_live_overrides(retopo) -> None:
    import blinder
    from blinder.api import create_uv_sphere

    blinder.ops.wm.read_factory_settings(use_empty=True)
    sphere = create_uv_sphere("HausdorffSphere", radius=1.0)
    target = {"faces": 200}

    def check_invalid(payload, path):
        assert payload["ok"] is False, payload
        assert payload["error"]["code"] == "INVALID_PARAM", payload
        assert payload["error"]["path"] == path, payload

    check_invalid(retopo.retopo(None, source=sphere.name, target=target, max_hausdorff_m=0), "max_hausdorff_m")
    check_invalid(retopo.retopo(None, source=sphere.name, target=target, max_hausdorff_rel=-0.1), "max_hausdorff_rel")
    unknown = retopo.retopo(None, source=sphere.name, target=target, max_hausdorff=0.01)
    check_invalid(unknown, "max_hausdorff")
    assert "max_hausdorff_m" in unknown["error"]["details"]["valid_keys"], unknown

    plain = retopo.retopo(None, source=sphere.name, target=target, dry_run=True)
    assert plain["ok"] is True, plain
    radius = plain["plan"]["radius_m"]
    assert abs(plain["plan"]["hausdorff_limit_m"] - 0.005 * radius) < 1e-12, plain["plan"]

    abs_only = retopo.retopo(None, source=sphere.name, target=target, dry_run=True, max_hausdorff_m=0.02)
    assert abs(abs_only["plan"]["hausdorff_limit_m"] - 0.02) < 1e-12, abs_only["plan"]

    rel_only = retopo.retopo(None, source=sphere.name, target=target, dry_run=True, max_hausdorff_rel=0.01)
    assert abs(rel_only["plan"]["hausdorff_limit_m"] - 0.01 * radius) < 1e-12, rel_only["plan"]

    both = retopo.retopo(
        None,
        source=sphere.name,
        target=target,
        dry_run=True,
        max_hausdorff_m=0.02,
        max_hausdorff_rel=0.002,
    )
    expected = min(0.02, 0.002 * radius)
    assert abs(both["plan"]["hausdorff_limit_m"] - expected) < 1e-12, both["plan"]


def main() -> int:
    live = _runtime_retopo()
    retopo = load_retopo()
    test_limit_calculation(retopo)
    test_invalid_overrides(retopo)
    test_gate_message_uses_applied_limit(retopo)
    test_params_are_not_swallowed(retopo)
    test_schema_wording()
    if live is None:
        print("[PASS] retopo Hausdorff limit calculation and override parsing")
        print("Live remesh checks skipped: this process is not a current Blinder with the override helpers.")
        return 0
    test_live_overrides(live)
    print("[PASS] retopo Hausdorff limit calculation, override parsing, and live dry_run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

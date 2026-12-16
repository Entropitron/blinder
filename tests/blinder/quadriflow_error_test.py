#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A cancelled QuadriFlow remesh is not a missing build.

Does not launch Blinder. The classifier is the same function retopo and
sculpt topology use when ``remesh_quadriflow`` raises.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "modules" / "blinder" / "meshtools" / "quadriflow_errors.py"

_CANCELLED = (
    "QuadriFlow remesh of 'Aslan' was cancelled ({'CANCELLED'}). "
    "The mesh needs to be manifold and have face normals that point in a consistent "
    "direction. Edges shorter than 0.0001 m, wire edges, and flipped faces are rejected."
)
_OLD_COMBINED = (
    "QuadriFlow remesh of 'Aslan' did not finish ({'CANCELLED'}). "
    "The mesh must be manifold with consistent face normals, and this build must "
    "be configured with WITH_QUADRIFLOW."
)
_MISSING = (
    "QuadriFlow is not available in this Blinder build (WITH_QUADRIFLOW=OFF). "
    "Rebuild the full agent preset to enable blinder_retopo."
)


def _load():
    spec = importlib.util.spec_from_file_location("quadriflow_errors", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    classify = _load().classify_quadriflow_failure
    assert classify(_CANCELLED) == "QUADRIFLOW_REJECTED", classify(_CANCELLED)
    assert classify(_OLD_COMBINED) == "QUADRIFLOW_REJECTED", classify(_OLD_COMBINED)
    assert classify(_MISSING) == "DEPENDENCY_MISSING", classify(_MISSING)
    assert classify("QuadriFlow remesh of 'Cube' failed: out of memory") == "QUADRIFLOW_FAILED"
    assert "WITH_QUADRIFLOW" not in _CANCELLED
    print("quadriflow_error_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

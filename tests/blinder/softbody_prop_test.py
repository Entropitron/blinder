#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Squishy prop squash, volume stability, and clean export.

    python3 tests/blinder/softbody_prop_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import zipfile
from pathlib import Path


def test_softbody_prop() -> None:
    import numpy as np
    import blinder
    from blinder.softbody_prop import simulate

    with tempfile.TemporaryDirectory(prefix="blinder_softbody_prop_") as tmp:
        root = Path(tmp)
        for preset, solver in (
            ("jelly", "soft_body"),
            ("cushion", "soft_body"),
            ("water_balloon", "cloth_pressure"),
            ("stuffed_animal", "cloth_pressure"),
        ):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = simulate(str(root / preset), preset=preset, frames=18, drop_height=0.55)
            assert report["ok"] is True, report
            assert report["solver"] == solver, report
            assert report["squash"] > 0.02, report
            assert np.isfinite(report["volume_ratio"]), report
            if preset in {"water_balloon", "stuffed_animal"}:
                assert 0.45 <= report["volume_ratio"] <= 1.6, report
            else:
                assert 0.25 <= report["volume_ratio"] <= 1.8, report
            meta = json.loads(Path(report["files"]["vat_meta"]).read_text(encoding="utf-8"))
            assert meta["frames"] == 18, meta
            assert meta["vertices"] == report["vertices"], meta
            assert np.isfinite(meta["min"]).all() and np.isfinite(meta["max"]).all(), meta
            for key in ("vat", "preview", "glb", "usd", "usdz", "cache"):
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)
            with zipfile.ZipFile(report["files"]["usdz"]) as archive:
                assert any(name.endswith((".usd", ".usda", ".usdc")) for name in archive.namelist())
            before = set(blinder.data.objects)
            blinder.ops.import_scene.gltf(filepath=report["files"]["glb"])
            assert any(obj not in before for obj in blinder.data.objects), preset


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_softbody_prop_host_")
    try:
        script_path = os.path.join(tmp, "inner.py")
        Path(script_path).write_text(
            textwrap.dedent(
                """
                import sys
                sys.path.insert(0, %r)
                from softbody_prop_test import test_softbody_prop
                test_softbody_prop()
                print("softbody_prop_test: squash, volume, and export passed")
                """
            )
            % os.path.dirname(os.path.abspath(__file__)),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "softbody_prop_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("softbody_prop_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("softbody_prop_test: squash, volume, and export passed")
        return 0
    test_softbody_prop()
    print("softbody_prop_test: squash, volume, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"softbody_prop_test FAILED: {exc}", file=sys.stderr)
        raise

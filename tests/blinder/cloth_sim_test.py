#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""XPBD drape, capsule clearance, USD point cache, glTF morphs, and VAT.

    python3 tests/blinder/cloth_sim_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_cloth_sim() -> None:
    import blinder
    from blinder.cloth_sim import simulate

    with tempfile.TemporaryDirectory(prefix="blinder_cloth_sim_") as tmp:
        for preset in ("flag", "cape", "curtain", "tablecloth", "skirt"):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = simulate(str(Path(tmp) / preset), preset=preset, frames=8, columns=6, rows=4)
            assert report["ok"] is True, report
            metrics = report["metrics"]
            if preset in ("flag", "cape", "curtain", "skirt"):
                assert metrics["pin_drift"] < 1e-5, (preset, metrics)
            if preset == "flag":
                assert metrics["drop"] > 0.04, metrics
                assert metrics["wind_shift"] > 0.02, metrics
            if preset == "cape":
                assert metrics["travel"] > 0.05, metrics
            if preset == "curtain":
                assert metrics["travel"] > 0.02, metrics
            if preset in ("tablecloth", "skirt"):
                assert metrics["clearance"] >= -1e-3, (preset, metrics)
            if preset == "tablecloth":
                assert metrics["drape"] > 0.03, metrics
            if preset == "skirt":
                assert metrics["travel"] > 0.05, metrics
            _assert_cache(report)
            _assert_vat(report)
            for key in ("cache", "glb", "usd", "usdz", "vat"):
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)
            obj = blinder.data.objects[report["object"]]
            assert obj.data.shape_keys is not None
            assert len(obj.data.shape_keys.key_blocks) == report["frames"]
            assert report["solver"] == "numpy", report
        blinder.ops.wm.read_factory_settings(use_empty=True)
        collided = simulate(str(Path(tmp) / "self"), preset="flag", frames=4, columns=6, rows=4, self_collision=True)
        assert collided["ok"] is True, collided
        from blinder.xpbd_native import available
        native = simulate(str(Path(tmp) / "native"), preset="flag", frames=4, columns=6, rows=4, solver="xpbd")
        assert native["ok"] is True, native
        if available():
            assert native["solver"] in ("xpbd", "numpy"), native
        else:
            assert native["solver"] == "numpy", native


def _assert_cache(report) -> None:
    text = Path(report["files"]["cache"]).read_text(encoding="utf-8")
    assert "points.timeSamples" in text
    last = text.split(f"{report['frames'] - 1}:", 1)[1]
    pos = report["sample_position"]
    token = f"({pos[0]:.5f}, {pos[1]:.5f}, {pos[2]:.5f})"
    assert token in last, token


def _assert_vat(report) -> None:
    import numpy as np
    import blinder

    meta = json.loads(Path(report["files"]["vat"]).with_suffix(".json").read_text(encoding="utf-8"))
    image = blinder.data.images.load(report["files"]["vat"])
    try:
        width, height = map(int, image.size)
        buffer = np.empty(width * height * int(image.channels), dtype=np.float32)
        image.pixels.foreach_get(buffer)
        pixels = buffer.reshape(height, width, int(image.channels))
    finally:
        blinder.data.images.remove(image)
    span = np.maximum(np.asarray(meta["max"]) - np.asarray(meta["min"]), 1e-8)
    origin = np.asarray(meta["min"])
    vertex = report["sample_vertex"]
    rest = pixels[0, vertex, :3] * span + origin
    moved = pixels[-1, vertex, :3] * span + origin
    assert np.all(np.abs(rest) < 0.02), rest.tolist()
    assert float(np.linalg.norm(moved - rest)) > 0.02, moved.tolist()


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_cloth_sim_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "cloth_sim_test:" not in proc.stdout:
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
            print("cloth_sim_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("cloth_sim_test: drape, collision, cache, morphs, and VAT passed")
        return 0
    test_cloth_sim()
    print("cloth_sim_test: drape, collision, cache, morphs, and VAT passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"cloth_sim_test FAILED: {exc}", file=sys.stderr)
        raise

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hair-card flow, shift, AO, and dithered alpha maps.

    python3 tests/blinder/hair_card_maps_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_hair_card_maps() -> None:
    import numpy as np
    import blinder
    from blinder.hair_card_maps import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory(prefix="blinder_hair_card_maps_") as tmp:
        report = bake(tmp, resolution=32, seed=3, strands=6)
        assert report["ok"] is True, report
        assert report["flow_g_mean"] > 0.7, report
        assert report["flow_r_span"] > 0.02, report
        assert report["shift_span"] > 0.15, report
        assert report["ao_root"] < report["ao_tip"] - 0.15, report
        assert report["alpha_center"] > 0.95, report
        assert 0.05 < report["alpha_edge"] < 0.95, report
        assert report["alpha_binary"] is True, report
        for key in ("flow", "shift", "ao", "alpha"):
            pixels = _read_png(report["files"][key])
            assert pixels.shape == (32, 32, 4), pixels.shape
            assert float(pixels.min()) >= -1e-3 and float(pixels.max()) <= 1.0 + 1e-3
        alpha = _read_png(report["files"]["alpha"])[..., 0]
        assert set(np.unique(np.round(alpha, 3))) <= {0.0, 1.0}
        card = blinder.data.objects[report["card"]]
        assert card.data.materials[0].name == "HairCardMaps"
        assert Path(report["files"]["glb"]).stat().st_size > 64
        usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "HairCardMaps" in usd


def _read_png(path: str):
    import blinder
    import numpy as np

    image = blinder.data.images.load(path)
    width, height = image.size
    pixels = np.zeros(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    blinder.data.images.remove(image)
    return pixels.reshape(height, width, 4)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_hair_card_maps_host_")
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
        if proc.returncode != 0 or "hair_card_maps_test:" not in proc.stdout:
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
            print("hair_card_maps_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("hair_card_maps_test: flow, shift, AO, and alpha passed")
        return 0
    test_hair_card_maps()
    print("hair_card_maps_test: flow, shift, AO, and alpha passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"hair_card_maps_test FAILED: {exc}", file=sys.stderr)
        raise

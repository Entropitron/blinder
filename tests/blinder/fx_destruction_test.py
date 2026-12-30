#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Destruction blast, VAT decode, and export.

    python3 tests/blinder/fx_destruction_test.py /path/to/blinder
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


def test_default_does_not_blast() -> None:
    import blinder
    from blinder.fx_destruction import destroy

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 1.2), calc_uvs=False)
    with tempfile.TemporaryDirectory(prefix="blinder_fx_default_") as tmp:
        report = destroy("Crate", tmp, count=6, seed=3, frames=12, fps=24)
        assert report["ok"] is True, report
        travels = []
        drops = []
        for track in report["tracks"].values():
            start = track[0]["location"]
            end = track[-1]["location"]
            travels.append(((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2 + (end[2] - start[2]) ** 2) ** 0.5)
            drops.append(start[2] - end[2])
        assert min(drops) > 0.2, drops
        assert max(travels) < 1.6, travels


def test_destruction() -> None:
    import blinder
    from blinder.fx_destruction import destroy

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Crate", size=1.0, location=(0.0, 0.0, 0.6), calc_uvs=False)
    with tempfile.TemporaryDirectory(prefix="blinder_fx_destruction_") as tmp:
        report = destroy(
            "Crate",
            tmp,
            count=6,
            seed=3,
            frames=12,
            fps=24,
            mode="radial",
            strength=3.5,
            spin=4.0,
        )
        assert report["ok"] is True, report
        assert report["shard_count"] >= 2, report
        assert report["max_travel_m"] > 0.05, report
        vat = report["vat"]
        assert Path(vat["position_texture"]).is_file()
        assert Path(vat["rotation_texture"]).is_file()
        meta = json.loads(Path(vat["metadata"]).read_text(encoding="utf-8"))
        assert meta["frames"] == 12
        assert meta["shards"] == report["shard_count"]
        assert meta["vertices"] >= report["shard_count"]
        assert vat["position_size"] == [meta["vertices"], 12]
        assert vat["rotation_size"] == [meta["shards"], 12]
        assert vat["decode_error"] < 1e-5, vat
        assert meta["position_bounds"]["max"][0] >= meta["position_bounds"]["min"][0]

        shard = blinder.data.objects[report["shards"][0]]
        blinder.context.scene.frame_set(1)
        blinder.context.view_layer.update()
        start = shard.matrix_world.translation.copy()
        blinder.context.scene.frame_set(12)
        blinder.context.view_layer.update()
        end = shard.matrix_world.translation
        assert (end - start).length > 0.02, (start, end)

        glb = str(Path(tmp) / "shards.glb")
        usd = str(Path(tmp) / "shards.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
        )
        blinder.ops.wm.usd_export(filepath=usd, export_animation=True)
        assert Path(glb).stat().st_size > 64
        text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "Crate" in text or "fracture" in text or "DestructionVAT" in text


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fx_destruction_host_")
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
        if proc.returncode != 0 or "fx_destruction_test:" not in proc.stdout:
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
            print("fx_destruction_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fx_destruction_test: fracture, blast, VAT decode, and export passed")
        return 0
    test_default_does_not_blast()
    test_destruction()
    print("fx_destruction_test: fracture, blast, VAT decode, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fx_destruction_test FAILED: {exc}", file=sys.stderr)
        raise

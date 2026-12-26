#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Coat flow, zone masks, patterns, and groom export.

    python3 tests/blinder/groom_coat_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_groom_coat() -> None:
    import blinder
    from blinder.groom_coat import apply

    patterns = ("stripes", "spots", "piebald", "tuxedo", "badger", "gradient")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_coat_") as tmp:
        for index, pattern in enumerate(patterns):
            blinder.ops.wm.read_factory_settings(use_empty=True)
            blinder.create_cube("Body", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
            import bmesh
            body = blinder.data.objects["Body"]
            bm = bmesh.new()
            bm.from_mesh(body.data)
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)
            bm.to_mesh(body.data)
            bm.free()
            body.data.update()
            style = ("clump", "curl", "braid")[index % 3]
            report = apply("Body", str(Path(tmp) / pattern), pattern=pattern, style=style, count=8, seed=index, resolution=32)
            assert report["ok"] is True, report
            assert report["groom_name"] == report["groom"], report
            assert isinstance(report["material_name"], str) and report["material_name"], report
            assert report["flow_mean_length"] > 0.99, report
            assert report["flow_span"] > 0.05, report
            assert report["length_mask"]["max"] > report["length_mask"]["min"], report
            assert report["density_mask"]["max"] > report["density_mask"]["min"], report
            assert sum(report["zones"].values()) == len(body.data.vertices)
            assert report["pattern_span"] > 0.05, report
            groom = blinder.data.objects[report["groom"]]
            assert groom.type == "CURVES" and len(groom.data.curves) > 0
            assert "coat_flow" in body.data.attributes
            assert "coat_length" in body.data.attributes
            for key in ("skin", "glb", "usd"):
                assert Path(report["files"][key]).is_file(), key
                assert Path(report["files"][key]).stat().st_size > 32

        # Verify lifted curve cap (>128) and configurable count_cap validation.
        blinder.ops.wm.read_factory_settings(use_empty=True)
        blinder.create_cube("BodyDense", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
        dense = apply(
            "BodyDense",
            str(Path(tmp) / "dense"),
            pattern="stripes",
            style="clump",
            count=256,
            seed=1,
            resolution=32,
        )
        assert dense["ok"] is True
        dense_groom = blinder.data.objects[dense["groom_name"]]
        assert len(dense_groom.data.curves) == 256
        try:
            apply("BodyDense", str(Path(tmp) / "capped"), count=64, count_cap=32, resolution=32)
        except ValueError:
            pass
        else:
            raise AssertionError("count > count_cap should raise ValueError")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_coat_host_")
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
        if proc.returncode != 0 or "groom_coat_test:" not in proc.stdout:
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
            print("groom_coat_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("groom_coat_test: flow, zones, patterns, and export passed")
        return 0
    test_groom_coat()
    print("groom_coat_test: flow, zones, patterns, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"groom_coat_test FAILED: {exc}", file=sys.stderr)
        raise

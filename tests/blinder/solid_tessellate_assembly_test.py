#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for tessellate animation pivots, mesh caching, and scene-transformed assembly checks (PR S2).

    python3 tests/blinder/solid_tessellate_assembly_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_s2_host_")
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
            timeout=300,
        )
        if proc.returncode != 0 or "solid_tessellate_assembly_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _close(actual: float, expected: float, tol: float, label: str) -> None:
    if abs(actual - expected) > tol:
        raise AssertionError(f"{label}: {actual} != {expected} (tol={tol})")


def test_pivots_caching_and_scene_transforms() -> None:
    import blinder
    from mathutils import Matrix
    from blinder import solid
    from blinder.solid import assembly_check, create, fastener, gear, meshing, tessellate

    blinder.ops.wm.read_factory_settings(use_empty=True)
    solid.clear()

    # 1. local_datum pivot on an off-origin gear (pivot_datum="pitch_axis")
    gear(
        "involute",
        name="OffGear",
        teeth=24,
        module_mm=0.5,
        thickness_mm=2.0,
        bore_radius_mm=1.5,
        origin_mm=[20.0, 10.0, 5.0],
    )
    res_store = tessellate("OffGear", mesh_name="OffGear_Store", pivot="store_origin")
    res_datum = tessellate("OffGear", mesh_name="OffGear_Pivot", pivot="local_datum", pivot_datum="pitch_axis")
    assert res_datum["pivot"] == "local_datum", res_datum
    assert res_datum["pivot_datum"] == "pitch_axis", res_datum
    obj_datum = blinder.data.objects["OffGear_Pivot"]
    _close(obj_datum.location.x, 0.020, 1e-6, "gear pivot x")
    _close(obj_datum.location.y, 0.010, 1e-6, "gear pivot y")
    _close(obj_datum.location.z, 0.005, 1e-6, "gear pivot z")
    # Local vertices centered around X=0, Y=0 so Z rotation spins around pitch axis
    lb = res_datum["local_bbox_m"]
    _close(0.5 * (lb[0] + lb[3]), 0.0, 1e-4, "gear local bbox x center")
    _close(0.5 * (lb[1] + lb[4]), 0.0, 1e-4, "gear local bbox y center")
    # World bbox matches store_origin tessellation
    for i in range(6):
        _close(res_datum["bbox_m"][i], res_store["bbox_m"][i], 1e-5, f"world bbox[{i}]")

    # 2. bbox_center pivot on an off-origin box
    create("OffBox", "box", size_mm=[10.0, 4.0, 6.0], origin_mm=[10.0, 20.0, 30.0])
    res_box = tessellate("OffBox", mesh_name="OffBox_Center", pivot="bbox_center")
    obj_box = blinder.data.objects["OffBox_Center"]
    _close(obj_box.location.x, 0.015, 1e-6, "box bbox_center x")
    _close(obj_box.location.y, 0.022, 1e-6, "box bbox_center y")
    _close(obj_box.location.z, 0.033, 1e-6, "box bbox_center z")
    _close(res_box["local_bbox_m"][0], -0.005, 1e-6, "box local x min")
    _close(res_box["local_bbox_m"][3], 0.005, 1e-6, "box local x max")

    # 3. share_mesh=True / instance=True datablock reuse + zero redundant B-Rep tessellation
    fastener("hex_bolt", name="BoltA", size="M6", length_mm=12.0, origin_mm=[0.0, 0.0, 0.0])
    fastener("hex_bolt", name="BoltB", size="M6", length_mm=12.0, origin_mm=[30.0, 0.0, 0.0])

    calls = {"count": 0}
    orig_build = meshing.build_mesh_data

    def counted_build(*args, **kwargs):
        calls["count"] += 1
        return orig_build(*args, **kwargs)

    meshing.build_mesh_data = counted_build
    try:
        r0 = tessellate("BoltA", mesh_name="BoltA_0", pivot="local_datum", share_mesh=True)
        r1 = tessellate("BoltA", mesh_name="BoltA_1", pivot="local_datum", share_mesh=True)
        r2 = tessellate("BoltB", mesh_name="BoltB_0", pivot="local_datum", instance=True)
    finally:
        meshing.build_mesh_data = orig_build

    assert r0["shared_mesh"] is False, r0
    assert r1["shared_mesh"] is True, r1
    assert r2["shared_mesh"] is True, r2
    assert calls["count"] == 1, f"expected 1 B-Rep tessellation for 3 shared bolts, got {calls['count']}"
    assert blinder.data.objects["BoltA_0"].data is blinder.data.objects["BoltA_1"].data
    assert blinder.data.objects["BoltA_0"].data is blinder.data.objects["BoltB_0"].data
    _close(blinder.data.objects["BoltB_0"].location.x, 0.030, 1e-6, "BoltB world location")

    # 4. assembly_check(..., use_scene_transforms=True) eliminates false penetrations on scene-offset parts
    create("PartA", "box", size_mm=[10.0, 10.0, 10.0])
    create("PartB", "box", size_mm=[10.0, 10.0, 10.0])
    tessellate("PartA")
    tessellate("PartB")

    # Without scene transforms, both sit at origin -> 1000 mm^3 overlap
    raw_check = assembly_check(["PartA", "PartB"])
    assert raw_check["passed"] is False, raw_check
    assert len(raw_check["penetrations"]) == 1, raw_check
    _close(raw_check["penetrations"][0]["overlap_volume_mm3"], 1000.0, 1e-2, "raw overlap")

    # Offset PartB in the Blender scene by +25 mm along X (0.025 m) -> 15 mm clearance
    blinder.data.objects["PartB"].location = (0.025, 0.0, 0.0)
    scene_check = assembly_check(["PartA", "PartB"], use_scene_transforms=True)
    assert scene_check["passed"] is True, scene_check
    assert scene_check["penetrations"] == [], scene_check
    assert scene_check["use_scene_transforms"] is True
    _close(scene_check["pair_distances"][0]["min_distance_mm"], 15.0, 1e-3, "scene clearance mm")

    # Explicit 4x4 Matrix transform (meters) and dict transform (mm)
    mat_check = assembly_check(
        ["PartA", "PartB"],
        transforms={"PartB": Matrix.Translation((0.025, 0.0, 0.0))},
    )
    assert mat_check["passed"] is True, mat_check
    _close(mat_check["pair_distances"][0]["min_distance_mm"], 15.0, 1e-3, "explicit matrix clearance mm")

    dict_check = assembly_check(
        ["PartA", "PartB"],
        transforms={"PartB": {"location_mm": [22.0, 0.0, 0.0]}},
    )
    assert dict_check["passed"] is True, dict_check
    _close(dict_check["pair_distances"][0]["min_distance_mm"], 12.0, 1e-3, "explicit dict clearance mm")

    # Pivot-tessellated part unmoved in scene should NOT double-translate
    create("PivotPart", "box", size_mm=[10.0, 10.0, 10.0], origin_mm=[30.0, 0.0, 0.0])
    tessellate("PivotPart", pivot="bbox_center")
    pivot_check = assembly_check(["PartA", "PivotPart"], use_scene_transforms=True)
    assert pivot_check["passed"] is True, pivot_check
    _close(pivot_check["pair_distances"][0]["min_distance_mm"], 20.0, 1e-3, "pivot part unmoved clearance mm")


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("solid_tessellate_assembly_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    test_pivots_caching_and_scene_transforms()
    print("solid_tessellate_assembly_test: animation pivots, mesh caching, and scene transforms passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"solid_tessellate_assembly_test FAILED: {exc}", file=sys.stderr)
        raise

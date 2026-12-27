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


def test_solid_package_export_and_tessellate_normals() -> None:
    import math
    import blinder

    # 1. `import blinder; blinder.solid` works without `from blinder import solid`
    assert hasattr(blinder, "solid"), "blinder.solid attribute missing on blinder package"
    assert "solid" in blinder.__all__, "solid missing from blinder.__all__"
    solid_mod = blinder.solid
    assert callable(solid_mod.tessellate), "blinder.solid.tessellate not callable"

    blinder.ops.wm.read_factory_settings(use_empty=True)
    solid_mod.clear()

    # 2. `solid.finish("fillet", selector="all")` tessellates cleanly without loop/normal mismatch
    solid_mod.create("FilletBox", "box", size_mm=[10.0, 10.0, 10.0])
    solid_mod.finish("fillet", name="FilletBox", selector="all", radius_mm=1.0, output_name="FilletBoxAll")
    res_box = solid_mod.tessellate("FilletBoxAll", linear_deflection_mm=0.05, angular_deflection_deg=15.0)
    assert res_box["triangles"] > 0, res_box
    mesh_box = blinder.data.objects["FilletBoxAll"].data
    assert len(mesh_box.loops) == len(mesh_box.polygons) * 3, (len(mesh_box.loops), len(mesh_box.polygons))

    solid_mod.create("PlateBase", "box", size_mm=[20.0, 20.0, 4.0])
    solid_mod.create("PlateHole", "cylinder", radius_mm=3.0, height_mm=6.0, origin_mm=[10.0, 10.0, -1.0])
    solid_mod.boolean("cut", name="PlateBase", tool="PlateHole", output_name="HoledPlate", keep_tools=False)
    solid_mod.finish("fillet", name="HoledPlate", selector="all", radius_mm=0.5, output_name="HoledPlateAll")
    res_plate = solid_mod.tessellate("HoledPlateAll", linear_deflection_mm=0.05, angular_deflection_deg=15.0)
    assert res_plate["triangles"] > 0, res_plate

    # 3. Curved 64-pt polygon extrusion respects crease_angle_deg=30.0:
    #    - Vertical side edges (dihedral 5.625 deg <= 30 deg) are smoothly shaded (no split flat strips)
    #    - Top/bottom cap edges (dihedral 90 deg > 30 deg) stay crisp/sharp with pure +/-Z cap normals
    pts = [[10.0 * math.cos(2.0 * math.pi * i / 64), 10.0 * math.sin(2.0 * math.pi * i / 64)] for i in range(64)]
    solid_mod.sketch("create", name="CurvedPoly64", plane="XY", profile={"kind": "polygon", "points_mm": pts})
    solid_mod.feature("extrude", name="CurvedPoly64Solid", sketch="CurvedPoly64", distance_mm=10.0)
    res_poly = solid_mod.tessellate("CurvedPoly64Solid", crease_angle_deg=30.0)
    assert res_poly["sharp_edges"] == 128, f"expected 128 cap edges sharp, got {res_poly['sharp_edges']}"
    poly_mesh = blinder.data.objects["CurvedPoly64Solid"].data

    side_normals_by_vert: dict[int, set[tuple[float, float, float]]] = {}
    cap_normals: list[tuple[float, float, float]] = []
    for poly in poly_mesh.polygons:
        for li in poly.loop_indices:
            n = poly_mesh.loops[li].normal
            nt = (round(float(n.x), 4), round(float(n.y), 4), round(float(n.z), 4))
            if abs(nt[2]) < 0.1:
                side_normals_by_vert.setdefault(poly_mesh.loops[li].vertex_index, set()).add(nt)
            else:
                cap_normals.append(nt)

    split_side_verts = sum(1 for normals in side_normals_by_vert.values() if len(normals) > 1)
    assert len(side_normals_by_vert) >= 128, f"expected >=128 side vertices, got {len(side_normals_by_vert)}"
    assert split_side_verts == 0, f"curved polygon side verts still have flat split normals: {split_side_verts}"
    assert cap_normals and all(abs(abs(n[2]) - 1.0) < 1e-3 for n in cap_normals), "cap normals bled across 90-deg crease"

    # With crease_angle_deg=0.0, all non-coplanar edges stay sharp (flat split normals preserved)
    res_flat = solid_mod.tessellate("CurvedPoly64Solid", mesh_name="CurvedPoly64Flat", crease_angle_deg=0.0)
    assert res_flat["sharp_edges"] >= 192, res_flat
    flat_mesh = blinder.data.objects["CurvedPoly64Flat"].data
    flat_side_by_vert: dict[int, set[tuple[float, float, float]]] = {}
    for poly in flat_mesh.polygons:
        for li in poly.loop_indices:
            n = flat_mesh.loops[li].normal
            nt = (round(float(n.x), 4), round(float(n.y), 4), round(float(n.z), 4))
            if abs(nt[2]) < 0.1:
                flat_side_by_vert.setdefault(flat_mesh.loops[li].vertex_index, set()).add(nt)
    flat_splits = sum(1 for normals in flat_side_by_vert.values() if len(normals) > 1)
    assert flat_splits == len(flat_side_by_vert), f"crease=0 should keep flat split normals: {flat_splits}/{len(flat_side_by_vert)}"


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
    test_solid_package_export_and_tessellate_normals()
    print("solid_tessellate_assembly_test: animation pivots, mesh caching, scene transforms, solid export, and tessellate normals passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"solid_tessellate_assembly_test FAILED: {exc}", file=sys.stderr)
        raise

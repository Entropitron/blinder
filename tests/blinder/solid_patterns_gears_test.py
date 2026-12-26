#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for circular pattern alias, boolean group support, arbitrary-angle gear phase, and gear driver binding (PR S3).

    python3 tests/blinder/solid_patterns_gears_test.py /path/to/blinder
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
    tmp = tempfile.mkdtemp(prefix="blinder_s3_host_")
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
        if proc.returncode != 0 or "solid_patterns_gears_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _close(actual: float, expected: float, tol: float, label: str) -> None:
    if abs(actual - expected) > tol:
        raise AssertionError(f"{label}: {actual} != {expected} (tol={tol})")


def _overlap_mm3(shape_a, shape_b) -> float:
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Common
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    common = BRepAlgoAPI_Common(shape_a, shape_b)
    if not common.IsDone():
        raise AssertionError("BRepAlgoAPI_Common failed")
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(common.Shape(), props)
    return abs(float(props.Mass()))


def test_patterns_and_gears() -> None:
    import math
    import blinder
    from blinder import solid
    from blinder.solid import boolean, create, gear, pattern, store, tessellate
    from blinder.solid.gears import bind_gear_driver, meshing_center_distance, meshing_phase_offset_deg

    blinder.ops.wm.read_factory_settings(use_empty=True)
    solid.clear()

    # 1. pattern("circular", ...) alias + structured "names" + boolean("cut", tools=pattern_group)
    plate = create("Disk", "cylinder", radius_mm=20.0, height_mm=4.0)
    create("CutSeed", "cylinder", radius_mm=2.5, height_mm=6.0, origin_mm=[11.0, 0.0, -1.0])
    circ = pattern("circular", name="LightenCuts", source="CutSeed", count=6, fuse=False)
    assert circ["kind"] == "polar", circ
    assert circ["names"] == [f"LightenCuts_{i}" for i in range(1, 7)], circ
    assert circ["numbered"] == circ["names"], circ

    cut = boolean("cut", name="Disk", tools="LightenCuts", output_name="LightenedDisk", keep_tools=False)
    assert cut["valid"], cut
    expected_vol = plate["volume_mm3"] - 6.0 * (math.pi * 2.5 * 2.5 * 4.0)
    _close(cut["volume_mm3"], expected_vol, 1e-2, "circular pattern boolean cut volume")
    remaining = set(store.names())
    assert "LightenCuts" not in remaining, remaining
    for i in range(1, 7):
        assert f"LightenCuts_{i}" not in remaining, remaining

    # Also test fused circular pattern returns "names": [result_name]
    fused = pattern("circular", name="FusedRing", source="CutSeed", count=4, fuse=True)
    assert fused["names"] == ["FusedRing"], fused

    # Also test linear pattern group mixed with regular solid in tools=[...]
    bar = create("Bar", "box", size_mm=[30.0, 10.0, 3.0])
    create("LinSeed", "cylinder", radius_mm=1.5, height_mm=5.0, origin_mm=[5.0, 5.0, -1.0])
    lin = pattern("linear", name="LinHoles", source="LinSeed", count=3, direction=[1.0, 0.0, 0.0], spacing_mm=7.0, fuse=False)
    assert lin["names"] == ["LinHoles_1", "LinHoles_2", "LinHoles_3"], lin
    create("ExtraHole", "cylinder", radius_mm=1.0, height_mm=5.0, origin_mm=[26.0, 5.0, -1.0])
    bar_cut = boolean("cut", name="Bar", tools=["LinHoles", "ExtraHole"], output_name="BarCut", keep_tools=False)
    expected_bar = bar["volume_mm3"] - (3.0 * math.pi * 1.5**2 + math.pi * 1.0**2) * 3.0
    _close(bar_cut["volume_mm3"], expected_bar, 1e-2, "mixed group + solid boolean cut volume")

    # 2. meshing_phase_offset_deg: single-arg backward compat + arbitrary-angle two-gear B-Rep verification
    _close(meshing_phase_offset_deg(12), 15.0, 1e-9, "single-arg phase 12T")
    _close(meshing_phase_offset_deg(48), 3.75, 1e-9, "single-arg phase 48T")

    module = 0.4
    z_a, z_b = 36, 18
    cd = meshing_center_distance(z_a, z_b, module)
    for idx, (contact_deg, phase_a) in enumerate([
        (0.0, 0.0),
        (37.0, 0.0),
        (60.0, 11.5),
        (135.0, -19.25),
        (-45.0, 7.0),
    ]):
        phase_b = meshing_phase_offset_deg(z_a, z_b, contact_angle_deg=contact_deg, phase_a_deg=phase_a)
        assert 0.0 <= phase_b < 360.0, phase_b
        bx = cd * math.cos(math.radians(contact_deg))
        by = cd * math.sin(math.radians(contact_deg))
        gear("involute", name=f"GA_{idx}", teeth=z_a, module_mm=module, thickness_mm=1.0, bore_radius_mm=1.0, rotation_deg=[0.0, 0.0, phase_a])
        gear("involute", name=f"GB_{idx}", teeth=z_b, module_mm=module, thickness_mm=1.0, bore_radius_mm=0.6, origin_mm=[bx, by, 0.0], rotation_deg=[0.0, 0.0, phase_b])
        ov = _overlap_mm3(store.get(f"GA_{idx}").shape, store.get(f"GB_{idx}").shape)
        if ov > 1e-5:
            raise AssertionError(
                f"arbitrary-angle gear mesh overlapped ({ov} mm^3) at contact={contact_deg}, phase_a={phase_a}, phase_b={phase_b}"
            )

    # 3. bind_gear_driver: exact -teeth_driver / teeth_driven ratio + phase offset in Blender depsgraph
    tessellate("GA_0", mesh_name="DriverGear")
    tessellate("GB_0", mesh_name="DrivenGear")
    driver_obj = blinder.data.objects["DriverGear"]
    driven_obj = blinder.data.objects["DrivenGear"]

    info = bind_gear_driver(
        driven_obj,
        driver_obj,
        teeth_driver=36,
        teeth_driven=18,
        axis="Z",
        phase_offset_deg=15.0,
        invert=True,
    )
    _close(info["ratio"], -2.0, 1e-9, "gear driver ratio")
    driver_obj.rotation_euler = (0.0, 0.0, math.radians(30.0))
    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    eval_driven = driven_obj.evaluated_get(depsgraph)
    _close(math.degrees(eval_driven.rotation_euler.z), -60.0 + 15.0, 1e-4, "driven gear evaluated z deg")

    # Multi-revolution rotation (720 deg = 2 full turns) stays continuous without [-pi, pi] wraparound snap
    driver_obj.rotation_euler = (0.0, 0.0, math.radians(720.0))
    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    eval_driven = driven_obj.evaluated_get(depsgraph)
    _close(math.degrees(eval_driven.rotation_euler.z), -1440.0 + 15.0, 1e-3, "multi-turn driven z deg")

    # Test non-inverted + string names
    info_pos = bind_gear_driver("DrivenGear", "DriverGear", 12, 24, axis="Z", phase_offset_deg=5.0, invert=False)
    _close(info_pos["ratio"], 0.5, 1e-9, "non-inverted ratio")
    driver_obj.rotation_euler = (0.0, 0.0, math.radians(40.0))
    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    eval_driven = driven_obj.evaluated_get(depsgraph)
    _close(math.degrees(eval_driven.rotation_euler.z), 20.0 + 5.0, 1e-4, "non-inverted driven z deg")


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("solid_patterns_gears_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    test_patterns_and_gears()
    print("solid_patterns_gears_test: circular alias, boolean pattern groups, arbitrary-angle gear phase, and driver binding passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"solid_patterns_gears_test FAILED: {exc}", file=sys.stderr)
        raise

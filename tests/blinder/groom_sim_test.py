#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Groom wind deflection, capsule clearance, surface roots, mesh collision, and USD curves.

    python3 tests/blinder/groom_sim_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _world_strands(groom):
    world = groom.matrix_world
    strands = []
    for curve in groom.data.curves:
        points = []
        for point in curve.points:
            co = world @ point.position
            points.append((float(co.x), float(co.y), float(co.z)))
        if len(points) >= 2:
            strands.append(points)
    return strands


def _assert_curves_usd(report) -> None:
    curves = Path(report["files"]["curves"])
    assert curves.is_file(), report["files"]
    assert curves.name == "groom_sim_curves.usda"
    text = curves.read_text(encoding="utf-8", errors="replace")
    assert "BasisCurves" in text or "GroomSimCurves" in text, text[:400]


def test_groom_sim() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_sim import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom = groom_on_surface("Scalp", count=6, length=0.16, seed=3, points=5, groom_name="ScalpGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_sim_") as tmp:
        # Strand tips on this seed reach x≈0.66. A capsule through that tip
        # starts inside the rest hair, so the solver has to push it back out.
        report = bake(
            groom["groom"],
            tmp,
            frames=10,
            wind=[1.0, 0.0, 0.0],
            wind_strength=2.5,
            motion=0.05,
            capsule_radius=0.08,
            capsule_center=[0.62, -0.19, 0.40],
            capsule_height=0.35,
        )
        assert report["ok"] is True, report
        assert report["strands"] == 6
        assert report["tip_travel_m"] > 0.01, report
        assert report["capsule_clearance_m"] + 1e-5 >= report["capsule_radius_m"], report
        assert report["capsule_clearance_m"] <= report["capsule_radius_m"] + 1e-4, report
        cards = blinder.data.objects[report["cards"]]
        assert cards.data.shape_keys and len(cards.data.shape_keys.key_blocks) == 11
        tip_index = 9
        blinder.context.scene.frame_set(1)
        blinder.context.view_layer.update()
        start = cards.evaluated_get(blinder.context.evaluated_depsgraph_get()).data.vertices[tip_index].co.copy()
        blinder.context.scene.frame_set(6)
        blinder.context.view_layer.update()
        end = cards.evaluated_get(blinder.context.evaluated_depsgraph_get()).data.vertices[tip_index].co.copy()
        assert (end - start).length > 0.01, (start, end)
        assert Path(report["files"]["glb"]).stat().st_size > 64
        usd = Path(report["files"]["usd"]).read_text(encoding="utf-8", errors="replace")
        assert "GroomSimCards" in usd or "ScalpGroom" in usd
        _assert_curves_usd(report)
        blinder.context.scene.frame_set(report["frames"])
        blinder.context.view_layer.update()
        _assert_strand_frame_cards(cards, "ScalpGroom")


def _assert_strand_frame_cards(cards, groom_name) -> None:
    import blinder
    import numpy as np

    groom = blinder.data.objects[groom_name]
    strands = _world_strands(groom)
    assert strands, groom_name
    mesh = cards.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
    vert = 0
    checked = 0
    yz_offsets = 0
    for strand in strands:
        points = [np.asarray(point, dtype=np.float64) for point in strand]
        for index, _point in enumerate(points):
            left = np.array(mesh.vertices[vert].co, dtype=np.float64)
            right = np.array(mesh.vertices[vert + 1].co, dtype=np.float64)
            offset = right - left
            if index == 0:
                tangent = points[1] - points[0]
            elif index == len(points) - 1:
                tangent = points[-1] - points[-2]
            else:
                tangent = points[index + 1] - points[index - 1]
            tangent_len = float(np.linalg.norm(tangent))
            offset_len = float(np.linalg.norm(offset))
            assert offset_len > 1e-4, (left, right)
            if tangent_len > 1e-8:
                align = abs(float(np.dot(offset / offset_len, tangent / tangent_len)))
                assert align < 0.35, (align, offset, tangent)
            if abs(float(offset[1])) + abs(float(offset[2])) > 1e-4:
                yz_offsets += 1
            vert += 2
            checked += 1
    assert checked >= 6, checked
    # Strand-frame ribbons are not locked to a constant world-X offset.
    assert yz_offsets >= 1, yz_offsets


def test_frame_cap() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_sim import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom = groom_on_surface("Scalp", count=4, length=0.12, seed=3, points=4, groom_name="CapGroom")
    with tempfile.TemporaryDirectory(prefix="blinder_groom_sim_cap_") as tmp:
        try:
            bake(groom["groom"], tmp, frames=4, frame_cap=3)
            raise AssertionError("frames above frame_cap should fail")
        except ValueError as exc:
            assert "frames" in str(exc), exc
        try:
            bake(groom["groom"], tmp, frames=121)
            raise AssertionError("default frame cap should stay 120")
        except ValueError as exc:
            assert "120" in str(exc), exc
        report = bake(
            groom["groom"],
            tmp,
            frames=4,
            frame_cap=4,
            capsule_radius=0.01,
            capsule_center=[10.0, 10.0, 10.0],
            capsule_height=0.05,
        )
        assert report["ok"] is True, report
        assert report["frames"] == 4


def test_deform_surface_roots() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_sim import bake

    blinder.ops.wm.read_factory_settings(use_empty=True)
    scalp = blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom_info = groom_on_surface("Scalp", count=6, length=0.16, seed=3, points=5, groom_name="ScalpGroom")
    frames = 8
    shift = 0.22
    scalp.location = (0.0, 0.0, 0.5)
    scalp.keyframe_insert("location", frame=1)
    scalp.location = (shift, 0.0, 0.5)
    scalp.keyframe_insert("location", frame=frames)
    action = scalp.animation_data.action if scalp.animation_data else None
    if action is not None and hasattr(action, "fcurves"):
        for curve in action.fcurves:
            for point in curve.keyframe_points:
                point.interpolation = "LINEAR"
    blinder.context.scene.frame_set(1)
    blinder.context.view_layer.update()
    groom = blinder.data.objects[groom_info["groom"]]
    roots0 = [strand[0] for strand in _world_strands(groom)]
    with tempfile.TemporaryDirectory(prefix="blinder_groom_sim_deform_") as tmp:
        report = bake(
            groom_info["groom"],
            tmp,
            frames=frames,
            motion=0.0,
            deform_surface="Scalp",
            capsule_radius=0.01,
            capsule_center=[10.0, 10.0, 10.0],
            capsule_height=0.05,
        )
        assert report["ok"] is True, report
        assert report["deform_surface"] == "Scalp"
        blinder.context.scene.frame_set(frames)
        blinder.context.view_layer.update()
        roots1 = [strand[0] for strand in _world_strands(groom)]
        assert len(roots1) == len(roots0)
        for start, end in zip(roots0, roots1):
            dx = end[0] - start[0]
            dy = end[1] - start[1]
            dz = end[2] - start[2]
            assert abs(dx - shift) < 0.03, (start, end, shift)
            assert abs(dy) < 0.03, (start, end)
            assert abs(dz) < 0.03, (start, end)
        _assert_curves_usd(report)


def test_collision_mesh() -> None:
    import blinder
    from blinder.groom import groom_on_surface
    from blinder.groom_sim import bake
    from mathutils import Vector

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.create_cube("Scalp", size=1.0, location=(0.0, 0.0, 0.5), calc_uvs=True)
    groom_info = groom_on_surface("Scalp", count=6, length=0.16, seed=3, points=5, groom_name="ScalpGroom")
    # After a view-layer update the scalp sits at z=0.5, so this seed's +X
    # tips land near (0.66, -0.19, 0.90). The body cube covers that tip.
    body = blinder.create_cube("Body", size=0.28, location=(0.62, -0.19, 0.90), calc_uvs=True)
    blinder.context.view_layer.update()
    groom = blinder.data.objects[groom_info["groom"]]
    rest = _world_strands(groom)
    penetrated = False
    inverse = body.matrix_world.inverted()
    half = 0.14
    for strand in rest:
        for point in strand[1:]:
            local = inverse @ Vector(point)
            if abs(local.x) < half and abs(local.y) < half and abs(local.z) < half:
                penetrated = True
                break
        if penetrated:
            break
    assert penetrated, "collision mesh should start inside the rest hair"
    with tempfile.TemporaryDirectory(prefix="blinder_groom_sim_mesh_") as tmp:
        report = bake(
            groom_info["groom"],
            tmp,
            frames=8,
            wind=[1.0, 0.0, 0.0],
            wind_strength=1.0,
            motion=0.02,
            collision_mesh="Body",
            capsule_radius=0.01,
            capsule_center=[10.0, 10.0, 10.0],
            capsule_height=0.05,
        )
        assert report["ok"] is True, report
        assert report["collision_mesh"] == "Body"
        blinder.context.scene.frame_set(report["frames"])
        blinder.context.view_layer.update()
        inverse = body.matrix_world.inverted()
        for strand in _world_strands(groom):
            for point in strand[1:]:
                local = inverse @ Vector(point)
                inside = abs(local.x) < half - 1e-4 and abs(local.y) < half - 1e-4 and abs(local.z) < half - 1e-4
                assert not inside, (point, tuple(local))
        _assert_curves_usd(report)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_sim_host_")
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
        if proc.returncode != 0 or "groom_sim_test:" not in proc.stdout:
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
            print("groom_sim_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("groom_sim_test: deflection, capsule clearance, surface roots, mesh collision, and export passed")
        return 0
    test_groom_sim()
    test_frame_cap()
    test_deform_surface_roots()
    test_collision_mesh()
    print("groom_sim_test: deflection, capsule clearance, surface roots, mesh collision, and export passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"groom_sim_test FAILED: {exc}", file=sys.stderr)
        raise

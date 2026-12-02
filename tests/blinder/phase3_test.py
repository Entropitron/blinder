#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder Phase 3 headless operators and the stateless API.

Usage:
    python3 tests/blinder/phase3_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


MARKER = "BLINDER_PHASE3_JSON:"

ERR_INVALID_PARAMS = -32602
ERR_EXECUTION = -32000

STARTUP_TIMEOUT_S = 180.0
RPC_TIMEOUT_S = 120.0


def run_blinder(
    blinder_bin: str,
    args: list[str],
    timeout: int = 180,
) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.monotonic() - start
    return proc, elapsed


def extract_json_marker(stdout: str, marker: str = MARKER) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(marker):
            found = json.loads(line[len(marker):])
    if found is None:
        raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def run_script(
    blinder_bin: str,
    source: str,
    *,
    timeout: int = 300,
) -> tuple[dict[str, Any], float]:
    """Run a Blender Python script and return its JSON marker payload.

    The script's ``OUTDIR`` is the temporary directory, removed in ``finally``.
    """
    tmp = tempfile.mkdtemp(prefix="blinder_phase3_")
    try:
        script_path = os.path.join(tmp, "script.py")
        header = f"OUTDIR = {tmp!r}\n"
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(header + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _pass(name: str, elapsed: float, detail: str) -> None:
    print(f"[PASS] {name} ({elapsed:.3f}s): {detail}")


# ---------------------------------------------------------------------------
# 1. Batch view-layer updates
# ---------------------------------------------------------------------------


def test_batch_view_layer_update(blinder_bin: str) -> None:
    data, elapsed = run_script(
        blinder_bin,
        """\
        import json
        import time

        import bpy

        import blinder

        def rv(values):
            return [round(float(v), 6) for v in values]

        def expect(cond, msg):
            if not cond:
                raise AssertionError(msg)

        # Nested batch blocks toggle the defer flag and unwind on exception.
        expect(blinder.is_batch_deferred() is False, "defer flag set before batch()")
        nested = []
        try:
            with blinder.batch():
                nested.append(blinder.is_batch_deferred())
                try:
                    with blinder.batch():
                        nested.append(blinder.is_batch_deferred())
                        raise RuntimeError("inner-boom")
                except RuntimeError as exc:
                    expect(str(exc) == "inner-boom", exc)
                    nested.append(blinder.is_batch_deferred())
                nested.append("outer-live")
        except Exception:
            raise
        expect(nested == [True, True, True, "outer-live"], nested)
        expect(blinder.is_batch_deferred() is False, "inner exception left defer flag set")

        try:
            with blinder.batch():
                expect(blinder.is_batch_deferred() is True, "outer batch did not defer")
                raise RuntimeError("outer-boom")
        except RuntimeError as exc:
            expect(str(exc) == "outer-boom", exc)
        expect(blinder.is_batch_deferred() is False, "outer exception left defer flag set")

        # matrix_world stays stale while deferred and flushes on exit.
        flush = blinder.create_cube("FlushCube", location=(0.0, 0.0, 0.0))
        blinder.sync()
        expect(rv(flush.matrix_world.translation) == [0.0, 0.0, 0.0], rv(flush.matrix_world.translation))
        with blinder.batch():
            expect(blinder.is_batch_deferred() is True, "flush batch is not deferred")
            flush.location = (8.0, -3.5, 1.25)
            inside = rv(flush.matrix_world.translation)
        after = rv(flush.matrix_world.translation)
        expect(inside == [0.0, 0.0, 0.0], f"matrix_world updated inside batch: {inside}")
        expect(after == [8.0, -3.5, 1.25], f"matrix_world was not flushed on exit: {after}")
        expect(blinder.is_batch_deferred() is False, "defer flag still set after batch exit")

        prefs = bpy.context.preferences
        if hasattr(prefs.edit, "use_global_undo"):
            prefs.edit.use_global_undo = False

        def evaluated_vert_counts():
            depsgraph = bpy.context.evaluated_depsgraph_get()
            counts = []
            for obj in bpy.data.objects:
                if obj.type != "MESH":
                    continue
                evaluated = obj.evaluated_get(depsgraph)
                mesh = evaluated.to_mesh()
                try:
                    counts.append(len(mesh.vertices))
                finally:
                    evaluated.to_mesh_clear()
            counts.sort()
            return counts

        def build_cubes(count, batched):
            def once():
                for index in range(count):
                    bpy.ops.mesh.primitive_cube_add(location=(float(index) * 2.5, 0.0, 0.0))
                    obj = bpy.context.view_layer.objects.active
                    expect(obj is not None, f"primitive_cube_add produced no active object at {index}")
                    mod = obj.modifiers.new(name="Bevel", type="BEVEL")
                    mod.width = 0.05
                    mod.segments = 2

            if batched:
                with blinder.batch():
                    expect(blinder.is_batch_deferred() is True, "speed batch is not deferred")
                    once()
            else:
                once()

        # Warm the operator and modifier paths so the comparison measures deferral.
        build_cubes(1, False)
        blinder.clear_scene()

        cube_count = 120
        started = time.perf_counter()
        build_cubes(cube_count, False)
        unbatched_s = time.perf_counter() - started
        unbatched_counts = evaluated_vert_counts()
        blinder.clear_scene()

        started = time.perf_counter()
        build_cubes(cube_count, True)
        batched_s = time.perf_counter() - started
        batched_counts = evaluated_vert_counts()
        expect(blinder.is_batch_deferred() is False, "speed batch left defer flag set")
        expect(len(unbatched_counts) == cube_count, unbatched_counts)
        expect(len(batched_counts) == cube_count, batched_counts)
        expect(unbatched_counts == batched_counts, (unbatched_counts[:3], batched_counts[:3], unbatched_counts != batched_counts))
        expect(unbatched_counts[0] > 8, unbatched_counts[0])
        expect(batched_s > 0.0, batched_s)
        ratio = unbatched_s / batched_s
        expect(ratio >= 3.0, f"batched {batched_s:.3f}s vs unbatched {unbatched_s:.3f}s is only {ratio:.2f}x")

        blinder.clear_scene()

        # view_layer=None must still update the overridden scene, and only that scene.
        scene_a = bpy.context.scene
        obj_a = blinder.create_cube("SceneACube", location=(0.0, 0.0, 0.0))
        blinder.sync()
        obj_a.location = (3.0, 1.0, 0.0)
        expect(rv(obj_a.matrix_world.translation) == [0.0, 0.0, 0.0], rv(obj_a.matrix_world.translation))

        scene_b = bpy.data.scenes.new("SceneB")
        mesh_b = bpy.data.meshes.new("SceneBMesh")
        obj_b = bpy.data.objects.new("SceneBCube", mesh_b)
        scene_b.collection.objects.link(obj_b)
        with bpy.context.temp_override(scene=scene_b, view_layer=scene_b.view_layers[0]):
            status = bpy.ops.wm.memory_statistics()
            expect("FINISHED" in status, sorted(status))
        expect(rv(obj_b.matrix_world.translation) == [0.0, 0.0, 0.0], rv(obj_b.matrix_world.translation))
        obj_b.location = (4.0, 5.0, 6.0)
        expect(rv(obj_b.matrix_world.translation) == [0.0, 0.0, 0.0], "scene B matrix was not stale")

        with bpy.context.temp_override(scene=scene_b, view_layer=None):
            view_layer_is_none = bpy.context.view_layer is None
            scene_is_b = bpy.context.scene == scene_b
            status = bpy.ops.wm.memory_statistics()
        expect(view_layer_is_none is True, f"temp_override view_layer is {bpy.context.view_layer!r}")
        expect(scene_is_b is True, bpy.context.scene)
        expect("FINISHED" in status, sorted(status))
        expect(rv(obj_b.matrix_world.translation) == [4.0, 5.0, 6.0], rv(obj_b.matrix_world.translation))
        expect(rv(obj_a.matrix_world.translation) == [0.0, 0.0, 0.0], rv(obj_a.matrix_world.translation))
        expect(bpy.context.scene == scene_a, "temp_override did not restore the original scene")

        payload = {
            "unbatched_s": round(unbatched_s, 4),
            "batched_s": round(batched_s, 4),
            "ratio": round(ratio, 3),
            "evaluated_verts": unbatched_counts[0],
            "cubes": cube_count,
            "scene_b": rv(obj_b.matrix_world.translation),
            "scene_a_stale": rv(obj_a.matrix_world.translation),
        }
        print("BLINDER_PHASE3_JSON:" + json.dumps(payload))
        """,
        timeout=600,
    )
    if data["ratio"] < 3.0:
        raise AssertionError(f"batch speedup below 3x: {data}")
    if data["evaluated_verts"] <= 8 or data["cubes"] != 120:
        raise AssertionError(data)
    if data["scene_b"] != [4.0, 5.0, 6.0] or data["scene_a_stale"] != [0.0, 0.0, 0.0]:
        raise AssertionError(data)
    _pass(
        "test_batch_view_layer_update",
        elapsed,
        f"nested defer + flush, {data['cubes']} cubes {data['ratio']:.2f}x "
        f"({data['unbatched_s']:.3f}s -> {data['batched_s']:.3f}s, {data['evaluated_verts']} eval verts), "
        f"view_layer=None updates SceneB only",
    )


# ---------------------------------------------------------------------------
# 2. Headless operators that used to require a VIEW_3D region
# ---------------------------------------------------------------------------


def test_decoupled_headless_operators(blinder_bin: str) -> None:
    data, elapsed = run_script(
        blinder_bin,
        """\
        import json

        import bpy

        def rv(values):
            return [round(float(v), 6) for v in values]

        def expect(cond, msg):
            if not cond:
                raise AssertionError(msg)

        def finished(status, what):
            expect("FINISHED" in status, f"{what} returned {sorted(status)}")

        # Startup still builds a screen layout, but operator context has no area.
        # Retype every VIEW_3D so the snaps and bevel cannot depend on one.
        # PROPERTIES stays registered when WITH_UI_EDITORS is off. CONSOLE does not,
        # and its draw code calls the info editor.
        for window in bpy.context.window_manager.windows:
            screen = window.screen
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.type = "PROPERTIES"
        area_types = []
        region_types = []
        for window in bpy.context.window_manager.windows:
            screen = window.screen
            if screen is None:
                continue
            for area in screen.areas:
                area_types.append(area.type)
                for region in area.regions:
                    region_types.append([area.type, region.type])
        expect("VIEW_3D" not in area_types, area_types)
        expect(all(area_type != "VIEW_3D" for area_type, _region_type in region_types), region_types)
        expect(bpy.context.area is None, getattr(bpy.context.area, "type", None))
        expect(bpy.context.region is None, bpy.context.region)

        def select(objs, active):
            for obj in bpy.data.objects:
                obj.select_set(obj in objs)
            bpy.context.view_layer.objects.active = active

        bpy.ops.mesh.primitive_cube_add(location=(2.0, 0.0, 0.0))
        obj_a = bpy.context.view_layer.objects.active
        obj_a.name = "SnapA"
        bpy.ops.mesh.primitive_cube_add(location=(0.0, 4.0, 0.0))
        obj_b = bpy.context.view_layer.objects.active
        obj_b.name = "SnapB"

        select([obj_a, obj_b], obj_a)
        finished(bpy.ops.view3d.snap_cursor_to_selected(), "snap_cursor_to_selected")
        cursor = bpy.context.scene.cursor
        expect(rv(cursor.location) == [1.0, 2.0, 0.0], rv(cursor.location))

        cursor.location = (9.0, 8.0, 7.0)
        cursor.rotation_euler = (0.2, 0.3, 0.4)
        finished(bpy.ops.view3d.snap_cursor_to_center(), "snap_cursor_to_center")
        expect(rv(cursor.location) == [0.0, 0.0, 0.0], rv(cursor.location))
        expect(rv(cursor.rotation_euler) == [0.0, 0.0, 0.0], rv(cursor.rotation_euler))

        select([obj_a, obj_b], obj_b)
        finished(bpy.ops.view3d.snap_cursor_to_active(), "snap_cursor_to_active")
        expect(rv(cursor.location) == [0.0, 4.0, 0.0], rv(cursor.location))

        cursor.location = (5.0, 6.0, 7.0)
        select([obj_a, obj_b], obj_a)
        finished(
            bpy.ops.view3d.snap_selected_to_cursor(use_offset=False),
            "snap_selected_to_cursor",
        )
        expect(rv(obj_a.location) == [5.0, 6.0, 7.0], rv(obj_a.location))
        expect(rv(obj_b.location) == [5.0, 6.0, 7.0], rv(obj_b.location))

        obj_a.location = (1.0, 2.0, 3.0)
        obj_b.location = (8.0, 8.0, 8.0)
        select([obj_a, obj_b], obj_a)
        finished(bpy.ops.view3d.snap_selected_to_active(), "snap_selected_to_active")
        expect(rv(obj_a.location) == [1.0, 2.0, 3.0], rv(obj_a.location))
        expect(rv(obj_b.location) == [1.0, 2.0, 3.0], rv(obj_b.location))

        finished(bpy.ops.transform.select_orientation(orientation="LOCAL"), "select_orientation")
        slot = bpy.context.scene.transform_orientation_slots[0]
        expect(slot.type == "LOCAL", slot.type)
        finished(
            bpy.ops.transform.create_orientation(name="AgentOri", use=False),
            "create_orientation",
        )
        expect(slot.type == "LOCAL", f"use=False changed orientation to {slot.type}")
        finished(bpy.ops.transform.select_orientation(orientation="AgentOri"), "select AgentOri")
        expect(slot.type == "AgentOri", slot.type)
        expect(slot.custom_orientation is not None, "AgentOri missing")
        expect(slot.custom_orientation.name == "AgentOri", slot.custom_orientation.name)

        select([obj_a], obj_a)
        finished(bpy.ops.object.mode_set(mode="EDIT"), "mode_set EDIT")
        expect(bpy.context.region is None, "region appeared before bevel")
        finished(bpy.ops.mesh.select_all(action="SELECT"), "select_all")
        verts_before = len(obj_a.data.vertices)
        finished(bpy.ops.mesh.bevel("INVOKE_DEFAULT", offset=0.1), "bevel INVOKE_DEFAULT")
        finished(bpy.ops.object.mode_set(mode="OBJECT"), "mode_set OBJECT")
        verts_after = len(obj_a.data.vertices)
        expect(verts_before == 8, verts_before)
        expect(verts_after > verts_before, (verts_before, verts_after))

        payload = {
            "areas": area_types,
            "cursor": rv(cursor.location),
            "a": rv(obj_a.location),
            "b": rv(obj_b.location),
            "orientation": slot.type,
            "bevel_verts": verts_after,
        }
        print("BLINDER_PHASE3_JSON:" + json.dumps(payload))
        """,
        timeout=180,
    )
    if data["orientation"] != "AgentOri" or data["bevel_verts"] <= 8:
        raise AssertionError(data)
    if data["a"] != [1.0, 2.0, 3.0] or data["b"] != [1.0, 2.0, 3.0]:
        raise AssertionError(data)
    _pass(
        "test_decoupled_headless_operators",
        elapsed,
        f"snaps at exact coordinates, orientation {data['orientation']}, "
        f"bevel INVOKE_DEFAULT {data['bevel_verts']} verts, no VIEW_3D",
    )


# ---------------------------------------------------------------------------
# 3. Stateless primitives and hierarchy
# ---------------------------------------------------------------------------


def test_stateless_primitives_and_hierarchy(blinder_bin: str) -> None:
    data, elapsed = run_script(
        blinder_bin,
        """\
        import json

        import bpy
        from mathutils import Vector

        import blinder

        def rv(values):
            return [round(float(v), 6) for v in values]

        def expect(cond, msg):
            if not cond:
                raise AssertionError(msg)

        def dims(obj):
            return blinder.bounds(obj, evaluated=True)["dimensions"]

        def axis_matches(obj, point, track=(0.0, 0.0, -1.0)):
            direction = Vector(point) - Vector(obj.location)
            direction.normalize()
            forward = obj.rotation_euler.to_quaternion() @ Vector(track)
            forward.normalize()
            return (forward - direction).length

        cube = blinder.create_cube("Cube", size=2.0)
        sphere = blinder.create_uv_sphere("Sphere", radius=1.0, segments=8, rings=4)
        ico = blinder.create_icosphere("Icosphere", radius=1.0, subdivisions=2)
        cylinder = blinder.create_cylinder("Cylinder", radius=1.0, depth=2.0, segments=8)
        cone = blinder.create_cone("Cone", radius1=1.0, radius2=0.0, depth=2.0, segments=8)
        plane = blinder.create_plane("Plane", size=2.0)
        grid = blinder.create_grid("Grid", x_segments=2, y_segments=3, size=2.0)
        custom = blinder.create_mesh(
            "CustomMesh",
            vertices=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
            faces=[(0, 1, 2)],
        )
        empty = blinder.create_empty(
            "Empty",
            location=(1.0, 2.0, 3.0),
            display_type="ARROWS",
            display_size=0.5,
        )
        camera = blinder.create_camera(
            "Camera",
            location=(0.0, -5.0, 2.0),
            look_at_point=(0.0, 0.0, 0.0),
            lens=50.0,
            set_active=True,
        )
        light = blinder.create_light(
            "Light",
            light_type="AREA",
            energy=250.0,
            color=(0.2, 0.4, 0.8),
            location=(4.0, -2.0, 6.0),
            look_at_point=(0.0, 0.0, 0.0),
            size=1.5,
        )
        no_uv = blinder.create_cube("NoUV", calc_uvs=False)
        collected = blinder.create_cube("Collected", collection="Phase3Col")
        collected_b = blinder.create_cube("CollectedB", collection="Phase3Col")

        names = {
            "Cube": cube.name,
            "Sphere": sphere.name,
            "Icosphere": ico.name,
            "Cylinder": cylinder.name,
            "Cone": cone.name,
            "Plane": plane.name,
            "Grid": grid.name,
            "CustomMesh": custom.name,
            "Empty": empty.name,
            "Camera": camera.name,
            "Light": light.name,
        }
        for expected, actual in names.items():
            expect(actual == expected, f"{expected} named {actual}")
        expect(cube.type == "MESH" and plane.type == "MESH", "primitive type")
        expect(empty.type == "EMPTY" and camera.type == "CAMERA" and light.type == "LIGHT", "object types")
        expect(dims(cube) == [2.0, 2.0, 2.0], dims(cube))
        expect(dims(plane) == [2.0, 2.0, 0.0], dims(plane))
        expect(len(cube.data.vertices) == 8 and len(cube.data.polygons) == 6, "cube topology")
        expect(len(plane.data.vertices) == 4 and len(plane.data.polygons) == 1, "plane topology")
        expect(len(sphere.data.vertices) == 26, len(sphere.data.vertices))
        expect(len(ico.data.vertices) == 42, len(ico.data.vertices))
        expect(len(cylinder.data.vertices) == 16, len(cylinder.data.vertices))
        expect(len(cylinder.data.polygons) == 10, len(cylinder.data.polygons))
        expect(len(cone.data.vertices) == 9, len(cone.data.vertices))
        expect(len(cone.data.polygons) == 9, len(cone.data.polygons))
        expect(dims(cylinder) == [2.0, 2.0, 2.0], dims(cylinder))
        expect(dims(cone) == [2.0, 2.0, 2.0], dims(cone))
        expect(dims(sphere) == [2.0, 2.0, 2.0], dims(sphere))
        expect(len(grid.data.vertices) == 12, len(grid.data.vertices))
        expect(dims(grid) == [2.0, 2.0, 0.0], dims(grid))
        expect(len(custom.data.vertices) == 3 and len(custom.data.polygons) == 1, "custom mesh")
        expect(empty.empty_display_type == "ARROWS", empty.empty_display_type)
        expect(abs(empty.empty_display_size - 0.5) < 1e-8, empty.empty_display_size)
        expect(rv(empty.location) == [1.0, 2.0, 3.0], rv(empty.location))
        expect([uv.name for uv in cube.data.uv_layers] == ["UVMap"], [uv.name for uv in cube.data.uv_layers])
        expect(len(no_uv.data.uv_layers) == 0, [uv.name for uv in no_uv.data.uv_layers])
        uv_data = [tuple(loop.uv) for loop in cube.data.uv_layers["UVMap"].data]
        expect(any(abs(u) > 1e-6 or abs(v) > 1e-6 for u, v in uv_data), "cube UVs are empty")

        col = bpy.data.collections["Phase3Col"]
        expect(collected.name in col.objects and collected_b.name in col.objects, list(col.objects))
        expect(len([c for c in bpy.data.collections if c.name == "Phase3Col"]) == 1, "collection duplicated")
        expect(bpy.context.scene.camera == camera, bpy.context.scene.camera)
        expect(abs(camera.data.lens - 50.0) < 1e-8, camera.data.lens)
        expect(axis_matches(camera, (0.0, 0.0, 0.0)) < 1e-5, axis_matches(camera, (0.0, 0.0, 0.0)))
        expect(light.data.type == "AREA", light.data.type)
        expect(abs(light.data.energy - 250.0) < 1e-6, light.data.energy)
        expect(abs(light.data.size - 1.5) < 1e-6, light.data.size)
        expect(rv(light.data.color) == [0.2, 0.4, 0.8], rv(light.data.color))
        expect(axis_matches(light, (0.0, 0.0, 0.0)) < 1e-5, axis_matches(light, (0.0, 0.0, 0.0)))

        linked = blinder.duplicate(cube, name="CubeLinked", linked=True)
        copied = blinder.duplicate(cube, name="CubeCopy", linked=False, location=(5.0, 6.0, 7.0))
        expect(linked.name == "CubeLinked" and copied.name == "CubeCopy", (linked.name, copied.name))
        expect(linked.data == cube.data, "linked duplicate did not share mesh data")
        expect(copied.data != cube.data, "unlinked duplicate shared mesh data")
        expect(rv(copied.location) == [5.0, 6.0, 7.0], rv(copied.location))

        victim = blinder.create_cube("Victim")
        victim_mesh = victim.data.name
        cam_victim = blinder.create_camera(
            "CamVictim",
            location=(1.0, -2.0, 0.5),
            look_at_point=None,
            rotation=(0.0, 0.0, 0.0),
            set_active=False,
        )
        cam_data = cam_victim.data.name
        deleted = blinder.delete([victim, cam_victim], purge_data=True)
        expect(deleted == ["Victim", "CamVictim"], deleted)
        expect("Victim" not in bpy.data.objects and "CamVictim" not in bpy.data.objects, "objects remain")
        expect(victim_mesh not in bpy.data.meshes, victim_mesh)
        expect(cam_data not in bpy.data.cameras, cam_data)
        expect(cube.name in bpy.data.objects, "delete purged an unrelated object")

        parent = blinder.create_empty("Parent", location=(10.0, -4.0, 2.0))
        child = blinder.create_cube("Child", location=(1.25, 2.5, -3.75))
        blinder.sync()
        world_before = rv(child.matrix_world.translation)
        expect(world_before == [1.25, 2.5, -3.75], world_before)
        blinder.set_parent(child, parent, keep_transform=True)
        blinder.sync()
        world_parented = rv(child.matrix_world.translation)
        expect(child.parent == parent, child.parent)
        expect(world_parented == world_before, world_parented)
        blinder.clear_parent(child, keep_transform=True)
        blinder.sync()
        world_cleared = rv(child.matrix_world.translation)
        expect(child.parent is None, child.parent)
        expect(world_cleared == world_before, world_cleared)
        expect(rv(child.location) == world_before, rv(child.location))

        payload = {
            "names": names,
            "cube_dims": dims(cube),
            "plane_dims": dims(plane),
            "world": world_cleared,
            "uvs": len(cube.data.uv_layers),
        }
        print("BLINDER_PHASE3_JSON:" + json.dumps(payload))
        """,
        timeout=180,
    )
    if data["cube_dims"] != [2.0, 2.0, 2.0] or data["plane_dims"] != [2.0, 2.0, 0.0]:
        raise AssertionError(data)
    if data["world"] != [1.25, 2.5, -3.75] or data["uvs"] != 1:
        raise AssertionError(data)
    _pass(
        "test_stateless_primitives_and_hierarchy",
        elapsed,
        "all primitives, Phase3Col, linked/unlinked duplicate, purge, parent world "
        f"{data['world']}",
    )


# ---------------------------------------------------------------------------
# 4. Mesh ops, UVs, materials, exports, and selection invariants
# ---------------------------------------------------------------------------


def test_stateless_mesh_ops_uvs_materials_and_selection_invariants(blinder_bin: str) -> None:
    data, elapsed = run_script(
        blinder_bin,
        """\
        import json
        import os

        import bpy
        from mathutils import Vector

        import blinder

        SENTINEL = "Sentinel"
        CURSOR = (1.25, -2.5, 3.75)

        def rv(values):
            return [round(float(v), 6) for v in values]

        def expect(cond, msg):
            if not cond:
                raise AssertionError(msg)

        def check(step):
            view_layer = bpy.context.view_layer
            selected = sorted(obj.name for obj in view_layer.objects if obj.select_get())
            active = view_layer.objects.active.name if view_layer.objects.active else None
            cursor = rv(bpy.context.scene.cursor.location)
            expected_cursor = rv(CURSOR)
            if selected != [SENTINEL] or active != SENTINEL or cursor != expected_cursor:
                raise AssertionError(
                    f"{step}: selection invariant broken: selected={selected} active={active} cursor={cursor}"
                )

        sentinel = blinder.create_cube(SENTINEL, location=(10.0, 20.0, 30.0))
        blinder.sync()
        bpy.context.scene.cursor.location = CURSOR
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj == sentinel)
        bpy.context.view_layer.objects.active = sentinel
        check("setup")

        xform = blinder.create_cube(
            "Xform",
            location=(1.0, 0.0, 0.0),
            rotation=(0.0, 0.0, 0.4),
            scale=(2.0, 1.0, 1.0),
        )
        blinder.apply_transform(xform, location=False, rotation=True, scale=True)
        check("apply_transform")
        expect(rv(xform.rotation_euler) == [0.0, 0.0, 0.0], rv(xform.rotation_euler))
        expect(rv(xform.scale) == [1.0, 1.0, 1.0], rv(xform.scale))
        expect(rv(xform.location) == [1.0, 0.0, 0.0], rv(xform.location))

        origin = blinder.create_cube("OriginCube", location=(4.0, 0.0, 0.0), size=2.0)
        blinder.set_origin(origin, "CENTER_OF_MASS")
        check("set_origin CENTER_OF_MASS")
        blinder.set_origin(origin, (4.0, 0.0, 1.0))
        check("set_origin xyz")
        expect(rv(origin.location) == [4.0, 0.0, 1.0], rv(origin.location))

        mod_cube = blinder.create_cube("ModCube", size=2.0)
        verts_before = len(mod_cube.data.vertices)
        mod = blinder.add_modifier(mod_cube, "BEVEL", name="Bevel", width=0.1, segments=1)
        expect(mod.name == "Bevel" and mod.type == "BEVEL", (mod.name, mod.type))
        blinder.apply_modifier(mod_cube, "Bevel")
        check("apply_modifier")
        expect("Bevel" not in mod_cube.modifiers, list(mod_cube.modifiers))
        expect(len(mod_cube.data.vertices) > verts_before, len(mod_cube.data.vertices))

        all_mods = blinder.create_cube("AllMods")
        blinder.add_modifier(all_mods, "TRIANGULATE", name="Tri")
        blinder.add_modifier(all_mods, "WELD", name="Weld", merge_threshold=0.0001)
        blinder.apply_all_modifiers(all_mods)
        check("apply_all_modifiers")
        expect(len(all_mods.modifiers) == 0, list(all_mods.modifiers))
        expect(all(len(poly.vertices) == 3 for poly in all_mods.data.polygons), "not triangulated")

        join_a = blinder.create_cube("JoinA", location=(0.0, 0.0, 0.0))
        blinder.create_cube("JoinB", location=(3.0, 0.0, 0.0))
        joined = blinder.join(["JoinA", "JoinB"], name="Joined")
        check("join")
        expect(joined.name == "Joined", joined.name)
        expect("JoinB" not in bpy.data.objects, "join left the secondary object")
        expect(len(joined.data.vertices) == 16, len(joined.data.vertices))

        smooth = blinder.create_cube("Smooth")
        blinder.shade_smooth(smooth, smooth=True)
        check("shade_smooth")
        expect(all(poly.use_smooth for poly in smooth.data.polygons), "faces are flat")

        normals = blinder.create_cube("Normals")
        blinder.recalc_normals(normals, inside=True)
        check("recalc_normals inside")
        poly = normals.data.polygons[0]
        expect(Vector(poly.normal).dot(Vector(poly.center)) < 0.0, poly.normal)
        blinder.recalc_normals(normals, inside=False)
        check("recalc_normals")
        poly = normals.data.polygons[0]
        expect(Vector(poly.normal).dot(Vector(poly.center)) > 0.0, poly.normal)

        weld = blinder.create_mesh(
            "WeldMe",
            vertices=[(0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
            faces=[(0, 2, 3)],
        )
        expect(len(weld.data.vertices) == 4, len(weld.data.vertices))
        blinder.merge_by_distance(weld, distance=1e-4)
        check("merge_by_distance")
        expect(len(weld.data.vertices) == 3, len(weld.data.vertices))

        tri = blinder.create_plane("TriPlane", size=2.0)
        expect(len(tri.data.polygons) == 1 and len(tri.data.polygons[0].vertices) == 4, "plane not a quad")
        blinder.triangulate(tri)
        check("triangulate")
        expect(len(tri.data.polygons) == 2, len(tri.data.polygons))
        expect(all(len(poly.vertices) == 3 for poly in tri.data.polygons), "triangulate left a quad")

        uv = blinder.create_cube("UVCube", calc_uvs=False)
        expect(len(uv.data.uv_layers) == 0, "UVCube unexpectedly has UVs")
        blinder.uv_smart_project(uv)
        check("uv_smart_project")
        expect([layer.name for layer in uv.data.uv_layers] == ["UVMap"], [layer.name for layer in uv.data.uv_layers])
        blinder.uv_unwrap(uv, method="ANGLE_BASED")
        check("uv_unwrap")
        blinder.uv_pack_islands(uv)
        check("uv_pack_islands")
        expect(uv.data.uv_layers.active is not None and uv.data.uv_layers.active.name == "UVMap", "active UV")
        expect(len(uv.data.uv_layers.active.data) > 0, "UV loops missing")

        mat = blinder.create_pbr_material(
            "AgentPBR",
            base_color=(0.2, 0.4, 0.6, 1.0),
            metallic=0.25,
            roughness=0.4,
            emission=(1.0, 0.0, 0.0),
            emission_strength=2.0,
        )
        blinder.assign_material(uv, mat)
        check("assign_material")
        expect(uv.data.materials[0].name == "AgentPBR", uv.data.materials[0])
        bsdf = mat.node_tree.nodes["Principled BSDF"]
        expect(abs(bsdf.inputs["Metallic"].default_value - 0.25) < 1e-6, bsdf.inputs["Metallic"].default_value)
        expect(abs(bsdf.inputs["Roughness"].default_value - 0.4) < 1e-6, bsdf.inputs["Roughness"].default_value)
        expect(rv(bsdf.inputs["Base Color"].default_value) == [0.2, 0.4, 0.6, 1.0], rv(bsdf.inputs["Base Color"].default_value))

        export_me = blinder.create_cube("ExportMe", location=(2.0, 0.0, 0.0))
        blinder.create_cube("NotExported", location=(-4.0, 0.0, 0.0))
        paths = {
            "gltf": blinder.export_gltf(os.path.join(OUTDIR, "export.glb"), targets=["ExportMe"]),
            "obj": blinder.export_obj(os.path.join(OUTDIR, "export.obj"), targets=["ExportMe"]),
            "stl": blinder.export_stl(os.path.join(OUTDIR, "export.stl"), targets=["ExportMe"]),
            "ply": blinder.export_ply(os.path.join(OUTDIR, "export.ply"), targets=["ExportMe"]),
            "fbx": blinder.export_fbx(os.path.join(OUTDIR, "export.fbx"), targets=["ExportMe"]),
        }
        check("exports")
        sizes = {key: os.path.getsize(path) for key, path in paths.items()}
        expect(all(size > 0 for size in sizes.values()), sizes)
        with open(paths["gltf"], "rb") as fh:
            expect(fh.read(4) == b"glTF", "bad glb magic")
        with open(paths["ply"], "rb") as fh:
            expect(fh.read(3) == b"ply", "bad ply magic")
        with open(paths["fbx"], "rb") as fh:
            expect(fh.read(18) == b"Kaydara FBX Binary", "bad fbx magic")
        with open(paths["obj"], "r", encoding="utf-8", errors="replace") as fh:
            obj_text = fh.read()
        expect("ExportMe" in obj_text and "NotExported" not in obj_text and "Sentinel" not in obj_text, "obj export selection")

        target = blinder.create_cube("TargetOnly", location=(5.0, 0.0, 0.0))
        glb_path = blinder.export_gltf(os.path.join(OUTDIR, "target.glb"), targets=["TargetOnly"])
        check("export_gltf targets")
        with open(glb_path, "rb") as fh:
            glb = fh.read()
        expect(b"TargetOnly" in glb, "TargetOnly missing from glb")
        expect(b"Sentinel" not in glb, "Sentinel leaked into targeted glb")
        expect(b"NotExported" not in glb, "NotExported leaked into targeted glb")

        inspect_me = blinder.create_cube("InspectMe", size=2.0, location=(2.0, -1.0, 0.5))
        info = blinder.inspect_object(inspect_me, evaluated=False)
        check("inspect base")
        expect(info["name"] == "InspectMe" and info["type"] == "MESH", info["name"])
        expect(info["mesh"]["vertices"] == 8, info["mesh"])
        expect(info["mesh"]["edges"] == 12, info["mesh"])
        expect(info["mesh"]["polygons"] == 6, info["mesh"])
        expect(info["mesh"]["triangles"] == 12, info["mesh"])
        expect(info["bounds_world"]["dimensions"] == [2.0, 2.0, 2.0], info["bounds_world"])
        expect(info["bounds_world"]["center"] == [2.0, -1.0, 0.5], info["bounds_world"])
        expect(info["bounds_world"]["min"] == [1.0, -2.0, -0.5], info["bounds_world"])
        expect(info["bounds_world"]["max"] == [3.0, 0.0, 1.5], info["bounds_world"])
        expect(blinder.bounds(inspect_me, evaluated=False) == info["bounds_world"], "bounds mismatch")

        blinder.add_modifier(inspect_me, "BEVEL", name="Bevel", width=0.1, segments=1)
        inspect_mat = blinder.create_pbr_material("InspectMat", base_color=(0.1, 0.2, 0.3, 1.0))
        blinder.assign_material(inspect_me, inspect_mat)
        blinder.uv_unwrap(inspect_me)
        check("inspect setup")
        evaluated = blinder.inspect_object(inspect_me, evaluated=True)
        check("inspect evaluated")
        expect(evaluated["mesh"]["vertices"] == 8, evaluated["mesh"])
        expect(evaluated["mesh"]["triangles"] == 12, evaluated["mesh"])
        expect(evaluated["mesh"]["uv_layers"] == ["UVMap"], evaluated["mesh"])
        expect(evaluated["mesh"]["active_uv_layer"] == "UVMap", evaluated["mesh"])
        expect(evaluated["materials"] == ["InspectMat"], evaluated["materials"])
        expect(evaluated["modifiers"] == [{"name": "Bevel", "type": "BEVEL"}], evaluated["modifiers"])
        expect(evaluated["evaluated_mesh"]["vertices"] == 24, evaluated["evaluated_mesh"])
        expect(evaluated["evaluated_mesh"]["edges"] == 48, evaluated["evaluated_mesh"])
        expect(evaluated["evaluated_mesh"]["polygons"] == 26, evaluated["evaluated_mesh"])
        expect(evaluated["evaluated_mesh"]["triangles"] == 44, evaluated["evaluated_mesh"])
        expect(evaluated["world_location"] == [2.0, -1.0, 0.5], evaluated["world_location"])
        cage = blinder.bounds(inspect_me, evaluated=False)
        live = blinder.bounds(inspect_me, evaluated=True)
        expect(cage["dimensions"] == [2.0, 2.0, 2.0], cage)
        expect(cage["center"] == [2.0, -1.0, 0.5], cage)
        expect(live["dimensions"] == [2.0, 2.0, 2.0], live)
        expect(live["center"] == [2.0, -1.0, 0.5], live)
        expect(live["min"] == [1.0, -2.0, -0.5] and live["max"] == [3.0, 0.0, 1.5], live)
        check("bounds")
        bevel_verts = len(mod_cube.data.vertices)
        joined_verts = len(joined.data.vertices)
        evaluated_verts = evaluated["evaluated_mesh"]["vertices"]
        live_dims = live["dimensions"]

        blinder.clear_scene()
        bpy.ops.import_scene.gltf(filepath=glb_path)
        imported = sorted(obj.name for obj in bpy.data.objects)
        meshes = [obj for obj in bpy.data.objects if obj.type == "MESH"]
        expect(len(meshes) == 1, imported)
        expect(all("Sentinel" not in name for name in imported), imported)
        expect(all("NotExported" not in name for name in imported), imported)
        expect(any("TargetOnly" in name for name in imported), imported)
        expect(len(meshes[0].data.vertices) >= 8, len(meshes[0].data.vertices))

        payload = {
            "sizes": sizes,
            "bevel_verts": bevel_verts,
            "joined_verts": joined_verts,
            "evaluated_verts": evaluated_verts,
            "imported": imported,
            "live_dims": live_dims,
        }
        print("BLINDER_PHASE3_JSON:" + json.dumps(payload))
        """,
        timeout=240,
    )
    if data["evaluated_verts"] != 24 or not data["imported"]:
        raise AssertionError(data)
    if any(size <= 0 for size in data["sizes"].values()):
        raise AssertionError(data)
    _pass(
        "test_stateless_mesh_ops_uvs_materials_and_selection_invariants",
        elapsed,
        "sentinel selection held, "
        f"exports {data['sizes']['gltf']}B glb, "
            f"bevel eval {data['evaluated_verts']} verts, imported {data['imported']}",
    )


# ---------------------------------------------------------------------------
# 5. Persistent worker integration
# ---------------------------------------------------------------------------


def _dump(value: Any) -> str:
    try:
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        return repr(value)


class _PipePump:
    def __init__(self, stream: Any, line_queue: queue.Queue[str | None] | None = None) -> None:
        self.lines: list[str] = []
        self.error: BaseException | None = None
        self._queue = line_queue
        self._thread = threading.Thread(target=self._run, args=(stream,), daemon=True)
        self._thread.start()

    def _run(self, stream: Any) -> None:
        try:
            for line in stream:
                self.lines.append(line)
                if self._queue is not None:
                    self._queue.put(line)
        except BaseException as exc:  # noqa: BLE001 - surfaced to the test thread
            self.error = exc
        finally:
            if self._queue is not None:
                self._queue.put(None)

    def join(self, timeout: float = 5.0) -> None:
        self._thread.join(timeout=timeout)

    def text(self) -> str:
        return "".join(self.lines)


class WorkerSession:
    """Stdio JSON-RPC client for one ``blinder -c serve`` process."""

    def __init__(self, blinder_bin: str) -> None:
        self.command = [blinder_bin, "-c", "serve"]
        self.proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        self._out_q: queue.Queue[str | None] = queue.Queue()
        assert self.proc.stdout is not None and self.proc.stderr is not None
        self._stdout_pump = _PipePump(self.proc.stdout, self._out_q)
        self._stderr_pump = _PipePump(self.proc.stderr)
        self._next_id = 1
        self._closed = False
        self.responses_read = 0

    def __enter__(self) -> WorkerSession:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False

    def _diagnostics(self) -> str:
        return (
            f"command: {self.command!r}\n"
            f"pid: {self.proc.pid} returncode: {self.proc.poll()}\n"
            f"--- stderr ---\n{self._stderr_pump.text()[-4000:]}"
        )

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = RPC_TIMEOUT_S,
    ) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            body["params"] = params
        if self.proc.poll() is not None or self.proc.stdin is None:
            raise AssertionError(f"worker is not running.\n{self._diagnostics()}")
        self.proc.stdin.write(json.dumps(body, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()
        effective = timeout if self.responses_read else max(timeout, STARTUP_TIMEOUT_S)
        try:
            line = self._out_q.get(timeout=effective)
        except queue.Empty as exc:
            raise AssertionError(
                f"{method} id={req_id}: timed out after {effective:.1f}s.\n{self._diagnostics()}"
            ) from exc
        if line is None:
            raise AssertionError(f"{method} id={req_id}: stdout closed.\n{self._diagnostics()}")
        self.responses_read += 1
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{method} id={req_id}: not JSON: {line!r}") from exc
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or payload.get("id") != req_id:
            raise AssertionError(f"{method} id={req_id}: bad envelope:\n{_dump(payload)}")
        if ("result" in payload) == ("error" in payload):
            raise AssertionError(f"{method} id={req_id}: expected one of result/error:\n{_dump(payload)}")
        return payload

    def ok(self, response: dict[str, Any], *, what: str) -> dict[str, Any]:
        if "error" in response:
            raise AssertionError(f"{what}: expected a result, got error:\n{_dump(response)}\n{self._diagnostics()}")
        result = response["result"]
        if not isinstance(result, dict):
            raise AssertionError(f"{what}: expected a result object, got {result!r}")
        return result

    def error(self, response: dict[str, Any], code: int, *, what: str) -> dict[str, Any]:
        if "error" not in response:
            raise AssertionError(f"{what}: expected error {code}, got:\n{_dump(response)}")
        err = response["error"]
        if not isinstance(err, dict) or err.get("code") != code:
            raise AssertionError(f"{what}: expected error {code}, got:\n{_dump(response)}")
        if not isinstance(err.get("message"), str) or not err["message"]:
            raise AssertionError(f"{what}: empty error message:\n{_dump(response)}")
        return err

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.poll() is None:
                try:
                    self.request("shutdown", timeout=20.0)
                except Exception:
                    pass
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=20.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        finally:
            self._stdout_pump.join()
            self._stderr_pump.join()


def test_worker_phase3_integration(blinder_bin: str) -> None:
    started = time.monotonic()
    code = textwrap.dedent(
        """\
        with blinder.batch():
            cube = blinder.create_cube("WorkerCube", location=(1.5, -2.0, 0.5), size=2.0)
            blinder.add_modifier(cube, "BEVEL", name="Bevel", width=0.1, segments=1)
            material = blinder.create_pbr_material(
                "WorkerMat",
                base_color=(0.2, 0.4, 0.6, 1.0),
                metallic=0.3,
                roughness=0.4,
            )
            blinder.assign_material(cube, material)
        result = cube.name
        """
    )
    if "import blinder" in code:
        raise AssertionError("worker exec script must not import blinder explicitly")

    with WorkerSession(blinder_bin) as session:
        ping = session.ok(session.request("ping"), what="ping")
        if ping.get("pong") is not True:
            raise AssertionError(f"worker ping failed:\n{_dump(ping)}")

        created = session.ok(
            session.request("exec", {"code": code, "return_expr": "blinder.inspect_object('WorkerCube')"}),
            what="exec batch build",
        )
        direct = created["result"]
        if not isinstance(direct, dict) or direct.get("name") != "WorkerCube":
            raise AssertionError(f"exec inspect result is not WorkerCube:\n{_dump(created)}")

        one = session.ok(session.request("scene.inspect", {"name": "WorkerCube"}), what="scene.inspect name")
        inspected = one.get("object")
        if inspected != direct:
            raise AssertionError(
                "scene.inspect single object does not match exec inspect:\n"
                f"rpc:\n{_dump(inspected)}\nexec:\n{_dump(direct)}"
            )
        mesh = inspected["mesh"]
        evaluated = inspected["evaluated_mesh"]
        bounds = inspected["bounds_world"]
        if mesh["vertices"] != 8 or mesh["polygons"] != 6 or mesh["triangles"] != 12:
            raise AssertionError(f"base mesh stats changed:\n{_dump(mesh)}")
        if evaluated["vertices"] <= mesh["vertices"] or evaluated["triangles"] <= mesh["triangles"]:
            raise AssertionError(f"bevel did not affect evaluated mesh:\n{_dump(evaluated)}")
        if bounds["dimensions"] != [2.0, 2.0, 2.0] or bounds["center"] != [1.5, -2.0, 0.5]:
            raise AssertionError(f"world bounds are wrong:\n{_dump(bounds)}")
        if bounds["min"] != [0.5, -3.0, -0.5] or bounds["max"] != [2.5, -1.0, 1.5]:
            raise AssertionError(f"world min/max are wrong:\n{_dump(bounds)}")
        if inspected["materials"] != ["WorkerMat"]:
            raise AssertionError(f"materials are wrong:\n{_dump(inspected['materials'])}")
        if inspected["modifiers"] != [{"name": "Bevel", "type": "BEVEL"}]:
            raise AssertionError(f"modifiers are wrong:\n{_dump(inspected['modifiers'])}")
        if inspected["world_location"] != [1.5, -2.0, 0.5]:
            raise AssertionError(f"world location is wrong:\n{_dump(inspected['world_location'])}")

        whole = session.ok(session.request("scene.inspect", {}), what="scene.inspect scene")
        objects = whole.get("objects")
        if not isinstance(objects, list) or not objects:
            raise AssertionError(f"whole-scene inspect missing objects:\n{_dump(whole)}")
        names = [obj["name"] for obj in objects]
        if names != sorted(names):
            raise AssertionError(f"whole-scene objects are not name-sorted: {names}")
        matched = [obj for obj in objects if obj["name"] == "WorkerCube"]
        if matched != [inspected]:
            raise AssertionError(f"whole-scene WorkerCube does not match single inspect:\n{_dump(matched)}")
        if not isinstance(whole.get("scene_name"), str) or not whole["scene_name"]:
            raise AssertionError(f"scene_name missing:\n{_dump(whole)}")

        missing = session.error(
            session.request("scene.inspect", {"name": "MissingCube"}),
            ERR_INVALID_PARAMS,
            what="missing object",
        )
        if "MissingCube" not in missing["message"]:
            raise AssertionError(f"missing-object error does not name the object:\n{_dump(missing)}")

        leak = textwrap.dedent(
            """\
            import _bpy
            previous = _bpy._blinder_defer_view_layer_update_set(True)
            if _bpy._blinder_defer_view_layer_update_get() is not True:
                raise AssertionError("defer flag did not turn on")
            raise RuntimeError("phase3 defer leak")
            """
        )
        failed = session.error(
            session.request("exec", {"code": leak}),
            ERR_EXECUTION,
            what="exec defer leak",
        )
        data = failed.get("data")
        if not isinstance(data, dict) or data.get("exception_type") != "RuntimeError":
            raise AssertionError(f"defer-leak exec error payload is wrong:\n{_dump(failed)}")

        reset = session.ok(
            session.request("exec", {"code": "result = blinder.is_batch_deferred()\n"}),
            what="defer flag after exception",
        )
        if reset.get("result") is not False:
            raise AssertionError(f"worker left view-layer deferral enabled:\n{_dump(reset)}")

        eval_verts = evaluated["vertices"]

    elapsed = time.monotonic() - started
    _pass(
        "test_worker_phase3_integration",
        elapsed,
        f"pre-injected blinder, scene.inspect bounds/materials/eval {eval_verts} verts, "
        f"missing name {ERR_INVALID_PARAMS}, defer flag reset after exec exception",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Phase 3 end-to-end tests.")
    parser.add_argument("blinder_bin", help="Path to the built blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2
    if not os.access(blinder_bin, os.X_OK):
        print(f"Error: blinder executable is not executable: {blinder_bin}", file=sys.stderr)
        return 2

    test_batch_view_layer_update(blinder_bin)
    test_decoupled_headless_operators(blinder_bin)
    test_stateless_primitives_and_hierarchy(blinder_bin)
    test_stateless_mesh_ops_uvs_materials_and_selection_invariants(blinder_bin)
    test_worker_phase3_integration(blinder_bin)
    print("All Blinder Phase 3 tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

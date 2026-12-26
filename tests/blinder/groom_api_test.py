#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent groom API, Principled Hair defaults, and Scene IR round trip.

The same seed repeats evaluated hair. Restyle and guide attachment keep the
curves datablock identity. Guide curves are scene objects read by Interpolate
Curves. Scene IR save/load restores the groom parameters, those guides, and
the hair shader.

Usage:
    python3 tests/blinder/groom_api_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import time
from typing import Any


MARKER = "BLINDER_GROOM_API_JSON:"
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def run_inside() -> None:
    import blinder
    from blinder.api import create_mesh
    from blinder.groom import groom_state
    from blinder.node_allowlist import node_type_allowed
    from blinder.protocol import RpcError
    from blinder.scene_ir import extract_scene_ir, load_scene_ir, save_scene_ir
    from blinder.worker import BlinderWorker, WorkerConfig

    blinder.ops.wm.read_factory_settings(use_empty=True)

    blocked = {
        "GeometryNodeSimulationInput": node_type_allowed("GeometryNodeSimulationInput"),
        "GeometryNodeSimulationOutput": node_type_allowed("GeometryNodeSimulationOutput"),
        "GeometryNodeGreasePencil": node_type_allowed("GeometryNodeGreasePencil"),
        "GeometryNodeVolumeCube": node_type_allowed("GeometryNodeVolumeCube"),
        "GeometryNodeSDFGridFillet": node_type_allowed("GeometryNodeSDFGridFillet"),
    }
    allowed = {
        "GeometryNodeBlinderHairGenerate": node_type_allowed("GeometryNodeBlinderHairGenerate"),
        "GeometryNodeBlinderHairShape": node_type_allowed("GeometryNodeBlinderHairShape"),
        "GeometryNodeBlinderHairClump": node_type_allowed("GeometryNodeBlinderHairClump"),
        "GeometryNodeBlinderHairFrizzCurl": node_type_allowed("GeometryNodeBlinderHairFrizzCurl"),
        "GeometryNodeBlinderHairPart": node_type_allowed("GeometryNodeBlinderHairPart"),
        "GeometryNodeInterpolateCurves": node_type_allowed("GeometryNodeInterpolateCurves"),
        "GeometryNodeDeformCurvesOnSurface": node_type_allowed("GeometryNodeDeformCurvesOnSurface"),
        "ShaderNodeBsdfHairPrincipled": node_type_allowed("ShaderNodeBsdfHairPrincipled"),
    }
    assert not any(blocked.values()), blocked
    assert all(allowed.values()), allowed

    cube = create_mesh(
        "Scalp",
        [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
         (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
        [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
    )
    worker = BlinderWorker(WorkerConfig())
    try:
        worker.dispatch("groom.create", {"name": cube.name, "nope": 1})
        raise AssertionError("groom.create accepted an unknown parameter")
    except RpcError as exc:
        assert exc.code == -32602 and "Unknown groom.create params" in exc.message, exc.message

    created = worker.dispatch(
        "groom.create",
        {
            "name": cube.name,
            "count": 8,
            "length": 0.2,
            "seed": 11,
            "points": 4,
            "groom_name": "ApiGroom",
        },
    )
    other = worker.dispatch(
        "groom.create",
        {
            "name": cube.name,
            "count": 8,
            "length": 0.2,
            "seed": 11,
            "points": 4,
            "groom_name": "ApiGroomSame",
        },
    )
    different = worker.dispatch(
        "groom.create",
        {
            "name": cube.name,
            "count": 8,
            "length": 0.2,
            "seed": 12,
            "points": 4,
            "groom_name": "ApiGroomOther",
        },
    )
    groom = blinder.data.objects[created["groom"]]
    same = blinder.data.objects[other["groom"]]
    other_obj = blinder.data.objects[different["groom"]]
    assert datablock_positions(groom) == datablock_positions(same)
    assert datablock_positions(groom) != datablock_positions(other_obj)
    first_eval = evaluated_curves(groom)
    assert len(first_eval) == 8 and finite(first_eval), len(first_eval)
    assert first_eval == evaluated_curves(same)
    assert first_eval != evaluated_curves(other_obj)
    blinder.data.objects.remove(same, do_unlink=True)
    blinder.data.objects.remove(other_obj, do_unlink=True)

    hair = hair_shader(groom)
    assert hair["parametrization"] == "MELANIN", hair
    assert hair["model"] == "CHIANG", hair
    assert math.isclose(hair["melanin"], 0.55, abs_tol=1e-5), hair
    assert math.isclose(hair["roughness"], 0.35, abs_tol=1e-5), hair
    assert math.isclose(hair["coat"], 0.45, abs_tol=1e-5), hair
    assert node_types(groom) >= {
        "GeometryNodeBlinderHairGenerate",
        "GeometryNodeBlinderHairShape",
        "GeometryNodeBlinderHairClump",
        "GeometryNodeBlinderHairFrizzCurl",
        "GeometryNodeBlinderHairPart",
    }
    assert_strand_material(groom)

    before = identity(groom)
    try:
        worker.dispatch("groom.update", {"name": groom.name, "nope": 1})
        raise AssertionError("groom.update accepted an unknown parameter")
    except RpcError as exc:
        assert exc.code == -32602 and "Unknown groom.update params" in exc.message, exc.message
    updated = worker.dispatch(
        "groom.update",
        {"name": groom.name, "clump_strength": 0.4, "frizz": 0.01, "curl": 0.02, "fall": 0.0},
    )
    assert identity(groom) == before, "styling update rewrote curve identity"
    assert "clump_strength" in updated["updated"]
    state = groom_state(groom)
    assert math.isclose(state["clump_strength"], 0.4, abs_tol=1e-5), state
    assert math.isclose(state["frizz"], 0.01, abs_tol=1e-5), state
    assert max_abs(first_eval, evaluated_curves(groom)) > 1e-4, "styling sockets did not change evaluated hair"

    guide_a = make_guide("GuideA", [(0.0, 0.0, 1.0), (0.0, 0.0, 1.4), (0.2, 0.0, 1.8)])
    guide_b = make_guide("GuideB", [(0.4, 0.0, 1.0), (0.4, 0.0, 1.5), (0.8, 0.0, 1.9)])
    try:
        worker.dispatch("groom.guides", {"name": groom.name, "extra": 1})
        raise AssertionError("groom.guides accepted an unknown parameter")
    except RpcError as exc:
        assert exc.code == -32602 and "Unknown groom.guides params" in exc.message, exc.message
    guided = worker.dispatch("groom.guides", {"name": groom.name, "guides": [guide_a.name, guide_b.name]})
    assert guided["guides"] == ["GuideA", "GuideB"], guided["guides"]
    assert identity(groom) == before
    types = node_types(groom)
    assert "GeometryNodeInterpolateCurves" in types, types
    assert "GeometryNodeJoinGeometry" in types, types
    group = groom.modifiers["BlinderGroom"].node_group
    assert group.nodes["guide_0"].inputs["Object"].default_value.name == "GuideA"
    assert group.nodes["guide_1"].inputs["Object"].default_value.name == "GuideB"

    worker.dispatch("groom.guides", {"name": groom.name, "guides": "GuideA"})
    assert identity(groom) == before
    guided_eval = evaluated_curves(groom)
    assert len(guided_eval) == 8 and finite(guided_eval), len(guided_eval)
    tip = guide_a.data.points[-1]
    tip.position = (tip.position.x + 3.0, tip.position.y, tip.position.z + 2.0)
    guide_a.data.update_tag()
    moved_eval = evaluated_curves(groom)
    assert len(moved_eval) == 8 and finite(moved_eval)
    assert max_abs(guided_eval, moved_eval) > 0.01, "moving the guide curve did not change evaluated hair"
    group = groom.modifiers["BlinderGroom"].node_group
    assert group.nodes["guides"].inputs["Object"].default_value.name == "GuideA"
    assert identity(groom) == before

    worker.dispatch(
        "groom.update",
        {"name": groom.name, "part_mode": "field", "part_id": 3, "part_push": 0.02, "part_width": 0.08},
    )
    field = groom_state(groom)["part"]
    assert field["mode"] == "field" and field["id"] == 3, field
    worker.dispatch(
        "groom.update",
        {
            "name": groom.name,
            "part": {
                "mode": "field",
                "attribute": "part_id",
                "push": 0.03,
                "width": 0.06,
            },
        },
    )
    named = groom_state(groom)["part"]
    assert named == {"mode": "field", "attribute": "part_id", "push": 0.03, "width": 0.06}, named
    group = groom.modifiers["BlinderGroom"].node_group
    assert group.nodes["part_field"].inputs["Name"].default_value == "part_id"
    worker.dispatch(
        "groom.update",
        {
            "name": groom.name,
            "density": 0.5,
            "part_mode": "plane",
            "part_point": [0.0, 0.25, 0.0],
            "part_normal": [0.0, 1.0, 0.0],
            "part_push": 0.04,
            "part_width": 0.07,
            "deform_surface": cube.name,
        },
    )
    assert identity(groom) == before
    final = groom_state(groom)
    assert math.isclose(final["density"], 0.5, abs_tol=1e-5), final
    assert final["part"]["mode"] == "plane", final["part"]
    assert final["deform_surface"] == cube.name, final
    assert "rest_position" in cube.data.attributes
    assert groom.data.surface.name == cube.name
    assert "GeometryNodeDeformCurvesOnSurface" in node_types(groom)
    deformed = evaluated_curves(groom)
    assert len(deformed) == 8 and finite(deformed), len(deformed)
    assert_strand_material(groom)
    assert len(groom.data.points) == 32
    ids = identity(groom)[0]
    assert ids == list(range(8)), ids

    # Verify standardized return keys + non-hardcoded Material binding when material=None.
    assert created["groom_name"] == created["groom"]
    assert isinstance(created["material_name"], str) and created["material_name"] == created["material"]
    custom_mat = blinder.data.materials.new("CustomSlotOverride")
    ct = custom_mat.node_tree
    ct.nodes.clear()
    em = ct.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (0.0, 1.0, 0.0, 1.0)
    em.inputs["Strength"].default_value = 4.0
    cout = ct.nodes.new("ShaderNodeOutputMaterial")
    ct.links.new(em.outputs["Emission"], cout.inputs["Surface"])

    from blinder.groom import groom_on_surface
    from blinder.nodes import set_geometry_node_inputs

    free_res = groom_on_surface(
        cube.name, count=12, length=0.18, seed=11, points=4, groom_name="SlotGroom"
    )
    assert free_res["groom_name"] == "SlotGroom"
    assert isinstance(free_res["material_name"], str) and free_res["material_name"] == free_res["material"]
    slot_groom = blinder.data.objects["SlotGroom"]
    slot_mod = slot_groom.modifiers["BlinderGroom"]
    slot_set_mat = slot_mod.node_group.nodes.get("set_material")
    assert slot_set_mat is not None and slot_set_mat.inputs["Material"].is_linked
    assert slot_set_mat.inputs["Material"].default_value is None
    # Assigning to obj.data.materials[0] syncs onto the OBJECT slot and renders without GN override.
    slot_groom.data.materials[0] = custom_mat
    slot_groom.update_tag()
    blinder.context.view_layer.update()
    assert slot_groom.material_slots[0].material == custom_mat
    # Explicit modifier Material socket override also works cleanly.
    bound = set_geometry_node_inputs(slot_groom, "BlinderGroom", {"Material": custom_mat.name})
    assert bound["modifier_inputs"]["Material"] == custom_mat.name
    blinder.data.objects.remove(slot_groom, do_unlink=True)

    out_dir = tempfile.mkdtemp(prefix="blinder_groom_ir_")
    path = os.path.join(out_dir, "groom.blinder.json")
    save_scene_ir(path)
    loaded = load_scene_ir(path)
    assert loaded["object_count"] >= 1
    again = extract_scene_ir()
    groom_again = blinder.data.objects["ApiGroom"]
    assert_strand_material(groom_again)
    round_hair = hair_shader(groom_again)
    for key in ("parametrization", "model"):
        assert round_hair[key] == hair[key], round_hair
    for key in ("melanin", "roughness", "coat"):
        assert math.isclose(round_hair[key], hair[key], abs_tol=1e-4), round_hair
    first_doc = json.loads(open(path, encoding="utf-8").read())
    by_name = {obj["name"]: obj for obj in first_doc["objects"]}
    saved = by_name["ApiGroom"]
    live = next(obj for obj in again["objects"] if obj["name"] == "ApiGroom")
    assert saved["kind"] == "groom" and live["kind"] == "groom"
    assert saved["surface"] == "Scalp" and live["surface"] == "Scalp"
    assert saved["guides"] == ["GuideA"] and live["guides"] == ["GuideA"]
    assert_close_mapping(saved["groom"], live["groom"])
    assert blinder.data.objects["GuideA"].type == "CURVES"
    assert "GuideA" in {item["name"] for item in saved["guide_curves"]}
    worker.close()

    print(MARKER + json.dumps({
        "evaluated": len(deformed),
        "guide_delta": max_abs(guided_eval, moved_eval),
        "material": round_hair,
        "groom": live["groom"],
    }))


def make_guide(name: str, points: list[tuple[float, float, float]]) -> Any:
    import blinder

    curves = blinder.data.hair_curves.new(name)
    curves.add_curves([len(points)])
    curves.set_types(type="POLY")
    flat: list[float] = []
    for point in points:
        flat.extend(point)
    curves.points.foreach_set("position", flat)
    obj = blinder.data.objects.new(name, curves)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def datablock_positions(obj: Any) -> list[tuple[float, float, float]]:
    return [tuple(round(float(component), 5) for component in point.position) for point in obj.data.points]


def evaluated_curves(obj: Any) -> list[list[tuple[float, float, float]]]:
    import blinder

    obj.update_tag()
    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    data = obj.evaluated_get(depsgraph).data
    if not hasattr(data, "curves"):
        raise AssertionError(f"{obj.name} evaluated as {type(data).__name__}")
    curves = []
    for curve in data.curves:
        curves.append([tuple(round(float(component), 4) for component in point.position) for point in curve.points])
    return curves


def finite(curves: list[list[tuple[float, float, float]]]) -> bool:
    return bool(curves) and all(
        math.isfinite(component) for curve in curves for point in curve for component in point
    )


def max_abs(a: list[list[tuple[float, float, float]]], b: list[list[tuple[float, float, float]]]) -> float:
    if len(a) != len(b):
        return float("inf")
    worst = 0.0
    for curve_a, curve_b in zip(a, b):
        if len(curve_a) != len(curve_b):
            return float("inf")
        for point_a, point_b in zip(curve_a, curve_b):
            for left, right in zip(point_a, point_b):
                worst = max(worst, abs(left - right))
    return worst


def identity(obj: Any) -> tuple[list[int], list[float], list[float]]:
    data = obj.data
    count = len(data.curves)
    ids = [0] * count
    data.attributes["curve_id"].data.foreach_get("value", ids)
    uvs = [0.0] * (count * 2)
    data.attributes["surface_uv_coordinate"].data.foreach_get("vector", uvs)
    positions = [0.0] * (len(data.points) * 3)
    data.points.foreach_get("position", positions)
    return (
        list(ids),
        [round(float(value), 6) for value in uvs],
        [round(float(value), 6) for value in positions],
    )


def node_types(obj: Any) -> set[str]:
    group = obj.modifiers["BlinderGroom"].node_group
    return {node.bl_idname for node in group.nodes}


def assert_strand_material(obj: Any) -> None:
    """The generated curves carry material_index 0 and resolve to the object's active slot or Material socket."""
    import blinder

    modifier = obj.modifiers["BlinderGroom"]
    group = modifier.node_group
    node = group.nodes.get("set_material")
    assert node is not None and node.bl_idname == "GeometryNodeSetMaterial", node_types(obj)
    assert node.inputs["Material"].is_linked, "set_material.Material should be wired to modifier input"
    input_names = [
        item.name for item in group.interface.items_tree if getattr(item, "in_out", None) == "INPUT"
    ]
    assert "Material" in input_names, input_names
    original = obj.data.materials[0]
    assert obj.material_slots and obj.material_slots[0].material is not None
    assert obj.material_slots[0].material.name == original.name
    obj.update_tag()
    blinder.context.view_layer.update()
    data = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
    slots = [None if slot is None else slot.name for slot in data.materials]
    assert len(slots) >= 1, slots
    count = len(data.curves)
    indices = [0] * count
    data.attributes["material_index"].data.foreach_get("value", indices)
    assert indices and set(indices) == {0}, indices[:8]


def hair_shader(obj: Any) -> dict[str, Any]:
    mat = obj.data.materials[0]
    bsdf = next(node for node in mat.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfHairPrincipled")
    return {
        "parametrization": bsdf.parametrization,
        "model": bsdf.model,
        "melanin": float(bsdf.inputs["Melanin"].default_value),
        "roughness": float(bsdf.inputs["Roughness"].default_value),
        "coat": float(bsdf.inputs["Coat"].default_value),
    }


def assert_close_mapping(left: dict[str, Any], right: dict[str, Any]) -> None:
    assert set(left) == set(right), (left, right)
    for key, value in left.items():
        other = right[key]
        if isinstance(value, dict):
            assert_close_mapping(value, other)
        elif isinstance(value, list) and value and isinstance(value[0], (int, float)) and not isinstance(value[0], bool):
            assert len(value) == len(other)
            for item, pair in zip(value, other):
                assert math.isclose(float(item), float(pair), abs_tol=1e-4), (key, value, other)
        else:
            assert value == other, (key, value, other)


def main() -> None:
    if os.environ.get("BLINDER_GROOM_API_INSIDE") == "1":
        run_inside()
        return
    if len(sys.argv) != 2:
        raise SystemExit("usage: groom_api_test.py /path/to/blinder")
    blinder_bin = sys.argv[1]
    if not os.path.isfile(blinder_bin):
        raise SystemExit(f"blinder binary not found: {blinder_bin}")
    env = os.environ.copy()
    env["BLINDER_GROOM_API_INSIDE"] = "1"
    started = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "--python", os.path.abspath(__file__)],
        capture_output=True,
        text=True,
        timeout=900,
        env=env,
        cwd=REPO_ROOT,
    )
    elapsed = time.monotonic() - started
    if proc.returncode != 0:
        raise SystemExit(
            f"groom api script failed ({proc.returncode}) in {elapsed:.3f}s\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    found = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise SystemExit(f"missing marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    print(
        f"[PASS] groom_api ({elapsed:.3f}s): "
        f"{found['evaluated']} evaluated curves, guide delta {found['guide_delta']:.4f}, "
        f"melanin {found['material']['melanin']}"
    )


if __name__ == "__main__":
    main()

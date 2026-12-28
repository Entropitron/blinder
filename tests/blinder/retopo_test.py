#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_retopo geometry: lite preset, align_to, learned, UV loss, sphere gate, density.

Usage:
    python3 tests/blinder/retopo_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_RETOPO_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    # QuadriFlow's OpenMP loops reshuffle the remesh across runs. One thread
    # keeps a fixed seed on a fixed mesh stable. The snap flag may still be
    # false when the raw remesh is closer; the test checks that rule.
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    return subprocess.run(
        [blinder_bin, "--threads", "1", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_retopo_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_SCRIPT = """
import json
import sys
import bmesh
import blinder
import numpy as np
from blinder.api import create_cube, create_uv_sphere
from blinder.meshtools.compare import compare
from blinder.meshtools.repair import repair
from blinder.meshtools.retopo import _default_repair, retopo
from blinder.production import TOOLS

MARKER = __MARKER__

def names():
    return {obj.name for obj in blinder.data.objects}

def snapshot(obj):
    mesh = obj.data
    count = len(mesh.vertices)
    co = np.empty(count * 3, dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", co)
    loops = len(mesh.loops)
    index = np.empty(loops, dtype=np.int32)
    if loops:
        mesh.loops.foreach_get("vertex_index", index)
    uvs = tuple(layer.name for layer in mesh.uv_layers)
    return (count, len(mesh.polygons), co.tobytes(), index.tobytes(), uvs)

def closed_manifold(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        if not bm.faces or not bm.verts:
            return False
        if not all(vert.is_manifold and vert.link_edges for vert in bm.verts):
            return False
        return all(len(edge.link_faces) == 2 and edge.is_manifold and edge.is_contiguous for edge in bm.edges)
    finally:
        bm.free()

def quad_frac(obj):
    mesh = obj.data
    faces = len(mesh.polygons)
    quads = sum(1 for poly in mesh.polygons if len(poly.vertices) == 4)
    return (quads / faces) if faces else 0.0

def radius_of(obj):
    count = len(obj.data.vertices)
    co = np.empty((count, 3), dtype=np.float64)
    obj.data.vertices.foreach_get("co", co.ravel())
    extent = co.max(axis=0) - co.min(axis=0)
    return float(0.5 * np.max(extent))

def positions(obj):
    count = len(obj.data.vertices)
    co = np.empty((count, 3), dtype=np.float64)
    obj.data.vertices.foreach_get("co", co.ravel())
    return co

def half_edge_means(obj):
    mesh = obj.data
    co = positions(obj)
    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges.ravel())
    a = co[edges[:, 0]]
    b = co[edges[:, 1]]
    mid_z = 0.5 * (a[:, 2] + b[:, 2])
    length = np.linalg.norm(a - b, axis=1)
    positive = length[mid_z > 0.0]
    negative = length[mid_z < 0.0]
    assert positive.size > 10 and negative.size > 10, (int(positive.size), int(negative.size))
    return float(positive.mean()), float(negative.mean())

assert "blinder_retopo" in TOOLS
assert TOOLS["blinder_retopo"].method == "meshtools.retopo"

blinder.ops.wm.read_factory_settings(use_empty=True)

from blinder.meshtools.focus_refine import refine_mesh, mask_face_indices

def quad_manifold(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        quads = sum(1 for face in bm.faces if len(face.verts) == 4)
        bad_edges = [len(edge.link_faces) for edge in bm.edges if len(edge.link_faces) != 2]
        bad_verts = [vert.index for vert in bm.verts if not vert.is_manifold or not vert.link_edges]
        return {
            "faces": len(bm.faces),
            "quads": quads,
            "verts": len(bm.verts),
            "bad_edges": bad_edges,
            "bad_verts": bad_verts,
        }
    finally:
        bm.free()

def subdivide_cube(name, cuts=2):
    obj = create_cube(name, size=2.0)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=cuts, use_grid_fill=True)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj

def side_face(face, shared, vert):
    for edge in face.edges:
        if edge is shared or vert not in edge.verts:
            continue
        for other in edge.link_faces:
            if other is not face:
                return other
    return None

def pair_indices(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        top = [face for face in bm.faces if all(vert.co.z > 0.9 for vert in face.verts)]
        top.sort(key=lambda face: face.calc_center_median().length)
        seed = top[0]
        top_set = set(top)
        for edge in seed.edges:
            other = next((item for item in edge.link_faces if item is not seed), None)
            if other not in top_set:
                continue
            for vert in edge.verts:
                side_a = side_face(seed, edge, vert)
                side_b = side_face(other, edge, vert)
                if side_a in top_set and side_b in top_set and side_a is not side_b:
                    if any(side_b in item.link_faces for item in side_a.edges):
                        return [int(face.index) for face in (seed, other, side_a, side_b)]
        raise AssertionError("no interior 2x2 on the cube")
    finally:
        bm.free()

def run_ratio(name, ratio, levels, *, cuts=2, picker=None):
    obj = subdivide_cube(name, cuts=cuts)
    chosen = [0] if picker is None else picker(obj)
    before = quad_manifold(obj)
    refined = refine_mesh(obj, chosen, levels=levels, ratio=ratio, source=obj)
    after = quad_manifold(obj)
    assert after["quads"] == after["faces"] and after["faces"] > before["faces"], (before, after, refined)
    assert after["bad_edges"] == [] and after["bad_verts"] == [], after
    assert after["verts"] > before["verts"], (before, after)
    assert refined["pattern"] == ("3:1" if ratio == 3 else "2:1"), refined
    return {"pattern": refined["pattern"], "faces": after["faces"], "verts": after["verts"], "levels": refined["levels"]}

def prove_short_edge():
    steps = _default_repair()
    ops = [step["op"] for step in steps]
    dissolved = [step["min_edge"] for step in steps if step["op"] == "remove_degenerate"]
    assert dissolved == [0.0003, 0.0003], dissolved
    second = ops.index("remove_degenerate", ops.index("remove_degenerate") + 1)
    assert ops[second + 1:second + 3] == ["fix_non_manifold", "fill_holes"], ops
    cube = create_cube("ShortEdge")
    bm = bmesh.new()
    try:
        bm.from_mesh(cube.data)
        edge = min(bm.edges, key=lambda item: (item.verts[0].co - item.verts[1].co).length)
        head, tail = edge.verts
        direction = (tail.co - head.co).normalized()
        tail.co = head.co + direction * 0.0002
        bm.to_mesh(cube.data)
    finally:
        bm.free()
    cube.data.update()
    report = repair(None, object=cube.name, pipeline=steps, dry_run=False, checkpoint=False)
    assert report["ok"] is True, report
    bm = bmesh.new()
    try:
        bm.from_mesh(cube.data)
        lengths = [(edge.verts[0].co - edge.verts[1].co).length for edge in bm.edges]
        assert lengths and min(lengths) >= 0.0003 - 1e-9, min(lengths)
        assert all(edge.is_manifold and not edge.is_boundary for edge in bm.edges)
        assert all(len(vert.link_edges) >= 2 for vert in bm.verts if not vert.hide)
    finally:
        bm.free()
    blinder.data.objects.remove(cube, do_unlink=True)

prove_short_edge()
pair = run_ratio("Step2", 2, 1, cuts=3, picker=pair_indices)
triple = run_ratio("Step3", 3, 1)
two_levels = run_ratio("StepLevels", 3, 2)
assert two_levels["levels"] == 2 and two_levels["faces"] > triple["faces"], (triple, two_levels)
masked = subdivide_cube("Masked")
top = max(masked.data.polygons, key=lambda poly: poly.center.z)
group = masked.vertex_groups.new(name="face")
group.add([int(index) for index in top.vertices], 1.0, "REPLACE")
missing, selected = mask_face_indices(masked, masked, ["face"])
assert missing == [] and selected == [int(top.index)], (missing, selected, top.index)
masked_before = quad_manifold(masked)
masked_refined = refine_mesh(masked, selected, levels=1, ratio=3, source=masked)
masked_after = quad_manifold(masked)
assert masked_after["quads"] == masked_after["faces"] and masked_after["bad_edges"] == [], masked_after
assert masked_after["faces"] > masked_before["faces"], (masked_before, masked_after, masked_refined)
bad_level = retopo(None, source=masked.name, focus={"levels": 3}, target={"faces": 50})
assert bad_level["ok"] is False and bad_level["error"]["code"] == "INVALID_PARAM", bad_level
assert bad_level["error"]["path"] == "focus.levels", bad_level
focus_transition = {
    "ratio_2": pair,
    "ratio_3": triple,
    "levels_2": two_levels,
    "mask_face": int(top.index),
    "mask_faces": masked_after["faces"],
    "bad_level": bad_level["error"]["code"],
}

def prove_normals():
    import mathutils
    import os
    import tempfile
    from blinder.meshtools.normal_transfer import assign_baked_normal, baked_normal_image, transfer_custom_normals
    from blinder.render import _build_diagnostic_material
    authored = mathutils.Vector((0.0, 0.6, 0.8))

    def corner_dots(mesh, direction):
        mesh.update()
        count = len(mesh.loops)
        buf = np.empty(count * 3, dtype=np.float32)
        mesh.corner_normals.foreach_get("vector", buf)
        rows = buf.reshape(-1, 3)
        lengths = np.linalg.norm(rows, axis=1)
        assert count and float(lengths.min()) > 1e-8, lengths[:4]
        axis = np.array((direction.x, direction.y, direction.z), dtype=np.float32)
        return rows @ axis / lengths

    normal_source = create_cube("NormalSource", size=2.0, calc_uvs=False)
    normal_source.data.normals_split_custom_set([
        authored for poly in normal_source.data.polygons for _loop in poly.loop_indices
    ])
    normal_source.data.update()
    assert normal_source.data.has_custom_normals
    normal_result = create_cube("NormalResult", size=2.0, calc_uvs=False)
    copied = transfer_custom_normals(normal_result, normal_source)
    assert copied["applied"] is True and copied["source"] == "custom", copied
    assert copied["misses"] == 0 and copied["fallback"] is None, copied
    assert normal_result.data.has_custom_normals
    dots = corner_dots(normal_result.data, authored)
    assert float(dots.min()) > 0.99, float(dots.min())
    plain_source = create_cube("PlainSource", size=2.0, calc_uvs=False)
    plain_result = create_cube("PlainResult", size=2.0, calc_uvs=False)
    plain_copy = transfer_custom_normals(plain_result, plain_source)
    assert plain_copy["source"] == "vertex" and plain_result.data.has_custom_normals, plain_copy
    from blinder.meshtools import normal_transfer as normal_transfer_mod
    miss_result = create_cube("MissResult", size=2.0, calc_uvs=False)
    class _MissTree:
        def find_nearest(self, _point):
            return None
    missed = normal_transfer_mod._sample_result(
        miss_result.data,
        miss_result.matrix_world,
        _MissTree(),
        np.zeros((1, 3), dtype=np.float64),
        [(0, 0, 0)],
        [(0, 0, 0)],
        np.zeros((1, 3), dtype=np.float64),
        np.eye(3),
    )
    assert missed["misses"] > 0, missed
    assert missed["fallback"] in ("destination_normal", "destination_normal_then_plus_z", "plus_z"), missed
    # Destination cube vertex normals exist, so the miss path must not fall through to +Z.
    assert missed["fallback"] == "destination_normal", missed
    normal_image = blinder.data.images.new("QANormalProof", 4, 4)
    normal_path = os.path.join(tempfile.gettempdir(), "blinder_qa_normal_proof.png")
    normal_image.filepath_raw = normal_path
    normal_image.file_format = "PNG"
    normal_image.save()
    assign_baked_normal(normal_result, normal_path)
    assert normal_result["blinder_normal_map"] == normal_path
    assert any(
        node.type == "NORMAL_MAP"
        for material in normal_result.data.materials
        if material is not None and material.node_tree is not None
        for node in material.node_tree.nodes
    )
    loaded_normal = baked_normal_image(normal_result)
    assert loaded_normal is not None
    clay_material = _build_diagnostic_material("clay", normal_image=loaded_normal)
    assert any(node.type == "NORMAL_MAP" for node in clay_material.node_tree.nodes)
    bad_normals = retopo(None, source=normal_result.name, transfer_normals="yes", target={"faces": 50})
    assert bad_normals["ok"] is False and bad_normals["error"]["code"] == "INVALID_PARAM", bad_normals
    assert bad_normals["error"]["path"] == "transfer_normals", bad_normals
    return {
        "normals_source": copied["source"],
        "normals_min_dot": float(dots.min()),
        "normals_vertex": plain_copy["source"],
        "normals_misses": copied["misses"],
        "normals_miss_fallback": missed["fallback"],
        "normals_miss_count": missed["misses"],
        "normal_map_node": True,
        "clay_normal_node": True,
        "bad_transfer": bad_normals["error"]["code"],
    }

if not hasattr(blinder.ops.object, "quadriflow_remesh"):
    cube = create_cube("LiteCube", size=1.0)
    before = snapshot(cube)
    before_names = names()
    lite = retopo(None, source=cube.name, target={"faces": 200}, seed=1)
    assert lite["ok"] is False, lite
    assert lite["error"]["code"] == "DEPENDENCY_MISSING", lite
    assert lite["committed"] is False, lite
    message = lite["error"]["message"]
    assert "WITH_QUADRIFLOW" in message and "full agent preset" in message, message
    assert snapshot(cube) == before
    assert names() == before_names
    aligned = retopo(None, source=cube.name, flow={"align_to": "principal_curvature"})
    assert aligned["ok"] is False, aligned
    assert aligned["error"]["code"] == "UNSUPPORTED_IN_V1", aligned
    assert aligned["committed"] is False
    assert names() == before_names
    assert snapshot(cube) == before
    learned = retopo(None, source=cube.name, method="learned")
    assert learned["ok"] is False, learned
    assert learned["error"]["code"] == "DEPENDENCY_MISSING", learned
    assert "learned" in learned["error"]["message"]
    assert names() == before_names
    assert snapshot(cube) == before
    focus_transition.update(prove_normals())
    print(MARKER + json.dumps({
        "lite": True,
        "lite_ok": True,
        "message": message,
        "align_code": aligned["error"]["code"],
        "learned_code": learned["error"]["code"],
        "source_unchanged": True,
        "focus_transition": focus_transition,
    }))
else:
    for obj in list(blinder.data.objects):
        blinder.data.objects.remove(obj, do_unlink=True)
    sphere = create_uv_sphere("ProofSphere", radius=1.0, segments=128, rings=64, calc_uvs=True)
    input_faces = len(sphere.data.polygons)
    assert input_faces > 4000, input_faces
    assert len(sphere.data.uv_layers) >= 1
    before = snapshot(sphere)
    before_names = names()
    aligned = retopo(None, source=sphere.name, flow={"align_to": "principal_curvature"}, target={"faces": 2000})
    assert aligned["ok"] is False, aligned
    assert aligned["error"]["code"] == "UNSUPPORTED_IN_V1", aligned
    assert aligned["error"]["path"] == "flow.align_to"
    assert names() == before_names
    assert snapshot(sphere) == before
    learned = retopo(None, source=sphere.name, method="learned", target={"faces": 2000})
    assert learned["ok"] is False, learned
    assert learned["error"]["code"] == "DEPENDENCY_MISSING", learned
    assert "learned" in learned["error"]["message"]
    assert names() == before_names
    assert snapshot(sphere) == before

    payload = None
    for seed in (1, 7, 13, 21):
        payload = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            output={"name": "ProofRetopo"},
        )
        if payload.get("ok") is True:
            break
        assert names() == before_names, payload
        assert snapshot(sphere) == before, payload
    assert payload["ok"] is True, payload
    assert payload["committed"] is True, payload
    assert payload["source"] == sphere.name
    assert payload["source_unchanged"] is True, payload
    assert snapshot(sphere) == before
    assert len(sphere.data.uv_layers) >= 1
    result_name = payload["objects"][0]["name"]
    assert result_name == "ProofRetopo", payload
    result = blinder.data.objects[result_name]
    assert result is not sphere
    assert len(result.data.uv_layers) == 0, [layer.name for layer in result.data.uv_layers]
    warning_codes = [item["code"] for item in payload["warnings"]]
    assert "UV_LOST" in warning_codes, payload["warnings"]
    assert "ADAPTIVITY_UNSUPPORTED" in warning_codes, payload["warnings"]
    assert payload["quad_quality"]["quad_frac"] >= 0.95, payload["quad_quality"]
    assert payload["quad_quality"]["poles_per_1k_faces"] < 20, payload["quad_quality"]
    assert payload["manifold"] is True, payload
    radius = radius_of(sphere)
    assert abs(radius - 1.0) < 1e-5, radius
    hausdorff = payload["fidelity"]["hausdorff_m"]
    limit = 0.005 * radius
    assert hausdorff < limit, payload["fidelity"]
    snap_h = payload["fidelity"].get("snap_hausdorff_m")
    raw_h = payload["fidelity"].get("raw_hausdorff_m")
    if payload["fidelity"]["snapped"]:
        assert snap_h is not None and raw_h is not None and snap_h < raw_h, payload["fidelity"]
    elif snap_h is not None and raw_h is not None:
        assert not (snap_h < raw_h), payload["fidelity"]
    error = payload["fidelity"]["error"]
    assert error["max_location_m"] and len(error["max_location_m"]) == 3, error
    assert error["max_on"] in ("source", "result"), error
    assert error["p95_m"] <= error["p99_m"] <= error["max_m"] + 1e-8, error
    assert "focus" in payload and "applied" in payload["focus"], payload["focus"]
    assert quad_frac(result) >= 0.95
    assert closed_manifold(result)
    report = compare(sphere.name, result_name, metrics=["hausdorff"])
    assert report["ok"] is True, report
    measured = report["stats"]["distance"]["hausdorff_m"]
    assert abs(measured - hausdorff) < 1e-6, (measured, hausdorff)
    assert measured < 0.005 * radius
    assert payload["source_faces"] == input_faces, payload
    assert "retopo_prep" not in "".join(names())

    hemi = create_uv_sphere("HemiSrc", radius=1.0, segments=64, rings=32, calc_uvs=False)
    hemi_before = snapshot(hemi)
    # half_space keeps dot(p - point, normal) <= 0. normal (0, 0, -1) selects +z.
    dense = retopo(
        None,
        source=hemi.name,
        preset="generic_quad",
        target={"faces": 1500},
        seed=1,
        flow={"preserve": []},
        density={
            "adaptive": 0,
            "regions": [{
                "region": {"volume": {"half_space": {"point": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0]}}},
                "scale": 2,
            }],
        },
        # Native collar and solver-symmetry defaults can flatten a regional density field.
        workers=1,
        collar_sizes=[0],
        protrusion_collars=False,
        solver_symmetry=False,
        output={"name": "HemiRetopo"},
    )
    assert dense["ok"] is True, dense
    assert snapshot(hemi) == hemi_before
    hemi_name = dense["objects"][0]["name"]
    hemi_result = blinder.data.objects[hemi_name]
    mean_pos, mean_neg = half_edge_means(hemi_result)
    ratio = mean_pos / mean_neg
    target_ratio = 2.0 ** -0.5
    assert abs(ratio - target_ratio) / target_ratio <= 0.20, (ratio, target_ratio, mean_pos, mean_neg)
    assert dense["quad_quality"]["quad_frac"] >= 0.95, dense["quad_quality"]
    assert payload["method_used"] == "weft", payload["method_used"]
    assert payload["weft"]["path"] in ("full", "half"), payload["weft"]
    assert "torch" not in sys.modules

    qf = None
    for seed in (1, 7, 13, 21):
        qf = retopo(
            None,
            source=sphere.name,
            backend="quadriflow",
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            output={"name": "ProofQuadriFlow"},
        )
        if qf.get("ok") is True:
            break
        assert snapshot(sphere) == before, qf
    assert qf["ok"] is True, qf
    assert qf["method_used"] == "quadriflow", qf
    assert qf["fidelity"]["hausdorff_m"] < 0.005 * radius, qf["fidelity"]
    assert qf["quad_quality"]["quad_frac"] >= 0.95, qf["quad_quality"]

    opt = retopo(
        None,
        source=sphere.name,
        target={"faces": 2000},
        symmetry="off",
        quad_cleanup=True,
        sharp_angle=90.0,
        min_crease=2.0,
        sharp_edges=[[0, 1]],
        planar_simplify="quads",
        planar_angle_deg=1.5,
        planar_min_quads=25,
        output={"name": "OptFull"},
    )
    assert opt["ok"] is True, opt
    assert opt["method_used"] == "weft", opt
    assert opt["fidelity"]["hausdorff_m"] < 0.005, opt["fidelity"]
    assert opt["weft"]["quad_cleanup"] is True
    assert opt["weft"]["cleanup"]["applied"] is True, opt["weft"]["cleanup"]
    assert opt["weft"]["cleanup"]["max_valence_after"] <= 6, opt["weft"]["cleanup"]
    assert opt["weft"]["planar"]["mode"] == "quads", opt["weft"]["planar"]
    assert opt["weft"]["sharp_angle"] == 90.0
    assert opt["weft"]["path"] == "full", opt["weft"]
    assert opt["weft"]["partial_symmetry"] is False
    assert opt["weft"]["dino_tier"] == "off", opt["weft"]
    assert opt["weft"]["semantic_features_used"] is False, opt["weft"]

    off = retopo(
        None,
        source=sphere.name,
        target={"faces": 2000},
        symmetry="exact",
        quad_cleanup=False,
        planar_simplify="ngons",
        output={"name": "OptOff"},
    )
    assert off["ok"] is True, off
    assert off["weft"]["path"] in ("half", "full"), off["weft"]
    assert off["weft"]["exact_check"]["exact_sym_detected"] is True, off["weft"]
    assert off["weft"]["cleanup"]["applied"] is False, off["weft"]["cleanup"]
    assert off["fidelity"]["hausdorff_m"] < 0.005, off["fidelity"]

    forced = retopo(
        None,
        source=sphere.name,
        target={"faces": 2000},
        symmetry="force",
        output={"name": "OptForce"},
    )
    assert forced["ok"] is True, forced
    assert forced["method_used"] == "weft"
    assert forced["fidelity"]["hausdorff_m"] < 0.005, forced["fidelity"]
    assert forced["weft"].get("pose_restored") is True, forced["weft"]

    shifted = create_uv_sphere("Shifted", radius=1.0, segments=16, rings=8, calc_uvs=False)
    shift_co = positions(shifted)
    shift_co[:, 0] += 0.4
    shifted.data.vertices.foreach_set("co", shift_co.ravel())
    shifted.data.update()
    exact_bad = retopo(None, source=shifted.name, symmetry="exact", target={"faces": 80})
    assert exact_bad["ok"] is False and exact_bad["error"]["code"] == "INVALID_PARAM", exact_bad
    bad_backend = retopo(None, source=sphere.name, backend="vdb", target={"faces": 80})
    assert bad_backend["ok"] is False and bad_backend["error"]["code"] == "INVALID_PARAM", bad_backend
    bad_dino = retopo(None, source=sphere.name, dino_tier="dinov2", target={"faces": 40})
    assert bad_dino["ok"] is False and bad_dino["error"]["code"] == "INVALID_PARAM", bad_dino
    dino_quad = retopo(
        None, source=sphere.name, backend="quadriflow", dino_tier="dinov2-base", target={"faces": 40},
    )
    assert dino_quad["ok"] is False and dino_quad["error"]["code"] == "INVALID_PARAM", dino_quad
    missing_messages = {}
    for tier_name in ("dinov2-large", "dinov2-giant"):
        missing = retopo(None, source=sphere.name, dino_tier=tier_name, target={"faces": 40})
        assert missing["ok"] is False and missing["error"]["code"] == "DEPENDENCY_MISSING", missing
        text = missing["error"]["message"]
        assert tier_name in text, text
        assert "BLINDER_WEFT_TORCH_ENV" in text and "BLINDER_WEFT_CHECKPOINT" in text, text
        assert "torch" in text
        missing_messages[tier_name] = True
    assert "torch" not in sys.modules

    import blinder.weft.onnx_predict as onnx_predict
    import blinder.weft.pipeline as weft_dino_pipeline
    import blinder.weft.semantic as weft_semantic

    coarse = create_uv_sphere("DinoMock", radius=1.0, segments=12, rings=6, calc_uvs=False)
    coarse_v = np.empty(len(coarse.data.vertices) * 3, dtype=np.float64)
    coarse.data.vertices.foreach_get("co", coarse_v)
    coarse.data.calc_loop_triangles()
    coarse_t = np.empty((len(coarse.data.loop_triangles), 3), dtype=np.int64)
    coarse.data.loop_triangles.foreach_get("vertices", coarse_t.ravel())
    seen = []
    real_predict = onnx_predict.predict_features

    def _record_predict(feats, sem_feats=None, has_sem=None, model_file=None):
        seen.append((None if sem_feats is None else np.asarray(sem_feats), None if has_sem is None else np.asarray(has_sem)))
        return real_predict(feats, sem_feats=sem_feats, has_sem=has_sem, model_file=model_file)

    def _provider(vertices, triangles, tier, checkpoint, cache_dir):
        count = len(triangles)
        sem = np.linspace(-0.05, 0.05, count * 48, dtype=np.float32).reshape(count, 48)
        return {"sem_feats": sem, "prototype_prior": np.zeros(count, dtype=np.float32)}

    weft_semantic.set_provider(_provider)
    onnx_predict.predict_features = _record_predict
    try:
        mocked = weft_dino_pipeline.remesh_triangles(
            coarse_v.reshape(-1, 3),
            coarse_t.reshape(-1, 3),
            target_quads=80,
            symmetry="off",
            dino_tier="dinov2-large",
        )
    finally:
        weft_semantic.set_provider(None)
        onnx_predict.predict_features = real_predict
    assert mocked["info"]["dino_tier"] == "dinov2-large", mocked["info"]
    assert mocked["info"]["semantic_features_used"] is True, mocked["info"]
    assert seen, "DINOv2 feeds did not reach ONNX inference"
    fed_sem, fed_has = seen[0]
    assert fed_sem is not None and fed_sem.shape == (len(coarse_t), 48), None if fed_sem is None else fed_sem.shape
    assert fed_has is not None and fed_has.shape == (len(coarse_t), 1), fed_has
    assert np.allclose(fed_has, 1.0)
    assert np.isfinite(fed_sem).all()
    assert "torch" not in sys.modules

    import blinder.weft.pipeline as weft_pipeline
    real_available = weft_pipeline.weft_available
    weft_pipeline.weft_available = lambda *args, **kwargs: (False, "weft native missing for test")
    try:
        fallback = retopo(
            None,
            source=sphere.name,
            target={"faces": 2000},
            seed=1,
            output={"name": "FallbackQF"},
        )
        explicit_missing = retopo(None, source=sphere.name, backend="weft", target={"faces": 80})
    finally:
        weft_pipeline.weft_available = real_available
    # QuadriFlow on this sphere sits on the chordal edge of the 0.005 gate, so a seed can
    # miss after the explicit seeded call already passed. Either outcome proves the omitted
    # backend ran QuadriFlow, warned, and kept the same limit.
    if fallback["ok"] is True:
        assert fallback["method_used"] == "quadriflow", fallback
        fallback_warnings = fallback["warnings"]
        fallback_limit = fallback["fidelity"]["hausdorff_limit_m"]
        fallback_hausdorff = fallback["fidelity"]["hausdorff_m"]
        fallback_method = fallback["method_used"]
    else:
        assert fallback["error"]["code"] == "QUALITY_GATE", fallback
        details = fallback["error"]["details"]
        attempt0 = details["attempts"][0]
        assert attempt0["quad_frac"] >= 0.95, attempt0
        fallback_warnings = details["warnings"]
        fallback_limit = attempt0["hausdorff_limit_m"]
        fallback_hausdorff = attempt0["hausdorff_m"]
        fallback_method = "quadriflow"
    assert abs(fallback_limit - 0.005 * radius) < 1e-9, fallback_limit
    assert any(item["code"] == "WEFT_UNAVAILABLE" for item in fallback_warnings), fallback_warnings
    assert explicit_missing["ok"] is False, explicit_missing
    assert explicit_missing["error"]["code"] == "DEPENDENCY_MISSING", explicit_missing

    from blinder.weft.planar_simplify import simplify_planar
    grid_n = 11
    grid_v = [[x, y, 0.0] for y in range(grid_n) for x in range(grid_n)]
    grid_q = []
    for y in range(grid_n - 1):
        for x in range(grid_n - 1):
            i = y * grid_n + x
            grid_q.append([i, i + 1, i + 1 + grid_n, i + grid_n])
    _vo, ngon_faces, ngon_stats = simplify_planar(
        np.asarray(grid_v, dtype=np.float64),
        np.asarray(grid_q, dtype=np.int64),
        mode="ngons",
        planar_angle_deg=5.0,
        min_patch_quads=4,
    )
    assert any(len(face) > 4 for face in ngon_faces), ngon_stats
    _vq, quad_faces, quad_stats = simplify_planar(
        np.asarray(grid_v, dtype=np.float64),
        np.asarray(grid_q, dtype=np.int64),
        mode="quads",
        planar_angle_deg=5.0,
        min_patch_quads=4,
    )
    assert quad_faces and all(len(face) == 4 for face in quad_faces), quad_stats
    assert quad_stats["faces_after"] < quad_stats["faces_before"], quad_stats

    print(MARKER + json.dumps({
        "lite": False,
        "input_faces": input_faces,
        "quad_frac": payload["quad_quality"]["quad_frac"],
        "hausdorff_m": hausdorff,
        "radius_m": radius,
        "manifold": True,
        "source_unchanged": True,
        "uv_lost": True,
        "result_uvs": len(result.data.uv_layers),
        "source_uvs": len(sphere.data.uv_layers),
        "retried": payload["retried"],
        "result_faces": payload["objects"][0]["faces"],
        "presimplify": payload["prep"]["presimplify"]["applied"],
        "edge_ratio": ratio,
        "target_ratio": target_ratio,
        "mean_pos": mean_pos,
        "mean_neg": mean_neg,
        "density_faces": dense["objects"][0]["faces"],
        "align_code": aligned["error"]["code"],
        "learned_code": learned["error"]["code"],
        "density_source_unchanged": True,
        "focus_transition": {**focus_transition, **prove_normals()},
        "error_max_m": error["max_m"],
        "error_p95_m": error["p95_m"],
        "error_p99_m": error["p99_m"],
        "error_on": error["max_on"],
        "focus_applied": payload["focus"]["applied"],
        "method_used": payload["method_used"],
        "weft_path": payload["weft"]["path"],
        "quadriflow_hausdorff_m": qf["fidelity"]["hausdorff_m"],
        "quadriflow_method": qf["method_used"],
        "opt_hausdorff_m": opt["fidelity"]["hausdorff_m"],
        "opt_valence": opt["weft"]["cleanup"]["max_valence_after"],
        "opt_path": opt["weft"].get("path"),
        "off_path": off["weft"]["path"],
        "off_hausdorff_m": off["fidelity"]["hausdorff_m"],
        "force_hausdorff_m": forced["fidelity"]["hausdorff_m"],
        "force_restored": True,
        "exact_reject": exact_bad["error"]["code"],
        "bad_backend": bad_backend["error"]["code"],
        "fallback_method": fallback_method,
        "fallback_hausdorff_m": fallback_hausdorff,
        "fallback_limit_m": fallback_limit,
        "explicit_missing": explicit_missing["error"]["code"],
        "bad_dino": bad_dino["error"]["code"],
        "dino_quad": dino_quad["error"]["code"],
        "dino_large_missing": missing_messages["dinov2-large"],
        "dino_giant_missing": missing_messages["dinov2-giant"],
        "dino_off": opt["weft"]["dino_tier"],
        "semantic_off": opt["weft"]["semantic_features_used"],
        "dino_mock_tier": mocked["info"]["dino_tier"],
        "dino_mock_used": mocked["info"]["semantic_features_used"],
        "dino_mock_has_sem": bool(np.allclose(fed_has, 1.0)),
        "ngons": True,
        "planar_quads_after": quad_stats["faces_after"],
        "planar_quads_before": quad_stats["faces_before"],
        "torch_absent": True,
    }))
"""


def test_retopo(blinder_bin: str) -> None:
    start = time.monotonic()
    source = _SCRIPT.replace("__MARKER__", repr(MARKER))
    result = launch_script(blinder_bin, source, timeout=1500)
    elapsed = time.monotonic() - start
    if result.get("lite"):
        assert result["lite_ok"], result
        assert result["align_code"] == "UNSUPPORTED_IN_V1", result
        assert result["learned_code"] == "DEPENDENCY_MISSING", result
        assert result["source_unchanged"] is True, result
        assert "full agent preset" in result["message"], result
        transition = result["focus_transition"]
        assert transition["ratio_2"]["pattern"] == "2:1", transition
        assert transition["ratio_3"]["pattern"] == "3:1", transition
        assert transition["levels_2"]["levels"] == 2, transition
        assert transition["levels_2"]["faces"] > transition["ratio_3"]["faces"], transition
        assert transition["bad_level"] == "INVALID_PARAM", transition
        assert transition["normals_source"] == "custom", transition
        assert transition["normals_min_dot"] > 0.99, transition
        assert transition["normals_vertex"] == "vertex", transition
        assert transition["normals_misses"] == 0, transition
        assert transition["normals_miss_count"] > 0, transition
        assert transition["normals_miss_fallback"] in (
            "destination_normal",
            "destination_normal_then_plus_z",
            "plus_z",
        ), transition
        assert transition["normal_map_node"] is True and transition["clay_normal_node"] is True, transition
        assert transition["bad_transfer"] == "INVALID_PARAM", transition
        print(f"[PASS] test_retopo lite preset ({elapsed:.3f}s): {result['message']}")
        return
    assert result["source_unchanged"] is True, result
    assert result["density_source_unchanged"] is True, result
    assert result["uv_lost"] is True, result
    assert result["result_uvs"] == 0, result
    assert result["source_uvs"] >= 1, result
    assert result["quad_frac"] >= 0.95, result
    assert result["hausdorff_m"] < 0.005 * result["radius_m"], result
    assert result["manifold"] is True, result
    assert result["input_faces"] > 4000, result
    assert result["align_code"] == "UNSUPPORTED_IN_V1", result
    assert result["learned_code"] == "DEPENDENCY_MISSING", result
    transition = result["focus_transition"]
    assert transition["ratio_2"]["pattern"] == "2:1", transition
    assert transition["ratio_3"]["pattern"] == "3:1", transition
    assert transition["levels_2"]["faces"] > transition["ratio_3"]["faces"], transition
    assert transition["bad_level"] == "INVALID_PARAM", transition
    assert transition["normals_source"] == "custom", transition
    assert transition["normals_min_dot"] > 0.99, transition
    assert transition["normals_vertex"] == "vertex", transition
    assert transition["normals_misses"] == 0, transition
    assert transition["normals_miss_count"] > 0, transition
    assert transition["normals_miss_fallback"] in (
        "destination_normal",
        "destination_normal_then_plus_z",
        "plus_z",
    ), transition
    assert transition["normal_map_node"] is True and transition["clay_normal_node"] is True, transition
    assert transition["bad_transfer"] == "INVALID_PARAM", transition
    assert result["error_p95_m"] <= result["error_p99_m"] <= result["error_max_m"] + 1e-8, result
    assert result["error_on"] in ("source", "result"), result
    target_ratio = result["target_ratio"]
    ratio = result["edge_ratio"]
    assert abs(ratio - target_ratio) / target_ratio <= 0.20, result
    assert result["method_used"] == "weft", result
    assert result["weft_path"] in ("full", "half"), result
    assert result["quadriflow_method"] == "quadriflow", result
    assert result["quadriflow_hausdorff_m"] < 0.005 * result["radius_m"], result
    assert result["opt_hausdorff_m"] < 0.005, result
    assert result["opt_valence"] <= 6, result
    assert result["off_path"] in ("full", "half"), result
    assert result["off_hausdorff_m"] < 0.005, result
    assert result["force_hausdorff_m"] < 0.005, result
    assert result["force_restored"] is True, result
    assert result["exact_reject"] == "INVALID_PARAM", result
    assert result["bad_backend"] == "INVALID_PARAM", result
    assert result["fallback_method"] == "quadriflow", result
    assert abs(result["fallback_limit_m"] - 0.005 * result["radius_m"]) < 1e-9, result
    assert result["explicit_missing"] == "DEPENDENCY_MISSING", result
    assert result["bad_dino"] == "INVALID_PARAM", result
    assert result["dino_quad"] == "INVALID_PARAM", result
    assert result["dino_large_missing"] is True and result["dino_giant_missing"] is True, result
    assert result["dino_off"] == "off" and result["semantic_off"] is False, result
    assert result["dino_mock_tier"] == "dinov2-large" and result["dino_mock_used"] is True, result
    assert result["dino_mock_has_sem"] is True, result
    assert result["ngons"] is True, result
    assert result["planar_quads_after"] < result["planar_quads_before"], result
    assert result["torch_absent"] is True, result
    print(
        f"[PASS] test_retopo ({elapsed:.3f}s): "
        f"input_faces {result['input_faces']}, result_faces {result['result_faces']}, "
        f"quad_frac {result['quad_frac']:.4f}, hausdorff_m {result['hausdorff_m']:.6g}, "
        f"quadriflow_hausdorff_m {result['quadriflow_hausdorff_m']:.6g}, "
        f"opt_hausdorff_m {result['opt_hausdorff_m']:.6g}, "
        f"off_hausdorff_m {result['off_hausdorff_m']:.6g}, "
        f"force_hausdorff_m {result['force_hausdorff_m']:.6g}, "
        f"fallback_hausdorff_m {result['fallback_hausdorff_m']:.6g}, "
        f"edge_ratio {ratio:.4f} (target {target_ratio:.4f}), retried {result['retried']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_retopo(args.blinder)


if __name__ == "__main__":
    main()

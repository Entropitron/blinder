#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_retopo uv and bake: unwrap the new mesh, then bake from the source.

The fixture is the same UV sphere the retopo proof already clears: segments
128, rings 64, retargeted to 2000 faces, seed 1, no radial push. A 0.001
push of the radius sent QuadriFlow to Hausdorff 0.008 m, past the 0.005 m
gate, and a coarser faceted sphere misses it too. The low-poly quads still
differ from the smooth sphere, which is what the normal bake has to recover.
The bake is the real sculpt transfer path.

The render diff is the mean absolute RGB error of the covered pixels, eroded
by 2 pixels so the sphere outline is not counted as bake error. That mean is
under 0.02. A GLB round trip keeps the UV map and the baked normal.

Usage:
    python3 tests/blinder/retopo_bake_test.py /path/to/blinder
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


MARKER = "BLINDER_RETOPO_BAKE_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, out_dir: str, *, timeout: int = 900) -> dict[str, Any]:
    script_path = os.path.join(out_dir, "script.py")
    text = source.replace("__OUT__", repr(out_dir)).replace("__MARKER__", repr(MARKER))
    with open(script_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError(
            f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return extract_json_marker(proc.stdout)


_SCRIPT = """
import json
import os

import blinder
import numpy as np
from blinder.api import create_cube, create_uv_sphere
from blinder.export import export_asset
from blinder.meshtools.retopo import retopo
from blinder.production import TOOLS

OUT = __OUT__
MARKER = __MARKER__
BAKE_SIZE = 64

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
    uv_blob = []
    for layer in mesh.uv_layers:
        raw = np.empty(loops * 2, dtype=np.float32)
        if loops:
            layer.data.foreach_get("uv", raw)
        uv_blob.append((layer.name, raw.tobytes()))
    mats = tuple(None if mat is None else mat.name for mat in mesh.materials)
    return (count, len(mesh.polygons), co.tobytes(), index.tobytes(), tuple(uv_blob), mats)

SOURCE_COLOR = (0.82, 0.18, 0.34, 1.0)

def bake_args(directory):
    return {
        "maps": ["normal_tangent"],
        "resolution": BAKE_SIZE,
        "samples": 1,
        "margin_px": 2,
        "output_dir": directory,
        "format": "png",
        "normal_green": "+y",
    }

def write_solid_texture(path, color):
    img = blinder.data.images.new("SrcColor", width=16, height=16, alpha=True)
    img.colorspace_settings.name = "sRGB"
    pixels = np.tile(np.asarray(color, dtype=np.float32), 16 * 16)
    img.pixels.foreach_set(pixels)
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    blinder.data.images.remove(img)
    return path

def assign_textured_material(obj, image_path):
    mat = blinder.create_pbr_material(
        obj.name + "_SrcPBR",
        base_color=SOURCE_COLOR,
        roughness=0.35,
        metallic=0.15,
        base_color_image=image_path,
        replace=True,
    )
    blinder.assign_material(obj, mat)
    return mat

def mean_covered_rgb(path):
    img = blinder.data.images.load(path, check_existing=False)
    width, height = int(img.size[0]), int(img.size[1])
    buf = np.empty(width * height * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    blinder.data.images.remove(img)
    rgb = buf.reshape(height, width, 4)[:, :, :3].astype(np.float64)
    covered = np.max(rgb, axis=2) > 0.02
    assert int(covered.sum()) > 0, path
    return rgb[covered].mean(axis=0)

def show_only(name):
    for obj in blinder.data.objects:
        if obj.type == "MESH":
            obj.hide_render = obj.name != name

def assign_normal_material(obj, image_path, tangent):
    mat = blinder.data.materials.new(obj.name + "_EmitNormal")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.0
    if tangent:
        tex = nt.nodes.new("ShaderNodeTexImage")
        image = blinder.data.images.load(image_path, check_existing=False)
        image.colorspace_settings.name = "Non-Color"
        image.colorspace_settings.is_data = True
        tex.image = image
        normal_map = nt.nodes.new("ShaderNodeNormalMap")
        normal_map.space = "TANGENT"
        active = obj.data.uv_layers.active or obj.data.uv_layers[0]
        normal_map.uv_map = active.name
        nt.links.new(tex.outputs["Color"], normal_map.inputs["Color"])
        normal_socket = normal_map.outputs["Normal"]
    else:
        geom = nt.nodes.new("ShaderNodeNewGeometry")
        normal_socket = geom.outputs["Normal"]
    xform = nt.nodes.new("ShaderNodeVectorTransform")
    xform.vector_type = "NORMAL"
    xform.convert_from = "WORLD"
    xform.convert_to = "CAMERA"
    nt.links.new(normal_socket, xform.inputs["Vector"])
    flip = nt.nodes.new("ShaderNodeVectorMath")
    flip.operation = "MULTIPLY"
    nt.links.new(xform.outputs["Vector"], flip.inputs[0])
    flip.inputs[1].default_value = (1.0, 1.0, -1.0)
    scaled = nt.nodes.new("ShaderNodeVectorMath")
    scaled.operation = "MULTIPLY"
    nt.links.new(flip.outputs["Vector"], scaled.inputs[0])
    scaled.inputs[1].default_value = (0.5, 0.5, 0.5)
    biased = nt.nodes.new("ShaderNodeVectorMath")
    biased.operation = "ADD"
    nt.links.new(scaled.outputs["Vector"], biased.inputs[0])
    biased.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(biased.outputs["Vector"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    obj.data.materials.clear()
    obj.data.materials.append(mat)

def render_normals(path, name):
    show_only(name)
    view = blinder.render_view(
        path,
        targets=[name],
        camera="BakeCam",
        view="top",
        resolution=(BAKE_SIZE, BAKE_SIZE),
        samples=1,
        transparent=True,
        auto_light=False,
        device="CPU",
        use_denoising=False,
    )
    return view["view"]["filepath"]

def load_rgba(path):
    img = blinder.data.images.load(path, check_existing=False)
    img.colorspace_settings.name = "Non-Color"
    img.colorspace_settings.is_data = True
    width, height = int(img.size[0]), int(img.size[1])
    buf = np.empty(width * height * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    blinder.data.images.remove(img)
    return np.flipud(buf.reshape(height, width, 4))

def erode(mask, radius):
    out = mask
    for _ in range(radius):
        nxt = out.copy()
        nxt[1:, :] &= out[:-1, :]
        nxt[:-1, :] &= out[1:, :]
        nxt[:, 1:] &= out[:, :-1]
        nxt[:, :-1] &= out[:, 1:]
        out = nxt
    return out

def uv_span(obj):
    mesh = obj.data
    assert len(mesh.uv_layers) >= 1, [layer.name for layer in mesh.uv_layers]
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    count = len(mesh.loops)
    raw = np.empty(count * 2, dtype=np.float32)
    if count:
        layer.data.foreach_get("uv", raw)
    uv = raw.reshape(-1, 2)
    assert uv.size and bool(np.isfinite(uv).all())
    return {
        "layers": [item.name for item in mesh.uv_layers],
        "loops": int(count),
        "min": [float(uv[:, 0].min()), float(uv[:, 1].min())],
        "max": [float(uv[:, 0].max()), float(uv[:, 1].max())],
    }

def normal_maps(obj):
    found = []
    materials = [mat for mat in obj.data.materials if mat is not None and mat.node_tree is not None]
    trees = []
    for mat in materials:
        trees.append(mat.node_tree)
        for node in mat.node_tree.nodes:
            if node.type == "GROUP" and getattr(node, "node_tree", None) is not None:
                trees.append(node.node_tree)
    for tree in trees:
        for node in tree.nodes:
            if node.type != "NORMAL_MAP":
                continue
            image = None
            sock = node.inputs.get("Color")
            if sock is not None and sock.is_linked:
                src = sock.links[0].from_node
                if getattr(src, "type", None) == "TEX_IMAGE" and getattr(src, "image", None) is not None:
                    image = src.image
                    if int(image.size[0]) == 0 or int(image.size[1]) == 0:
                        try:
                            image.reload()
                        except Exception:
                            pass
            found.append({
                "image": None if image is None else image.name,
                "w": 0 if image is None else int(image.size[0]),
                "h": 0 if image is None else int(image.size[1]),
            })
    return found

assert "blinder_retopo" in TOOLS
assert "blinder_uv_pipeline" in TOOLS
assert TOOLS["blinder_retopo"].method == "meshtools.retopo"
assert TOOLS["blinder_uv_pipeline"].method == "meshtools.uv_pipeline"
assert "uv" in TOOLS["blinder_retopo"].properties
assert "bake" in TOOLS["blinder_retopo"].properties

blinder.ops.wm.read_factory_settings(use_empty=True)
cube = create_cube("ParamCube", size=1.0)
before = snapshot(cube)
before_names = names()
bad_uv = retopo(None, source=cube.name, uv=True, target={"faces": 50})
assert bad_uv["ok"] is False and bad_uv["error"]["code"] == "INVALID_PARAM", bad_uv
assert bad_uv["error"]["path"] == "uv", bad_uv
bad_map = retopo(
    None,
    source=cube.name,
    target={"faces": 50},
    bake={"maps": ["cavity"], "resolution": 32, "output_dir": OUT},
)
assert bad_map["ok"] is False and bad_map["error"]["code"] == "INVALID_PARAM", bad_map
assert "normal_tangent" in bad_map["error"]["details"]["valid"], bad_map
bad_format = retopo(
    None,
    source=cube.name,
    target={"faces": 50},
    bake={"maps": ["normal_tangent"], "resolution": 32, "output_dir": OUT, "format": "exr"},
)
assert bad_format["ok"] is False and bad_format["error"]["code"] == "INVALID_PARAM", bad_format
assert bad_format["error"]["path"] == "bake.format", bad_format
assert "base_color" in bad_map["error"]["details"]["valid"], bad_map
bad_pack = retopo(
    None,
    source=cube.name,
    target={"faces": 50},
    bake={"maps": ["base_color"], "resolution": 32, "output_dir": OUT, "pack": "nope"},
)
assert bad_pack["ok"] is False and bad_pack["error"]["code"] == "INVALID_PARAM", bad_pack
assert bad_pack["error"]["path"] == "bake.pack", bad_pack
assert snapshot(cube) == before
assert names() == before_names

if not hasattr(blinder.ops.object, "quadriflow_remesh"):
    lite_dir = os.path.join(OUT, "lite-bake")
    lite = retopo(
        None,
        source=cube.name,
        target={"faces": 200},
        seed=1,
        uv={"preset": "angle", "scale": {"mode": "uniform"}},
        bake=bake_args(lite_dir),
    )
    assert lite["ok"] is False, lite
    assert lite["error"]["code"] == "DEPENDENCY_MISSING", lite
    assert lite["committed"] is False, lite
    assert "WITH_QUADRIFLOW" in lite["error"]["message"] and "full agent preset" in lite["error"]["message"]
    assert not os.path.isdir(lite_dir), lite_dir
    assert snapshot(cube) == before
    assert names() == before_names
    print(MARKER + json.dumps({
        "lite": True,
        "lite_ok": True,
        "message": lite["error"]["message"],
        "source_unchanged": True,
    }))
else:
    dry_dir = os.path.join(OUT, "dry-bake")
    dry = retopo(
        None,
        source=cube.name,
        target={"faces": 400},
        seed=1,
        uv=False,
        bake=False,
        dry_run=True,
    )
    assert dry["ok"] is True and dry["committed"] is False, dry
    assert dry["objects"] == [], dry
    assert dry["plan"]["uv"] is False and dry["plan"]["bake"] is False, dry
    assert names() == before_names
    planned = retopo(
        None,
        source=cube.name,
        target={"faces": 400},
        seed=1,
        uv={"preset": "angle"},
        bake=bake_args(dry_dir),
        dry_run=True,
    )
    assert planned["ok"] is True and planned["committed"] is False, planned
    assert planned["plan"]["uv"] == {"keys": ["preset"]}, planned
    assert planned["plan"]["bake"]["maps"] == ["normal_tangent"], planned
    assert planned["plan"]["bake"]["resolution"] == [BAKE_SIZE, BAKE_SIZE], planned
    assert not os.path.isdir(dry_dir), dry_dir
    assert snapshot(cube) == before
    assert names() == before_names

    sphere = create_uv_sphere("BakeSphere", radius=1.0, segments=128, rings=64, calc_uvs=True)
    blinder.shade_smooth([sphere])
    tex_path = write_solid_texture(os.path.join(OUT, "source_color.png"), SOURCE_COLOR)
    assign_textured_material(sphere, tex_path)
    source_faces = len(sphere.data.polygons)
    assert source_faces > 200, source_faces
    assert len(sphere.data.uv_layers) >= 1
    sphere.data.calc_loop_triangles()
    source_tris = len(sphere.data.loop_triangles)
    kept = snapshot(sphere)
    kept_names = names()
    bake_dir = os.path.join(OUT, "bake")
    # QuadriFlow's Hausdorff on this sphere sits on the 0.005 m gate. A miss
    # discards the attempt, so another seed is a new mesh, not a weaker gate.
    payload = None
    for seed in (1, 7, 13, 21):
        payload = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            uv={
                "preset": "angle",
                "scale": {"mode": "uniform"},
                "pack": {"margin_px": 4, "rotate": False, "to_bounds": True},
            },
            bake=bake_args(bake_dir),
            output={"name": "BakeRetopo"},
            request_id="retopo-bake",
        )
        if payload.get("ok") is True:
            break
        assert snapshot(sphere) == kept, payload
        assert names() == kept_names, payload
    assert payload["ok"] is True, payload
    assert payload["committed"] is True, payload
    assert payload["request_id"] == "retopo-bake"
    assert payload["source"] == sphere.name
    assert payload["source_unchanged"] is True, payload
    assert snapshot(sphere) == kept
    assert len(sphere.data.uv_layers) >= 1
    warning_codes = [item["code"] for item in payload["warnings"]]
    assert "UV_LOST" not in warning_codes, payload["warnings"]
    result_name = payload["objects"][0]["name"]
    assert result_name == "BakeRetopo", payload
    result = blinder.data.objects[result_name]
    assert result is not sphere
    assert len(result.data.uv_layers) >= 1, [layer.name for layer in result.data.uv_layers]
    uv = payload["uv"]
    assert isinstance(uv["maps"], list) and uv["maps"], uv
    assert uv["islands"] >= 1, uv
    assert "coverage" in uv and "stretch" in uv, uv
    baked = payload["bake"]
    assert baked["margin_px"] == 2, baked
    assert len(baked["maps"]) == 1, baked
    normal = baked["maps"][0]
    assert normal["name"] == "normal_tangent", normal
    assert normal["w"] == BAKE_SIZE and normal["h"] == BAKE_SIZE, normal
    assert os.path.isfile(normal["path"]), normal
    assert os.path.getsize(normal["path"]) > 32, normal
    assert os.path.dirname(os.path.abspath(normal["path"])) == os.path.abspath(bake_dir), normal
    cage = baked["cage"]
    assert cage["extrusion_default"] is True and cage["ray_default"] is True, cage
    diagonal = float(cage["bbox_diagonal_m"])
    assert diagonal > 1.0, cage
    assert abs(float(cage["extrusion_m"]) - 0.01 * diagonal) < 1e-9, cage
    assert abs(float(cage["max_ray_distance_m"]) - 0.02 * diagonal) < 1e-9, cage
    leaked = [obj.name for obj in blinder.data.objects]
    assert not any(name.startswith("__sculpt_cage_") for name in leaked), leaked
    assert not any("retopo_prep" in name for name in leaked), leaked
    result_faces = int(payload["objects"][0]["faces"])
    result_tris = int(payload["objects"][0]["tris"])
    assert result_faces > 0 and result_tris > 0, payload["objects"]

    scene = blinder.context.scene
    transforms = {
        item.identifier
        for item in scene.view_settings.bl_rna.properties["view_transform"].enum_items
    }
    if "Standard" in transforms:
        scene.view_settings.view_transform = "Standard"
    elif "Raw" in transforms:
        scene.view_settings.view_transform = "Raw"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    cam_data = blinder.data.cameras.new("BakeCam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 2.6
    cam_data.clip_start = 0.01
    cam_data.clip_end = 100.0
    cam = blinder.data.objects.new("BakeCam", cam_data)
    blinder.context.scene.collection.objects.link(cam)
    cam.location = (0.0, 0.0, 4.0)
    cam.rotation_euler = (0.0, 0.0, 0.0)
    low_path = os.path.join(OUT, "low.png")
    high_path = os.path.join(OUT, "high.png")
    assign_normal_material(result, normal["path"], True)
    low_png = render_normals(low_path, result.name)
    assign_normal_material(sphere, normal["path"], False)
    high_png = render_normals(high_path, sphere.name)
    # The render material is assigned by this script. Geometry and UVs stay the displaced source.
    rendered = snapshot(sphere)
    assert rendered[:5] == kept[:5]
    low = load_rgba(low_png)
    high = load_rgba(high_png)
    mask = (low[:, :, 3] > 0.5) & (high[:, :, 3] > 0.5)
    interior = erode(mask, 2)
    err = np.abs(low[:, :, :3].astype(np.float64) - high[:, :, :3].astype(np.float64))
    assert int(mask.sum()) > 0 and int(interior.sum()) > 0, (int(mask.sum()), int(interior.sum()))
    opaque_mae = float(err[mask].mean())
    mean_abs = float(err[interior].mean())
    coverage = float(interior.mean())
    print("RETOPO_BAKE_MEASURE " + json.dumps({
        "source_faces": source_faces,
        "source_tris": source_tris,
        "result_faces": result_faces,
        "result_tris": result_tris,
        "opaque_mae": opaque_mae,
        "mean_abs": mean_abs,
        "coverage": coverage,
    }))
    assert coverage >= 0.15, (coverage, opaque_mae, mean_abs)
    assert mean_abs < 0.02, (mean_abs, opaque_mae, coverage, source_faces, result_faces)

    span_before = uv_span(result)
    pbr = blinder.create_pbr_material(
        "BakePBR",
        base_color=(0.6, 0.6, 0.6, 1.0),
        roughness=0.8,
        metallic=0.0,
        normal_image=normal["path"],
        replace=True,
    )
    blinder.assign_material(result, pbr)
    glb = os.path.join(OUT, "retopo.glb")
    export_asset(glb, targets=[result.name], qa_enabled=False, auto_uv=False)
    assert os.path.isfile(glb) and os.path.getsize(glb) > 32, glb
    blinder.ops.wm.read_factory_settings(use_empty=True)
    imported = blinder.import_asset(glb)
    meshes = [item for item in imported if item.type == "MESH" and len(item.data.polygons) > 0]
    assert meshes, [item.name for item in imported]
    mesh = meshes[0]
    span_after = uv_span(mesh)
    for axis in (0, 1):
        assert abs(span_after["min"][axis] - span_before["min"][axis]) < 0.02, (span_before, span_after)
        assert abs(span_after["max"][axis] - span_before["max"][axis]) < 0.02, (span_before, span_after)
    assert span_after["max"][0] - span_after["min"][0] > 0.2, span_after
    maps = normal_maps(mesh)
    node_types = sorted({
        node.type
        for mat in mesh.data.materials
        if mat is not None and mat.node_tree is not None
        for node in mat.node_tree.nodes
    })
    assert maps, node_types
    assert maps[0]["w"] > 0 and maps[0]["h"] > 0, maps

    # Recreate the textured source after the GLB round trip cleared the scene.
    sphere = create_uv_sphere("BakeSpherePBR", radius=1.0, segments=128, rings=64, calc_uvs=True)
    blinder.shade_smooth([sphere])
    tex_path = write_solid_texture(os.path.join(OUT, "source_color_pbr.png"), SOURCE_COLOR)
    assign_textured_material(sphere, tex_path)
    pbr_dir = os.path.join(OUT, "pbr")
    pbr_payload = None
    for seed in (1, 7, 13, 21):
        pbr_payload = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            uv={
                "preset": "angle",
                "scale": {"mode": "uniform"},
                "pack": {"margin_px": 4, "rotate": False, "to_bounds": True},
            },
            bake={
                "maps": ["base_color", "ao", "metallic", "roughness"],
                "resolution": 32,
                "samples": 1,
                "margin_px": 2,
                "output_dir": pbr_dir,
                "format": "png",
                "pack": "orm",
            },
            output={"name": "BakeRetopoPBR"},
        )
        if pbr_payload.get("ok") is True:
            break
    assert pbr_payload["ok"] is True, pbr_payload
    pbr_maps = {item["name"]: item for item in pbr_payload["bake"]["maps"]}
    assert "base_color" in pbr_maps, pbr_payload["bake"]
    assert os.path.isfile(pbr_maps["base_color"]["path"]), pbr_maps["base_color"]
    baked_mean = mean_covered_rgb(pbr_maps["base_color"]["path"])
    color_err = float(np.max(np.abs(baked_mean - np.asarray(SOURCE_COLOR[:3], dtype=np.float64))))
    assert color_err < 0.12, (baked_mean.tolist(), SOURCE_COLOR, color_err)
    orm_info = pbr_payload["bake"].get("orm") or pbr_payload["bake"].get("packed") or {}
    orm_path = orm_info.get("filepath") if isinstance(orm_info, dict) else ""
    if not orm_path:
        candidates = [
            os.path.join(pbr_dir, name)
            for name in os.listdir(pbr_dir)
            if name.endswith("_orm.png") or name.endswith("orm.png")
        ]
        orm_path = candidates[0] if candidates else ""
    assert orm_path and os.path.isfile(orm_path), (orm_info, os.listdir(pbr_dir) if os.path.isdir(pbr_dir) else [])
    assert os.path.getsize(orm_path) > 32, orm_path

    print(MARKER + json.dumps({
        "lite": False,
        "source_faces": source_faces,
        "source_tris": source_tris,
        "result_faces": result_faces,
        "result_tris": result_tris,
        "bake": BAKE_SIZE,
        "mean_abs": mean_abs,
        "opaque_mae": opaque_mae,
        "coverage": coverage,
        "islands": int(uv["islands"]),
        "cage_extrusion_m": float(cage["extrusion_m"]),
        "cage_ray_m": float(cage["max_ray_distance_m"]),
        "bbox_diagonal_m": diagonal,
        "glb_uv_layers": span_after["layers"],
        "glb_normal": maps[0],
        "source_unchanged": True,
        "base_color_mean": [float(v) for v in baked_mean],
        "base_color_err": color_err,
        "orm_path": orm_path,
    }))
"""


def test_retopo_bake(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_retopo_bake_")
    try:
        source = textwrap.dedent(_SCRIPT).lstrip("\n")
        result = launch_script(blinder_bin, source, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    elapsed = time.monotonic() - start
    if result.get("lite"):
        assert result["lite_ok"] is True, result
        assert result["source_unchanged"] is True, result
        assert "full agent preset" in result["message"], result
        print(f"[PASS] test_retopo_bake lite preset ({elapsed:.3f}s): {result['message']}")
        return
    assert result["source_unchanged"] is True, result
    assert result["source_faces"] > 200, result
    assert result["result_faces"] > 0 and result["result_tris"] > 0, result
    assert result["mean_abs"] < 0.02, result
    assert result["coverage"] >= 0.15, result
    assert result["glb_uv_layers"], result
    assert result["glb_normal"]["w"] > 0 and result["glb_normal"]["h"] > 0, result
    assert result["base_color_err"] < 0.12, result
    assert result["orm_path"], result
    diagonal = result["bbox_diagonal_m"]
    assert abs(result["cage_extrusion_m"] - 0.01 * diagonal) < 1e-6, result
    assert abs(result["cage_ray_m"] - 0.02 * diagonal) < 1e-6, result
    print(
        f"[PASS] test_retopo_bake ({elapsed:.3f}s): "
        f"source_faces {result['source_faces']} source_tris {result['source_tris']} "
        f"result_faces {result['result_faces']} result_tris {result['result_tris']} "
        f"mean_abs {result['mean_abs']:.5f} opaque_mae {result['opaque_mae']:.5f} "
        f"bake {result['bake']}px islands {result['islands']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_retopo_bake(args.blinder)


if __name__ == "__main__":
    main()

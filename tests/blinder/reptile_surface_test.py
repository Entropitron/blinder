#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reptile scales preset, 4K synthesis, triplanar atlas projection, and dual-UV wiring.

Usage:
    python3 tests/blinder/reptile_surface_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import zlib

if __name__ != "__main__":
    import numpy as np

MAPS = ("base_color", "metallic", "roughness", "normal", "height", "ao")


def read_png(path: str) -> np.ndarray:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    pos = 8
    width = height = bit = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color = struct.unpack(">IIBB", chunk[:10])
        elif tag == b"IDAT":
            idat += chunk
    channels = {0: 1, 2: 3, 6: 4}[color]
    bpp = channels * (bit // 8)
    stride = width * bpp
    raw = zlib.decompress(idat)
    dtype = ">u2" if bit == 16 else "u1"
    rows = np.frombuffer(raw, dtype="u1").reshape(height, 1 + stride)
    if np.any(rows[:, 0] != 0):
        raise AssertionError("Expected filter type 0 PNGs")
    arr = np.frombuffer(np.ascontiguousarray(rows[:, 1:]).tobytes(), dtype=dtype)
    return arr.reshape(height, width, channels).astype(np.float64) / ((1 << bit) - 1)


def read_glb_json(path: str) -> dict:
    raw = open(path, "rb").read()
    magic, _version, _length = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF", f"Not a GLB file: {path}"
    chunk_len, chunk_type = struct.unpack_from("<II", raw, 12)
    assert chunk_type == 0x4E4F534A, f"First chunk is not JSON: {chunk_type:#x}"
    return json.loads(raw[20 : 20 + chunk_len].decode("utf-8"))


def sha256_files(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for role in MAPS:
        h.update(open(files[role], "rb").read())
    return h.hexdigest()


def expect(fn, exc, needle: str) -> None:
    try:
        fn()
    except exc as err:
        assert needle in str(err), f"Expected {needle!r} in {err!r}"
        return
    raise AssertionError(f"Expected {exc.__name__} containing {needle!r}")


def _assert_tileable(img: np.ndarray, label: str) -> None:
    assert np.array_equal(img[0], img[-1]), f"{label}: top/bottom seam mismatch"
    assert np.array_equal(img[:, 0], img[:, -1]), f"{label}: left/right seam mismatch"


def test_reptile_scales_512(surfaces, root: Path) -> dict:
    out = str(root / "scales_512")
    spec = surfaces.generate_surface(
        out,
        preset="reptile_scales",
        resolution=512,
        seed=7,
        pack="orm",
        span_mm=80.0,
        scale_mm=6.0,
        aspect=1.35,
        overlap=0.55,
        direction="u",
        osteoderms=0.20,
        relief_mm=1.5,
    )
    assert spec["preset"] == "reptile_scales"
    assert spec["resolution"] == 512
    assert spec["period"] == 511
    assert spec["pbr"]["height_scale"] == 1.5 / 1000.0
    assert spec["packed"] is not None and os.path.isfile(spec["packed"]["path"])

    maps = {role: read_png(spec["files"][role]) for role in MAPS}
    for role, img in maps.items():
        assert img.shape[:2] == (512, 512), (role, img.shape)
        assert np.all(np.isfinite(img)), role
        _assert_tileable(img, role)

    orm = read_png(spec["packed"]["path"])
    assert orm.shape == (512, 512, 3)
    _assert_tileable(orm, "orm")
    assert np.array_equal(orm[..., 0], maps["ao"][..., 0])
    assert np.array_equal(orm[..., 1], maps["roughness"][..., 0])
    assert np.array_equal(orm[..., 2], maps["metallic"][..., 0])

    # Deterministic seed
    out_repeat = str(root / "scales_512_repeat")
    spec_repeat = surfaces.generate_surface(
        out_repeat,
        preset="reptile_scales",
        resolution=512,
        seed=7,
        pack="orm",
        span_mm=80.0,
        scale_mm=6.0,
        aspect=1.35,
        overlap=0.55,
        direction="u",
        osteoderms=0.20,
        relief_mm=1.5,
    )
    assert sha256_files(spec["files"]) == sha256_files(spec_repeat["files"])

    # Crevice roughness > crown roughness
    height = maps["height"][..., 0]
    rough = maps["roughness"][..., 0]
    lo_thresh = np.quantile(height, 0.15)
    hi_thresh = np.quantile(height, 0.85)
    crevice_rough = float(np.mean(rough[height <= lo_thresh]))
    crown_rough = float(np.mean(rough[height >= hi_thresh]))
    assert crevice_rough > crown_rough + 0.05, (crevice_rough, crown_rough)

    # Directional imbrication along flow axis ('u' -> horizontal X) vs cross axis (Y):
    # Forward ramps gently upward along +u and drops sharply at the posterior lip,
    # creating a strongly skewed gradient along u compared to near-symmetric v.
    dx = height[:, 1:] - height[:, :-1]
    dy = height[1:, :] - height[:-1, :]
    skew_x = float(np.mean(dx ** 3) / (np.std(dx) ** 3 + 1e-12))
    skew_y = float(np.mean(dy ** 3) / (np.std(dy) ** 3 + 1e-12))
    assert abs(skew_x) > 0.35 and abs(skew_x) > 2.5 * abs(skew_y), (skew_x, skew_y)

    # Flipping direction='v' flips the imbrication asymmetry onto the vertical axis.
    spec_v = surfaces.generate_surface(
        str(root / "scales_512_v"),
        preset="reptile_scales",
        resolution=256,
        seed=7,
        overlap=0.55,
        direction="v",
        osteoderms=0.0,
    )
    hv = read_png(spec_v["files"]["height"])[..., 0]
    dx_v = hv[:, 1:] - hv[:, :-1]
    dy_v = hv[1:, :] - hv[:-1, :]
    skew_xv = float(np.mean(dx_v ** 3) / (np.std(dx_v) ** 3 + 1e-12))
    skew_yv = float(np.mean(dy_v ** 3) / (np.std(dy_v) ** 3 + 1e-12))
    assert abs(skew_yv) > 0.35 and abs(skew_yv) > 2.5 * abs(skew_xv), (skew_xv, skew_yv)

    # Osteoderms=0.0 vs osteoderms=0.5 produces measurable height/relief difference.
    spec_o0 = surfaces.generate_surface(
        str(root / "scales_ost_0"),
        preset="reptile_scales",
        resolution=256,
        seed=7,
        osteoderms=0.0,
    )
    spec_o5 = surfaces.generate_surface(
        str(root / "scales_ost_5"),
        preset="reptile_scales",
        resolution=256,
        seed=7,
        osteoderms=0.5,
    )
    h0 = read_png(spec_o0["files"]["height"])[..., 0]
    h5 = read_png(spec_o5["files"]["height"])[..., 0]
    diff = float(np.mean(np.abs(h5 - h0)))
    assert diff > 0.015, f"osteoderms=0.5 should measurably alter height, got mean abs diff={diff}"
    assert float(np.quantile(h5, 0.99)) > float(np.quantile(h0, 0.99)) + 0.03

    # Validation checks
    expect(
        lambda: surfaces.generate_surface(str(root / "bad_span"), preset="reptile_scales", resolution=32, span_mm=600),
        ValueError,
        "span_mm",
    )
    expect(
        lambda: surfaces.generate_surface(str(root / "bad_scale_mm"), preset="reptile_scales", resolution=32, span_mm=40, scale_mm=50),
        ValueError,
        "scale_mm",
    )
    expect(
        lambda: surfaces.generate_surface(str(root / "bad_aspect"), preset="reptile_scales", resolution=32, aspect=5.0),
        ValueError,
        "aspect",
    )
    expect(
        lambda: surfaces.generate_surface(str(root / "bad_dir"), preset="reptile_scales", resolution=32, direction="z"),
        ValueError,
        "direction",
    )
    return spec


def test_reptile_scales_4096(surfaces, root: Path) -> None:
    out = str(root / "scales_4096")
    t0 = time.perf_counter()
    spec = surfaces.generate_surface(
        out,
        preset="reptile_scales",
        resolution=4096,
        seed=11,
        pack="orm",
    )
    elapsed = time.perf_counter() - t0
    print(f"4096x4096 reptile_scales elapsed: {elapsed:.2f}s", flush=True)

    assert spec["resolution"] == 4096
    assert spec["period"] == 4095
    assert spec["packed"] is not None and os.path.isfile(spec["packed"]["path"])

    for role in MAPS:
        img = read_png(spec["files"][role])
        assert img.shape[:2] == (4096, 4096), (role, img.shape)
        _assert_tileable(img, f"4096/{role}")
        if role == "normal":
            # OpenGL tangent-space normals: unit length and mean Z > 0.5
            n = img * 2.0 - 1.0
            norms = np.linalg.norm(n, axis=-1)
            assert float(np.mean(n[..., 2])) > 0.5, float(np.mean(n[..., 2]))
            assert float(np.max(np.abs(norms - 1.0))) < 0.05, float(np.max(np.abs(norms - 1.0)))

    orm = read_png(spec["packed"]["path"])
    assert orm.shape == (4096, 4096, 3)
    _assert_tileable(orm, "4096/orm")


def test_project_surface_to_atlas(surfaces, scale_spec: dict, root: Path) -> None:
    import blinder
    from blinder import api

    api.clear_scene()
    # Create a UV-unwrapped UV sphere with seam islands + two material slots.
    blinder.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.5, location=(0, 0, 0))
    sphere = blinder.context.active_object
    sphere.name = "ReptileSphere"
    mat_a = blinder.data.materials.new("ScaleBody")
    mat_b = blinder.data.materials.new("ScaleBelly")
    sphere.data.materials.append(mat_a)
    sphere.data.materials.append(mat_b)
    for idx, poly in enumerate(sphere.data.polygons):
        poly.material_index = 0 if poly.center.z >= 0.0 else 1

    # Add a clear margin around islands so gutter padding is exercised.
    uv_layer = sphere.data.uv_layers.active
    assert uv_layer is not None
    for loop in uv_layer.data:
        u, v = loop.uv.x, loop.uv.y
        loop.uv.x = 0.08 + u * 0.84
        loop.uv.y = 0.08 + v * 0.84

    # 1. Triplanar projection across full mesh
    atlas_tri = surfaces.project_surface_to_atlas(
        "ReptileSphere",
        str(root / "atlas_tri"),
        files=scale_spec["files"],
        resolution=256,
        projection="triplanar",
        world_scale_m=0.30,
        gutter_px=6,
        pack="orm",
    )
    assert atlas_tri["projection"] == "triplanar"
    assert atlas_tri["resolution"] == 256
    assert atlas_tri["tileable"] is False
    assert atlas_tri["stats"]["mapped_texels"] > 1000, atlas_tri["stats"]
    assert atlas_tri["gutter"]["padded_texels"] > 0, atlas_tri["gutter"]
    assert atlas_tri["packed"] is not None and os.path.isfile(atlas_tri["packed"]["path"])

    tri_maps = {role: read_png(atlas_tri["files"][role]) for role in MAPS}
    for role, img in tri_maps.items():
        assert img.shape[:2] == (256, 256), (role, img.shape)
        assert np.all(np.isfinite(img)), role

    # Non-trivial albedo & normal variation inside the projected atlas
    albedo_std = float(np.std(tri_maps["base_color"]))
    normal_vec = tri_maps["normal"] * 2.0 - 1.0
    normal_xy_std = float(np.std(normal_vec[..., :2]))
    assert albedo_std > 0.01, f"Expected non-trivial albedo variation, got std={albedo_std}"
    assert normal_xy_std > 0.03, f"Expected non-trivial normal variation, got std={normal_xy_std}"
    assert float(np.mean(normal_vec[..., 2])) > 0.5, float(np.mean(normal_vec[..., 2]))

    orm = read_png(atlas_tri["packed"]["path"])
    assert np.array_equal(orm[..., 0], tri_maps["ao"][..., 0])
    assert np.array_equal(orm[..., 1], tri_maps["roughness"][..., 0])
    assert np.array_equal(orm[..., 2], tri_maps["metallic"][..., 0])

    # 2. Material slot filtering (by index and by name)
    atlas_slot_idx = surfaces.project_surface_to_atlas(
        "ReptileSphere",
        str(root / "atlas_slot_idx"),
        surface_dir=os.path.dirname(scale_spec["files"]["base_color"]),
        resolution=128,
        projection="triplanar",
        world_scale_m=0.30,
        material_slot=0,
        gutter_px=4,
    )
    atlas_slot_name = surfaces.project_surface_to_atlas(
        "ReptileSphere",
        str(root / "atlas_slot_name"),
        surface_dir=os.path.dirname(scale_spec["files"]["base_color"]),
        resolution=128,
        projection="triplanar",
        world_scale_m=0.30,
        material_slot="ScaleBody",
        gutter_px=4,
    )
    assert 0 < atlas_slot_idx["stats"]["mapped_texels"] < (128 * 128)
    assert atlas_slot_idx["stats"]["mapped_texels"] == atlas_slot_name["stats"]["mapped_texels"]
    assert atlas_slot_idx["stats"]["face_count"] == atlas_slot_name["stats"]["face_count"]
    assert atlas_slot_idx["stats"]["face_count"] < len(sphere.data.polygons)

    # 3. UV projection mode
    atlas_uv = surfaces.project_surface_to_atlas(
        "ReptileSphere",
        str(root / "atlas_uv"),
        files=scale_spec["files"],
        resolution=128,
        projection="uv",
        world_scale_m=0.5,
        gutter_px=4,
    )
    assert atlas_uv["projection"] == "uv"
    assert atlas_uv["stats"]["mapped_texels"] > 500
    assert atlas_uv["gutter"]["padded_texels"] > 0


def test_dual_uv_wiring(scale_spec: dict, root: Path) -> None:
    import blinder
    from blinder import api

    api.clear_scene()
    mesh = blinder.data.meshes.new("DualUVQuad")
    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
    faces = [(0, 1, 2, 3)]
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    uv0 = mesh.uv_layers.new(name="UVMap")
    uv1 = mesh.uv_layers.new(name="UVDetail")
    coords = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for i, uv_xy in enumerate(coords):
        uv0.data[i].uv = uv_xy
        uv1.data[i].uv = uv_xy
    mesh.uv_layers.active = uv0
    uv0.active_render = True

    obj = blinder.data.objects.new("DualUVQuad", mesh)
    blinder.context.collection.objects.link(obj)

    mat = api.create_pbr_material(
        "DualUVMat",
        base_color_image=scale_spec["files"]["base_color"],
        normal_image=scale_spec["files"]["normal"],
        roughness_image=scale_spec["files"]["roughness"],
        uv_bindings={
            "base_color_image": "UVMap",
            "normal_image": "UVDetail",
            "roughness_image": "UVDetail",
        },
        uv_transforms={
            "UVDetail": {"scale": [8, 8, 1]},
        },
    )
    obj.data.materials.append(mat)

    glb_path = str(root / "dual_uv.glb")
    blinder.ops.export_scene.gltf(filepath=glb_path, export_format="GLB", use_selection=False)
    doc = read_glb_json(glb_path)
    assert len(doc["materials"]) == 1, doc["materials"]
    gmat = doc["materials"][0]

    base_tex = gmat["pbrMetallicRoughness"]["baseColorTexture"]
    base_xform = (base_tex.get("extensions") or {}).get("KHR_texture_transform")
    assert base_tex.get("texCoord", 0) == 0, base_tex
    assert base_xform is None or base_xform.get("scale") != [8.0, 8.0], base_tex

    norm_tex = gmat["normalTexture"]
    norm_xform = (norm_tex.get("extensions") or {}).get("KHR_texture_transform")
    assert norm_tex.get("texCoord", 0) == 1, norm_tex
    assert norm_xform is not None and norm_xform.get("scale") == [8.0, 8.0], norm_tex

    mr_tex = gmat["pbrMetallicRoughness"]["metallicRoughnessTexture"]
    mr_xform = (mr_tex.get("extensions") or {}).get("KHR_texture_transform")
    assert mr_tex.get("texCoord", 0) == 1, mr_tex
    assert mr_xform is not None and mr_xform.get("scale") == [8.0, 8.0], mr_tex

    # Also verify slot-name keying + fallback to uv_transform
    mat_slot = api.create_pbr_material(
        "SlotKeyMat",
        base_color_image=scale_spec["files"]["base_color"],
        normal_image=scale_spec["files"]["normal"],
        uv_transform={"scale": [2, 2]},
        uv_transforms={"normal_image": {"scale": [6, 6, 1]}},
    )
    obj.data.materials[0] = mat_slot
    glb_slot_path = str(root / "slot_uv.glb")
    blinder.ops.export_scene.gltf(filepath=glb_slot_path, export_format="GLB", use_selection=False)
    doc_slot = read_glb_json(glb_slot_path)
    gmat_slot = doc_slot["materials"][0]
    b_xf = gmat_slot["pbrMetallicRoughness"]["baseColorTexture"]["extensions"]["KHR_texture_transform"]
    n_xf = gmat_slot["normalTexture"]["extensions"]["KHR_texture_transform"]
    assert b_xf["scale"] == [2.0, 2.0], b_xf
    assert n_xf["scale"] == [6.0, 6.0], n_xf

    # Mismatched metallic/roughness transforms should be rejected
    expect(
        lambda: api.create_pbr_material(
            "BadSlotPair",
            metallic_image=scale_spec["files"]["metallic"],
            roughness_image=scale_spec["files"]["roughness"],
            uv_transforms={"roughness_image": {"scale": [4, 4]}},
        ),
        ValueError,
        "metallic_image and roughness_image must use the same UV transform",
    )


def run_in_blinder(root_str: str) -> None:
    from blinder import surfaces

    root = Path(root_str)
    spec = test_reptile_scales_512(surfaces, root)
    test_reptile_scales_4096(surfaces, root)
    test_project_surface_to_atlas(surfaces, spec, root)
    test_dual_uv_wiring(spec, root)


def test_mcp_roundtrip(binary: str, root: Path) -> None:
    from agent_e2e_test import McpClient

    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        surf, _ = client.tool(
            "blinder_generate_surface",
            {
                "output_dir": str(root / "mcp_scales"),
                "preset": "reptile_scales",
                "resolution": 128,
                "seed": 3,
                "overlap": 0.5,
                "osteoderms": 0.25,
                "pack": "orm",
            },
        )
        assert surf["preset"] == "reptile_scales"
        assert surf["pbr"]["height_scale"] == 1.5 / 1000.0

        # Compile a dual-UV mesh using uv_transforms in Scene IR
        scene = {
            "scene_version": 1,
            "materials": {
                "ReptileDual": {
                    "pbr": {
                        "base_color_image": surf["files"]["base_color"],
                        "normal_image": surf["files"]["normal"],
                        "roughness_image": surf["files"]["roughness"],
                        "uv_bindings": {
                            "base_color_image": "UVMap",
                            "normal_image": "UVDetail",
                            "roughness_image": "UVDetail",
                        },
                        "uv_transforms": {
                            "UVDetail": {"scale": [8, 8, 1]},
                        },
                    }
                }
            },
            "objects": [
                {
                    "name": "ScaleQuad",
                    "kind": "mesh",
                    "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2, 3]],
                    "uv_layers": [
                        {"name": "UVMap", "uvs": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]], "active": True, "active_render": True},
                        {"name": "UVDetail", "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]], "active": False, "active_render": False},
                    ],
                    "material": "ReptileDual",
                }
            ],
        }
        client.tool("blinder_compile_scene", {"spec": scene})

        # Project surface onto ScaleQuad via MCP blinder_project_surface
        proj, _ = client.tool(
            "blinder_project_surface",
            {
                "target": "ScaleQuad",
                "output_dir": str(root / "mcp_atlas"),
                "surface_dir": str(root / "mcp_scales"),
                "resolution": 128,
                "uv_layer": "UVMap",
                "projection": "triplanar",
                "world_scale_m": 0.4,
                "gutter_px": 4,
                "pack": "orm",
            },
        )
        assert proj["stats"]["mapped_texels"] > 1000, proj["stats"]
        assert proj["gutter"]["padded_texels"] > 0, proj["gutter"]
        assert os.path.isfile(proj["packed"]["path"])

        glb_path = str(root / "mcp_dual.glb")
        client.tool(
            "blinder_export_asset",
            {"filepath": glb_path, "profile": "gltf_glb", "targets": ["ScaleQuad"], "qa_enabled": False},
        )
        doc = read_glb_json(glb_path)
        gmat = doc["materials"][0]
        assert gmat["pbrMetallicRoughness"]["baseColorTexture"].get("texCoord", 0) == 0
        assert gmat["normalTexture"]["texCoord"] == 1
        assert gmat["normalTexture"]["extensions"]["KHR_texture_transform"]["scale"] == [8.0, 8.0]
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        code = (
            f"import runpy; runpy.run_path({os.path.abspath(__file__)!r})['run_in_blinder']({tmp!r})"
        )
        subprocess.run([args.blinder, "--python-exit-code", "1", "--python-expr", code], check=True, timeout=240)
        test_mcp_roundtrip(args.blinder, Path(tmp))
    print("ok")


if __name__ == "__main__":
    main()

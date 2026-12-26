#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure Python glTF/GLB runtime budgets, plus one Blender export check.

Usage:
    python3 tests/blinder/realtime_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import struct
import subprocess
import tempfile
import textwrap
import zlib
from typing import Any

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MODULES = os.path.join(REPO_ROOT, "scripts", "modules", "blinder")
MARKER = "BLINDER_REALTIME_JSON:"
KTX2_ID = bytes((0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A))


def load_realtime():
    spec = importlib.util.spec_from_file_location(
        "blinder_realtime_under_test",
        os.path.join(MODULES, "realtime.py"),
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load realtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RT = load_realtime()


def codes(report: dict[str, Any], bucket: str) -> list[str]:
    return [item["code"] for item in report[bucket]]


def assert_json(report: dict[str, Any]) -> None:
    json.dumps(report, allow_nan=False)

    def walk(value: Any) -> None:
        if isinstance(value, float):
            raise AssertionError(f"float in report: {value!r}")
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(report)
    assert report["schema"] == "blinder.realtime.v1"
    assert report["measurement"]["resident_bytes"] == "tight_texel_estimate_or_unavailable"
    assert report["measurement"]["encoded_bytes"] == "exact_or_unavailable"
    assert report["limits"]["rgb_expanded_to_rgba"] is False


def pack_glb(doc: dict[str, Any], blob: bytes = b"") -> bytes:
    payload = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    body = struct.pack("<II", len(payload), 0x4E4F534A) + payload
    if blob:
        padded = blob + b"\x00" * ((4 - len(blob) % 4) % 4)
        body += struct.pack("<II", len(padded), 0x004E4942) + padded
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


class Builder:
    def __init__(self) -> None:
        self.blob = bytearray()
        self.views: list[dict[str, Any]] = []
        self.accessors: list[dict[str, Any]] = []
        self.meshes: list[dict[str, Any]] = []
        self.nodes: list[dict[str, Any]] = []
        self.scenes: list[dict[str, Any]] = [{"nodes": [0]}]
        self.scene: int | None = 0
        self.images: list[dict[str, Any]] = []
        self.textures: list[dict[str, Any]] = []
        self.materials: list[dict[str, Any]] = []
        self.skins: list[dict[str, Any]] = []
        self.used: list[str] = []
        self.required: list[str] = []

    def add_view(self, data: bytes, *, stride: int | None = None, extra: dict[str, Any] | None = None) -> int:
        while len(self.blob) % 4:
            self.blob.append(0)
        offset = len(self.blob)
        self.blob.extend(data)
        view: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if stride is not None:
            view["byteStride"] = stride
        if extra:
            view.update(extra)
        self.views.append(view)
        return len(self.views) - 1

    def add_accessor(self, view: int | None, count: int, type_name: str, component: int, **extra: Any) -> int:
        accessor: dict[str, Any] = {"count": count, "type": type_name, "componentType": component}
        if view is not None:
            accessor["bufferView"] = view
        accessor.update(extra)
        self.accessors.append(accessor)
        return len(self.accessors) - 1

    def add_mesh(self, positions: list[tuple[float, float, float]], indices: list[int], *, mode: int | None = None, material: int | None = None, joints: bool = False) -> int:
        pos = struct.pack("<" + "f" * (len(positions) * 3), *[coord for point in positions for coord in point])
        idx = struct.pack("<" + "H" * len(indices), *indices)
        position_accessor = self.add_accessor(self.add_view(pos), len(positions), "VEC3", 5126)
        index_accessor = self.add_accessor(self.add_view(idx), len(indices), "SCALAR", 5123)
        primitive: dict[str, Any] = {"attributes": {"POSITION": position_accessor}, "indices": index_accessor}
        if mode is not None:
            primitive["mode"] = mode
        if material is not None:
            primitive["material"] = material
        if joints:
            joint_bytes = struct.pack("<" + "BBBB" * len(positions), *([0, 0, 0, 0] * len(positions)))
            joint_accessor = self.add_accessor(self.add_view(joint_bytes), len(positions), "VEC4", 5121)
            primitive["attributes"]["JOINTS_0"] = joint_accessor
            weights = self.add_view(bytes([255, 0, 0, 0]) * len(positions))
            primitive["attributes"]["WEIGHTS_0"] = self.add_accessor(
                weights, len(positions), "VEC4", 5121, normalized=True)
        self.meshes.append({"primitives": [primitive]})
        return len(self.meshes) - 1

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"asset": {"version": "2.0"}, "nodes": self.nodes, "scenes": self.scenes}
        if self.scene is not None:
            doc["scene"] = self.scene
        if self.meshes:
            doc["meshes"] = self.meshes
        if self.views:
            doc["buffers"] = [{"byteLength": len(self.blob)}]
            doc["bufferViews"] = self.views
        if self.accessors:
            doc["accessors"] = self.accessors
        if self.images:
            doc["images"] = self.images
        if self.textures:
            doc["textures"] = self.textures
        if self.materials:
            doc["materials"] = self.materials
        if self.skins:
            doc["skins"] = self.skins
        if self.used:
            doc["extensionsUsed"] = self.used
        if self.required:
            doc["extensionsRequired"] = self.required
        return doc

    def glb(self) -> bytes:
        return pack_glb(self.document(), bytes(self.blob))


def write_glb(directory: str, name: str, builder: Builder) -> str:
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(builder.glb())
    return path


def png(width: int, height: int, color_type: int, *, bit_depth: int = 8, trns: bool = False, srgb: bool = False) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    body = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0))]
    if srgb:
        body.append(chunk(b"sRGB", b"\x00"))
    if trns and color_type == 2:
        body.append(chunk(b"tRNS", b"\x00\x01\x00\x02\x00\x03"))
    body.append(chunk(b"IEND", b""))
    return b"".join(body)


def jpeg(width: int, height: int, components: int = 3) -> bytes:
    payload = bytes([8]) + struct.pack(">HHB", height, width, components)
    payload += b"".join(bytes((index + 1, 0x11, 0)) for index in range(components))
    return b"\xff\xd8" + b"\xff\xc0" + struct.pack(">H", len(payload) + 2) + payload + b"\xff\xd9"


def ktx2(vk_format: int, width: int, height: int, *, level_count: int = 1, faces: int = 1, layers: int = 0) -> bytes:
    return KTX2_ID + struct.pack("<13I2Q", vk_format, 1, width, height, 0, layers, faces, level_count, 0, 0, 0, 0, 0, 0, 0)


TRI = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def test_scene_instances_and_modes(tmp: str) -> None:
    built = Builder()
    built.add_mesh(TRI, [0, 1, 2])
    built.add_mesh(TRI, [0, 1, 2, 0, 1, 2])
    built.add_mesh(TRI + [(1.0, 1.0, 0.0)], [0, 1, 2, 3], mode=6)
    built.add_mesh([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)], [0, 1, 2, 3], mode=1)
    built.nodes = [
        {"mesh": 0},
        {"mesh": 0},
        {"mesh": 1},
        {"children": [0]},
        {"mesh": 2},
        {"mesh": 3},
        {"mesh": 1, "children": [6]},
    ]
    built.scenes = [{"nodes": [3, 1]}, {"nodes": [2]}, {"nodes": [4, 5]}]
    built.scene = 0
    path = write_glb(tmp, "scene.glb", built)
    report = RT.analyze(path)
    assert_json(report)
    assert report["scene"]["source"] == "asset"
    assert report["scene"]["index"] == 0
    assert report["scene"]["mesh_nodes"] == 2
    assert report["scene"]["instance_count"] == 2
    assert report["geometry"]["triangles"] == 2
    assert report["geometry"]["visible_triangles"] == 2
    assert report["geometry"]["draws"] == 2
    assert report["geometry"]["by_mode"]["TRIANGLES"]["draws"] == 2
    assert report["ok"] is True

    other = RT.analyze(path, scene=1)
    assert other["geometry"]["triangles"] == 2
    assert other["scene"]["source"] == "argument"
    fan = RT.analyze(path, scene=2)
    assert fan["geometry"]["by_mode"]["TRIANGLE_FAN"]["triangles"] == 2
    assert fan["geometry"]["by_mode"]["LINES"]["lines"] == 2
    assert fan["geometry"]["by_mode"]["LINES"]["triangles"] == 0
    assert fan["geometry"]["by_mode"]["LINES"]["visible_triangles"] == 0
    assert fan["geometry"]["triangles"] == 2

    built.scene = None
    omitted = write_glb(tmp, "omitted.glb", built)
    defaulted = RT.analyze(omitted)
    assert defaulted["scene"]["source"] == "default"
    assert "active_scene_unspecified" in codes(defaulted, "missing")
    assert defaulted["geometry"]["triangles"] == 2
    assert defaulted["ok"] is True

    try:
        RT.analyze(path, scene=9)
    except ValueError as exc:
        assert "outside" in str(exc)
    else:
        raise AssertionError("out-of-range scene did not raise")


def test_degenerates_strip_and_sparse(tmp: str) -> None:
    built = Builder()
    built.add_mesh([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)], [0, 1, 2])
    built.add_mesh(TRI, [0, 1, 2, 2], mode=5)
    built.nodes = [{"mesh": 0}, {"mesh": 1}]
    built.scenes = [{"nodes": [0]}, {"nodes": [1]}]
    flat = RT.analyze(write_glb(tmp, "flat.glb", built), scene=0)
    assert flat["geometry"]["triangles"] == 1
    assert flat["geometry"]["visible_triangles"] == 0
    strip = RT.analyze(write_glb(tmp, "flat.glb", built), scene=1)
    assert strip["geometry"]["by_mode"]["TRIANGLE_STRIP"]["triangles"] == 2
    assert strip["geometry"]["visible_triangles"] == 1

    sparse = Builder()
    base = struct.pack("<9f", *([0.0] * 9))
    indices = struct.pack("<2H", 1, 2)
    values = struct.pack("<6f", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    tri = struct.pack("<3H", 0, 1, 2)
    value_view = sparse.add_view(values)
    sparse.add_accessor(sparse.add_view(base), 3, "VEC3", 5126, sparse={
        "count": 2,
        "indices": {"bufferView": sparse.add_view(indices), "componentType": 5123},
        "values": {"bufferView": value_view},
    })
    # The accessor above was appended after views were created in the call. Rebuild explicitly.
    sparse = Builder()
    base_view = sparse.add_view(base)
    index_view = sparse.add_view(indices)
    value_view = sparse.add_view(values)
    tri_view = sparse.add_view(tri)
    position = sparse.add_accessor(
        base_view,
        3,
        "VEC3",
        5126,
        sparse={
            "count": 2,
            "indices": {"bufferView": index_view, "componentType": 5123},
            "values": {"bufferView": value_view},
        },
    )
    element = sparse.add_accessor(tri_view, 3, "SCALAR", 5123)
    sparse.meshes = [{"primitives": [{"attributes": {"POSITION": position}, "indices": element}]}]
    sparse.nodes = [{"mesh": 0}]
    sparse.scenes = [{"nodes": [0]}]
    report = RT.analyze(write_glb(tmp, "sparse.glb", sparse))
    assert report["errors"] == [], report["errors"]
    assert report["geometry"]["triangles"] == 1
    assert report["geometry"]["visible_triangles"] == 1
    offset = sparse.views[index_view]["byteOffset"]
    struct.pack_into("<2H", sparse.blob, offset, 1, 1)
    invalid = RT.analyze(write_glb(tmp, "duplicate.glb", sparse))
    assert "sparse" in codes(invalid, "errors")

    stride = Builder()
    blob = b"".join(struct.pack("<4f", *point, 1.0) for point in TRI)
    view = stride.add_view(blob, stride=16)
    stride.add_accessor(view, 3, "VEC3", 5126)
    elements = stride.add_accessor(stride.add_view(struct.pack("<3H", 0, 1, 2)), 3, "SCALAR", 5123)
    stride.meshes = [{"primitives": [{"attributes": {"POSITION": 0}, "indices": elements}]}]
    stride.nodes = [{"mesh": 0}]
    report = RT.analyze(write_glb(tmp, "stride.glb", stride))
    assert report["geometry"]["visible_triangles"] == 1, report["errors"]


def test_instancing_and_joints(tmp: str) -> None:
    built = Builder()
    built.add_mesh(TRI, [0, 1, 2])
    translations = struct.pack("<12f", *([0.0, 0.0, 0.0] * 4))
    scales = struct.pack("<15f", *([1.0, 1.0, 1.0] * 5))
    trans = built.add_accessor(built.add_view(translations), 4, "VEC3", 5126)
    scale = built.add_accessor(built.add_view(scales), 5, "VEC3", 5126)
    built.nodes = [
        {"mesh": 0, "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": trans}}}},
        {"mesh": 0, "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": trans, "SCALE": scale}}}},
    ]
    built.scenes = [{"nodes": [0]}, {"nodes": [1]}]
    built.used = ["EXT_mesh_gpu_instancing"]
    path = write_glb(tmp, "gpu.glb", built)
    instanced = RT.analyze(path, scene=0)
    assert instanced["scene"]["instance_count"] == 4
    assert instanced["scene"]["mesh_nodes"] == 1
    assert instanced["geometry"]["draws"] == 1
    assert instanced["geometry"]["triangles"] == 4
    assert instanced["geometry"]["by_mode"]["TRIANGLES"]["instances"] == 4
    assert instanced["instancing"]["nodes"] == 1
    assert instanced["instancing"]["gpu_instances"] == 4
    assert instanced["ok"] is True

    mismatched = RT.analyze(path, scene=1)
    assert mismatched["geometry"]["triangles"] is None
    assert mismatched["scene"]["instance_count"] is None
    assert "instance_count_mismatch" in codes(mismatched, "errors")
    assert mismatched["instancing"]["mismatches"][0]["counts"]["SCALE"] == 5
    assert mismatched["ok"] is False

    hidden = Builder()
    hidden.add_mesh(TRI, [0, 1, 2])
    hidden.nodes = [{"mesh": 0, "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": 0}}}}]
    hidden.used = []
    hidden.accessors.append({"bufferView": 0, "count": 4, "type": "VEC3", "componentType": 5126})
    quiet = RT.analyze(write_glb(tmp, "undeclared.glb", hidden))
    assert quiet["geometry"]["triangles"] == 1
    assert "extension_undeclared" in codes(quiet, "errors")

    skinned = Builder()
    skinned.add_mesh(TRI, [0, 1, 2], joints=True)
    inverse = skinned.add_accessor(skinned.add_view(b"\x00" * (3 * 64)), 3, "MAT4", 5126)
    skinned.skins = [{"joints": [0, 1, 2], "inverseBindMatrices": inverse}]
    skinned.nodes = [{"name": "a"}, {"name": "b"}, {"name": "c"}, {"mesh": 0, "skin": 0, "children": [0, 1, 2]}]
    skinned.scenes = [{"nodes": [3]}]
    report = RT.analyze(write_glb(tmp, "skin.glb", skinned))
    assert report["errors"] == [], report["errors"]
    assert report["joints"]["skins"] == 1
    assert report["joints"]["unique_joints"] == 3
    assert report["joints"]["max_per_skin"] == 3
    assert report["joints"]["max_influence_slots"] == 4
    assert report["joints"]["max_influences"] == 1
    assert report["joints"]["per_skin"][0]["inverse_bind_matrices"] == 3
    attrs = skinned.meshes[0]["primitives"][0]["attributes"]
    attrs["JOINTS_1"] = skinned.add_accessor(skinned.add_view(bytes([1, 2, 0, 0])*3), 3, "VEC4", 5121)
    for key, weights in (("WEIGHTS_0", [127, 0, 0, 0]), ("WEIGHTS_1", [64, 64, 0, 0])):
        attrs[key] = skinned.add_accessor(skinned.add_view(bytes(weights)*3), 3, "VEC4", 5121, normalized=True)
    multi = RT.analyze(write_glb(tmp, "multi.glb", skinned), budgets={"max_influences": 2})
    assert multi["joints"]["max_influence_slots"] == 8 and multi["joints"]["max_influences"] == 3
    assert codes(multi, "budget_errors") == ["over_budget"]
    del attrs["WEIGHTS_1"]
    mismatch = RT.analyze(write_glb(tmp, "missing-weights.glb", skinned), budgets={"max_influences": 4})
    assert "skin_attributes" in codes(mismatch, "errors")
    assert "missing_metric" in codes(mismatch, "budget_errors")
    short = Builder()
    short.add_mesh(TRI, [0, 1, 2], joints=True)
    bad = short.add_accessor(None, 1, "MAT4", 5126)
    short.skins = [{"joints": [0, 0], "inverseBindMatrices": bad}]
    short.nodes = [{"mesh": 0, "skin": 0}]
    short.scenes = [{"nodes": [0]}]
    broken = RT.analyze(write_glb(tmp, "skin-bad.glb", short))
    assert "duplicate_joints" in codes(broken, "errors")
    assert "inverse_bind_count" in codes(broken, "errors")
    assert broken["ok"] is False


def test_textures_and_budgets(tmp: str) -> None:
    rgba = png(2, 2, 6)
    rgb = png(1, 1, 2)
    keyed = png(1, 1, 2, trns=True)
    srgb = png(1, 1, 6, srgb=True)
    indexed = png(1, 1, 3)
    jpeg_bytes = jpeg(3, 5)
    ktx = ktx2(37, 1, 1, level_count=1)
    basis = ktx2(0, 8, 8, level_count=1)
    bc7 = ktx2(145, 4, 4, level_count=1)
    pyramid = ktx2(37, 4, 4, level_count=0)

    def image_mesh(payload: bytes, mime: str, *, name: str, extensions: dict[str, Any] | None = None, used: list[str] | None = None) -> str:
        built = Builder()
        built.add_mesh(TRI, [0, 1, 2], material=0)
        view = built.add_view(payload)
        image: dict[str, Any] = {"bufferView": view, "mimeType": mime}
        built.images = [image]
        texture: dict[str, Any] = {"source": 0}
        if extensions:
            texture["extensions"] = extensions
        built.textures = [texture]
        built.materials = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
        built.nodes = [{"mesh": 0}]
        built.used = used or []
        return write_glb(tmp, name, built)

    rgba_report = RT.analyze(image_mesh(rgba, "image/png", name="rgba.glb"))
    image = rgba_report["textures"]["images"][0]
    assert image["pixel_format"] == "R8G8B8A8_UNORM"
    assert image["pixel_format_explicit"] is True
    assert image["encoded_bytes"] == len(rgba)
    assert image["resident_base_bytes"] == 16
    assert image["resident_mip_bytes"] == 20
    assert image["mips_generated"] is True
    assert image["resident_estimate"] is True
    assert rgba_report["textures"]["resident_bytes"] == 20
    assert rgba_report["textures"]["resident_estimate"] is True
    assert rgba_report["textures"]["encoded_bytes"] == len(rgba)
    base_only = RT.analyze(image_mesh(rgba, "image/png", name="rgba.glb"), generate_mips=False)
    assert base_only["textures"]["resident_bytes"] == 16
    assert base_only["textures"]["images"][0]["mips_generated"] is False

    rgb_report = RT.analyze(image_mesh(rgb, "image/png", name="rgb.glb"))
    assert rgb_report["textures"]["resident_bytes"] == 3
    keyed_report = RT.analyze(image_mesh(keyed, "image/png", name="keyed.glb"))
    assert keyed_report["textures"]["images"][0]["pixel_format"] == "R8G8B8A8_UNORM"
    assert keyed_report["textures"]["resident_bytes"] == 4
    srgb_report = RT.analyze(image_mesh(srgb, "image/png", name="srgb.glb"))
    assert srgb_report["textures"]["images"][0]["pixel_format"] == "R8G8B8A8_SRGB"

    indexed_report = RT.analyze(image_mesh(indexed, "image/png", name="indexed.glb"))
    assert indexed_report["textures"]["resident_bytes"] is None
    assert "indexed_pixel_format" in codes(indexed_report, "missing")
    assert indexed_report["textures"]["encoded_bytes"] == len(indexed)
    assert indexed_report["ok"] is True

    jpeg_report = RT.analyze(image_mesh(jpeg_bytes, "image/jpeg", name="jpeg.glb"))
    assert jpeg_report["textures"]["images"][0]["width"] == 3
    assert jpeg_report["textures"]["images"][0]["height"] == 5
    assert jpeg_report["textures"]["resident_bytes"] is None
    assert jpeg_report["textures"]["encoded_bytes"] == len(jpeg_bytes)
    assert "pixel_format_not_explicit" in codes(jpeg_report, "missing")

    bc7_report = RT.analyze(image_mesh(bc7, "image/ktx2", name="bc7.glb"))
    assert bc7_report["textures"]["images"][0]["pixel_format"] == "BC7_UNORM_BLOCK"
    assert bc7_report["textures"]["resident_bytes"] == 16
    assert bc7_report["textures"]["images"][0]["mips_generated"] is False
    level0 = RT.analyze(image_mesh(pyramid, "image/ktx2", name="mips.glb"))
    assert level0["textures"]["images"][0]["resident_base_bytes"] == 64
    assert level0["textures"]["resident_bytes"] == 84
    assert level0["textures"]["images"][0]["mips_generated"] is True

    both = Builder()
    both.add_mesh(TRI, [0, 1, 2], material=0)
    png_view = both.add_view(rgba)
    ktx_view = both.add_view(ktx)
    both.images = [
        {"bufferView": png_view, "mimeType": "image/png"},
        {"bufferView": ktx_view, "mimeType": "image/ktx2"},
    ]
    both.textures = [{"source": 0, "extensions": {"KHR_texture_basisu": {"source": 1}}}]
    both.materials = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
    both.nodes = [{"mesh": 0}]
    both.used = ["KHR_texture_basisu"]
    selected = RT.analyze(write_glb(tmp, "basisu.glb", both))
    assert selected["errors"] == [], selected["errors"]
    assert selected["textures"]["encoded_bytes"] == len(ktx)
    assert selected["textures"]["resident_bytes"] == 4
    assert selected["textures"]["fallback_resident_bytes"] == 20
    assert selected["textures"]["fallback_resident_estimate"] is True
    assert selected["textures"]["images_used"] == 1

    both.used = []
    ignored = RT.analyze(write_glb(tmp, "basisu-undeclared.glb", both))
    assert ignored["textures"]["resident_bytes"] == 20
    assert "extension_undeclared" in codes(ignored, "errors")

    basis_file = image_mesh(
        basis,
        "image/ktx2",
        name="basis.glb",
        extensions={"KHR_texture_basisu": {"source": 0}},
        used=["KHR_texture_basisu"],
    )
    # The helper's extension source points at image 0, which is the only image.
    basis_report = RT.analyze(basis_file)
    assert basis_report["textures"]["images"][0]["width"] == 8
    assert basis_report["textures"]["resident_bytes"] is None
    assert basis_report["textures"]["encoded_bytes"] == len(basis)
    assert "pixel_format_not_explicit" in codes(basis_report, "missing")

    over = RT.analyze(image_mesh(rgba, "image/png", name="rgba.glb"), budgets={"max_triangles": 0, "max_resident_bytes": 16})
    triangle_error = next(item for item in over["budget_errors"] if item["metric"] == "max_triangles")
    resident_error = next(item for item in over["budget_errors"] if item["metric"] == "max_resident_bytes")
    assert triangle_error["code"] == "over_budget" and triangle_error["estimate"] is False and triangle_error["actual"] == 1
    assert resident_error["code"] == "over_budget" and resident_error["estimate"] is True and resident_error["actual"] == 20
    assert over["ok"] is False
    under = RT.analyze(image_mesh(rgba, "image/png", name="rgba.glb"), budgets={"max_resident_bytes": 20, "max_triangles": 1})
    assert under["ok"] is True and under["budget_errors"] == []
    unknown = RT.analyze(image_mesh(rgba, "image/png", name="rgba.glb"), budgets={"max_polys": 1, "max_file_bytes": 10**9})
    assert "unknown_budget" in codes(unknown, "budget_errors")
    assert unknown["ok"] is False
    missing_budget = RT.analyze(basis_file, budgets={"max_resident_bytes": 100})
    assert "missing_metric" in codes(missing_budget, "budget_errors")

    external = Builder()
    external.add_mesh(TRI, [0, 1, 2], material=0)
    external.images = [{"uri": "missing.png", "mimeType": "image/png"}]
    external.textures = [{"source": 0}]
    external.materials = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
    external.nodes = [{"mesh": 0}]
    gltf_path = os.path.join(tmp, "ext.gltf")
    with open(gltf_path, "w", encoding="utf-8") as handle:
        json.dump(external.document(), handle)
    missing = RT.analyze(gltf_path)
    assert "external_unavailable" in codes(missing, "missing")
    assert missing["textures"]["encoded_bytes"] is None
    assert missing["geometry"]["triangles"] == 1
    assert RT.analyze(gltf_path, budgets={"max_encoded_bytes": 10})["ok"] is False
    with open(os.path.join(tmp, "missing.png"), "wb") as handle:
        handle.write(rgb)
    present = RT.analyze(gltf_path)
    assert present["textures"]["encoded_bytes"] == len(rgb)
    assert present["textures"]["resident_bytes"] == 3

    data_png = png(1, 1, 6)
    uri = "data:image/png;base64," + base64.b64encode(data_png).decode("ascii")
    data_doc = Builder()
    data_doc.add_mesh(TRI, [0, 1, 2], material=0)
    data_doc.images = [{"uri": uri}]
    data_doc.textures = [{"source": 0}]
    data_doc.materials = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
    data_doc.nodes = [{"mesh": 0}]
    data_path = os.path.join(tmp, "data.gltf")
    with open(data_path, "w", encoding="utf-8") as handle:
        json.dump(data_doc.document(), handle)
    data_report = RT.analyze(data_path)
    assert data_report["textures"]["encoded_bytes"] == len(data_png)
    assert data_report["textures"]["images"][0]["uri"] == "data:"
    assert data_report["textures"]["resident_bytes"] == 4


def test_compressed_geometry_and_rejects(tmp: str) -> None:
    draco = Builder()
    draco.accessors = [
        {"count": 3, "type": "VEC3", "componentType": 5126},
        {"count": 3, "type": "SCALAR", "componentType": 5123},
    ]
    draco.meshes = [{
        "primitives": [{
            "attributes": {"POSITION": 0},
            "indices": 1,
            "extensions": {"KHR_draco_mesh_compression": {"bufferView": 0, "attributes": {"POSITION": 0}}},
        }]
    }]
    draco.nodes = [{"mesh": 0}]
    draco.used = ["KHR_draco_mesh_compression"]
    report = RT.analyze(write_glb(tmp, "draco.glb", draco))
    assert report["geometry"]["triangles"] == 1
    assert report["geometry"]["visible_triangles"] is None
    assert "compressed_geometry" in codes(report, "missing")
    assert report["ok"] is True

    meshopt = Builder()
    view = meshopt.add_view(b"\xff" * 12, extra={"extensions": {"EXT_meshopt_compression": {
        "buffer": 0, "byteOffset": 0, "byteLength": 12, "mode": "TRIANGLES", "count": 6,
    }}})
    meshopt.add_accessor(view, 6, "SCALAR", 5123)
    pos = meshopt.add_accessor(meshopt.add_view(struct.pack("<9f", *([0.0] * 9))), 3, "VEC3", 5126)
    meshopt.meshes = [{"primitives": [{"attributes": {"POSITION": pos}, "indices": 0}]}]
    meshopt.nodes = [{"mesh": 0}]
    meshopt.used = ["EXT_meshopt_compression"]
    compressed = RT.analyze(write_glb(tmp, "meshopt.glb", meshopt))
    assert compressed["geometry"]["triangles"] == 2
    assert compressed["geometry"]["visible_triangles"] is None
    assert "primitive_restart_index" not in codes(compressed, "errors")
    assert "compressed_geometry" in codes(compressed, "missing")
    extension = meshopt.views[view]["extensions"]
    extension["KHR_meshopt_compression"] = extension.pop("EXT_meshopt_compression")
    meshopt.used = ["KHR_meshopt_compression"]
    compressed = RT.analyze(write_glb(tmp, "meshopt-khr.glb", meshopt))
    assert compressed["geometry"]["visible_triangles"] is None
    assert "compressed_geometry" in codes(compressed, "missing")

    cycle = Builder()
    cycle.add_mesh(TRI, [0, 1, 2])
    cycle.nodes = [{"mesh": 0, "children": [0]}]
    cycle.scenes = [{"nodes": [0]}]
    cycled = RT.analyze(write_glb(tmp, "cycle.glb", cycle))
    assert cycled["geometry"]["triangles"] == 1
    assert "cycle" in codes(cycled, "errors")

    empty = os.path.join(tmp, "empty.gltf")
    with open(empty, "w", encoding="utf-8") as handle:
        json.dump({"asset": {"version": "2.0"}}, handle)
    quiet = RT.analyze(empty)
    assert quiet["geometry"]["triangles"] == 0
    assert "no_scene" in codes(quiet, "missing")
    old = os.path.join(tmp, "v1.gltf")
    with open(old, "w", encoding="utf-8") as handle:
        json.dump({"asset": {"version": "1.0"}}, handle)
    rejected = RT.analyze(old)
    assert rejected["ok"] is False
    assert rejected["geometry"]["triangles"] is None
    assert "unsupported_version" in codes(rejected, "errors")

    try:
        RT.analyze(os.path.join(tmp, "absent.glb"))
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("missing file did not raise")
    bad = os.path.join(tmp, "nope.bin")
    with open(bad, "wb") as handle:
        handle.write(b"not gltf")
    try:
        RT.analyze(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("non-glTF did not raise")


def test_blender_export(blinder_bin: str, tmp: str) -> None:
    fixture = Builder()
    fixture.add_mesh(TRI, [0, 1, 2])
    fixture.nodes = [{"mesh": 0}]
    fixture_path = write_glb(tmp, "fixture.glb", fixture)
    out = os.path.join(tmp, "cube.glb")
    script = os.path.join(tmp, "analyze.py")
    source = f"""
        import json
        import os
        import blinder
        from blinder import realtime
        from blinder.export import export_asset

        blinder.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 0))
        obj = blinder.context.active_object
        export_asset({out!r}, profile="gltf_glb", targets=[obj], qa_enabled=False)
        cube = realtime.analyze({out!r})
        fixture = realtime.analyze({fixture_path!r}, budgets={{"max_triangles": 1}})
        draco_path = os.path.join({tmp!r}, "cube_draco.glb")
        export_asset(draco_path, profile="gltf_draco", targets=[obj], qa_enabled=False)
        draco = realtime.analyze(draco_path)
        print({MARKER!r} + json.dumps({{
            "schema": cube["schema"],
            "triangles": cube["geometry"]["triangles"],
            "visible": cube["geometry"]["visible_triangles"],
            "draws": cube["geometry"]["draws"],
            "modes": sorted(cube["geometry"]["by_mode"]),
            "mesh_nodes": cube["scene"]["mesh_nodes"],
            "fixture_triangles": fixture["geometry"]["triangles"],
            "fixture_ok": fixture["ok"],
            "resident_note": cube["measurement"]["resident_bytes"],
            "draco_visible": draco["geometry"]["visible_triangles"],
            "draco_undecoded": "KHR_draco_mesh_compression" in draco["limits"]["undecoded"],
        }}))
    """
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(textwrap.dedent(source).lstrip("\n"))
    proc = subprocess.run([blinder_bin, "--python", script], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"blinder script failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    found = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
    if found is None:
        raise AssertionError(f"missing marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    assert found["schema"] == "blinder.realtime.v1"
    assert found["triangles"] == 12, found
    assert found["visible"] == 12, found
    assert found["draws"] == 1, found
    assert found["modes"] == ["TRIANGLES"], found
    assert found["mesh_nodes"] == 1, found
    assert found["fixture_triangles"] == 1 and found["fixture_ok"] is True
    assert found["resident_note"] == "tight_texel_estimate_or_unavailable"
    assert found["draco_visible"] == 12, found
    assert found["draco_undecoded"] is False, found


def main() -> None:
    parser = argparse.ArgumentParser(description="Run glTF runtime budget checks.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        raise SystemExit(f"blinder binary not found: {args.blinder_bin}")
    tmp = tempfile.mkdtemp(prefix="blinder_realtime_")
    try:
        test_scene_instances_and_modes(tmp)
        test_degenerates_strip_and_sparse(tmp)
        test_instancing_and_joints(tmp)
        test_textures_and_budgets(tmp)
        test_compressed_geometry_and_rejects(tmp)
        print("[PASS] realtime pure python")
        test_blender_export(args.blinder_bin, tmp)
        print("[PASS] realtime_test")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

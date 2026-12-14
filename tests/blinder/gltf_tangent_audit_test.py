#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tangent precision, local repair, and the binary glTF geometry audit."""

import argparse
import json
import math
import struct
import subprocess
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from gltf_basisu_test import parse_glb
from reference_project_test import png


LEGACY_COUNTS = {"cube": 24, "sphere": 559, "monkey": 1066}

BUILD = r"""
import os
import blinder

OUT = __OUT__
NORMAL = __PNG__

def export(label, build, **kwargs):
    blinder.clear_scene()
    build()
    path = os.path.join(OUT, label + ".glb")
    blinder.ops.export_scene.gltf(
        filepath=path,
        export_format="GLB",
        export_apply=True,
        export_yup=True,
        export_normals=True,
        export_tangents=True,
        export_texcoords=True,
        export_materials="EXPORT",
        **kwargs,
    )
    return path

def cube():
    blinder.create_cube("Cube", size=2.0, calc_uvs=True)
    blinder.create_pbr_material("MatCube", base_color=(0.8, 0.2, 0.1, 1.0), roughness=0.4, replace=True)
    blinder.assign_material(blinder.get_object("Cube"), "MatCube")

def sphere():
    obj = blinder.create_uv_sphere("Sphere", radius=1.0, segments=32, rings=16, calc_uvs=True)
    blinder.shade_smooth(obj, smooth=True)
    blinder.create_pbr_material("MatSphere", base_color=(0.2, 0.6, 0.8, 1.0), roughness=0.3, replace=True)
    blinder.assign_material(obj, "MatSphere")

def monkey():
    blinder.ops.mesh.primitive_monkey_add()
    obj = blinder.context.active_object
    obj.name = "Monkey"
    blinder.ops.object.mode_set(mode="EDIT")
    blinder.ops.uv.smart_project()
    blinder.ops.object.mode_set(mode="OBJECT")
    blinder.shade_smooth(obj, smooth=True)
    blinder.create_pbr_material("MatMonkey", base_color=(0.7, 0.7, 0.2, 1.0), roughness=0.5, replace=True)
    blinder.assign_material(obj, "MatMonkey")

def game_monkey():
    blinder.clear_scene()
    blinder.ops.mesh.primitive_monkey_add()
    obj = blinder.context.active_object
    obj.name = "Monkey"
    blinder.ops.object.mode_set(mode="EDIT")
    blinder.ops.uv.smart_project()
    blinder.ops.object.mode_set(mode="OBJECT")
    blinder.shade_smooth(obj, smooth=True)
    red = blinder.create_pbr_material(
        "Red", base_color=(0.8, 0.15, 0.1, 1.0), roughness=0.45, normal_image=NORMAL, replace=True,
    )
    blue = blinder.create_pbr_material(
        "Blue", base_color=(0.1, 0.25, 0.8, 1.0), roughness=0.35, normal_image=NORMAL, replace=True,
    )
    mesh = obj.data
    mesh.materials.clear()
    blinder.assign_material(obj, red, slot=0)
    blinder.assign_material(obj, blue, slot=1)
    half = len(mesh.polygons) // 2
    for poly in mesh.polygons:
        poly.material_index = 0 if poly.index < half else 1

precise = {
    "export_normal_tangent_rounding": -1,
    "export_orthogonalize_tangents": True,
    "export_repair_degenerate_tangents": True,
}
paths = {}
for name, fn in (("cube", cube), ("sphere", sphere), ("monkey", monkey)):
    paths[name + "-legacy"] = export(name + "-legacy", fn)
    paths[name + "-precise"] = export(name + "-precise", fn, **precise)
game_monkey()
result = paths
"""


def call(client, name, arguments=None):
    payload, _content = client.tool(name, arguments or {})
    return payload


def position_counts(path):
    doc, _blob = parse_glb(Path(path))
    rows = []
    for mesh_index, mesh in enumerate(doc.get("meshes", [])):
        for primitive_index, primitive in enumerate(mesh.get("primitives", [])):
            attributes = primitive.get("attributes", {})
            position = doc["accessors"][attributes["POSITION"]]["count"] if "POSITION" in attributes else None
            tangent = doc["accessors"][attributes["TANGENT"]]["count"] if "TANGENT" in attributes else None
            rows.append({
                "mesh": mesh_index,
                "primitive": primitive_index,
                "position": position,
                "tangent": tangent,
            })
    return rows


def attribute_vectors(path, mesh_index, primitive_index, name):
    doc, blob = parse_glb(Path(path))
    primitive = doc["meshes"][mesh_index]["primitives"][primitive_index]
    accessor = doc["accessors"][primitive["attributes"][name]]
    view = doc["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    width = {"VEC2": 2, "VEC3": 3, "VEC4": 4}[accessor["type"]]
    if accessor["componentType"] != 5126:
        raise AssertionError(accessor)
    stride = view.get("byteStride", width * 4)
    rows = []
    for index in range(accessor["count"]):
        rows.append(struct.unpack_from("<" + "f" * width, blob, start + index * stride))
    return rows


def pack_glb(doc, blob):
    payload = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    blob = bytes(blob)
    if len(blob) % 4:
        blob += b"\x00" * (4 - len(blob) % 4)
    total = 12 + 8 + len(payload) + 8 + len(blob)
    out = bytearray()
    out += struct.pack("<4sII", b"glTF", 2, total)
    out += struct.pack("<I4s", len(payload), b"JSON")
    out += payload
    out += struct.pack("<I4s", len(blob), b"BIN\x00")
    out += blob
    return bytes(out)


def accessor(blob, values, kind):
    width = {"VEC2": 2, "VEC3": 3, "VEC4": 4, "SCALAR": 1}[kind]
    component = 5123 if kind == "SCALAR" else 5126
    if kind == "SCALAR":
        payload = struct.pack("<" + "H" * len(values), *values)
    else:
        flat = [value for row in values for value in row]
        payload = struct.pack("<" + "f" * len(flat), *flat)
    view = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(payload)}
    if kind == "SCALAR":
        view["target"] = 34963
    else:
        view["target"] = 34962
    blob.extend(payload)
    pad = (4 - len(blob) % 4) % 4
    blob.extend(b"\x00" * pad)
    spec = {"bufferView": None, "componentType": component, "count": len(values), "type": kind}
    return view, spec


def build_orientation_glb(path):
    """One flipped triangle, one outward tetrahedron, one undecodable primitive, one unlinked mesh."""
    blob = bytearray()
    views = []
    accessors = []

    def add(values, kind):
        view, spec = accessor(blob, values, kind)
        spec["bufferView"] = len(views)
        views.append(view)
        accessors.append(spec)
        return len(accessors) - 1

    quad = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, -1, 0)]
    flipped = {
        "attributes": {
            "POSITION": add(quad, "VEC3"),
            "NORMAL": add([(0, 0, 1)] * 4, "VEC3"),
            "TANGENT": add([(1, 0, 0, 1)] * 4, "VEC4"),
            "TEXCOORD_0": add([(0, 0), (1, 0), (0, 1), (1, 1)], "VEC2"),
        },
        "indices": add([0, 1, 2, 0, 2, 1], "SCALAR"),
        "material": 0,
    }
    tet_v = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    centroid = (0.25, 0.25, 0.25)
    tet_n = []
    for vertex in tet_v:
        delta = tuple(vertex[axis] - centroid[axis] for axis in range(3))
        length = math.sqrt(sum(component * component for component in delta))
        tet_n.append(tuple(component / length for component in delta))
    tet_t = []
    for normal in tet_n:
        axis = min(range(3), key=lambda index: abs(normal[index]))
        helper = [0.0, 0.0, 0.0]
        helper[axis] = 1.0
        tangent = [helper[i] - sum(normal[j] * helper[j] for j in range(3)) * normal[i] for i in range(3)]
        length = math.sqrt(sum(component * component for component in tangent))
        tet_t.append(tuple(component / length for component in tangent) + (1.0,))
    tet = {
        "attributes": {
            "POSITION": add(tet_v, "VEC3"),
            "NORMAL": add(tet_n, "VEC3"),
            "TANGENT": add(tet_t, "VEC4"),
        },
        "indices": add([0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3], "SCALAR"),
    }
    hidden = {
        "attributes": {
            "POSITION": add([(2, 0, 0), (3, 0, 0), (2, 1, 0)], "VEC3"),
            "NORMAL": add([(0, 0, 1)] * 3, "VEC3"),
        },
        "indices": add([0, 1, 2], "SCALAR"),
    }
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1, 2]}, {"nodes": [3]}],
        "nodes": [{"mesh": 0}, {"mesh": 1}, {"mesh": 2}, {"mesh": 3}],
        "materials": [{
            "name": "Tiled",
            "normalTexture": {
                "index": 0,
                "texCoord": 0,
                "extensions": {"KHR_texture_transform": {"scale": [8, 8], "texCoord": 1}},
            },
        }],
        "textures": [{"source": 0}],
        "images": [{"uri": "pixel.png"}],
        "meshes": [
            {"name": "Flipped", "primitives": [flipped]},
            {"name": "Tetrahedron", "primitives": [tet]},
            {"name": "Broken", "primitives": [{"mode": 4}]},
            {"name": "Hidden", "primitives": [hidden]},
        ],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
        "extensionsUsed": ["KHR_texture_transform"],
    }
    path.write_bytes(pack_glb(doc, blob))


def strip_texcoord(source, dest, attribute):
    doc, blob = parse_glb(source)
    for mesh in doc["meshes"]:
        for primitive in mesh.get("primitives", []):
            primitive.get("attributes", {}).pop(attribute, None)
    dest.write_bytes(pack_glb(doc, blob))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def audit_summary(report):
    summary = report["summary"]
    return {
        "ok": report["ok"],
        "dot": summary["max_normal_tangent_dot"],
        "outliers": summary["orthogonal_outliers"],
        "zero_tangents": summary["zero_tangents"],
        "invalid_handedness": summary["invalid_handedness"],
        "normal_unit": summary["max_normal_unit_error"],
        "tangent_unit": summary["max_tangent_unit_error"],
        "misoriented": summary["misoriented_triangles"],
    }


def assert_precise(report, label):
    summary = report["summary"]
    require(report["ok"] is True, (label, audit_summary(report), report["findings"][:6]))
    require(summary["max_normal_tangent_dot"] < 1e-5, (label, summary["max_normal_tangent_dot"]))
    require(summary["zero_tangents"] == 0, (label, summary["zero_tangents"]))
    require(summary["invalid_handedness"] == 0, label)
    require(summary["max_normal_unit_error"] < 1e-3, (label, summary["max_normal_unit_error"]))
    require(summary["max_tangent_unit_error"] < 1e-3, (label, summary["max_tangent_unit_error"]))
    require(summary["nonfinite_normals"] == 0 and summary["nonfinite_tangents"] == 0, label)
    for primitive in report["primitives"]:
        tangents = primitive.get("tangents") or {}
        require(tangents.get("present") is True, (label, primitive.get("mesh_name"), tangents))
        require(tangents.get("zero") == 0 and tangents.get("invalid_handedness") == 0, (label, tangents))


def export_game(client, path, **extra):
    arguments = {
        "filepath": str(path),
        "profile": "gltf_game",
        "qa_enabled": False,
        "qa_strict": False,
        "post_export_audit": True,
    }
    arguments.update(extra)
    report = call(client, "blinder_export_asset", arguments)
    require("filepath" in report and "sha256" in report and "primitive_count" in report, report.keys())
    require("gltf_audit" in report, report.keys())
    return report


def validate(binary, path, *flags):
    proc = subprocess.run(
        [binary, "-c", "validate", str(path), "--preset", "web_gltf", "--json", *flags],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"validate did not return JSON ({proc.returncode}): {proc.stdout[-500:]}\n{proc.stderr[-500:]}") from exc
    return proc.returncode, payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blinder")
    args = parser.parse_args()
    binary = args.blinder
    with tempfile.TemporaryDirectory(prefix="blinder_tangent_") as tmp:
        root = Path(tmp)
        normal = png(root / "normal.png", lambda _x, _y: (128, 128, 255))
        color = png(root / "color.png", lambda _x, _y: (180, 90, 40))
        code = BUILD.replace("__OUT__", json.dumps(str(root))).replace("__PNG__", json.dumps(normal))
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "tangent-audit", "version": "1"}})
        client.notify("notifications/initialized")
        try:
            built = call(client, "blinder_run_python", {"code": code, "timeout_s": 180})
            require(built["ok"] is True, built.get("traceback") or built)
            paths = built["result"]
            measured = {}
            for name in ("cube", "sphere", "monkey"):
                legacy = position_counts(paths[name + "-legacy"])
                precise = position_counts(paths[name + "-precise"])
                require(len(legacy) == 1 and legacy[0]["position"] == LEGACY_COUNTS[name], (name, legacy))
                require(legacy[0]["tangent"] == legacy[0]["position"], legacy)
                require(len(precise) == 1, precise)
                require(LEGACY_COUNTS[name] <= precise[0]["position"] <= 20000, (name, legacy, precise))
                require(precise[0]["position"] == precise[0]["tangent"], precise)
                measured[name] = {"legacy": legacy[0]["position"], "precise": precise[0]["position"]}
            print("VERTEX_COUNTS " + json.dumps(measured))

            legacy_monkey = call(client, "blinder_audit_gltf", {"filepath": paths["monkey-legacy"]})
            precise_monkey = call(client, "blinder_audit_gltf", {"filepath": paths["monkey-precise"]})
            require(legacy_monkey["ok"] is False, audit_summary(legacy_monkey))
            require(legacy_monkey["summary"]["max_normal_tangent_dot"] > 1e-4, audit_summary(legacy_monkey))
            require(any(item["code"] == "normal_tangent_dot" for item in legacy_monkey["findings"]), legacy_monkey["findings"])
            offenders = legacy_monkey["primitives"][0]["tangents"]["offenders"]
            require(offenders and abs(offenders[0]["dot"]) > 1e-4, offenders[:3])
            assert_precise(precise_monkey, "monkey-precise")

            game = export_game(client, root / "game.glb")
            assert_precise(game["gltf_audit"], "gltf_game")
            require(game["material_count"] == 2, game["material_count"])
            require(game["options_applied"]["export_normal_tangent_rounding"] == -1, game["options_applied"])
            require(game["options_applied"]["export_orthogonalize_tangents"] is True, game["options_applied"])
            require(game["options_applied"]["export_repair_degenerate_tangents"] is True, game["options_applied"])
            game_counts = position_counts(root / "game.glb")
            print("GLTF_GAME_COUNTS " + json.dumps(game_counts))

            seven = export_game(client, root / "seven.glb", options={"tangent_precision": 7})
            full = export_game(client, root / "full.glb", options={"tangent_precision": 0})
            assert_precise(seven["gltf_audit"], "precision-7")
            assert_precise(full["gltf_audit"], "precision-0")
            low = export_game(client, root / "low.glb", options={
                "export_normal_tangent_rounding": 4,
                "export_orthogonalize_tangents": False,
                "export_repair_degenerate_tangents": False,
            })
            require(low["gltf_audit"]["summary"]["max_normal_tangent_dot"] > 1e-4, audit_summary(low["gltf_audit"]))
            require(low["gltf_audit"]["ok"] is False, audit_summary(low["gltf_audit"]))

            plain = call(client, "blinder_inspect_gltf", {"filepath": paths["cube-legacy"]})
            require("gltf_audit" not in plain, plain.keys())
            inspected = call(client, "blinder_inspect_gltf", {
                "filepath": paths["monkey-precise"],
                "audit": True,
                "max_normal_tangent_dot": 1e-4,
            })
            for key in ("sha256", "scene", "counts", "extensions_used", "materials", "extension_report"):
                require(key in inspected, inspected.keys())
            assert_precise(inspected["gltf_audit"], "inspect")

            # This MikkTSpace build substitutes (1, 0, 0) for a zero-area UV triangle.
            # A corner normal parallel to the UV tangent is what writes (0, 0, 0):
            # the second triangle is a real chart, and its split normals point along +X.
            degenerate_code = """
import blinder
blinder.clear_scene()
obj = blinder.create_mesh(
    "Degenerate",
    [[0, 0, 0], [1, 0, 0], [0, 1, 0], [2, 0, 0], [3, 0, 0], [2, 1, 0]],
    [[0, 1, 2], [3, 4, 5]],
)
mesh = obj.data
layer = mesh.uv_layers.new(name="UVMap")
for loop, pair in zip(layer.data, [[0, 0], [1, 0], [0, 1], [0, 0], [1, 0], [0, 1]]):
    loop.uv = pair
normals = []
for poly in mesh.polygons:
    direction = (1.0, 0.0, 0.0) if poly.index == 1 else (0.0, 0.0, 1.0)
    normals.extend([direction] * poly.loop_total)
mesh.normals_split_custom_set(normals)
blinder.create_pbr_material(
    "Bad", base_color=(0.6, 0.6, 0.6, 1.0), roughness=0.5,
    normal_image=__PNG__, replace=True,
)
blinder.assign_material(obj, "Bad")
result = obj.name
""".replace("__PNG__", json.dumps(normal))
            built_degenerate = call(client, "blinder_run_python", {"code": degenerate_code, "timeout_s": 60})
            require(built_degenerate["ok"] is True, built_degenerate.get("traceback") or built_degenerate)
            broken = export_game(client, root / "degenerate-off.glb", options={
                "export_normal_tangent_rounding": 4,
                "export_orthogonalize_tangents": False,
                "export_repair_degenerate_tangents": False,
            })
            zeros = []
            for row in position_counts(root / "degenerate-off.glb"):
                tangents = attribute_vectors(root / "degenerate-off.glb", row["mesh"], row["primitive"], "TANGENT")
                found = [
                    index for index, tangent in enumerate(tangents)
                    if not all(math.isfinite(component) for component in tangent[:3])
                    or math.sqrt(sum(component * component for component in tangent[:3])) < 1e-6
                ]
                if found:
                    zeros.append((row, found))
            require(zeros, "collapsed UV triangle did not produce a zero tangent")
            flagged = [
                (primitive["mesh"], primitive["primitive"], primitive["tangents"]["zero_vertices"])
                for primitive in broken["gltf_audit"]["primitives"]
                if (primitive.get("tangents") or {}).get("zero")
            ]
            require(flagged, broken["gltf_audit"])
            for row, found in zeros:
                match = next(item for item in flagged if item[0] == row["mesh"] and item[1] == row["primitive"])
                require(match[2] == found[:32], (match, found))
            repaired = export_game(client, root / "degenerate-on.glb")
            assert_precise(repaired["gltf_audit"], "repaired")

            tiled = {
                "schema_version": "1.0",
                "name": "TiledUV",
                "materials": {"Paint": {"pbr": {
                    "base_color": [1, 1, 1, 1],
                    "roughness": 0.4,
                    "base_color_image": color,
                    "normal_image": normal,
                    "uv_bindings": {"base_color_image": "UVMap", "normal_image": "UV1"},
                    "uv_transform": {"scale": [8, 8]},
                }}},
                "objects": [{
                    "name": "Panel",
                    "kind": "mesh",
                    "shade": "flat",
                    "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                    "faces": [[0, 1, 2], [0, 2, 3]],
                    "uv_layers": [
                        {"name": "UVMap", "uvs": [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]], "active_render": True},
                        {"name": "UV1", "uvs": [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]], "active": True},
                    ],
                    "material": "Paint",
                }],
            }
            call(client, "blinder_compile_scene", {"spec": tiled, "clear": True, "timeout_s": 60})
            tiled_export = export_game(client, root / "tiled.glb")
            assert_precise(tiled_export["gltf_audit"], "tiled")
            doc, _blob = parse_glb(root / "tiled.glb")
            primitive = doc["meshes"][0]["primitives"][0]
            require("TEXCOORD_0" in primitive["attributes"] and "TEXCOORD_1" in primitive["attributes"], primitive["attributes"])
            material = doc["materials"][primitive["material"]]
            normal_info = material["normalTexture"]
            transform = normal_info["extensions"]["KHR_texture_transform"]
            require(transform.get("texCoord", normal_info.get("texCoord")) == 1, normal_info)
            require(all(abs(value - 8) < 1e-5 for value in transform["scale"]), transform)
            bindings = tiled_export["gltf_audit"]["primitives"][0]["texcoords"]["bindings"]
            normal_binding = next(item for item in bindings if item["slot"] == "normalTexture")
            require(normal_binding["attribute"] == "TEXCOORD_1" and normal_binding["present"] and normal_binding["finite"], normal_binding)
            require(normal_binding["transform"]["scale"] == [8.0, 8.0] or all(
                abs(value - 8) < 1e-5 for value in normal_binding["transform"]["scale"]
            ), normal_binding)
            corrupt = root / "tiled-missing.glb"
            strip_texcoord(root / "tiled.glb", corrupt, "TEXCOORD_1")
            missing = call(client, "blinder_audit_gltf", {"filepath": str(corrupt)})
            require(missing["ok"] is False, audit_summary(missing))
            require(any(
                item["code"] == "missing_texcoord" and item.get("attribute") == "TEXCOORD_1"
                for item in missing["findings"]
            ), missing["findings"])

            orientation = root / "orientation.glb"
            build_orientation_glb(orientation)
            winding = call(client, "blinder_audit_gltf", {"filepath": str(orientation)})
            by_name = {item.get("mesh_name"): item for item in winding["primitives"]}
            require(set(by_name) == {"Flipped", "Tetrahedron", "Broken"}, by_name.keys())
            flipped = by_name["Flipped"]["triangles"]
            require(flipped["misoriented"] == 1 and flipped["misoriented_indices"] == [1], flipped)
            require(flipped["misoriented_vertices"][0]["triangle"] == 1, flipped["misoriented_vertices"])
            tetra = by_name["Tetrahedron"]["triangles"]
            require(tetra["closed_shell"] is True and tetra["volume_consistent"] is True, tetra)
            require(tetra["misoriented"] == 0 and tetra["signed_volume"] > 0, tetra)
            require(by_name["Broken"]["skipped"], by_name["Broken"])
            require(any(item["code"] == "missing_texcoord" and item.get("attribute") == "TEXCOORD_1" for item in winding["findings"]), winding["findings"])
            require(winding["summary"]["texture_transforms"], winding["summary"]["texture_transforms"])

            quiet_code, quiet = validate(binary, paths["monkey-legacy"])
            require(quiet_code == 0 and quiet["passed"] is True and quiet["kind"] == "asset", (quiet_code, quiet.get("passed"), quiet.get("qa", {}).get("summary")))
            require("gltf_audit" in quiet and quiet["gltf_audit"]["ok"] is False, quiet.keys())
            strict_code, strict = validate(binary, paths["monkey-legacy"], "--audit-gltf", "--strict")
            require(strict_code == 1 and strict["passed"] is False and strict["gltf_audit"]["ok"] is False, (strict_code, strict.get("passed")))
            good_code, good = validate(binary, paths["cube-precise"], "--audit-gltf", "--strict", "--max-normal-tangent-dot", "0.0001")
            require(good_code == 0 and good["passed"] is True and good["gltf_audit"]["ok"] is True, (good_code, good.get("passed"), good.get("qa", {}).get("summary"), audit_summary(good["gltf_audit"])))
        finally:
            client.close()
    print("[PASS] gltf_tangent_audit")


if __name__ == "__main__":
    main()

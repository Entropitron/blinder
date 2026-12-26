#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""WebGL, Unreal, Unity, and 3D-print delivery profile checks through MCP and Python.

Usage:
    python3 tests/blinder/delivery_profiles_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient


def write_png(path: Path, width: int, height: int, rgb: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(payload)
    return payload


def pack_glb(document: dict, blob: bytes) -> bytes:
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - (len(payload) % 4)) % 4)
    blob += b"\x00" * ((4 - (len(blob) % 4)) % 4)
    body = struct.pack("<II", len(payload), 0x4E4F534A) + payload
    if blob:
        body += struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _pad4(blob: bytes) -> bytes:
    return blob + b"\x00" * ((4 - (len(blob) % 4)) % 4)


CUBE_POSITIONS = [
    (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
    (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
]
CUBE_FACES = [
    (0, 3, 2), (0, 2, 1),  # -Z
    (4, 5, 6), (4, 6, 7),  # +Z
    (0, 1, 5), (0, 5, 4),  # -Y
    (3, 7, 6), (3, 6, 2),  # +Y
    (0, 4, 7), (0, 7, 3),  # -X
    (1, 2, 6), (1, 6, 5),  # +X
]


def write_mesh_glb(
    path: Path,
    *,
    size: float = 1.0,
    uv: bool = True,
    uv1: bool = False,
    material: bool = True,
    material_name: str = "Paint",
    scale: tuple[float, float, float] | None = None,
    texture: bytes | None = None,
    open_top: bool = False,
    influences: int = 0,
    bones: int = 0,
    pad_bytes: int = 0,
) -> None:
    positions = [(x * size, y * size, z * size) for x, y, z in CUBE_POSITIONS]
    faces = CUBE_FACES[:2] + CUBE_FACES[4:] if open_top else CUBE_FACES
    indices = [index for face in faces for index in face]
    blob = b""
    views = []
    accessors = []

    def add_view(data: bytes, target: int | None = None) -> int:
        nonlocal blob
        blob = _pad4(blob)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), **({"target": target} if target else {})})
        blob += data
        return len(views) - 1

    pos_bytes = b"".join(struct.pack("<fff", *point) for point in positions)
    pos_view = add_view(pos_bytes, 34962)
    accessors.append({
        "bufferView": pos_view, "componentType": 5126, "count": len(positions), "type": "VEC3",
        "min": [0, 0, 0], "max": [size, size, size],
    })
    idx_bytes = b"".join(struct.pack("<H", index) for index in indices)
    idx_view = add_view(idx_bytes, 34963)
    accessors.append({"bufferView": idx_view, "componentType": 5123, "count": len(indices), "type": "SCALAR"})
    attributes = {"POSITION": 0}
    next_accessor = 2
    if uv:
        uvs = [(0.0, 0.0)] * len(positions)
        uv_bytes = b"".join(struct.pack("<ff", *item) for item in uvs)
        uv_view = add_view(uv_bytes, 34962)
        accessors.append({"bufferView": uv_view, "componentType": 5126, "count": len(positions), "type": "VEC2"})
        attributes["TEXCOORD_0"] = next_accessor
        next_accessor += 1
        if uv1:
            uv1_view = add_view(uv_bytes, 34962)
            accessors.append({"bufferView": uv1_view, "componentType": 5126, "count": len(positions), "type": "VEC2"})
            attributes["TEXCOORD_1"] = next_accessor
            next_accessor += 1
    images = []
    textures = []
    materials = []
    primitive = {"attributes": attributes, "indices": 1, "mode": 4}
    if material:
        mat = {"name": material_name, "pbrMetallicRoughness": {"baseColorFactor": [0.2, 0.4, 0.8, 1], "metallicFactor": 0, "roughnessFactor": 0.5}}
        if texture is not None:
            image_view = add_view(texture)
            images.append({"bufferView": image_view, "mimeType": "image/png"})
            textures.append({"source": 0})
            mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        materials.append(mat)
        primitive["material"] = 0
    skins = []
    nodes = [{"mesh": 0, "name": "Mesh"}]
    if scale is not None:
        nodes[0]["scale"] = list(scale)
    if influences:
        joint_count = max(bones, influences)
        joints_per_vertex = []
        weights_per_vertex = []
        extra_joints = []
        extra_weights = []
        for _ in positions:
            row_j = [i % joint_count for i in range(min(influences, 4))]
            row_w = [1.0 / influences] * min(influences, 4)
            while len(row_j) < 4:
                row_j.append(0)
                row_w.append(0.0)
            joints_per_vertex.append(row_j)
            weights_per_vertex.append(row_w)
            if influences > 4:
                extra_joints.append([4] + [0, 0, 0])
                extra_weights.append([1.0 / influences] + [0.0, 0.0, 0.0])
                weights_per_vertex[-1] = [1.0 / influences] * 4
        joint_bytes = b"".join(struct.pack("<4B", *row) for row in joints_per_vertex)
        weight_bytes = b"".join(struct.pack("<4f", *row) for row in weights_per_vertex)
        joint_view = add_view(joint_bytes, 34962)
        weight_view = add_view(weight_bytes, 34962)
        accessors.append({"bufferView": joint_view, "componentType": 5121, "count": len(positions), "type": "VEC4"})
        accessors.append({"bufferView": weight_view, "componentType": 5126, "count": len(positions), "type": "VEC4"})
        attributes["JOINTS_0"] = next_accessor
        attributes["WEIGHTS_0"] = next_accessor + 1
        next_accessor += 2
        if influences > 4:
            extra_j = b"".join(struct.pack("<4B", *row) for row in extra_joints)
            extra_w = b"".join(struct.pack("<4f", *row) for row in extra_weights)
            extra_jv = add_view(extra_j, 34962)
            extra_wv = add_view(extra_w, 34962)
            accessors.append({"bufferView": extra_jv, "componentType": 5121, "count": len(positions), "type": "VEC4"})
            accessors.append({"bufferView": extra_wv, "componentType": 5126, "count": len(positions), "type": "VEC4"})
            attributes["JOINTS_1"] = next_accessor
            attributes["WEIGHTS_1"] = next_accessor + 1
        ibm = b"".join(struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1) for _ in range(joint_count))
        ibm_view = add_view(ibm)
        accessors.append({"bufferView": ibm_view, "componentType": 5126, "count": joint_count, "type": "MAT4"})
        joint_nodes = []
        for index in range(joint_count):
            joint_nodes.append(len(nodes))
            nodes.append({"name": f"Bone{index}"})
        nodes[0]["skin"] = 0
        skins.append({"joints": joint_nodes, "inverseBindMatrices": len(accessors) - 1})
    if pad_bytes:
        add_view(b"\x00" * pad_bytes)
    blob = _pad4(blob)
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
        "meshes": [{"primitives": [primitive]}],
        "nodes": nodes,
        "scenes": [{"nodes": [0] + ([skin_node for skin_node in range(1, len(nodes))] if skins else [])}],
        "scene": 0,
    }
    if materials:
        document["materials"] = materials
    if images:
        document["images"] = images
        document["textures"] = textures
    if skins:
        document["skins"] = skins
        nodes[0]["skin"] = 0
    path.write_bytes(pack_glb(document, blob))


def write_cube_3mf(path: Path, size: float = 50.0) -> None:
    vertices = "".join(
        f'<vertex x="{x * size}" y="{y * size}" z="{z * size}"/>' for x, y, z in CUBE_POSITIONS
    )
    triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in CUBE_FACES)
    model = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        "<resources><object id=\"1\" type=\"model\"><mesh>"
        f"<vertices>{vertices}</vertices><triangles>{triangles}</triangles>"
        "</mesh></object></resources><build><item objectid=\"1\"/></build></model>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr("3D/3dmodel.model", model)


def refuse(client: McpClient, arguments: dict, reason: str) -> str:
    result = client.call("tools/call", {"name": "blinder_verify_delivery", "arguments": arguments})["result"]
    text = result["content"][0]["text"]
    assert result["isError"] is True, text
    assert reason in text, text
    return text


def python_call(binary: str, code: str) -> dict:
    proc = subprocess.run(
        [binary, "--python-exit-code", "1", "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, proc.stdout + proc.stderr
    return json.loads(lines[-1])


def issue_ids(report: dict) -> set[str]:
    block = None
    for key in ("webgl", "unreal", "unity", "print3d"):
        if key in report:
            block = report[key]
            break
    errors = (block or report).get("errors") or []
    ids = {item["id"] if isinstance(item, dict) else str(item).split(":", 1)[0] for item in errors}
    ids.update(item.split(":", 1)[0] for item in report.get("errors") or [] if isinstance(item, str))
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description="Run delivery profile tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="delivery-profiles-") as tmp:
        root = Path(tmp)
        client = McpClient(args.blinder_bin)
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            tools = {item["name"]: item for item in client.call("tools/list")["result"]["tools"]}
            assert "profile" in tools["blinder_verify_delivery"]["inputSchema"]["properties"]
            assert tools["blinder_verify_delivery"]["inputSchema"]["required"] == ["output_dir"]
            assert len(tools) == 258

            png = write_png(root / "albedo.png", 8, 8)
            clean = root / "webgl-clean"
            clean.mkdir()
            write_mesh_glb(clean / "asset.glb", size=1.0, uv=True, material=True, texture=png)
            webgl, _ = client.tool("blinder_verify_delivery", {"output_dir": str(clean), "profile": "webgl"})
            assert webgl["ok"] and webgl["webgl"]["ok"], webgl
            alias, _ = client.tool("blinder_verify_delivery", {"output_dir": str(clean), "profile": "threejs"})
            assert alias["ok"], alias

            heavy = root / "webgl-heavy"
            heavy.mkdir()
            huge = write_png(heavy / "albedo.png", 4096, 64)
            write_mesh_glb(heavy / "asset.glb", size=1.0, uv=True, material=True, texture=huge, pad_bytes=26 * 1024 * 1024)
            failed, _ = client.tool("blinder_verify_delivery", {"output_dir": str(heavy), "profile": "web"})
            assert not failed["ok"], failed
            ids = issue_ids(failed)
            assert "texture_resolution" in ids, failed
            assert "file_size" in ids, failed

            pbr = root / "pbr-clean"
            pbr.mkdir()
            write_mesh_glb(pbr / "asset.glb", size=1.0, uv=True, uv1=True, material=True, material_name="HeroPaint")
            unreal, _ = client.tool("blinder_verify_delivery", {"output_dir": str(pbr), "profile": "unreal"})
            assert unreal["ok"] and unreal["unreal"]["ok"], unreal
            unity, _ = client.tool("blinder_verify_delivery", {"output_dir": str(pbr), "profile": "unity"})
            assert unity["ok"] and unity["unity"]["ok"], unity
            ue_alias, _ = client.tool("blinder_verify_delivery", {"output_dir": str(pbr), "profile": "ue5"})
            assert ue_alias["ok"], ue_alias
            urp, _ = client.tool("blinder_verify_delivery", {"output_dir": str(pbr), "profile": "urp"})
            assert urp["ok"], urp

            missing = root / "missing-uv"
            missing.mkdir()
            write_mesh_glb(missing / "asset.glb", size=1.0, uv=False, material=True)
            uv_unreal, _ = client.tool("blinder_verify_delivery", {"output_dir": str(missing), "profile": "nanite"})
            assert not uv_unreal["ok"] and "uv" in issue_ids(uv_unreal), uv_unreal
            uv_unity, _ = client.tool("blinder_verify_delivery", {"output_dir": str(missing), "profile": "hdrp"})
            assert not uv_unity["ok"] and "uv" in issue_ids(uv_unity), uv_unity

            mirrored = root / "neg-scale"
            mirrored.mkdir()
            write_mesh_glb(mirrored / "asset.glb", size=1.0, uv=True, material=True, scale=(-1.0, 1.0, 1.0))
            neg, _ = client.tool("blinder_verify_delivery", {"output_dir": str(mirrored), "profile": "unreal"})
            assert not neg["ok"] and "negative_scale" in issue_ids(neg), neg
            unity_scale, _ = client.tool("blinder_verify_delivery", {"output_dir": str(mirrored), "profile": "unity"})
            assert not unity_scale["ok"] and "scale" in issue_ids(unity_scale), unity_scale

            skin = root / "skin-heavy"
            skin.mkdir()
            write_mesh_glb(skin / "asset.glb", size=1.0, uv=True, material=True, influences=5, bones=5)
            influences, _ = client.tool("blinder_verify_delivery", {"output_dir": str(skin), "profile": "unity"})
            assert not influences["ok"] and "skin_influences" in issue_ids(influences), influences

            printed = root / "print-clean"
            printed.mkdir()
            write_mesh_glb(printed / "asset.glb", size=0.05, uv=False, material=False)
            printed_ok, _ = client.tool("blinder_verify_delivery", {"output_dir": str(printed), "profile": "print3d"})
            assert printed_ok["ok"] and printed_ok["print3d"]["ok"], printed_ok
            assert printed_ok["print3d"]["counts"]["overhang_ratio"] > 0, printed_ok
            assert printed_ok["print3d"]["counts"]["min_wall_mm"] > 1, printed_ok
            stl_alias, _ = client.tool("blinder_verify_delivery", {"output_dir": str(printed), "profile": "stl"})
            assert stl_alias["ok"], stl_alias

            packed = root / "print-3mf"
            packed.mkdir()
            write_cube_3mf(packed / "asset.3mf")
            printed_3mf, _ = client.tool("blinder_verify_delivery", {"output_dir": str(packed), "profile": "print3d"})
            assert printed_3mf["ok"] and printed_3mf["print3d"]["ok"], printed_3mf

            overhang = root / "print-overhang"
            overhang.mkdir()
            write_mesh_glb(overhang / "asset.glb", size=0.05, uv=False, material=False)
            overhang_report, _ = client.tool("blinder_verify_delivery", {
                "output_dir": str(overhang), "profile": "print3d", "limits": {"max_overhang_ratio": 0.1},
            })
            assert any(item["id"] == "overhang_ratio" for item in overhang_report["print3d"]["warnings"]), overhang_report

            thin, _ = client.tool("blinder_verify_delivery", {
                "output_dir": str(printed), "profile": "print3d", "limits": {"min_wall_mm": 100},
            })
            assert not thin["ok"] and "wall_thickness" in issue_ids(thin), thin

            opened = root / "print-open"
            opened.mkdir()
            write_mesh_glb(opened / "asset.glb", size=0.05, uv=False, material=False, open_top=True)
            opened_report, _ = client.tool("blinder_verify_delivery", {"output_dir": str(opened), "profile": "manufacturing"})
            assert not opened_report["ok"], opened_report
            open_ids = issue_ids(opened_report)
            assert "watertight" in open_ids or "boundary_edges" in open_ids, opened_report
            assert opened_report["print3d"]["counts"]["boundary_edges"] > 0, opened_report
            assert "overhang_ratio" in opened_report["print3d"]["counts"], opened_report

            unknown = refuse(client, {"output_dir": str(clean), "profile": "godot"}, "Valid profiles")
            for name in ("realitykit", "webgl", "unreal", "unity", "print3d"):
                assert name in unknown, unknown
            payload = json.loads(unknown)
            assert payload.get("code") == -32602, payload

            py = python_call(
                args.blinder_bin,
                "import json\n"
                "from blinder.delivery_profiles import validate_profile_directory, resolve_profile\n"
                "from blinder.delivery_verify import blinder_verify_delivery\n"
                f"report = validate_profile_directory({str(clean)!r}, 'webgl')\n"
                f"checked = blinder_verify_delivery({str(clean)!r}, profile='webgl')\n"
                "print(json.dumps({'validate': report['ok'], 'verify': checked['ok'], "
                "'profile': checked['profile'], 'alias': resolve_profile('3dprint')}))\n",
            )
            assert py == {"validate": True, "verify": True, "profile": "webgl", "alias": "print3d"}, py
        finally:
            client.close()

    print("delivery_profiles ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

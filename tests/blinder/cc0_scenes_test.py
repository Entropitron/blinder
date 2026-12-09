#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import the vendored CC0 USD scenes through the MCP server and round-trip them.

Usage:
    python3 tests/blinder/cc0_scenes_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RPC_TIMEOUT_S = 180.0
ROOT = Path(__file__).resolve().parents[2]

# Counts below were recorded from blinder_import_asset / blinder_scene_inspect /
# blinder_inspect_mesh / blinder_inspect_scene / blinder_qa_validate /
# blinder_export_asset / blinder_render_view on these two files.
SCENES: list[dict[str, Any]] = [
    {
        "label": "teapot",
        "path": ROOT / "tests/scenes/teapot/Teapot.usd",
        "mesh": "Geometry",
        "vertices": 6072,
        "faces": 6120,
        "triangles": 12144,
        "uv": "st",
        "material": "PorcelainFlowers",
        "images": 2,
        "glb_vertices": 6660,
        "glb_triangles": 12144,
        "glb_images": 2,
        "usdz_vertices": 6072,
        "usdz_triangles": 12144,
        "usdz_images": 2,
    },
    {
        "label": "antique_ceramic_vase_01",
        "path": ROOT / "tests/scenes/antique_ceramic_vase_01/antique_ceramic_vase_01_1k.usdc",
        "mesh": "Cylinder_006",
        "vertices": 4706,
        "faces": 4704,
        "triangles": 9408,
        "uv": "st",
        "material": "antique_ceramic_vase_01",
        "images": 4,
        "glb_vertices": 5024,
        "glb_triangles": 9408,
        "glb_images": 3,
        "usdz_vertices": 4706,
        "usdz_triangles": 9408,
        "usdz_images": 4,
    },
]


def parse_png_dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        raise AssertionError(f"Invalid PNG bytes (len={len(raw)})")
    return struct.unpack(">II", raw[16:24])


class StdioJsonRpcClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._next_id = 0

        def _pump_stdout() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _pump_stderr() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr_lines.append(line)

        threading.Thread(target=_pump_stdout, daemon=True).start()
        threading.Thread(target=_pump_stderr, daemon=True).start()

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def call(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._next_id += 1
            payload["id"] = self._next_id
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        if notify:
            return {}
        try:
            line = self._stdout_q.get(timeout=RPC_TIMEOUT_S)
        except queue.Empty as exc:
            raise AssertionError(f"Timed out waiting for {method}.\nSTDERR:\n{self.stderr_text}") from exc
        if line is None:
            raise AssertionError(f"EOF waiting for {method}.\nSTDERR:\n{self.stderr_text}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"{name} failed: {resp}\nSTDERR:\n{self.stderr_text}"
        result = resp["result"]
        text = result["content"][0]["text"]
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = text
        result["data"] = data
        return result

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def _mesh_objects(inspected: dict[str, Any]) -> list[dict[str, Any]]:
    return [obj for obj in inspected["objects"] if obj["type"] == "MESH"]


def _assert_source_scene(client: StdioJsonRpcClient, scene: dict[str, Any]) -> None:
    imported = client.tool("blinder_import_asset", {"filepath": str(scene["path"])})
    assert imported["isError"] is False, imported["data"]
    names = [obj["name"] for obj in imported["data"]["imported_objects"] if obj["type"] == "MESH"]
    assert names == [scene["mesh"]], imported["data"]["imported_objects"]

    inspected = client.tool("blinder_scene_inspect", {})
    assert inspected["isError"] is False, inspected["data"]
    meshes = _mesh_objects(inspected["data"])
    assert len(meshes) == 1, meshes
    mesh = meshes[0]
    assert mesh["name"] == scene["mesh"]
    assert mesh["mesh"]["vertices"] == scene["vertices"], mesh["mesh"]
    assert mesh["mesh"]["polygons"] == scene["faces"], mesh["mesh"]
    assert mesh["mesh"]["triangles"] == scene["triangles"], mesh["mesh"]
    assert mesh["mesh"]["uv_layers"] == [scene["uv"]], mesh["mesh"]
    assert mesh["materials"] == [scene["material"]], mesh["materials"]

    detailed = client.tool("blinder_inspect_mesh", {"name": scene["mesh"]})
    assert detailed["isError"] is False, detailed["data"]
    counts = detailed["data"]["counts"]
    assert counts["vertices"] == scene["vertices"], counts
    assert counts["faces"] == scene["faces"], counts
    shading = detailed["data"]["shading"]
    assert shading["has_material"] is True
    assert shading["materials"] == [scene["material"]], shading
    assert detailed["data"]["uvs"]["has_uvs"] is True
    assert detailed["data"]["uvs"]["layers"] == [scene["uv"]]

    holistic = client.tool("blinder_inspect_scene", {})
    assert holistic["isError"] is False, holistic["data"]
    totals = holistic["data"]["totals"]
    assert totals["mesh_objects"] == 1
    assert totals["materials"] == 1
    assert totals["images"] == scene["images"], totals

    qa = client.tool("blinder_qa_validate", {"preset": "film_vfx"})
    assert qa["isError"] is False, qa["data"]
    report = qa["data"]
    assert report["passed"] is True, report
    assert report["summary"]["mesh_count"] == 1
    assert report["summary"]["material_count"] == 1
    assert not any(finding["code"] == "missing_texture" for finding in report["findings"]), report["findings"]


def _assert_reimport(
    client: StdioJsonRpcClient,
    path: str,
    *,
    material: str,
    vertices: int,
    triangles: int,
    images: int,
) -> None:
    client.tool("blinder_scene_reset", {})
    imported = client.tool("blinder_import_asset", {"filepath": path})
    assert imported["isError"] is False, imported["data"]
    meshes = [obj for obj in imported["data"]["imported_objects"] if obj["type"] == "MESH"]
    assert len(meshes) == 1, imported["data"]["imported_objects"]

    inspected = client.tool("blinder_scene_inspect", {})
    mesh = _mesh_objects(inspected["data"])
    assert len(mesh) == 1, mesh
    assert mesh[0]["materials"] == [material], mesh[0]["materials"]
    assert mesh[0]["mesh"]["vertices"] == vertices, mesh[0]["mesh"]
    assert mesh[0]["mesh"]["triangles"] == triangles, mesh[0]["mesh"]

    holistic = client.tool("blinder_inspect_scene", {})
    totals = holistic["data"]["totals"]
    assert totals["materials"] == 1, totals
    assert totals["images"] == images, totals

    qa = client.tool("blinder_qa_validate", {"preset": "film_vfx"})
    assert qa["data"]["passed"] is True, qa["data"]
    assert not any(finding["code"] == "missing_texture" for finding in qa["data"]["findings"])


def _gltf_document(path: str) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    if path.lower().endswith(".gltf"):
        return json.loads(data.decode("utf-8"))
    assert data[:4] == b"glTF", path
    offset = 12
    while offset + 8 <= len(data):
        length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset : offset + length]
        offset += length
        if chunk_type == 0x4E4F534A:
            return json.loads(chunk.decode("utf-8"))
    raise AssertionError(f"{path} has no glTF JSON chunk")


def _assert_gltf_report(data: dict[str, Any], path: str, *, images: int) -> None:
    doc = _gltf_document(path)
    primitives = sum(len(mesh.get("primitives") or []) for mesh in doc.get("meshes") or [])
    materials = len(doc.get("materials") or [])
    image_count = len(doc.get("images") or [])
    version = str((doc.get("asset") or {}).get("version") or "")
    assert version.startswith("2"), version
    assert data["primitive_count"] == primitives, data
    assert data["material_count"] == materials, data
    assert data["image_count"] == image_count == images, data
    assert data["up_axis"] == "+Y", data
    assert data["units"] == "meters", data
    assert primitives >= 1 and materials >= 1


def _usd_file_counts(client: StdioJsonRpcClient, path: str) -> dict[str, Any]:
    code = (
        "from pxr import Usd, UsdGeom, UsdShade\n"
        f"stage = Usd.Stage.Open({path!r})\n"
        "if not stage:\n"
        f"    raise RuntimeError('USD stage did not open: {path!r}')\n"
        "up = str(UsdGeom.GetStageUpAxis(stage))\n"
        "if up in ('X', 'Y', 'Z'):\n"
        "    up = '+' + up\n"
        "meters = float(UsdGeom.GetStageMetersPerUnit(stage))\n"
        "if abs(meters - 1.0) <= 1e-4:\n"
        "    units = 'meters'\n"
        "elif abs(meters - 0.01) <= 1e-6:\n"
        "    units = 'centimeters'\n"
        "else:\n"
        "    units = f'{meters:g} meters'\n"
        "primitives = materials = 0\n"
        "images = set()\n"
        "for prim in stage.Traverse():\n"
        "    if prim.IsA(UsdGeom.Mesh):\n"
        "        primitives += 1\n"
        "    if prim.IsA(UsdShade.Material):\n"
        "        materials += 1\n"
        "    if not prim.IsA(UsdShade.Shader):\n"
        "        continue\n"
        "    shader = UsdShade.Shader(prim)\n"
        "    ident = None\n"
        "    getter = getattr(shader, 'GetShaderId', None)\n"
        "    if getter is not None:\n"
        "        try:\n"
        "            ident = getter()\n"
        "        except TypeError:\n"
        "            ident = None\n"
        "    if not ident:\n"
        "        attr = shader.GetIdAttr()\n"
        "        ident = attr.Get() if attr is not None else None\n"
        "    if str(ident or '') != 'UsdUVTexture':\n"
        "        continue\n"
        "    file_input = shader.GetInput('file')\n"
        "    value = file_input.Get() if file_input is not None else None\n"
        "    asset = ''\n"
        "    if value is not None:\n"
        "        asset = str(getattr(value, 'resolvedPath', '') or getattr(value, 'path', '') or value).strip('@')\n"
        "    images.add(asset or str(prim.GetPath()))\n"
        "result = {\n"
        "    'primitive_count': primitives,\n"
        "    'material_count': materials,\n"
        "    'image_count': len(images),\n"
        "    'up_axis': up,\n"
        "    'units': units,\n"
        "}\n"
    )
    reply = client.tool("blinder_run_python", {"code": code})
    assert reply["isError"] is False, reply["data"]
    return reply["data"]["result"]


def _assert_usd_report(client: StdioJsonRpcClient, data: dict[str, Any], path: str, *, images: int) -> None:
    parsed = _usd_file_counts(client, path)
    for key in ("primitive_count", "material_count", "image_count", "up_axis", "units"):
        assert data[key] == parsed[key], (key, data, parsed)
    assert data["image_count"] == images, data
    assert data["up_axis"] == "+Y", data
    assert data["units"] == "meters", data
    assert data["primitive_count"] >= 1 and data["material_count"] >= 1, data
    import zipfile

    with zipfile.ZipFile(path) as archive:
        packed = [
            name
            for name in archive.namelist()
            if os.path.splitext(name)[1].lower() in {".png", ".jpg", ".jpeg", ".webp"}
        ]
    assert len(packed) == images, packed


def test_cc0_scenes(blinder_bin: str) -> None:
    for scene in SCENES:
        if not scene["path"].is_file():
            raise AssertionError(f"Missing vendored scene: {scene['path']}")

    client = StdioJsonRpcClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_cc0_scenes_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-cc0-scenes", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)

        for index, scene in enumerate(SCENES):
            if index:
                client.tool("blinder_scene_reset", {})
            _assert_source_scene(client, scene)

            glb_path = os.path.join(tmp, f"{scene['label']}.glb")
            usdz_path = os.path.join(tmp, f"{scene['label']}.usdz")
            glb = client.tool(
                "blinder_export_asset",
                {"filepath": glb_path, "profile": "gltf_glb", "targets": [scene["mesh"]]},
            )
            assert glb["isError"] is False, glb["data"]
            assert glb["data"]["size_bytes"] > 0 and os.path.isfile(glb_path)

            usdz = client.tool(
                "blinder_export_asset",
                {"filepath": usdz_path, "profile": "usd_arkit", "targets": [scene["mesh"]]},
            )
            assert usdz["isError"] is False, usdz["data"]
            assert usdz["data"]["size_bytes"] > 0 and os.path.isfile(usdz_path)
            _assert_gltf_report(glb["data"], glb_path, images=scene["glb_images"])
            _assert_usd_report(client, usdz["data"], usdz_path, images=scene["usdz_images"])

            probe = client.tool("blinder_render_probe", {"prefer_gpu": False})
            assert probe["isError"] is False, probe["data"]
            assert probe["data"]["cycles_available"] is True
            assert probe["data"]["devices"]

            view = client.tool(
                "blinder_render_view",
                {
                    "targets": [scene["mesh"]],
                    "view": "iso",
                    "resolution": [64, 64],
                    "samples": 2,
                    "device": "CPU",
                    "inline_image": True,
                },
            )
            assert view["isError"] is False, view["data"]
            assert [block["type"] for block in view["content"]] == ["text", "image"]
            assert view["content"][1]["mimeType"] == "image/png"
            width, height = parse_png_dimensions(base64.b64decode(view["content"][1]["data"]))
            assert (width, height) == (64, 64), (width, height)

            _assert_reimport(
                client,
                glb_path,
                material=scene["material"],
                vertices=scene["glb_vertices"],
                triangles=scene["glb_triangles"],
                images=scene["glb_images"],
            )
            _assert_reimport(
                client,
                usdz_path,
                material=scene["material"],
                vertices=scene["usdz_vertices"],
                triangles=scene["usdz_triangles"],
                images=scene["usdz_images"],
            )
            print(
                f"[PASS] {scene['label']}: mesh {scene['mesh']} "
                f"{scene['vertices']} verts / {scene['faces']} faces, "
                f"material {scene['material']}, {scene['images']} images, "
                f"GLB {glb['data']['primitive_count']} prims / {glb['data']['image_count']} images, "
                f"USDZ {usdz['data']['primitive_count']} prims / {usdz['data']['image_count']} images, "
                f"{glb['data']['up_axis']} {glb['data']['units']}, 64x64 preview"
            )
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Round-trip the vendored CC0 USD scenes through MCP.")
    parser.add_argument("blinder_bin", help="Path to the Blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2
    test_cc0_scenes(args.blinder_bin)
    print("All CC0 scene tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

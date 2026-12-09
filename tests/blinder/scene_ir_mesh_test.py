#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene IR mesh slots, face groups, and sharp edges through the MCP server.

Usage:
    python3 tests/blinder/scene_ir_mesh_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import subprocess
import tempfile
from typing import Any


BOX_VERTS = [
    [0.0, 0.0, 0.0],
    [1.0, 0.0, 0.0],
    [1.0, 1.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 1.0],
    [1.0, 0.0, 1.0],
    [1.0, 1.0, 1.0],
    [0.0, 1.0, 1.0],
]
BOX_FACES = [
    [0, 1, 2, 3],
    [4, 7, 6, 5],
    [0, 4, 5, 1],
    [1, 5, 6, 2],
    [2, 6, 7, 3],
    [3, 7, 4, 0],
]
BOX_SLOTS = ["Red", "Green", "Blue"]
BOX_FACE_MATERIALS = [0, 0, 1, 1, 2, 2]
BOX_GROUPS = {"lid": [1], "sides": [2, 3, 4, 5]}


def uv_sphere_mesh(segments: int = 16, rings: int = 8) -> tuple[list, list, list]:
    """UV sphere with one longitudinal seam in the per-loop UVs."""
    verts: list[list[float]] = [[0.0, 0.0, 1.0]]
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        z = math.cos(phi)
        radius = math.sin(phi)
        for seg in range(segments):
            theta = 2.0 * math.pi * seg / segments
            verts.append([radius * math.cos(theta), radius * math.sin(theta), z])
    verts.append([0.0, 0.0, -1.0])

    faces: list[list[int]] = []
    uvs: list[list[float]] = []

    def u_at(seg: int, *, seam_end: bool) -> float:
        return 1.0 if seam_end else seg / segments

    for seg in range(segments):
        seam = seg == segments - 1
        v1 = 1 + seg
        v2 = 1 + ((seg + 1) % segments)
        faces.append([0, v2, v1])
        vlat = 1.0 - (1.0 / rings)
        uvs.extend(
            [
                [(seg + 0.5) / segments, 1.0],
                [u_at(seg + 1, seam_end=seam), vlat],
                [u_at(seg, seam_end=False), vlat],
            ]
        )

    for ring in range(rings - 2):
        for seg in range(segments):
            seam = seg == segments - 1
            a = 1 + ring * segments + seg
            b = 1 + ring * segments + ((seg + 1) % segments)
            c = 1 + (ring + 1) * segments + ((seg + 1) % segments)
            d = 1 + (ring + 1) * segments + seg
            faces.append([a, b, c, d])
            ua = u_at(seg, seam_end=False)
            ub = u_at(seg + 1, seam_end=seam)
            va = 1.0 - (ring + 1) / rings
            vb = 1.0 - (ring + 2) / rings
            uvs.extend([[ua, va], [ub, va], [ub, vb], [ua, vb]])

    base = 1 + (rings - 2) * segments
    south = len(verts) - 1
    for seg in range(segments):
        seam = seg == segments - 1
        faces.append([base + seg, base + ((seg + 1) % segments), south])
        vlat = 1.0 / rings
        uvs.extend(
            [
                [u_at(seg, seam_end=False), vlat],
                [u_at(seg + 1, seam_end=seam), vlat],
                [(seg + 0.5) / segments, 0.0],
            ]
        )
    return verts, faces, uvs


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "120"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
        if expect_error:
            assert res["isError"] is True, payload
        else:
            assert res["isError"] is False, payload
        return payload

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def glb_json(path: str) -> dict[str, Any]:
    raw = open(path, "rb").read()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise AssertionError(f"{path} is not a GLB ({len(raw)} bytes)")
    offset = 12
    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        chunk = raw[offset + 8 : offset + 8 + chunk_len]
        offset += 8 + chunk_len
        if chunk_type == 0x4E4F534A:
            return json.loads(chunk)
    raise AssertionError(f"{path} has no JSON chunk")


def position_count(doc: dict[str, Any]) -> int:
    total = 0
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            accessor = doc["accessors"][prim["attributes"]["POSITION"]]
            total += int(accessor["count"])
    return total


def _pbr(color: list[float]) -> dict[str, Any]:
    return {"pbr": {"base_color": color, "metallic": 0.0, "roughness": 0.5}}


def _mesh_object(name: str, verts, faces, **extra: Any) -> dict[str, Any]:
    obj: dict[str, Any] = {"name": name, "kind": "mesh", "verts": verts, "faces": faces}
    obj.update(extra)
    return obj


def _read_ir(client: McpClient) -> dict[str, Any]:
    res = client.call("resources/read", {"uri": "blinder://scene/ir"})["result"]
    return json.loads(res["contents"][0]["text"])


def _object(spec: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [obj for obj in spec["objects"] if obj["name"] == name]
    assert len(matches) == 1, spec["objects"]
    return matches[0]


def test_scene_ir_mesh(blinder_bin: str) -> None:
    sphere_verts, sphere_faces, sphere_uvs = uv_sphere_mesh()
    materials = {
        "Red": _pbr([0.8, 0.1, 0.1, 1.0]),
        "Green": _pbr([0.1, 0.7, 0.2, 1.0]),
        "Blue": _pbr([0.1, 0.2, 0.8, 1.0]),
        "Gray": _pbr([0.6, 0.6, 0.6, 1.0]),
    }
    spec = {
        "schema_version": "1.0",
        "name": "MeshSurface",
        "materials": materials,
        "objects": [
            _mesh_object(
                "Box",
                BOX_VERTS,
                BOX_FACES,
                material_slots=BOX_SLOTS,
                face_materials=BOX_FACE_MATERIALS,
                groups=BOX_GROUPS,
            ),
            _mesh_object(
                "SharpCube",
                BOX_VERTS,
                BOX_FACES,
                material="Gray",
                sharp_angle_deg=50,
            ),
            _mesh_object(
                "SmoothSphere",
                sphere_verts,
                sphere_faces,
                uvs=sphere_uvs,
                material="Gray",
                shade_smooth=True,
            ),
            _mesh_object(
                "FlatSphere",
                sphere_verts,
                sphere_faces,
                uvs=sphere_uvs,
                material="Gray",
                shade_smooth=False,
            ),
            _mesh_object(
                "AngleSphere",
                sphere_verts,
                sphere_faces,
                uvs=sphere_uvs,
                material="Gray",
                sharp_angle_deg=50,
            ),
        ],
    }

    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_scene_ir_mesh_")
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "scene-ir-mesh", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")

        bad = client.tool(
            "blinder_compile_scene",
            {
                "spec": {
                    "schema_version": "1.0",
                    "materials": {"Red": materials["Red"]},
                    "objects": [
                        _mesh_object(
                            "Bad",
                            BOX_VERTS,
                            BOX_FACES,
                            material_slots=["Red", "Missing"],
                            face_materials=[0, 0, 0, 0, 0, 1],
                        )
                    ],
                }
            },
            expect_error=True,
        )
        assert "unknown materials" in bad["error"], bad

        compiled = client.tool("blinder_compile_scene", {"spec": spec})
        assert set(compiled["objects_created"]) == {
            "Box",
            "SharpCube",
            "SmoothSphere",
            "FlatSphere",
            "AngleSphere",
        }, compiled

        counts: dict[str, int] = {}
        for name in ("Box", "SharpCube", "SmoothSphere", "FlatSphere", "AngleSphere"):
            path = os.path.join(tmp, f"{name}.glb")
            exported = client.tool(
                "blinder_export_asset",
                {"filepath": path, "profile": "gltf_glb", "targets": [name], "qa_strict": False},
            )
            assert exported["size_bytes"] > 0 and os.path.isfile(path), exported
            doc = glb_json(path)
            counts[name] = position_count(doc)
            if name == "Box":
                assert len(doc["meshes"]) == 1, doc["meshes"]
                assert len(doc["meshes"][0]["primitives"]) == 3, doc["meshes"][0]["primitives"]
                assert len(doc["materials"]) == 3, doc["materials"]

        assert counts["SharpCube"] == 24, counts
        assert counts["AngleSphere"] == counts["SmoothSphere"], counts
        assert counts["AngleSphere"] < counts["FlatSphere"], counts

        extracted = _read_ir(client)
        box = _object(extracted, "Box")
        assert box["material_slots"] == BOX_SLOTS, box
        assert box["face_materials"] == BOX_FACE_MATERIALS, box
        assert box["groups"] == BOX_GROUPS, box

        patched = client.tool(
            "blinder_patch_scene",
            {
                "patch": {"metadata": {"name": "MeshSurfaceRoundTrip"}},
                "save": False,
                "recompile": True,
            },
        )
        again = _object(patched["spec"], "Box")
        assert again["material_slots"] == BOX_SLOTS, again
        assert again["face_materials"] == BOX_FACE_MATERIALS, again
        assert again["groups"] == BOX_GROUPS, again
        live = _object(_read_ir(client), "Box")
        assert live["material_slots"] == BOX_SLOTS, live
        assert live["face_materials"] == BOX_FACE_MATERIALS, live
        assert live["groups"] == BOX_GROUPS, live
        print(
            "[PASS] scene_ir_mesh "
            f"box_prims=3 sharp_cube={counts['SharpCube']} "
            f"sphere smooth={counts['SmoothSphere']} angle={counts['AngleSphere']} flat={counts['FlatSphere']}"
        )
    finally:
        client.close()
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", nargs="?", default=os.environ.get("BLINDER_BIN", "blinder"))
    args = parser.parse_args()
    test_scene_ir_mesh(args.blinder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

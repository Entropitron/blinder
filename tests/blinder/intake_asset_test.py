#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_intake_asset.

Usage:
    python3 tests/blinder/intake_asset_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import Any


SOURCE_COLOR = (0.82, 0.14, 0.09, 1.0)


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        env = os.environ.copy()
        env["BLINDER_SKINTOKENS_STUB"] = "1"
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "300"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": 180})
        assert payload["ok"] is True, payload
        return payload["result"]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


_BUILD = r"""
import hashlib
import os

import bmesh
import blinder
import numpy as np
from blinder.api import create_uv_sphere, export_gltf

PATH = PATH
COLOR = COLOR

blinder.clear_scene()
sphere = create_uv_sphere("IntakeSrc", radius=0.5, segments=64, rings=32, calc_uvs=True)
mesh = sphere.data

bm = bmesh.new()
bm.from_mesh(mesh)
bm.faces.ensure_lookup_table()
# Hole.
for face in list(bm.faces)[:6]:
    bm.faces.remove(face)
# Non-manifold fin: a third face on a south-pole interior edge, offset outward.
bm.normal_update()
bm.edges.ensure_lookup_table()
candidates = [item for item in bm.edges if len(item.link_faces) == 2]
edge = min(candidates, key=lambda item: item.verts[0].co.z + item.verts[1].co.z)
normal = (edge.verts[0].normal + edge.verts[1].normal).normalized()
mid = (edge.verts[0].co + edge.verts[1].co) * 0.5
extra = bm.verts.new(mid + normal * 0.015)
bm.faces.new((edge.verts[0], edge.verts[1], extra))
# Loose bits.
loose_a = bm.verts.new((1.4, 0.0, 0.0))
loose_b = bm.verts.new((1.5, 0.0, 0.0))
bm.edges.new((loose_a, loose_b))
bm.verts.new((1.6, 0.2, 0.0))
bm.edges.ensure_lookup_table()
bm.verts.ensure_lookup_table()
boundary_edges = sum(1 for edge in bm.edges if edge.is_boundary)
non_manifold_edges = sum(1 for edge in bm.edges if len(edge.link_faces) > 2)
loose_bits = sum(1 for vert in bm.verts if not vert.link_faces)
bm.to_mesh(mesh)
bm.free()
mesh.update()

if not mesh.uv_layers:
    mesh.uv_layers.new(name="UVMap")

image = blinder.data.images.new("IntakeFlat", 16, 16, alpha=True)
pixels = np.empty(16 * 16 * 4, dtype=np.float32)
pixels[0::4] = COLOR[0]
pixels[1::4] = COLOR[1]
pixels[2::4] = COLOR[2]
pixels[3::4] = COLOR[3]
image.pixels.foreach_set(pixels)
image.filepath_raw = os.path.join(os.path.dirname(PATH), "intake_flat.png")
image.file_format = "PNG"
image.save()

mat = blinder.data.materials.new("IntakeTex")
tree = mat.node_tree
bsdf = tree.nodes.get("Principled BSDF")
tex = tree.nodes.new("ShaderNodeTexImage")
tex.image = image
tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
mesh.materials.clear()
mesh.materials.append(mat)

export_gltf(PATH, targets=[sphere.name], export_format="GLB", export_texcoords=True, export_materials="EXPORT")

count = len(mesh.vertices)
coords = np.empty(count * 3, dtype=np.float32)
mesh.vertices.foreach_get("co", coords)
result = {
    "path": PATH,
    "verts": count,
    "digest": hashlib.sha256(coords.tobytes()).hexdigest(),
    "faces": len(mesh.polygons),
    "boundary_edges": boundary_edges,
    "non_manifold_edges": non_manifold_edges,
    "loose_bits": loose_bits,
}
"""

_SOURCE_STATE = r"""
import hashlib
import blinder
import numpy as np

obj = blinder.data.objects[NAME]
count = len(obj.data.vertices)
coords = np.empty(count * 3, dtype=np.float32)
obj.data.vertices.foreach_get("co", coords)
result = {
    "verts": count,
    "digest": hashlib.sha256(coords.tobytes()).hexdigest(),
    "name": obj.name,
}
"""

_LOW_STATE = r"""
import blinder
from blinder.inspect import inspect_mesh_geometry

obj = blinder.data.objects[NAME]
report = inspect_mesh_geometry(obj, evaluated=False)
counts = report["counts"]
faces = int(counts["faces"])
quads = int(counts["quads"])
result = {
    "name": obj.name,
    "manifold": bool(report["topology"]["is_manifold"]),
    "non_manifold_edges": int(report["topology"]["non_manifold_edges"]),
    "quad_fraction": (float(quads) / float(faces)) if faces else 0.0,
    "has_uvs": bool(report["uvs"]["has_uvs"]),
    "faces": faces,
    "quads": quads,
}
"""

_BAKE_MEAN = r"""
import blinder
import numpy as np

img = blinder.data.images.load(PATH, check_existing=False)
try:
    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    rgba = buf.reshape((h, w, 4))
    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]
    covered = alpha > 0.05
    if not np.any(covered):
        covered = np.ones((h, w), dtype=bool)
    mean = rgb[covered].mean(axis=0)
    result = {"mean": [float(v) for v in mean], "covered": int(covered.sum())}
finally:
    blinder.data.images.remove(img)
"""


def _code(template: str, **names: Any) -> str:
    header = "".join(f"{key} = {json.dumps(value)}\n" for key, value in names.items())
    return header + template


def _stage(payload: dict[str, Any], name: str) -> dict[str, Any]:
    stages = payload.get("stages") or []
    found = next((item for item in stages if item.get("name") == name), None)
    assert found is not None, (name, stages)
    return found


def test_intake_asset(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="intake_asset_test_")
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "intake-asset-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_intake_asset")
        assert "intake" in listed["description"].lower()

        glb_path = os.path.join(tmp, "dense_hole.glb")
        built = client.python(_code(_BUILD, PATH=glb_path, COLOR=list(SOURCE_COLOR)))
        assert os.path.isfile(glb_path), built
        assert built["verts"] > 100, built
        assert built["boundary_edges"] > 0, built
        assert built["non_manifold_edges"] > 0, built
        assert built["loose_bits"] > 0, built

        client.python("import blinder\nblinder.clear_scene()\nresult = {'cleared': True}\n")

        bake_dir = os.path.join(tmp, "bake")
        glb_out = os.path.join(tmp, "low.glb")
        usdz_out = os.path.join(tmp, "low.usdz")
        payload = client.tool("blinder_intake_asset", {
            "filepath": glb_path,
            "generator": "direct3d",
            "keep_source": True,
            "retopo": {
                "target": {"faces": 1200},
                "backend": "weft",
                "symmetry": "off",
                "max_hausdorff_rel": 0.05,
            },
            "uv": {"preset": "angle"},
            "bake": {
                "maps": ["base_color"],
                "resolution": 32,
                "samples": 2,
                "output_dir": bake_dir,
            },
            "export": [
                {"filepath": glb_out, "profile": "gltf_glb"},
                {"filepath": usdz_out, "profile": "usd_arkit"},
            ],
            "qa": {"preset": "web_gltf"},
            "timeout_s": 300,
        })
        assert payload["ok"] is True, payload
        source_name = payload["source"]
        low_name = payload["low"]
        assert source_name and low_name and source_name != low_name, payload
        digest_before = (payload.get("source_digest") or {}).get("digest")
        verts_before = (payload.get("source_digest") or {}).get("vertices")
        assert digest_before and verts_before, payload

        low = client.python(_code(_LOW_STATE, NAME=low_name))
        assert low["manifold"] is True, low
        assert low["non_manifold_edges"] == 0, low
        assert low["quad_fraction"] >= 0.5, low
        assert low["has_uvs"] is True, low

        repair_stage = _stage(payload, "repair")
        assert repair_stage["status"] == "ok", repair_stage
        repair_report = (repair_stage.get("outputs") or {}).get("report") or {}
        repair_ops = [
            step.get("op")
            for step in ((repair_report.get("pipeline") or {}).get("resolved") or [])
        ]
        follow_ops = [
            step.get("op")
            for step in (((repair_report.get("self_intersections") or {}).get("pipeline") or {}).get("resolved") or [])
        ]
        assert "fix_self_intersections" in repair_ops or "fix_self_intersections" in follow_ops, repair_stage

        bake_stage = _stage(payload, "bake")
        assert bake_stage["status"] == "ok", bake_stage
        maps = (bake_stage.get("outputs") or {}).get("maps") or payload.get("outputs", {}).get("bake") or {}
        base_path = maps.get("base_color")
        assert base_path and os.path.isfile(base_path), bake_stage
        mean = client.python(_code(_BAKE_MEAN, PATH=base_path))
        for got, expected in zip(mean["mean"], SOURCE_COLOR[:3]):
            assert abs(got - expected) < 0.18, (mean, SOURCE_COLOR)

        source_after = client.python(_code(_SOURCE_STATE, NAME=source_name))
        assert source_after["verts"] == verts_before, (built, source_after)
        assert source_after["digest"] == digest_before, (built, source_after)

        assert os.path.isfile(glb_out), payload
        assert os.path.isfile(usdz_out), payload
        assert _stage(payload, "export")["status"] == "ok", payload
        qa_stage = _stage(payload, "qa")
        assert qa_stage["status"] == "ok", qa_stage
        assert (qa_stage.get("metrics") or {}).get("passed") is True, qa_stage
        qa = client.tool("blinder_qa_validate", {"targets": [low_name], "preset": "web_gltf", "timeout_s": 60})
        assert qa.get("passed") is True, qa
        audit = client.tool("blinder_audit_gltf", {"filepath": glb_out, "timeout_s": 60})
        assert audit.get("ok", True) is not False, audit
        with zipfile.ZipFile(usdz_out) as archive:
            names = archive.namelist()
        assert any(name.lower().endswith((".usd", ".usda", ".usdc")) for name in names), names

        stop = client.tool("blinder_intake_asset", {
            "object": source_name,
            "stop_after": "repair",
            # Default repair boolean-unions the intersecting fin. That step is
            # about a minute idle and can pass 180s when the full suite shares
            # the runner, so this call uses the same budget as the other intakes.
            "timeout_s": 300,
        })
        assert stop["ok"] is True, stop
        assert _stage(stop, "repair")["status"] == "ok", stop
        later = [item for item in stop["stages"] if item["name"] != "repair"]
        assert later, stop
        assert all(item["status"] == "skipped" for item in later), stop
        assert stop.get("low") != low_name or _stage(stop, "retopo")["status"] == "skipped"

        rigged = client.tool("blinder_intake_asset", {
            "object": source_name,
            "retopo": {
                "target": {"faces": 800},
                "backend": "quadriflow",
                "symmetry": "off",
                "max_hausdorff_rel": 0.05,
            },
            "uv": {"preset": "angle"},
            "rig": "skintokens",
            "timeout_s": 300,
        })
        assert rigged["ok"] is True, rigged
        assert isinstance(rigged.get("rig_job_id"), str) and rigged["rig_job_id"], rigged
        assert _stage(rigged, "rig")["status"] == "ok", rigged
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: intake_asset_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_intake_asset(blinder_bin)
    print("[PASS] intake_asset_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""glTF log level, n-gon tangent preflight, and optional n-gon triangulation."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient


CUBE = r"""
import blinder
blinder.clear_scene()
cube = blinder.create_cube("Cube", size=2.0, calc_uvs=True)
blinder.assign_material(cube, blinder.create_pbr_material("CubeMat", base_color=(0.2, 0.6, 0.8, 1.0), roughness=0.4))
result = {"name": cube.name, "faces": len(cube.data.polygons)}
"""

PANEL = r"""
import math
import blinder
blinder.clear_scene()
verts = []
for index in range(5):
    angle = (2.0 * math.pi * index / 5.0) - math.pi / 2.0
    verts.append((math.cos(angle), math.sin(angle), 0.0))
verts.extend(((2.0, 0.0, 0.0), (3.0, 0.0, 0.0), (3.0, 1.0, 0.0), (2.0, 1.0, 0.0)))
obj = blinder.create_mesh("Panel", verts, [(0, 1, 2, 3, 4), (5, 6, 7, 8)])
mesh = obj.data
layer = mesh.uv_layers.new(name="UVMap")
for loop in mesh.loops:
    co = mesh.vertices[loop.vertex_index].co
    layer.data[loop.index].uv = ((co.x + 1.0) / 5.0, (co.y + 1.0) / 3.0)
blinder.assign_material(obj, blinder.create_pbr_material("PanelMat", base_color=(0.8, 0.3, 0.1, 1.0), roughness=0.45))

def face_counts(mesh):
    counts = {"tris": 0, "quads": 0, "ngons": 0}
    for poly in mesh.polygons:
        size = len(poly.vertices)
        if size == 3:
            counts["tris"] += 1
        elif size == 4:
            counts["quads"] += 1
        elif size > 4:
            counts["ngons"] += 1
    counts["uvs"] = len(mesh.uv_layers)
    return counts

result = face_counts(mesh)
"""

DISPLACED = r"""
import math
import blinder
blinder.clear_scene()
verts = []
for index in range(5):
    angle = (2.0 * math.pi * index / 5.0) - math.pi / 2.0
    verts.append((math.cos(angle), math.sin(angle), 0.0))
obj = blinder.create_mesh("Displaced", verts, [(0, 1, 2, 3, 4)])
mesh = obj.data
layer = mesh.uv_layers.new(name="UVMap")
for loop in mesh.loops:
    co = mesh.vertices[loop.vertex_index].co
    layer.data[loop.index].uv = ((co.x + 1.0) * 0.5, (co.y + 1.0) * 0.5)
blinder.assign_material(obj, blinder.create_pbr_material("DispMat", base_color=(0.2, 0.7, 0.3, 1.0), roughness=0.4))
modifier = obj.modifiers.new("Hold", "DISPLACE")
modifier.strength = 0.0
result = {
    "ngons": sum(1 for poly in mesh.polygons if len(poly.vertices) > 4),
    "modifiers": [item.name for item in obj.modifiers],
}
"""

DISPLACED_STATE = r"""
import blinder
obj = blinder.data.objects["Displaced"]
result = {
    "ngons": sum(1 for poly in obj.data.polygons if len(poly.vertices) > 4),
    "modifiers": [item.name for item in obj.modifiers],
}
"""

COUNTS = r"""
import blinder
mesh = blinder.data.objects["Panel"].data
counts = {"tris": 0, "quads": 0, "ngons": 0}
for poly in mesh.polygons:
    size = len(poly.vertices)
    if size == 3:
        counts["tris"] += 1
    elif size == 4:
        counts["quads"] += 1
    elif size > 4:
        counts["ngons"] += 1
result = counts
"""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def invoke(client, name, arguments):
    response = client.call("tools/call", {"name": name, "arguments": arguments})
    result = response["result"]
    payload = json.loads(result["content"][0]["text"])
    return bool(result["isError"]), payload


def python(client, code):
    failed, payload = invoke(client, "blinder_run_python", {"code": code, "timeout_s": 120})
    require(failed is False and payload.get("ok") is True, payload.get("traceback") or payload)
    return payload["result"]


def finding_codes(report):
    return [item.get("code") for item in (report or {}).get("findings", [])]


def assert_tangent_preflight(payload, *, strict):
    text = json.dumps(payload)
    require("Panel" in text, payload)
    require("triangulate_ngons=True" in text, payload)
    require("blinder_optimize_mesh(action='cleanup', triangulate=True)" in text, payload)
    report = payload.get("qa")
    if report is None and isinstance(payload.get("data"), dict):
        report = payload["data"].get("qa")
    codes = finding_codes(report)
    require("tangent_ngons" in codes, payload)
    findings = [item for item in report["findings"] if item.get("code") == "tangent_ngons"]
    require(len(findings) == 1 and findings[0]["object"] == "Panel", findings)
    require(findings[0]["details"]["ngons"] == 1, findings)
    require(findings[0]["severity"] == ("error" if strict else "warning"), findings)


def assert_tangents(audit):
    require(audit["ok"] is True, {"summary": audit.get("summary"), "findings": audit.get("findings", [])[:8]})
    require(audit["summary"]["missing_tangents"] == 0, audit["summary"])
    require(audit["primitives"], audit)
    for primitive in audit["primitives"]:
        tangents = primitive.get("tangents") or {}
        require(tangents.get("present") is True, primitive)
        require(primitive.get("skipped") in (None, False, ""), primitive)
        require(tangents.get("zero", 0) == 0, tangents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_ngon_") as tmp:
        root = Path(tmp)
        client = McpClient(args.blinder)
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ngon-preflight", "version": "1"}},
        )
        client.notify("notifications/initialized")
        try:
            cube = python(client, CUBE)
            require(cube["faces"] == 6, cube)
            log_path = root / "loglevel.glb"
            failed, exported = invoke(client, "blinder_export_asset", {
                "filepath": str(log_path),
                "profile": "gltf_glb",
                "targets": ["Cube"],
                "qa_enabled": False,
                "options": {"export_loglevel": 40},
            })
            require(failed is False, exported)
            require(log_path.is_file() and log_path.stat().st_size > 0, exported)
            require(exported["options_applied"]["export_loglevel"] == 40, exported["options_applied"])
            require("KeyError" not in json.dumps(exported) and "loglevel" not in str(exported.get("error")), exported)
            print("LOGLEVEL " + json.dumps({"bytes": log_path.stat().st_size, "loglevel": 40}))

            panel = python(client, PANEL)
            require(panel == {"tris": 0, "quads": 1, "ngons": 1, "uvs": 1}, panel)

            blocked = root / "blocked.glb"
            failed, blocked_payload = invoke(client, "blinder_export_asset", {
                "filepath": str(blocked),
                "profile": "gltf_glb",
                "targets": ["Panel"],
                "qa_strict": True,
                "auto_uv": False,
                "triangulate_ngons": False,
                "options": {"export_tangents": True},
            })
            require(failed is True, blocked_payload)
            require(blocked_payload.get("code") == -32005, blocked_payload)
            assert_tangent_preflight(blocked_payload, strict=True)
            require(not blocked.is_file(), blocked_payload)
            require(python(client, COUNTS) == {"tris": 0, "quads": 1, "ngons": 1}, "strict preflight edited the mesh")
            print("PREFLIGHT_STRICT " + json.dumps({
                "code": blocked_payload["code"],
                "finding": next(item for item in blocked_payload["data"]["qa"]["findings"] if item["code"] == "tangent_ngons"),
            }))

            # gltf_game already exports tangents. Publish forwards that operator dict.
            # N-gon caps stay a warning so game_realtime scenes still publish.
            profiled = root / "game_profile.glb"
            failed, profiled_payload = invoke(client, "blinder_export_asset", {
                "filepath": str(profiled),
                "profile": "gltf_game",
                "targets": ["Panel"],
                "qa_strict": True,
                "auto_uv": False,
                "triangulate_ngons": False,
                "options": {"export_tangents": True},
            })
            require(failed is False, profiled_payload)
            require(profiled.is_file() and profiled.stat().st_size > 0, profiled_payload)
            assert_tangent_preflight(profiled_payload, strict=False)
            require(profiled_payload.get("qa", {}).get("passed") is True, profiled_payload.get("qa"))
            require(python(client, COUNTS)["ngons"] == 1, "profile warning triangulated the mesh")
            print("PREFLIGHT_PROFILE " + json.dumps({"warnings": profiled_payload["warnings"]}))

            warned = root / "warned.glb"
            failed, warned_payload = invoke(client, "blinder_export_asset", {
                "filepath": str(warned),
                "profile": "gltf_glb",
                "targets": ["Panel"],
                "qa_strict": False,
                "auto_uv": False,
                "triangulate_ngons": False,
                "options": {"export_tangents": True},
            })
            require(failed is False, warned_payload)
            require(warned.is_file(), warned_payload)
            assert_tangent_preflight(warned_payload, strict=False)
            require(any("tangent_ngons" in message or "n-gon" in message for message in warned_payload["warnings"]), warned_payload["warnings"])
            require("triangulated_ngons" not in warned_payload, warned_payload.keys())
            require(python(client, COUNTS)["ngons"] == 1, "warning path triangulated the mesh")
            print("PREFLIGHT_WARN " + json.dumps({"warnings": warned_payload["warnings"]}))

            fixed = root / "tangents.glb"
            failed, fixed_payload = invoke(client, "blinder_export_asset", {
                "filepath": str(fixed),
                "profile": "gltf_game",
                "targets": ["Panel"],
                "qa_strict": True,
                "auto_uv": False,
                "triangulate_ngons": False,
                "post_export_audit": True,
                "options": {"triangulate_ngons": True},
            })
            require(failed is False, fixed_payload)
            require(fixed.is_file() and fixed.stat().st_size > 0, fixed_payload)
            triangulated = fixed_payload.get("triangulated_ngons")
            require(triangulated == [{"object": "Panel", "ngons": 1, "method": "bmesh"}], triangulated)
            counts = python(client, COUNTS)
            require(counts["ngons"] == 0 and counts["quads"] == 1 and counts["tris"] == 3, counts)
            assert_tangents(fixed_payload["gltf_audit"])
            failed, audit = invoke(client, "blinder_audit_gltf", {"filepath": str(fixed)})
            require(failed is False, audit)
            assert_tangents(audit)
            print("TRIANGULATED " + json.dumps({
                "triangulated_ngons": triangulated,
                "counts": counts,
                "missing_tangents": audit["summary"]["missing_tangents"],
                "primitives": len(audit["primitives"]),
            }))

            displaced = python(client, DISPLACED)
            require(displaced == {"ngons": 1, "modifiers": ["Hold"]}, displaced)
            displaced_path = root / "displaced.glb"
            failed, displaced_payload = invoke(client, "blinder_export_asset", {
                "filepath": str(displaced_path),
                "profile": "gltf_game",
                "targets": ["Displaced"],
                "qa_strict": True,
                "auto_uv": False,
                "triangulate_ngons": True,
                "post_export_audit": True,
            })
            require(failed is False, displaced_payload)
            require(
                displaced_payload.get("triangulated_ngons") == [{"object": "Displaced", "ngons": 1, "method": "modifier"}],
                displaced_payload.get("triangulated_ngons"),
            )
            assert_tangents(displaced_payload["gltf_audit"])
            state = python(client, DISPLACED_STATE)
            require(state == {"ngons": 1, "modifiers": ["Hold"]}, state)
            print("MODIFIER " + json.dumps({"triangulated_ngons": displaced_payload["triangulated_ngons"], "after": state}))
        finally:
            client.close()
    print("[PASS] gltf_export_preflight")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Topology telemetry for cleanup, and Direct3D imports that keep provider normals.

Usage:
    python3 tests/blinder/cleanup_provider_normals_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_CLEANUP_NORMALS_JSON:"
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

COUNT_KEYS = ("vertices", "edges", "faces", "triangles")
TOPO_KEYS = ("non_manifold_edges", "boundary_edges", "wire_edges", "is_watertight")


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "180"],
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
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        result = resp["result"]
        assert result["isError"] is False, f"Tool {name} failed: {result['content'][0]['text']}"
        return json.loads(result["content"][0]["text"])

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)
        return int(self.proc.returncode or 0)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)


def _assert_counts(snapshot: dict[str, Any], label: str) -> None:
    for key in COUNT_KEYS + TOPO_KEYS:
        assert key in snapshot, f"{label} missing {key}: {snapshot}"


def test_in_process(blinder_bin: str, glb_path: str, sphere_path: str) -> dict[str, Any]:
    script = r"""
    import array
    import json

    import bmesh
    import blinder
    import blinder.api
    import mathutils

    AUTHORED = (0.0, 0.0, 1.0)

    def fingerprint(obj):
        mesh = obj.data
        mesh.update()
        coords = array.array("f", [0.0]) * (len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coords)
        faces = [tuple(poly.vertices) for poly in mesh.polygons]
        return {
            "vertices": len(mesh.vertices),
            "faces": len(mesh.polygons),
            "coords": [round(value, 6) for value in coords],
            "faces_idx": faces,
        }

    def corner_dots(mesh, axis):
        mesh.update()
        count = len(mesh.loops)
        buf = array.array("f", [0.0]) * (count * 3)
        mesh.corner_normals.foreach_get("vector", buf)
        dots = []
        for index in range(count):
            normal = buf[index * 3 : index * 3 + 3]
            length = (normal[0] ** 2 + normal[1] ** 2 + normal[2] ** 2) ** 0.5
            if length < 1e-8:
                dots.append(0.0)
                continue
            dots.append((normal[0] * axis[0] + normal[1] * axis[1] + normal[2] * axis[2]) / length)
        return dots

    def make_facing_cubes(name):
        obj = blinder.create_cube(name, size=2.0, calc_uvs=False)
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        originals = list(bm.verts)
        offset = mathutils.Vector((2.001, 0.0, 0.0))
        copies = [bm.verts.new(vert.co + offset) for vert in originals]
        mapping = dict(zip(originals, copies))
        for face in list(bm.faces):
            bm.faces.new([mapping[vert] for vert in face.verts])
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        return obj

    blinder.clear_scene()
    cube = blinder.create_cube("CleanCube", size=2.0, calc_uvs=False)
    cleaned = blinder.cleanup_mesh(cube)
    for snap_name in ("before", "after"):
        snap = cleaned[snap_name]
        for key in ("vertices", "edges", "faces", "triangles", "non_manifold_edges", "boundary_edges", "wire_edges", "is_watertight"):
            assert key in snap, (snap_name, snap)
        assert snap["is_watertight"] is True, snap
        assert snap["non_manifold_edges"] == 0, snap
        assert snap["boundary_edges"] == 0, snap
        assert snap["wire_edges"] == 0, snap
    delta = cleaned["topology_delta"]
    assert delta["non_manifold_edges"] == 0, delta
    assert delta["boundary_edges"] == 0, delta
    assert delta["wire_edges"] == 0, delta
    assert delta["regressed"] is False, delta
    assert cleaned["reverted"] is False, cleaned
    assert "attempted_after" not in cleaned

    blinder.clear_scene()
    twins = make_facing_cubes("Twins")
    before_fp = fingerprint(twins)
    guarded = blinder.cleanup_mesh(twins, merge_distance=0.01, guard_topology=True)
    assert guarded["before"]["is_watertight"] is True, guarded["before"]
    assert guarded["reverted"] is True, guarded
    assert guarded["after"] == guarded["before"], guarded
    attempted = guarded["attempted_after"]
    assert attempted != guarded["before"], attempted
    edge_defect = (
        attempted["non_manifold_edges"] > guarded["before"]["non_manifold_edges"]
        or attempted["boundary_edges"] > guarded["before"]["boundary_edges"]
        or attempted["wire_edges"] > guarded["before"]["wire_edges"]
    )
    assert edge_defect, attempted
    assert guarded["topology_delta"]["regressed"] is True, guarded["topology_delta"]
    assert fingerprint(twins) == before_fp, (fingerprint(twins), before_fp)

    committed = blinder.cleanup_mesh(twins, merge_distance=0.01, guard_topology=False)
    assert committed["reverted"] is False, committed
    assert committed["topology_delta"]["regressed"] is True, committed
    assert fingerprint(twins) != before_fp

    blinder.clear_scene()
    source = blinder.create_cube("ProviderSource", size=2.0, calc_uvs=False)
    authored = mathutils.Vector(AUTHORED)
    loops = []
    for poly in source.data.polygons:
        for _loop in poly.loop_indices:
            loops.append(authored)
    source.data.normals_split_custom_set(loops)
    source.data.update()
    assert source.data.has_custom_normals
    blinder.export_gltf(__GLB__, targets=source)

    sphere = blinder.create_uv_sphere("Dense", segments=24, rings=12, radius=1.0, calc_uvs=False)
    sphere.data.calc_loop_triangles()
    dense_tris = len(sphere.data.loop_triangles)
    assert dense_tris > 200, dense_tris
    blinder.export_gltf(__SPHERE__, targets=sphere)

    blinder.clear_scene()
    preserved_objs = blinder.import_asset(
        __GLB__,
        generator="direct3d",
        preserve_normals=True,
        retain_metrics=True,
        max_triangles=100000,
    )
    preserved = preserved_objs[0]
    preserved_dots = corner_dots(preserved.data, AUTHORED)
    assert preserved.data.has_custom_normals, "preserve_normals dropped the custom normal layer"
    assert sum(dot > 0.95 for dot in preserved_dots) == len(preserved_dots), preserved_dots[:8]
    preserved_custom = bool(preserved.data.has_custom_normals)
    preserved_min_dot = min(preserved_dots)
    stored = json.loads(preserved["blinder_stage_metrics"])
    live = blinder.api.take_import_stage_metrics()
    assert live == stored, (live, stored)
    assert stored["normals_preserved"] is True, stored
    for stage_name in ("raw", "decimated", "cleanup"):
        stage = stored[stage_name]
        assert stage["triangles"] > 0, stored
        assert stage["objects"], stored
        row = stage["objects"][0]
        for key in ("vertices", "triangles", "non_manifold_edges", "boundary_edges", "wire_edges", "is_watertight"):
            assert key in row, (stage_name, row)
    assert stored["decimated"]["max_triangles"] == 100000, stored["decimated"]
    assert stored["decimated"]["decimated"] is False, stored["decimated"]
    assert stored["raw"]["triangles"] == stored["decimated"]["triangles"] == stored["cleanup"]["triangles"]

    blinder.clear_scene()
    clobbered_objs = blinder.import_asset(
        __GLB__,
        generator="direct3d",
        preserve_normals=False,
        retain_metrics=True,
        max_triangles=100000,
    )
    clobbered = clobbered_objs[0]
    clobbered_dots = corner_dots(clobbered.data, AUTHORED)
    assert sum(dot > 0.95 for dot in clobbered_dots) < len(clobbered_dots), clobbered_dots[:8]
    assert clobbered_dots != preserved_dots
    clobbered_high = sum(dot > 0.95 for dot in clobbered_dots) / float(len(clobbered_dots))
    assert clobbered_high < 1.0, clobbered_dots[:8]
    clobbered_metrics = json.loads(clobbered["blinder_stage_metrics"])
    assert clobbered_metrics["normals_preserved"] is False, clobbered_metrics

    blinder.clear_scene()
    capped = blinder.import_asset(
        __SPHERE__,
        generator="direct3d",
        preserve_normals=True,
        retain_metrics=True,
        max_triangles=80,
    )[0]
    capped_metrics = json.loads(capped["blinder_stage_metrics"])
    assert capped_metrics["normals_preserved"] is True
    assert capped_metrics["raw"]["triangles"] > 200, capped_metrics["raw"]
    assert capped_metrics["decimated"]["decimated"] is True, capped_metrics["decimated"]
    assert 0 < capped_metrics["decimated"]["triangles"] <= 80, capped_metrics["decimated"]
    assert capped_metrics["decimated"]["triangles"] < capped_metrics["raw"]["triangles"]
    assert capped_metrics["cleanup"]["triangles"] == capped_metrics["decimated"]["triangles"]
    assert "non_manifold_edges" in capped_metrics["cleanup"]["objects"][0]
    raw_tris = capped_metrics["raw"]["triangles"]
    decimated_tris = capped_metrics["decimated"]["triangles"]
    cleanup_tris = capped_metrics["cleanup"]["triangles"]
    guard_non_manifold = attempted["non_manifold_edges"]
    guard_boundary = attempted["boundary_edges"]

    blinder.clear_scene()
    compiled = blinder.compile_scene_ir({
        "schema_version": "1.0",
        "name": "GuardedCleanup",
        "objects": [{
            "name": "GuardedCube",
            "kind": "cube",
            "params": {"size": 1.0},
            "optimize": {"cleanup": {"guard_topology": True, "merge_distance": 0.0001}},
        }],
    })
    assert "GuardedCube" in compiled["objects_created"], compiled

    print(__MARKER__ + json.dumps({
        "clean_watertight": True,
        "guard_reverted": True,
        "guard_non_manifold": guard_non_manifold,
        "guard_boundary": guard_boundary,
        "preserved_custom": preserved_custom,
        "preserved_min_dot": preserved_min_dot,
        "clobbered_high_fraction": clobbered_high,
        "raw_tris": raw_tris,
        "decimated_tris": decimated_tris,
        "cleanup_tris": cleanup_tris,
    }))
    """
    script = script.replace("__GLB__", repr(glb_path))
    script = script.replace("__SPHERE__", repr(sphere_path))
    script = script.replace("__MARKER__", repr(MARKER))
    tmp = tempfile.mkdtemp(prefix="blinder_cleanup_normals_")
    try:
        script_path = os.path.join(tmp, "script.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(script).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mcp(blinder_bin: str, glb_path: str) -> None:
    client = McpClient(blinder_bin)
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "cleanup", "version": "1"}},
        )
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        optimize = next(tool for tool in tools if tool["name"] == "blinder_optimize_mesh")
        importer = next(tool for tool in tools if tool["name"] == "blinder_import_asset")
        assert "guard_topology" in optimize["inputSchema"]["properties"]
        assert optimize["inputSchema"]["properties"]["guard_topology"]["default"] is False
        assert "preserve_normals" in importer["inputSchema"]["properties"]
        assert importer["inputSchema"]["properties"]["preserve_normals"]["default"] is False
        assert "retain_metrics" in importer["inputSchema"]["properties"]

        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "RpcCleanup",
                    "objects": [{"name": "RpcCube", "kind": "cube", "params": {"size": 1.0}}],
                },
            },
        )
        cleaned = client.tool(
            "blinder_optimize_mesh",
            {"action": "cleanup", "target": "RpcCube", "guard_topology": False},
        )
        _assert_counts(cleaned["before"], "rpc before")
        _assert_counts(cleaned["after"], "rpc after")
        assert cleaned["topology_delta"]["regressed"] is False, cleaned["topology_delta"]
        assert cleaned["reverted"] is False, cleaned
        assert cleaned["after"]["is_watertight"] is True, cleaned["after"]

        imported = client.tool(
            "blinder_import_asset",
            {
                "filepath": glb_path,
                "generator": "direct3d",
                "preserve_normals": True,
                "retain_metrics": True,
                "max_triangles": 100000,
            },
        )
        metrics = imported["stage_metrics"]
        assert metrics["normals_preserved"] is True, metrics
        for stage_name in ("raw", "decimated", "cleanup"):
            stage = metrics[stage_name]
            assert stage["triangles"] > 0, metrics
            row = stage["objects"][0]
            for key in TOPO_KEYS:
                assert key in row, (stage_name, row)
        assert metrics["raw"]["triangles"] == metrics["cleanup"]["triangles"]
        assert client.close() == 0
    finally:
        client.force_close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    tmp = tempfile.mkdtemp(prefix="blinder_cleanup_normals_assets_")
    try:
        glb_path = os.path.join(tmp, "provider.glb")
        sphere_path = os.path.join(tmp, "dense.glb")
        report = test_in_process(blinder_bin, glb_path, sphere_path)
        assert report["guard_reverted"] is True, report
        assert report["preserved_custom"] is True, report
        assert report["preserved_min_dot"] > 0.95, report
        assert report["clobbered_high_fraction"] < 1.0, report
        assert report["raw_tris"] > report["decimated_tris"] == report["cleanup_tris"], report
        test_mcp(blinder_bin, glb_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(
        "[PASS] cleanup_provider_normals_test: "
        f"guard non_manifold={report['guard_non_manifold']} boundary={report['guard_boundary']}, "
        f"normals min_dot {report['preserved_min_dot']:.3f} vs clobber fraction {report['clobbered_high_fraction']:.3f}, "
        f"triangles {report['raw_tris']} -> {report['decimated_tris']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

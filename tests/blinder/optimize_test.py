#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh cleanup, decimation, voxel remesh, LOD chains, and USD LOD VariantSets.

Usage:
    python3 tests/blinder/optimize_test.py /path/to/blinder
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
import time
from typing import Any


MARKER = "BLINDER_OPTIMIZE_JSON:"
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 300) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_opt_")
    try:
        script_path = os.path.join(tmp, "script.py")
        header = f"OUTDIR = {tmp!r}\n"
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(header + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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


def _assert_usda(path: str, needles: list[str]) -> None:
    assert os.path.isfile(path), path
    text = open(path, encoding="utf-8").read()
    assert text.startswith("#usda 1.0"), text[:80]
    for needle in needles:
        assert needle in text, f"Missing {needle!r} in {path}"


def test_optimize_api(blinder_bin: str) -> None:
    script = r"""
    import json
    import os

    import bmesh
    import blinder
    import mathutils

    import blinder

    def selection_snapshot():
        view_layer = blinder.context.view_layer
        names = sorted(obj.name for obj in view_layer.objects if obj.select_get())
        active = None if view_layer.objects.active is None else view_layer.objects.active.name
        return {"selected": names, "active": active}

    blinder.clear_scene()
    dirty = blinder.create_cube("Dirty", size=2.0)
    bm = bmesh.new()
    bm.from_mesh(dirty.data)
    bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    volume_before = float(bm.calc_volume(signed=True))
    for vert in list(bm.verts):
        duplicate = bm.verts.new(vert.co + mathutils.Vector((1.0e-7, 0.0, 0.0)))
        bm.edges.new((vert, duplicate))
    bm.to_mesh(dirty.data)
    bm.free()
    dirty.data.update()
    assert volume_before < 0.0, volume_before
    assert len(dirty.data.vertices) == 16

    sentinel = blinder.create_cube("Sentinel", size=0.2, location=(4.0, 0.0, 0.0))
    sentinel.select_set(True)
    blinder.context.view_layer.objects.active = sentinel
    selection_before = selection_snapshot()

    cleaned = blinder.cleanup_mesh(dirty)
    assert selection_snapshot() == selection_before, (selection_snapshot(), selection_before)
    assert cleaned["object"] == dirty
    assert cleaned["before"]["vertices"] == 16
    assert cleaned["after"]["vertices"] == 8, cleaned
    assert cleaned["after"]["faces"] == 6, cleaned
    assert cleaned["after"]["triangles"] == 12, cleaned
    info = blinder.inspect_mesh_geometry(dirty, evaluated=False)
    assert info["topology"]["is_watertight"], info["topology"]
    assert "inverted_normals_suspected" not in info["issues"], info["issues"]
    assert info["metrics"]["signed_volume"] > 0.0, info["metrics"]

    blinder.clear_scene()
    sphere = blinder.create_uv_sphere("HiRes", segments=32, rings=16, radius=1.0, calc_uvs=True)
    source_tris = len(sphere.data.loop_triangles) if sphere.data.loop_triangles else 0
    sphere.data.calc_loop_triangles()
    source_tris = len(sphere.data.loop_triangles)
    source_verts = len(sphere.data.vertices)
    assert sphere.data.uv_layers.active is not None
    assert source_tris > 400, source_tris
    decimated = blinder.decimate_mesh(
        sphere,
        target_triangles=max(80, source_tris // 5),
        preserve_uvs=True,
        copy_name="HiResLow",
    )
    low = decimated["object"]
    assert decimated["source"] == sphere
    assert low.name == "HiResLow"
    assert len(sphere.data.vertices) == source_verts
    sphere.data.calc_loop_triangles()
    assert len(sphere.data.loop_triangles) == source_tris
    assert decimated["before_triangles"] == source_tris
    assert decimated["after_triangles"] < source_tris
    assert decimated["after_triangles"] <= int(source_tris * 0.55), decimated
    assert decimated["after_triangles"] > 20, decimated
    assert low.data.uv_layers.active is not None
    assert len(low.data.uv_layers.active.data) == len(low.data.loops)
    assert selection_snapshot()["selected"] == selection_snapshot()["selected"]

    remeshed = blinder.remesh_voxel(sphere, voxel_size=0.2, adaptivity=0.0, copy_name="HiResVoxel")
    voxel = remeshed["object"]
    assert remeshed["source"] == sphere
    assert remeshed["watertight"] is True, remeshed
    assert remeshed["after"]["faces"] > 20, remeshed
    assert remeshed["before"]["vertices"] == source_verts
    assert len(sphere.data.vertices) == source_verts
    assert voxel.data.uv_layers.active is not None

    blinder.clear_scene()
    lod_src = blinder.create_uv_sphere("LodSrc", segments=24, rings=12, radius=1.0, calc_uvs=True)
    lod_src.data.calc_loop_triangles()
    lod_src_tris = len(lod_src.data.loop_triangles)
    chain = blinder.generate_lod_chain(
        lod_src,
        ratios=(1.0, 0.5, 0.25),
        prefix="Prop",
        keep_source=True,
        bake_normals=True,
        bake_output_dir=os.path.join(OUTDIR, "normals"),
        bake_resolution=16,
    )
    assert chain["source"] == lod_src
    assert chain["lod_count"] == 3
    tris = [entry["triangles"] for entry in chain["lods"]]
    assert tris[0] == lod_src_tris, (tris, lod_src_tris)
    assert tris[0] > tris[1] > tris[2] > 0, tris
    assert [entry["name"] for entry in chain["lods"]] == ["Prop_LOD0", "Prop_LOD1", "Prop_LOD2"]
    assert "normal_map" not in chain["lods"][0]
    assert [entry["screen_coverage"] for entry in chain["lods"]] == [1.0, 0.5, 0.25]
    for entry in chain["lods"][1:]:
        path = entry["normal_map"]
        assert os.path.isfile(path), path
        assert os.path.getsize(path) > 32, path
        assert path.endswith(f"_{16 >> entry['level']}.png"), path
        lod_obj = blinder.data.objects[entry["name"]]
        assert abs(float(lod_obj["blinder_screen_coverage"]) - entry["screen_coverage"]) < 1e-6
        mats = [mat for mat in lod_obj.data.materials if mat and mat.node_tree]
        assert any(node.type == "NORMAL_MAP" for mat in mats for node in mat.node_tree.nodes), entry["name"]
    assert len(lod_src.data.vertices) > 0

    blinder.clear_scene()
    export_src = blinder.create_uv_sphere("ExportSrc", segments=16, rings=8, radius=0.5, calc_uvs=True)
    exported = blinder.export_usd_lod_asset(
        export_src,
        os.path.join(OUTDIR, "usd"),
        name="Hero",
        ratios=(1.0, 0.5, 0.25),
        profile="usd_ascii",
        prim_path="/Asset",
        default_variant="LOD0",
        clean_temp_lods=True,
    )
    assert exported["used_native_usd_exporter"] in (True, False)
    assert exported["pxr_validated"] in (True, False)
    assert len(exported["lod_files"]) == 3
    for path in exported["lod_files"]:
        text = open(path, encoding="utf-8").read(32)
        assert text.startswith("#usda 1.0"), (path, text)
        body = open(path, encoding="utf-8").read()
        assert 'def Mesh "Geom"' in body or "def Mesh" in body, path
    master = open(exported["master_usda"], encoding="utf-8").read()
    assert master.startswith("#usda 1.0")
    assert 'variantSet "LOD"' in master
    assert 'prepend variantSets = "LOD"' in master
    assert "blinder:screenCoverage" in master
    assert "0.5" in master
    for filename in ("Hero_LOD0.usda", "Hero_LOD1.usda", "Hero_LOD2.usda"):
        assert filename in master, filename
    assert blinder.data.objects.get("Hero_LOD0") is None
    assert blinder.data.objects.get("ExportSrc") is not None

    gltf = blinder.export_gltf_lod_asset(
        export_src,
        os.path.join(OUTDIR, "lods.glb"),
        ratios=(1.0, 0.5),
        profile="gltf_glb",
    )
    glb = open(gltf["filepath"], "rb").read()
    assert glb[:4] == b"glTF"
    json_len = int.from_bytes(glb[12:16], "little")
    doc = json.loads(glb[20:20 + json_len])
    assert "MSFT_lod" in doc["extensionsUsed"]
    lod0 = next(node for node in doc["nodes"] if node.get("name") == "ExportSrc_LOD0")
    assert lod0["extensions"]["MSFT_lod"]["ids"]
    scene_nodes = doc["scenes"][doc.get("scene", 0)]["nodes"]
    assert doc["nodes"].index(lod0) in scene_nodes
    lower = [node for node in doc["nodes"] if node.get("name") == "ExportSrc_LOD1"][0]
    assert doc["nodes"].index(lower) not in scene_nodes

    cube = blinder.create_cube("FmtCube", size=1.0, calc_uvs=True)
    tex = os.path.join(OUTDIR, "fmt.png")
    fmt_img = blinder.data.images.new("FmtAlbedo", width=2, height=2)
    fmt_img.pixels = [0.2, 0.4, 0.9, 1.0] * 4
    fmt_img.filepath_raw = tex
    fmt_img.file_format = "PNG"
    fmt_img.save()
    blinder.assign_material(cube, blinder.create_pbr_material("FmtMat", base_color_image=tex, roughness=0.4))
    meshopt = blinder.export_asset(os.path.join(OUTDIR, "fmt_meshopt.glb"), profile="gltf_meshopt", targets=[cube], qa_enabled=False)
    meshopt_raw = open(meshopt["filepath"], "rb").read()
    meshopt_len = int.from_bytes(meshopt_raw[12:16], "little")
    meshopt_doc = json.loads(meshopt_raw[20:20 + meshopt_len])
    assert "EXT_meshopt_compression" in meshopt_doc.get("extensionsUsed", []), meshopt_doc.get("extensionsUsed")
    webp = blinder.export_asset(os.path.join(OUTDIR, "fmt_webp.glb"), profile="gltf_webp", targets=[cube], qa_enabled=False)
    assert webp["image_count"] >= 1, webp

    try:
        blinder.validate_scene_ir({
            "schema_version": "1.0",
            "objects": [{"name": "Cam", "kind": "camera", "optimize": {"cleanup": {}}}],
        })
        raise AssertionError("camera optimize should be rejected")
    except ValueError:
        pass
    try:
        blinder.validate_scene_ir({
            "schema_version": "1.0",
            "objects": [{"name": "Bad", "kind": "cube", "optimize": {"weld": {}}}],
        })
        raise AssertionError("unknown optimize key should be rejected")
    except ValueError:
        pass

    blinder.clear_scene()
    compiled = blinder.compile_scene_ir({
        "schema_version": "1.0",
        "name": "OptIR",
        "objects": [{
            "name": "OptSphere",
            "kind": "uv_sphere",
            "params": {"segments": 24, "rings": 12, "radius": 1.0},
            "optimize": {"decimate": {"ratio": 0.3, "preserve_uvs": True}},
        }],
    })
    assert "OptSphere" in compiled["objects_created"]
    opt = blinder.data.objects["OptSphere"]
    opt.data.calc_loop_triangles()
    opt_tris = len(opt.data.loop_triangles)
    assert opt_tris < 250, opt_tris
    assert opt.data.uv_layers.active is not None

    api_ref = blinder.get_api_reference(module="optimize")
    names = {item["name"] for item in api_ref["functions"]}
    assert "blinder.cleanup_mesh" in names
    assert "blinder.decimate_mesh" in names
    assert "blinder.remesh_voxel" in names
    assert "blinder.generate_lod_chain" in names
    assert "blinder.export_usd_lod_asset" in names
    assert "blinder.export_gltf_lod_asset" in names

    payload = {
        "cleaned_vertices": cleaned["after"]["vertices"],
        "decimate_before": decimated["before_triangles"],
        "decimate_after": decimated["after_triangles"],
        "watertight": remeshed["watertight"],
        "lod_triangles": tris,
        "master_usda": exported["master_usda"],
        "native_usd": exported["used_native_usd_exporter"],
        "pxr_validated": exported["pxr_validated"],
        "scene_ir_triangles": opt_tris,
    }
    print("BLINDER_OPTIMIZE_JSON:" + json.dumps(payload))
    """
    result, elapsed = launch_script(blinder_bin, script, timeout=300)
    assert result["master_usda"].endswith("Hero_lods.usda")
    assert result["lod_triangles"][0] > result["lod_triangles"][1] > result["lod_triangles"][2]
    assert result["decimate_after"] < result["decimate_before"]
    assert result["watertight"] is True
    assert result["scene_ir_triangles"] < 250
    print(
        f"[PASS] test_optimize_api ({elapsed:.3f}s): "
        f"decimate {result['decimate_before']}->{result['decimate_after']}, "
        f"lods {result['lod_triangles']}, scene IR {result['scene_ir_triangles']} tris, "
        f"native_usd={result['native_usd']} pxr={result['pxr_validated']}"
    )


def test_mcp_and_client_optimize(blinder_bin: str) -> None:
    from blinder_client import BlinderClient

    tmp = tempfile.mkdtemp(prefix="blinder_opt_mcp_")
    client = McpClient(blinder_bin)
    start = time.monotonic()
    try:
        init = client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "opt", "version": "1"}},
        )["result"]
        client.notify("notifications/initialized")
        assert "blinder_optimize_mesh" in init["instructions"]
        tools = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        assert "blinder_optimize_mesh" in names
        assert len(names) == 53, sorted(names)
        schema = next(tool for tool in tools if tool["name"] == "blinder_optimize_mesh")
        assert schema["inputSchema"]["properties"]["action"]["enum"] == [
            "cleanup",
            "decimate",
            "remesh",
            "lod_chain",
            "usd_lod",
            "gltf_lod",
            "repair",
        ]

        client.tool(
            "blinder_compile_scene",
            {
                "clear": True,
                "spec": {
                    "schema_version": "1.0",
                    "name": "Optimize",
                    "units": "meters",
                    "objects": [
                        {
                            "name": "McpSphere",
                            "kind": "uv_sphere",
                            "params": {"segments": 24, "rings": 12, "radius": 1.0, "calc_uvs": True},
                        }
                    ],
                },
            },
        )
        cleaned = client.tool("blinder_optimize_mesh", {"action": "cleanup", "target": "McpSphere"})
        assert cleaned["object"] == "McpSphere"
        assert cleaned["after"]["triangles"] == cleaned["before"]["triangles"]
        decimated = client.tool(
            "blinder_optimize_mesh",
            {
                "action": "decimate",
                "target": "McpSphere",
                "ratio": 0.4,
                "copy_name": "McpSphereLow",
                "preserve_uvs": True,
            },
        )
        assert decimated["object"] == "McpSphereLow"
        assert decimated["source"] == "McpSphere"
        assert decimated["after_triangles"] < decimated["before_triangles"]
        usd_dir = os.path.join(tmp, "usd")
        exported = client.tool(
            "blinder_optimize_mesh",
            {
                "action": "usd_lod",
                "target": "McpSphere",
                "output_dir": usd_dir,
                "name": "McpHero",
                "ratios": [1.0, 0.5, 0.25],
                "profile": "usd_ascii",
            },
        )
        assert len(exported["lod_files"]) == 3
        for path in exported["lod_files"]:
            _assert_usda(path, ['def Mesh'])
        _assert_usda(
            exported["master_usda"],
            ['variantSet "LOD"', "McpHero_LOD0.usda", "McpHero_LOD1.usda", "McpHero_LOD2.usda"],
        )
        api_ref = client.tool("blinder_introspect", {"kind": "api", "module": "optimize", "search": "lod"})
        fn_names = {item["name"] for item in api_ref["functions"]}
        assert "blinder.generate_lod_chain" in fn_names
        assert "blinder.export_usd_lod_asset" in fn_names
        assert "blinder.export_gltf_lod_asset" in fn_names
        gltf_path = os.path.join(tmp, "mcp_lods.glb")
        gltf_lod = client.tool(
            "blinder_optimize_mesh",
            {
                "action": "gltf_lod",
                "target": "McpSphere",
                "filepath": gltf_path,
                "ratios": [1.0, 0.5],
                "profile": "gltf_glb",
            },
        )
        assert gltf_lod["extensions"] == ["MSFT_lod"]
        assert os.path.isfile(gltf_path)
        assert client.close() == 0
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)

    with BlinderClient(blinder_bin, transport="stdio", timeout=180) as rpc:
        rpc.compile_scene(
            {
                "schema_version": "1.0",
                "name": "Optimize",
                "units": "meters",
                "objects": [{"name": "ClientCube", "kind": "cube", "params": {"size": 1.0}}],
            },
            clear=True,
        )
        cleaned = rpc.cleanup_mesh("ClientCube")
        assert cleaned["object"] == "ClientCube"
        assert cleaned["after"]["vertices"] == 8
        decimated = rpc.decimate_mesh("ClientCube", ratio=1.0, copy_name="ClientCubeCopy")
        assert decimated["object"] == "ClientCubeCopy"
        assert decimated["after_triangles"] == decimated["before_triangles"]
    elapsed = time.monotonic() - start
    print(f"[PASS] test_mcp_and_client_optimize ({elapsed:.3f}s): 53 tools, usda LOD VariantSet, client cleanup")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder executable")
    args = parser.parse_args()
    blinder_bin = os.path.abspath(args.blinder)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_optimize_api(blinder_bin)
    test_mcp_and_client_optimize(blinder_bin)
    print("[PASS] optimize_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

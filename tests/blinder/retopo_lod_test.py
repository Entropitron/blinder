#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_retopo LOD chains: game_lod, custom ratios, target faces, MCP.

Usage:
    python3 tests/blinder/retopo_lod_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_RETOPO_LOD_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    return subprocess.run(
        [blinder_bin, "--threads", "1", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_retopo_lod_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class McpClient:
    def __init__(self, blinder_bin: str, timeout_s: int = 240) -> None:
        env = os.environ.copy()
        env["OMP_NUM_THREADS"] = "1"
        self.proc = subprocess.Popen(
            [blinder_bin, "--threads", "1", "-c", "mcp", "--default-timeout", str(timeout_s)],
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

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


_SCRIPT = """
import json
import bmesh
import blinder
import numpy as np
from blinder.api import create_cube, create_uv_sphere
from blinder.meshtools.retopo import retopo
from blinder.production import TOOLS

MARKER = __MARKER__

def names():
    return {obj.name for obj in blinder.data.objects}

def triangle_count(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    return int(len(mesh.loop_triangles))

def has_uvs(obj):
    return len(obj.data.uv_layers) > 0

def uv_finite(obj):
    mesh = obj.data
    if not mesh.uv_layers:
        return True
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float64)
    layer.data.foreach_get("uv", coords)
    return bool(np.all(np.isfinite(coords)))

def normals_ok(obj):
    mesh = obj.data
    mesh.update()
    count = len(mesh.vertices)
    if count == 0:
        return False
    normals = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("normal", normals)
    lengths = np.linalg.norm(normals.reshape(-1, 3), axis=1)
    return bool(np.all(np.isfinite(lengths)) and float(lengths.min()) > 1e-8)

def closed_manifold(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        if not bm.faces or not bm.verts:
            return False
        if not all(vert.is_manifold and vert.link_edges for vert in bm.verts):
            return False
        return all(len(edge.link_faces) == 2 and edge.is_manifold and edge.is_contiguous for edge in bm.edges)
    finally:
        bm.free()

def assert_invalid(payload, path=None):
    assert payload["ok"] is False, payload
    assert payload["error"]["code"] == "INVALID_PARAM", payload
    if path is not None:
        assert payload["error"]["path"] == path, payload

assert "blinder_retopo" in TOOLS
schema = TOOLS["blinder_retopo"]
assert "lods" in schema.properties, schema.properties.keys()
assert schema.properties["lods"]["type"] == "array", schema.properties["lods"]
assert schema.properties["lod_mode"]["enum"] == ["collapse", "quad"], schema.properties["lod_mode"]
assert "game_lod" in schema.properties["preset"]["enum"]
assert "project" not in schema.properties
assert "transfer" not in schema.properties
assert "verify" not in schema.properties
assert "Not this unit" not in schema.description
assert "is later" not in schema.description
assert "LODs are later" not in schema.properties["preset"]["description"]
uv_schema = TOOLS["blinder_uv_pipeline"]
assert "Not this unit" not in uv_schema.description
assert "is later" not in uv_schema.properties["verify"]["description"]

blinder.ops.wm.read_factory_settings(use_empty=True)
cube = create_cube("LodCube", size=1.0)
before_names = names()

assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[]), "lods")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods="half"), "lods")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[0.0]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[1.5]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[-0.2]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[3]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[True]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[{"ratio": 0.5, "target_faces": 20}]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[{"suffix": "_A"}]), "lods[0]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[{"ratio": 0.5, "extra": 1}]), "lods[0].extra")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[1.0, 0.5, 0.5]), "lods[2]")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, lods=[1.0, 0.5], lod_mode="tris"), "lod_mode")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, project={"to_source": True}), "project")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, transfer={"materials": True}), "transfer")
assert_invalid(retopo(None, source=cube.name, target={"faces": 20}, verify={"metrics": ["hausdorff"]}), "verify")
assert names() == before_names

plain = retopo(None, source=cube.name, target={"faces": 20}, dry_run=True, output={"name": "PlainDry"})
assert plain["ok"] is True, plain
assert "lods" not in plain or plain.get("lods") in (None, []), plain
assert plain["plan"]["output_name"] == "PlainDry", plain
assert plain["plan"].get("lods") in (None, []), plain

game_dry = retopo(None, source=cube.name, preset="game_lod", dry_run=True, output={"name": "GameDry"})
assert game_dry["ok"] is True, game_dry
assert game_dry["plan"]["preset"] == "game_lod", game_dry
assert [item["name"] for item in game_dry["plan"]["lods"]] == [
    "GameDry_LOD0", "GameDry_LOD1", "GameDry_LOD2", "GameDry_LOD3",
], game_dry["plan"]["lods"]
assert names() == before_names

if not hasattr(blinder.ops.object, "quadriflow_remesh"):
    print(MARKER + json.dumps({
        "lite": True,
        "invalid": True,
        "schema": True,
        "game_dry": True,
    }))
else:
    sphere = create_uv_sphere("LodSphere", radius=1.0, segments=128, rings=64, calc_uvs=True)
    source_before = names()

    game = None
    for seed in (1, 7, 13, 21):
        game = retopo(
            None,
            source=sphere.name,
            preset="game_lod",
            target={"faces": 2000},
            seed=seed,
            uv={"preset": "angle"},
            output={"name": "GameHero"},
        )
        if game.get("ok") is True:
            break
    assert game["ok"] is True, game
    assert game["preset"] == "game_lod", game
    lods = game["lods"]
    assert len(lods) == 4, lods
    assert [entry["name"] for entry in lods] == [
        "GameHero_LOD0", "GameHero_LOD1", "GameHero_LOD2", "GameHero_LOD3",
    ], lods
    assert [entry["level"] for entry in lods] == [0, 1, 2, 3], lods
    tris = [entry["triangles"] for entry in lods]
    assert tris[0] > tris[1] > tris[2] > tris[3], tris
    assert lods[0]["ratio"] == 1.0, lods[0]
    assert lods[0]["hausdorff_m"] == 0.0, lods[0]
    for entry in lods:
        obj = blinder.data.objects[entry["name"]]
        assert entry["vertices"] == len(obj.data.vertices), entry
        assert entry["faces"] == len(obj.data.polygons), entry
        assert entry["triangles"] == triangle_count(obj), entry
        assert has_uvs(obj) and uv_finite(obj), entry["name"]
        assert normals_ok(obj), entry["name"]
        assert entry["hausdorff_m"] is not None, entry
        assert obj.parent == blinder.data.objects[lods[0]["name"]].parent
        assert set(obj.users_collection) == set(blinder.data.objects[lods[0]["name"]].users_collection)
    assert closed_manifold(blinder.data.objects[lods[0]["name"]])
    assert [item["role"] for item in game["objects"]] == ["lod0", "lod1", "lod2", "lod3"], game["objects"]
    assert "uv" in game, game
    hausdorffs = [entry["hausdorff_m"] for entry in lods]
    assert hausdorffs[0] <= hausdorffs[-1] + 1e-9, hausdorffs

    custom = None
    for seed in (1, 7, 13, 21):
        custom = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            uv={"preset": "angle"},
            lods=[
                1.0,
                {"suffix": "_mid", "ratio": 0.5},
                {"name": "GameHeroCustomLow", "target_faces": 200},
            ],
            output={"name": "CustomHero"},
        )
        if custom.get("ok") is True:
            break
    assert custom["ok"] is True, custom
    custom_lods = custom["lods"]
    assert [entry["name"] for entry in custom_lods] == [
        "CustomHero_LOD0", "CustomHero_mid", "GameHeroCustomLow",
    ], custom_lods
    custom_tris = [entry["triangles"] for entry in custom_lods]
    assert custom_tris[0] > custom_tris[1] > custom_tris[2], custom_tris
    for entry in custom_lods:
        obj = blinder.data.objects[entry["name"]]
        assert has_uvs(obj) and uv_finite(obj), entry["name"]
        assert normals_ok(obj), entry["name"]

    counted = None
    for seed in (1, 7, 13, 21):
        counted = retopo(
            None,
            source=sphere.name,
            target={"faces": 2000},
            seed=seed,
            lods=[{"target_tris": 1800}, {"target_faces": 250}],
            output={"name": "CountHero"},
        )
        if counted.get("ok") is True:
            break
    assert counted["ok"] is True, counted
    count_tris = [entry["triangles"] for entry in counted["lods"]]
    assert len(count_tris) == 3, counted["lods"]
    assert count_tris[0] > count_tris[1] > count_tris[2], count_tris
    assert [entry["name"] for entry in counted["lods"]] == [
        "CountHero_LOD0", "CountHero_LOD1", "CountHero_LOD2",
    ], counted["lods"]

    backward = None
    for seed in (1, 7, 13, 21):
        backward = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            output={"name": "PlainRetopo"},
        )
        if backward.get("ok") is True:
            break
    assert backward["ok"] is True, backward
    assert backward["objects"][0]["name"] == "PlainRetopo", backward
    assert backward["objects"][0]["role"] == "base", backward
    assert "lods" not in backward, backward
    assert "PlainRetopo_LOD0" not in names()

    quad = None
    for seed in (1, 7, 13, 21):
        quad = retopo(
            None,
            source=sphere.name,
            preset="generic_quad",
            target={"faces": 2000},
            seed=seed,
            uv={"preset": "angle"},
            lods=[1.0, 0.5],
            lod_mode="quad",
            output={"name": "QuadHero"},
        )
        if quad.get("ok") is True:
            break
    assert quad["ok"] is True, quad
    quad_lods = quad["lods"]
    assert [entry["lod_mode"] for entry in quad_lods] == ["quad", "quad"], quad_lods
    assert quad_lods[0]["triangles"] > quad_lods[1]["triangles"], quad_lods
    assert quad_lods[1]["quads"] >= 0, quad_lods[1]

    print(MARKER + json.dumps({
        "lite": False,
        "schema": True,
        "invalid": True,
        "game_names": [entry["name"] for entry in lods],
        "game_tris": tris,
        "game_hausdorff": hausdorffs,
        "game_uvs": True,
        "custom_names": [entry["name"] for entry in custom_lods],
        "custom_tris": custom_tris,
        "count_tris": count_tris,
        "backward_name": backward["objects"][0]["name"],
        "quad_tris": [entry["triangles"] for entry in quad_lods],
        "quad_mode": [entry["lod_mode"] for entry in quad_lods],
        "source_kept": sphere.name in names(),
        "created": sorted(names() - source_before),
    }))
"""


def test_lods(blinder_bin: str) -> dict[str, Any]:
    start = time.monotonic()
    source = _SCRIPT.replace("__MARKER__", repr(MARKER))
    result = launch_script(blinder_bin, source, timeout=1800)
    elapsed = time.monotonic() - start
    assert result["schema"] is True, result
    assert result["invalid"] is True, result
    if result.get("lite"):
        print(f"[PASS] test_lods lite preset ({elapsed:.3f}s)")
        return result
    tris = result["game_tris"]
    assert tris[0] > tris[1] > tris[2] > tris[3], result
    custom = result["custom_tris"]
    assert custom[0] > custom[1] > custom[2], result
    counted = result["count_tris"]
    assert counted[0] > counted[1] > counted[2], result
    assert result["backward_name"] == "PlainRetopo", result
    assert result["game_uvs"] is True, result
    assert result["quad_mode"] == ["quad", "quad"], result
    assert result["quad_tris"][0] > result["quad_tris"][1], result
    print(
        f"[PASS] test_lods ({elapsed:.3f}s): "
        f"game_tris {tris}, custom_tris {custom}, count_tris {counted}"
    )
    return result


def test_mcp(blinder_bin: str) -> None:
    start = time.monotonic()
    client = McpClient(blinder_bin, timeout_s=300)
    try:
        client.call(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "retopo-lod", "version": "1"}},
        )
        client.notify("notifications/initialized")
        tools = {tool["name"]: tool for tool in client.call("tools/list")["result"]["tools"]}
        retopo = tools["blinder_retopo"]["inputSchema"]
        assert "lods" in retopo["properties"], retopo["properties"].keys()
        assert retopo["properties"]["lods"]["type"] == "array", retopo["properties"]["lods"]
        assert retopo["properties"]["lod_mode"]["enum"] == ["collapse", "quad"], retopo["properties"]["lod_mode"]
        assert "game_lod" in retopo["properties"]["preset"]["enum"]
        assert "project" not in retopo["properties"]
        assert "Not this unit" not in tools["blinder_retopo"]["description"]
        assert "is later" not in tools["blinder_uv_pipeline"]["inputSchema"]["properties"]["verify"]["description"]

        created = client.call(
            "tools/call",
            {
                "name": "blinder_compile_scene",
                "arguments": {
                    "clear": True,
                    "spec": {
                        "schema_version": "1.0",
                        "name": "LodMcp",
                        "units": "meters",
                        "objects": [{"name": "LodSphere", "kind": "uv_sphere", "params": {"radius": 1.0, "segments": 128, "rings": 64}}],
                    },
                },
            },
        )
        assert created["result"].get("isError") is False, created

        bad = client.call(
            "tools/call",
            {"name": "blinder_retopo", "arguments": {"source": "LodSphere", "target": {"faces": 40}, "lods": [1.0, 0.5, 0.5]}},
        )
        assert "result" in bad, bad
        bad_body = bad["result"]
        bad_payload = json.loads(bad_body["content"][0]["text"])
        assert bad_payload["ok"] is False, bad_payload
        assert bad_payload["error"]["code"] == "INVALID_PARAM", bad_payload

        hidden = client.call(
            "tools/call",
            {"name": "blinder_retopo", "arguments": {"source": "LodSphere", "target": {"faces": 40}, "project": True}},
        )
        hidden_body = hidden["result"]
        hidden_text = hidden_body["content"][0]["text"]
        hidden_payload = json.loads(hidden_text) if hidden_text.startswith("{") else {"raw": hidden_text}
        assert hidden_body.get("isError") is True or hidden_payload.get("ok") is False, hidden

        game = client.call(
            "tools/call",
            {
                "name": "blinder_retopo",
                "arguments": {
                    "source": "LodSphere",
                    "preset": "game_lod",
                    "target": {"faces": 2000},
                    "lods": [1.0, 0.5, 0.25],
                    "output": {"name": "McpHero"},
                    "seed": 1,
                },
            },
        )
        game_body = game["result"]
        game_payload = json.loads(game_body["content"][0]["text"])
        if game_payload.get("ok") is False and game_payload.get("error", {}).get("code") == "DEPENDENCY_MISSING":
            print(f"[PASS] test_mcp lite ({time.monotonic() - start:.3f}s)")
            return
        if game_payload.get("ok") is not True:
            game = client.call(
                "tools/call",
                {
                    "name": "blinder_retopo",
                    "arguments": {
                        "source": "LodSphere",
                        "preset": "game_lod",
                        "target": {"faces": 2000},
                        "lods": [1.0, 0.5, 0.25],
                        "output": {"name": "McpHero"},
                        "seed": 7,
                    },
                },
            )
            game_payload = json.loads(game["result"]["content"][0]["text"])
        assert game_payload.get("ok") is True, game_payload
        lods = game_payload["lods"]
        assert [entry["name"] for entry in lods] == ["McpHero_LOD0", "McpHero_LOD1", "McpHero_LOD2"], lods
        tris = [entry["triangles"] for entry in lods]
        assert tris[0] > tris[1] > tris[2], tris
        print(f"[PASS] test_mcp ({time.monotonic() - start:.3f}s): tris {tris}")
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_lods(args.blinder)
    test_mcp(args.blinder)


if __name__ == "__main__":
    main()

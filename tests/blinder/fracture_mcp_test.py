#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_fracture.

Drives the real binary over MCP. Closed pieces must be manifold, keep the
source materials, UVs, and parent, and pass CoACD. An open mesh stays open.

Usage:
    python3 tests/blinder/fracture_mcp_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "300"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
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
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": 300})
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


CUBE = """
import blinder
verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]
faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]
mesh = blinder.data.meshes.new("CubeMesh")
mesh.from_pydata(verts, [], faces)
mesh.uv_layers.new(name="UVMap")
obj = blinder.data.objects.new("Cube", mesh)
blinder.context.scene.collection.objects.link(obj)
skin = blinder.data.materials.new("Skin")
other = blinder.data.materials.new("Other")
mesh.materials.append(skin)
mesh.materials.append(other)
for poly in mesh.polygons:
    poly.material_index = 1 if poly.normal.z > 0.5 else 0
parent = blinder.data.objects.new("Parent", None)
blinder.context.scene.collection.objects.link(parent)
parent.location = (4.0, 0.0, 0.0)
obj.parent = parent
obj.location = (1.0, 2.0, 3.0)
blinder.context.view_layer.update()
result = {"world": list(obj.matrix_world.translation)}
"""

INSPECT = """
import bmesh
import blinder
names = {names}
rows = []
for name in names:
    obj = blinder.data.objects[name]
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    closed = bool(bm.edges) and all((not edge.is_boundary) and len(edge.link_faces) == 2 for edge in bm.edges)
    volume = bm.calc_volume(signed=True) if closed else None
    boundary = sum(1 for edge in bm.edges if edge.is_boundary)
    bm.free()
    mats = []
    for poly in obj.data.polygons:
        material = obj.data.materials[poly.material_index] if obj.data.materials else None
        mats.append(material.name if material else None)
    rows.append({{
        "name": name,
        "closed": closed,
        "volume": volume,
        "boundary": boundary,
        "parent": obj.parent.name if obj.parent else None,
        "world": [round(float(v), 5) for v in obj.matrix_world.translation],
        "materials": sorted(set(mats)),
        "slots": [material.name if material else None for material in obj.data.materials],
        "uv": [layer.name for layer in obj.data.uv_layers],
        "verts": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
    }})
result = rows
"""


def piece_names(payload: dict[str, Any]) -> list[str]:
    pieces = payload["pieces"]
    names = []
    for piece in pieces:
        if isinstance(piece, str):
            names.append(piece)
        else:
            names.append(piece["name"])
    return names


FAILURES: list[str] = []


def check(name: str, fn) -> None:
    try:
        fn()
    except Exception as exc:
        FAILURES.append(f"{name}: {exc}")
        print(f"[FAIL] {name}: {exc}")
    else:
        print(f"[PASS] {name}")


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        fracture = next(tool for tool in tools if tool["name"] == "blinder_fracture")
        schema = fracture["inputSchema"]["properties"]

        def schema_ok() -> None:
            assert schema["count"]["maximum"] >= 1000, schema["count"]
            assert "seeds" in schema and "cut_material" in schema
            assert "1000" in fracture["description"]
            assert "closed" in fracture["description"]

        check("schema", schema_ok)

        def closed_cube() -> None:
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            built = client.python(CUBE)
            world = [round(float(v), 5) for v in built["world"]]
            made = client.tool(
                "blinder_fracture",
                {"name": "Cube", "count": 8, "seed": 1, "cut_material": "CutFace", "timeout_s": 120},
            )
            assert made["requested"] == 8, made
            assert made["made"] == len(made["pieces"]) >= 8, made
            assert made["closed"] is True, made
            assert abs(made["volume"] - made["source_volume"]) <= 1e-4 * max(1.0, made["source_volume"]), made
            assert all(set(piece) == {"name"} for piece in made["pieces"]), made["pieces"][0]
            rows = client.python(INSPECT.format(names=piece_names(made)))
            assert all(row["closed"] and row["volume"] > 0.0 for row in rows), rows
            assert all(row["parent"] == "Parent" for row in rows), rows
            assert all(row["world"] == world for row in rows), rows
            assert all("UVMap" in row["uv"] for row in rows), rows
            assert all(row["slots"][-1] == "CutFace" for row in rows), rows
            assert all("Skin" in row["materials"] or "Other" in row["materials"] for row in rows), rows
            assert any("CutFace" in row["materials"] for row in rows), rows
            assert any("Other" in row["materials"] for row in rows), rows

        check("closed cube materials parent", closed_cube)

        def closed_cube_plain() -> None:
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            client.python(CUBE)
            made = client.tool("blinder_fracture", {"name": "Cube", "count": 8, "seed": 1, "timeout_s": 120})
            assert made.get("closed") is True, made
            rows = client.python(INSPECT.format(names=piece_names(made)))
            assert all(row["closed"] and row["volume"] and row["volume"] > 0.0 for row in rows), rows
            assert all(row["parent"] == "Parent" for row in rows), rows

        check("closed cube pieces", closed_cube_plain)

        def caller_seeds() -> None:
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            client.python(CUBE)
            seeded = client.tool(
                "blinder_fracture",
                {"name": "Cube", "seeds": [[-0.4, 0.0, 0.0], [0.4, 0.0, 0.0]], "seed": 9, "timeout_s": 60},
            )
            assert seeded["requested"] == 2 and seeded["made"] == 2, seeded
            left = client.python(
                "import blinder\n"
                f"obj = blinder.data.objects[{piece_names(seeded)[0]!r}]\n"
                "result = sum(v.co.x for v in obj.data.vertices) / len(obj.data.vertices)\n"
            )
            right = client.python(
                "import blinder\n"
                f"obj = blinder.data.objects[{piece_names(seeded)[1]!r}]\n"
                "result = sum(v.co.x for v in obj.data.vertices) / len(obj.data.vertices)\n"
            )
            assert left < 0.0 < right, (left, right)

        check("caller seeds", caller_seeds)

        def repeated_seed() -> None:
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            client.python(CUBE)
            repeat_a = client.tool("blinder_fracture", {"name": "Cube", "count": 6, "seed": 7, "timeout_s": 60})
            coords_a = client.python(
                "import blinder\n"
                f"names = {piece_names(repeat_a)!r}\n"
                "result = sorted(tuple(round(c, 5) for c in v.co) for name in names for v in blinder.data.objects[name].data.vertices)\n"
            )
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            client.python(CUBE)
            repeat_b = client.tool("blinder_fracture", {"name": "Cube", "count": 6, "seed": 7, "timeout_s": 60})
            coords_b = client.python(
                "import blinder\n"
                f"names = {piece_names(repeat_b)!r}\n"
                "result = sorted(tuple(round(c, 5) for c in v.co) for name in names for v in blinder.data.objects[name].data.vertices)\n"
            )
            assert coords_a == coords_b

        check("repeated seed", repeated_seed)

        def open_plane() -> None:
            client.python(
                "import blinder\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "mesh = blinder.data.meshes.new('Plane')\n"
                "mesh.from_pydata([(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)], [], [(0,1,2,3)])\n"
                "obj = blinder.data.objects.new('Plane', mesh)\n"
                "blinder.context.scene.collection.objects.link(obj)\n"
                "result = True\n"
            )
            opened = client.tool("blinder_fracture", {"name": "Plane", "count": 4, "seed": 2, "timeout_s": 60})
            assert opened["closed"] is False, opened
            assert opened["made"] >= 2, opened
            open_rows = client.python(INSPECT.format(names=piece_names(opened)))
            assert all(row["boundary"] > 0 and row["closed"] is False for row in open_rows), open_rows

        check("open plane stays open", open_plane)

        client.python(
            "import blinder\n"
            "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
            "verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
            "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
            "mesh = blinder.data.meshes.new('A')\n"
            "mesh.from_pydata(verts, [], faces)\n"
            "a = blinder.data.objects.new('A', mesh)\n"
            "blinder.context.scene.collection.objects.link(a)\n"
            "mesh_b = blinder.data.meshes.new('B')\n"
            "mesh_b.from_pydata(verts, [], faces)\n"
            "b = blinder.data.objects.new('B', mesh_b)\n"
            "blinder.context.scene.collection.objects.link(b)\n"
            "b.location = (1.5, 0.0, 0.0)\n"
            "b.scale = (0.5, 0.5, 0.5)\n"
            "mod = a.modifiers.new('U', 'BOOLEAN')\n"
            "mod.operation = 'UNION'\n"
            "mod.solver = 'EXACT'\n"
            "mod.object = b\n"
            "blinder.context.view_layer.objects.active = a\n"
            "a.select_set(True)\n"
            "blinder.ops.object.modifier_apply(modifier='U')\n"
            "a.name = 'Concave'\n"
            "result = len(a.data.polygons)\n"
        )
        def concave_and_coacd() -> None:
            concave = client.tool("blinder_fracture", {"name": "Concave", "count": 12, "seed": 4, "timeout_s": 120})
            assert concave["closed"] is True, concave
            assert abs(concave["volume_delta"]) <= 1e-4 * max(1.0, concave["source_volume"]), concave
            concave_rows = client.python(INSPECT.format(names=piece_names(concave)))
            assert all(row["closed"] and row["volume"] > 0.0 for row in concave_rows), concave_rows
            for name in piece_names(concave)[:2]:
                is_error, collision = client.tool_raw(
                    "blinder_collision",
                    {"name": name, "kinds": ["coacd"], "max_hulls": 4, "timeout_s": 120},
                )
                text = json.dumps(collision)
                assert is_error is False, collision
                assert "Unclosed" not in text, collision

        check("concave closed and CoACD", concave_and_coacd)

        client.python(
            "import blinder\n"
            "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
            "outer = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
            "faces = [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]\n"
            "inner = [(x*0.5, y*0.5, z*0.5) for x, y, z in outer]\n"
            "inner_faces = [tuple(reversed(face)) for face in faces]\n"
            "mesh = blinder.data.meshes.new('Hollow')\n"
            "mesh.from_pydata(outer + inner, [], faces + [tuple(i + 8 for i in face) for face in inner_faces])\n"
            "obj = blinder.data.objects.new('Hollow', mesh)\n"
            "blinder.context.scene.collection.objects.link(obj)\n"
            "result = True\n"
        )
        def hollow_wall() -> None:
            hollow = client.tool("blinder_fracture", {"name": "Hollow", "count": 10, "seed": 3, "timeout_s": 120})
            assert hollow["closed"] is True, hollow
            assert abs(hollow["source_volume"] - 7.0) <= 1e-4, hollow
            assert abs(hollow["volume_delta"]) <= 1e-4 * hollow["source_volume"], hollow
            hollow_rows = client.python(INSPECT.format(names=piece_names(hollow)))
            assert all(row["closed"] and row["volume"] > 0.0 for row in hollow_rows), hollow_rows

        check("hollow inner wall", hollow_wall)

        def thousand_pieces() -> None:
            client.python("import blinder\nblinder.ops.wm.read_factory_settings(use_empty=True)\nresult = True\n")
            client.python(CUBE)
            thousand = client.tool("blinder_fracture", {"name": "Cube", "count": 1000, "seed": 1, "timeout_s": 300})
            assert thousand["requested"] == 1000, thousand
            assert thousand["made"] >= 1000, thousand
            assert thousand["closed"] is True, thousand
            assert abs(thousand["volume_delta"]) <= 1e-4 * thousand["source_volume"], thousand
            encoded = json.dumps(thousand)
            assert len(encoded) < 80000, len(encoded)
            assert all(set(piece) == {"name"} for piece in thousand["pieces"])

        check("1000 pieces", thousand_pieces)

        def seeds_inside() -> None:
            # MCP stays short, so this reads the module the binary loaded.
            inside = client.python(
                "import blinder\n"
                "from blinder.fracture import fracture_mesh\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                + CUBE
                + "made = fracture_mesh('Cube', count=16, seed=5)\n"
                "result = all(max(abs(c) for c in piece['seed']) < 1.0 - 1e-4 for piece in made['pieces'])\n"
            )
            assert inside is True

        check("seeds inside closed cube", seeds_inside)

        def concave_seeds_inside() -> None:
            inside = client.python(
                "import bmesh\n"
                "import blinder\n"
                "from mathutils import Vector\n"
                "from mathutils.bvhtree import BVHTree\n"
                "from blinder.fracture import fracture_mesh\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
                "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
                "mesh = blinder.data.meshes.new('A')\n"
                "mesh.from_pydata(verts, [], faces)\n"
                "a = blinder.data.objects.new('A', mesh)\n"
                "blinder.context.scene.collection.objects.link(a)\n"
                "mesh_b = blinder.data.meshes.new('B')\n"
                "mesh_b.from_pydata(verts, [], faces)\n"
                "b = blinder.data.objects.new('B', mesh_b)\n"
                "blinder.context.scene.collection.objects.link(b)\n"
                "b.location = (1.5, 0.0, 0.0)\n"
                "b.scale = (0.5, 0.5, 0.5)\n"
                "mod = a.modifiers.new('U', 'BOOLEAN')\n"
                "mod.operation = 'UNION'\n"
                "mod.solver = 'EXACT'\n"
                "mod.object = b\n"
                "blinder.context.view_layer.objects.active = a\n"
                "a.select_set(True)\n"
                "blinder.ops.object.modifier_apply(modifier='U')\n"
                "bm = bmesh.new()\n"
                "bm.from_mesh(a.data)\n"
                "bvh = BVHTree.FromBMesh(bm)\n"
                "made = fracture_mesh(a.name, count=16, seed=4)\n"
                "def inside(point):\n"
                "    direction = Vector((1.0, 0.013, 0.007)).normalized()\n"
                "    origin = Vector(point)\n"
                "    hits = 0\n"
                "    for _ in range(64):\n"
                "        hit = bvh.ray_cast(origin, direction)\n"
                "        if hit[0] is None:\n"
                "            break\n"
                "        hits += 1\n"
                "        origin = hit[0] + direction * 1e-5\n"
                "    return hits % 2 == 1\n"
                "result = all(inside(piece['seed']) for piece in made['pieces'])\n"
                "bm.free()\n"
            )
            assert inside is True

        check("seeds inside concave mesh", concave_seeds_inside)

        def enclosed_cavity() -> None:
            client.python(
                "import blinder\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "outer = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
                "faces = [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]\n"
                "cx, h = 0.45, 0.12\n"
                "inner = [(cx+x*h, y*h, z*h) for x,y,z in outer]\n"
                "inner_faces = [tuple(reversed(face)) for face in faces]\n"
                "mesh = blinder.data.meshes.new('Cavity')\n"
                "mesh.from_pydata(outer + inner, [], faces + [tuple(i + 8 for i in face) for face in inner_faces])\n"
                "obj = blinder.data.objects.new('Cavity', mesh)\n"
                "blinder.context.scene.collection.objects.link(obj)\n"
                "result = True\n"
            )
            made = client.tool(
                "blinder_fracture",
                {"name": "Cavity", "seeds": [[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0]], "timeout_s": 60},
            )
            assert made["closed"] is True, made
            assert made["made"] == 2, made
            assert abs(made["volume_delta"]) <= 1e-4 * made["source_volume"], made
            rows = client.python(
                "import blinder\n"
                f"names = {piece_names(made)!r}\n"
                "rows = []\n"
                "for name in names:\n"
                "    obj = blinder.data.objects[name]\n"
                "    xs = [v.co.x for v in obj.data.vertices]\n"
                "    ys = [v.co.y for v in obj.data.vertices]\n"
                "    zs = [v.co.z for v in obj.data.vertices]\n"
                "    inside_void = bool(xs) and min(xs) >= 0.33 - 1e-4 and max(xs) <= 0.57 + 1e-4 and min(ys) >= -0.12 - 1e-4 and max(ys) <= 0.12 + 1e-4 and min(zs) >= -0.12 - 1e-4 and max(zs) <= 0.12 + 1e-4\n"
                "    rows.append({'name': name, 'inside_void': inside_void, 'verts': len(obj.data.vertices)})\n"
                "result = rows\n"
            )
            assert not any(row["inside_void"] for row in rows), rows
            holder = client.python(
                "import bmesh\n"
                "import blinder\n"
                f"names = {piece_names(made)!r}\n"
                "found = 0\n"
                "for name in names:\n"
                "    obj = blinder.data.objects[name]\n"
                "    if min(v.co.x for v in obj.data.vertices) >= -1e-4:\n"
                "        bm = bmesh.new()\n"
                "        bm.from_mesh(obj.data)\n"
                "        remaining = set(bm.faces)\n"
                "        shells = 0\n"
                "        while remaining:\n"
                "            start = remaining.pop()\n"
                "            stack = [start]\n"
                "            shells += 1\n"
                "            while stack:\n"
                "                face = stack.pop()\n"
                "                for edge in face.edges:\n"
                "                    for other in edge.link_faces:\n"
                "                        if other in remaining:\n"
                "                            remaining.remove(other)\n"
                "                            stack.append(other)\n"
                "        bm.free()\n"
                "        found = shells\n"
                "result = found\n"
            )
            assert holder == 2, holder

        check("enclosed cavity stays hollow", enclosed_cavity)

        def custom_data_survives() -> None:
            client.python(
                "import blinder\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
                "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
                "mesh = blinder.data.meshes.new('DataCube')\n"
                "mesh.from_pydata(verts, [], faces)\n"
                "mesh.uv_layers.new(name='UVMap')\n"
                "obj = blinder.data.objects.new('DataCube', mesh)\n"
                "blinder.context.scene.collection.objects.link(obj)\n"
                "group = obj.vertex_groups.new(name='Group')\n"
                "group.add(list(range(len(mesh.vertices))), 1.0, 'REPLACE')\n"
                "color = mesh.color_attributes.new(name='Col', type='FLOAT_COLOR', domain='POINT')\n"
                "for item in color.data:\n"
                "    item.color = (0.2, 0.4, 0.6, 1.0)\n"
                "for edge in mesh.edges:\n"
                "    edge.use_seam = True\n"
                "    edge.use_edge_sharp = True\n"
                "mesh.normals_split_custom_set([(0.0, 0.0, 1.0)] * len(mesh.loops))\n"
                "mesh.update()\n"
                "result = True\n"
            )
            made = client.tool(
                "blinder_fracture",
                {"name": "DataCube", "seeds": [[-0.4, 0.0, 0.0], [0.4, 0.0, 0.0]], "timeout_s": 60},
            )
            rows = client.python(
                "import blinder\n"
                f"names = {piece_names(made)!r}\n"
                "rows = []\n"
                "for name in names:\n"
                "    obj = blinder.data.objects[name]\n"
                "    mesh = obj.data\n"
                "    rows.append({\n"
                "        'groups': [g.name for g in obj.vertex_groups],\n"
                "        'colors': [a.name for a in mesh.color_attributes],\n"
                "        'seams': sum(1 for e in mesh.edges if e.use_seam),\n"
                "        'sharp': sum(1 for e in mesh.edges if e.use_edge_sharp),\n"
                "        'custom_normals': bool(mesh.has_custom_normals),\n"
                "        'uv': [layer.name for layer in mesh.uv_layers],\n"
                "    })\n"
                "result = rows\n"
            )
            assert all(row["groups"] == ["Group"] for row in rows), rows
            assert all("Col" in row["colors"] for row in rows), rows
            assert all(row["seams"] >= 1 for row in rows), rows
            assert all(row["sharp"] >= 1 for row in rows), rows
            weights = client.python(
                "import blinder\n"
                f"names = {piece_names(made)!r}\n"
                "rows = []\n"
                "for name in names:\n"
                "    obj = blinder.data.objects[name]\n"
                "    kept = 0\n"
                "    for vert in obj.data.vertices:\n"
                "        if abs(vert.co.x) > 0.99:\n"
                "            kept += 1 if abs(obj.vertex_groups[0].weight(vert.index) - 1.0) < 1e-6 else 0\n"
                "    rows.append(kept)\n"
                "result = rows\n"
            )
            assert all(count >= 1 for count in weights), weights
            assert all(row["custom_normals"] for row in rows), rows
            assert all("UVMap" in row["uv"] for row in rows), rows

        check("custom data survives", custom_data_survives)

        def uv_stays_with_face() -> None:
            aligned = client.python(
                "import bmesh\n"
                "import blinder\n"
                "from blinder.fracture import _split_islands\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "mesh = blinder.data.meshes.new('Dup')\n"
                "mesh.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0),(2,0,0),(2,1,0)], [], [(0,1,2,3),(0,1,2,3),(1,4,5,2)])\n"
                "mesh.uv_layers.new(name='UVMap')\n"
                "uv = mesh.uv_layers.active.data\n"
                "for poly in mesh.polygons:\n"
                "    for li in poly.loop_indices:\n"
                "        uv[li].uv = (float(poly.index), 0.0)\n"
                "bm = bmesh.new()\n"
                "bm.from_mesh(mesh)\n"
                "islands = _split_islands(bm)\n"
                "rows = []\n"
                "for island in islands:\n"
                "    layer = island.loops.layers.uv.active\n"
                "    island.faces.ensure_lookup_table()\n"
                "    for face in island.faces:\n"
                "        rows.append({'uv': face.loops[0][layer].uv.x, 'min_x': min(v.co.x for v in face.verts)})\n"
                "    island.free()\n"
                "bm.free()\n"
                "later = [row for row in rows if row['min_x'] >= 1.0 - 1e-6 and row['min_x'] > 0.5]\n"
                "result = later\n"
            )
            assert aligned, aligned
            assert all(abs(row["uv"] - 2.0) < 1e-6 for row in aligned), aligned

        check("uv stays with its face", uv_stays_with_face)

        def cut_faces_at_scale() -> None:
            for scale in (0.01, 1.0, 100.0):
                client.python(
                    "import blinder\n"
                    "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                    f"scale = {scale}\n"
                    "verts = [(x*scale, y*scale, z*scale) for x,y,z in [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]]\n"
                    "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
                    "mesh = blinder.data.meshes.new('ScaleCube')\n"
                    "mesh.from_pydata(verts, [], faces)\n"
                    "obj = blinder.data.objects.new('ScaleCube', mesh)\n"
                    "blinder.context.scene.collection.objects.link(obj)\n"
                    "skin = blinder.data.materials.new('Skin')\n"
                    "mesh.materials.append(skin)\n"
                    "result = True\n"
                )
                made = client.tool(
                    "blinder_fracture",
                    {
                        "name": "ScaleCube",
                        "seeds": [[-0.4 * scale, 0.0, 0.0], [0.4 * scale, 0.0, 0.0]],
                        "cut_material": "CutFace",
                        "timeout_s": 60,
                    },
                )
                rows = client.python(
                    "import blinder\n"
                    f"names = {piece_names(made)!r}\n"
                    "rows = []\n"
                    "for name in names:\n"
                    "    obj = blinder.data.objects[name]\n"
                    "    cut = sum(1 for poly in obj.data.polygons if obj.data.materials[poly.material_index].name == 'CutFace')\n"
                    "    rows.append(cut)\n"
                    "result = rows\n"
                )
                assert rows and all(cut >= 1 for cut in rows), (scale, rows)
            client.python(
                "import blinder\n"
                "blinder.ops.wm.read_factory_settings(use_empty=True)\n"
                "verts = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]\n"
                "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
                "mesh = blinder.data.meshes.new('ThinCube')\n"
                "mesh.from_pydata(verts, [], faces)\n"
                "obj = blinder.data.objects.new('ThinCube', mesh)\n"
                "blinder.context.scene.collection.objects.link(obj)\n"
                "skin = blinder.data.materials.new('Skin')\n"
                "mesh.materials.append(skin)\n"
                "result = True\n"
            )
            plane = 1.0 - 5e-5
            thin = client.tool(
                "blinder_fracture",
                {
                    "name": "ThinCube",
                    "seeds": [[plane - 0.2, 0.0, 0.0], [plane + 0.2, 0.0, 0.0]],
                    "cut_material": "CutFace",
                    "timeout_s": 60,
                },
            )
            thin_rows = client.python(
                "import blinder\n"
                f"names = {piece_names(thin)!r}\n"
                "result = [sum(1 for poly in blinder.data.objects[name].data.polygons if blinder.data.objects[name].data.materials[poly.material_index].name == 'CutFace') for name in names]\n"
            )
            assert thin_rows and all(cut >= 1 for cut in thin_rows), thin_rows

        check("cut faces at 0.01, 1, and 100", cut_faces_at_scale)

        def inside_small_mesh() -> None:
            classified = client.python(
                "import bmesh\n"
                "import blinder\n"
                "from mathutils import Vector\n"
                "from mathutils.bvhtree import BVHTree\n"
                "import inspect\n"
                "from blinder.fracture import _inside\n"
                "scale = 1e-6\n"
                "verts = [(x*scale, y*scale, z*scale) for x,y,z in [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]]\n"
                "faces = [(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3),(3,7,4,0)]\n"
                "mesh = blinder.data.meshes.new('Tiny')\n"
                "mesh.from_pydata(verts, [], faces)\n"
                "bm = bmesh.new()\n"
                "bm.from_mesh(mesh)\n"
                "bvh = BVHTree.FromBMesh(bm)\n"
                "eps = 1e-12\n"
                "def probe(point):\n"
                "    if len(inspect.signature(_inside).parameters) == 2:\n"
                "        return _inside(bvh, point)\n"
                "    return _inside(bvh, point, eps)\n"
                "result = {'inside': probe(Vector((0,0,0))), 'outside': probe(Vector((-2*scale, 0, 0)))}\n"
                "bm.free()\n"
            )
            assert classified["inside"] is True, classified
            assert classified["outside"] is False, classified

        check("inside test on a small mesh", inside_small_mesh)

        if FAILURES:
            raise AssertionError("fracture_mcp_test failed:\n" + "\n".join(FAILURES))
        print("fracture_mcp_test: closed pieces, materials, parent, open mesh, CoACD, and 1000 pieces passed")
    finally:
        client.close()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: fracture_mcp_test.py /path/to/blinder")
    run(sys.argv[1])


if __name__ == "__main__":
    main()

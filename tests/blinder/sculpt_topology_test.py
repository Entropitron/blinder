#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt_topology.

A voxel remesh that moves vertices keeps a sculpt layer and a mask, sampled
at one surface point, within one quarter of the mean edge. The epoch
increments. UVs and shape keys that do not survive are named the way
blinder_remesh documents them. A feature finer than 2.5 times the mean edge
is RESOLUTION_INSUFFICIENT and does not change the mesh digest.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "600"],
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


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty(count * 3, dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords)\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def epoch_of(client: McpClient, name: str) -> int:
    return int(
        client.python(
            "import blinder\n"
            f"mesh = blinder.data.objects[{name!r}].data\n"
            "result = int(mesh['blinder_sculpt_epoch']) if 'blinder_sculpt_epoch' in mesh.keys() else 0\n"
        )
    )


def sample(client: McpClient, name: str, point: tuple[float, float, float]) -> dict[str, Any]:
    px, py, pz = point
    return client.python(
        "import json\n"
        "import numpy as np\n"
        "from mathutils.bvhtree import BVHTree\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "mesh = obj.data\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float64)\n"
        "mesh.vertices.foreach_get('co', coords.ravel())\n"
        "mesh.calc_loop_triangles()\n"
        "ntris = len(mesh.loop_triangles)\n"
        "tris = np.empty((ntris, 3), dtype=np.int32)\n"
        "mesh.loop_triangles.foreach_get('vertices', tris.ravel())\n"
        "tree = BVHTree.FromPolygons(coords.tolist(), tris.tolist(), all_triangles=True)\n"
        f"query = np.array([{px!r}, {py!r}, {pz!r}], dtype=np.float64)\n"
        "location, _normal, index, _distance = tree.find_nearest((float(query[0]), float(query[1]), float(query[2])))\n"
        "index = int(index)\n"
        "corners = tris[index]\n"
        "a = coords[int(corners[0])]\n"
        "b = coords[int(corners[1])]\n"
        "c = coords[int(corners[2])]\n"
        "point = np.array(location, dtype=np.float64)\n"
        "v0, v1, v2 = b - a, c - a, point - a\n"
        "d00, d01, d11 = float(np.dot(v0, v0)), float(np.dot(v0, v1)), float(np.dot(v1, v1))\n"
        "d20, d21 = float(np.dot(v2, v0)), float(np.dot(v2, v1))\n"
        "denom = d00 * d11 - d01 * d01\n"
        "vv = (d11 * d20 - d01 * d21) / denom\n"
        "ww = (d00 * d21 - d01 * d20) / denom\n"
        "weights = np.clip(np.array([1.0 - vv - ww, vv, ww], dtype=np.float64), 0.0, None)\n"
        "weights /= float(weights.sum())\n"
        "mask_values = np.empty(count, dtype=np.float64)\n"
        "mesh.attributes['.sculpt_mask_band'].data.foreach_get('value', mask_values)\n"
        "mask = float(weights @ mask_values[corners])\n"
        "layer = np.empty((count, 3), dtype=np.float64)\n"
        "mesh.attributes['.sculpt_layer_ridge'].data.foreach_get('vector', layer.ravel())\n"
        "layer_z = float(weights @ layer[corners][:, 2])\n"
        "group = obj.vertex_groups['cap']\n"
        "group_values = np.zeros(count, dtype=np.float64)\n"
        "for vertex in mesh.vertices:\n"
        "    for element in vertex.groups:\n"
        "        if element.group == group.index:\n"
        "            group_values[int(vertex.index)] = float(element.weight)\n"
        "            break\n"
        "group_w = float(weights @ group_values[corners])\n"
        "anchor = json.loads(mesh['blinder_sculpt_anchors'])[0]\n"
        "anchor_w = np.array(anchor['barycentric'], dtype=np.float64)\n"
        "anchor_w /= float(anchor_w.sum())\n"
        "anchor_point = anchor_w @ coords[list(anchor['vertices'])]\n"
        "faces = np.empty(len(mesh.polygons), dtype=np.int32)\n"
        "mesh.attributes['.sculpt_face_set'].data.foreach_get('value', faces)\n"
        "result = {\n"
        "    'mask': mask,\n"
        "    'layer_z': layer_z,\n"
        "    'group': group_w,\n"
        "    'anchor': [float(item) for item in anchor_point],\n"
        "    'face_min': int(faces.min()),\n"
        "    'face_max': int(faces.max()),\n"
        "}\n"
    )


def _setup(client: McpClient) -> None:
    client.python(
        "import json\n"
        "import bmesh\n"
        "import numpy as np\n"
        "import blinder\n"
        "blinder.clear_scene()\n"
        "obj = blinder.create_cube('Topo', size=2.0, calc_uvs=True)\n"
        "bm = bmesh.new()\n"
        "bm.from_mesh(obj.data)\n"
        "bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)\n"
        "bm.to_mesh(obj.data)\n"
        "bm.free()\n"
        "mesh = obj.data\n"
        "mesh.update()\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float64)\n"
        "mesh.vertices.foreach_get('co', coords.ravel())\n"
        "mask = np.clip((coords[:, 0] + 1.0) / 2.0, 0.0, 1.0).astype(np.float32)\n"
        "attr = mesh.attributes.new(name='.sculpt_mask_band', type='FLOAT', domain='POINT')\n"
        "attr.data.foreach_set('value', mask)\n"
        "mesh['blinder_sculpt_masks'] = json.dumps({'order': ['band']}, separators=(',', ':'))\n"
        "base = coords.astype(np.float32)\n"
        "disp = np.zeros((count, 3), dtype=np.float32)\n"
        "disp[:, 2] = np.float32(1.0)\n"
        "base_attr = mesh.attributes.new(name='.sculpt_base', type='FLOAT_VECTOR', domain='POINT')\n"
        "base_attr.data.foreach_set('vector', np.ascontiguousarray(base).ravel())\n"
        "layer_attr = mesh.attributes.new(name='.sculpt_layer_ridge', type='FLOAT_VECTOR', domain='POINT')\n"
        "layer_attr.data.foreach_set('vector', np.ascontiguousarray(disp).ravel())\n"
        "mesh['blinder_sculpt_layers'] = json.dumps(\n"
        "    {'order': ['ridge'], 'layers': {'ridge': {'strength': 1.0, 'enabled': True}}},\n"
        "    separators=(',', ':'),\n"
        ")\n"
        "faces = np.full(len(mesh.polygons), 4, dtype=np.int32)\n"
        "face_attr = mesh.attributes.new(name='.sculpt_face_set', type='INT', domain='FACE')\n"
        "face_attr.data.foreach_set('value', faces)\n"
        "group = obj.vertex_groups.new(name='cap')\n"
        "for index, weight in enumerate(mask.tolist()):\n"
        "    if weight > 0.0:\n"
        "        group.add([index], float(weight), 'REPLACE')\n"
        "mesh.calc_loop_triangles()\n"
        "tri = mesh.loop_triangles[0]\n"
        "anchor = {\n"
        "    'version': 1,\n"
        "    'object': obj.name,\n"
        "    'scope': 'session:topology-test',\n"
        "    'topology': 'pending',\n"
        "    'face': int(tri.polygon_index),\n"
        "    'triangle': 0,\n"
        "    'vertices': [int(vertex) for vertex in tri.vertices],\n"
        "    'loops': [int(loop) for loop in tri.loops],\n"
        "    'barycentric': [1.0, 0.0, 0.0],\n"
        "}\n"
        "mesh['blinder_sculpt_anchors'] = json.dumps([anchor], separators=(',', ':'))\n"
        "obj.shape_key_add(name='Basis', from_mix=False)\n"
        "obj.shape_key_add(name='Bump', from_mix=False)\n"
        "mesh.update()\n"
        "result = True\n"
    )


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        tool = next(item for item in tools if item["name"] == "blinder_sculpt_topology")
        assert tool["inputSchema"]["additionalProperties"] is False
        for phrase in (
            "blinder_sculpt_epoch",
            "increments",
            "min_feature",
            "2.5",
            "RESOLUTION_INSUFFICIENT",
            "TRANSFER_ERROR",
            "one quarter",
            "are not kept",
            "do not carry over",
            "metres",
            "mathutils.bvhtree",
        ):
            assert phrase in tool["description"], phrase
        _setup(client)
        _prove(client)
    finally:
        client.close()


def _distance(a: list[float], b: list[float]) -> float:
    return sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)) ** 0.5


def _prove(client: McpClient) -> None:
    point = (0.5, 0.0, 1.0)
    before_digest = digest(client, "Topo")
    assert epoch_of(client, "Topo") == 0
    refused = client.tool(
        "blinder_sculpt_topology",
        {"object": "Topo", "action": "voxel", "feature_m": 0.001},
    )
    assert refused["ok"] is False and refused["error"]["code"] == "RESOLUTION_INSUFFICIENT", refused
    assert "min_feature" in refused["error"]["message"]
    assert "2.5" in refused["error"]["message"]
    advice = refused["error"]["details"]["resolution_advice"]
    edge = float(advice["mean_edge_m"])
    assert abs(float(advice["min_feature"]) - 2.5 * edge) <= 1e-9
    assert 0.001 < float(advice["min_feature"])
    assert digest(client, "Topo") == before_digest
    assert epoch_of(client, "Topo") == 0

    before = sample(client, "Topo", point)
    remesh = client.tool(
        "blinder_sculpt_topology",
        {
            "object": "Topo",
            "action": "voxel",
            "voxel_size": 0.1,
            "adaptivity": 0.0,
            "smooth_normals": False,
        },
    )
    assert remesh["ok"] is True and remesh["committed"] is True, remesh
    assert remesh["epoch"] == 1, remesh
    assert remesh["epoch_field"] == "blinder_sculpt_epoch"
    assert epoch_of(client, "Topo") == 1
    assert digest(client, "Topo") != before_digest
    limit = edge / 4.0
    assert float(remesh["transfer"]["error_m"]) < limit, remesh
    assert abs(float(remesh["transfer"]["limit_m"]) - limit) <= 1e-9
    assert "The remesh replaces the mesh datablock, so UVs and shape keys on the old mesh are not kept." in remesh[
        "warnings"
    ]
    assert remesh["lost"] == ["UVs", "shape keys"], remesh

    after = sample(client, "Topo", point)
    assert abs(after["mask"] - before["mask"]) < limit, (before, after, limit)
    assert abs(after["layer_z"] - before["layer_z"]) < limit, (before, after, limit)
    assert abs(after["group"] - before["group"]) < limit, (before, after, limit)
    assert _distance(before["anchor"], after["anchor"]) < limit, (before, after, limit)
    assert after["face_min"] == 4 and after["face_max"] == 4, after

    kept = digest(client, "Topo")
    unknown = client.python(
        "from blinder.sculpt.topology import topology\n"
        "result = topology(object='Topo', action='voxel', nope=1)\n"
    )
    assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
    valid = unknown["error"]["details"]["valid_keys"]
    for key in ("object", "action", "feature_m", "voxel_size", "target_faces", "ratio", "preset"):
        assert key in valid, unknown
    assert "nope" in unknown["error"]["message"]
    foreign = client.tool(
        "blinder_sculpt_topology",
        {"object": "Topo", "action": "voxel", "target_faces": 12},
    )
    assert foreign["ok"] is False and foreign["error"]["code"] == "INVALID_PARAM", foreign
    assert "voxel_size" in foreign["error"]["details"]["valid_keys"], foreign
    assert "target_faces" not in foreign["error"]["details"]["valid_keys"], foreign
    bad_action = client.tool(
        "blinder_sculpt_topology",
        {"object": "Topo", "action": "sideways"},
    )
    assert bad_action["ok"] is False and bad_action["error"]["code"] == "INVALID_PARAM", bad_action
    assert "voxel" in bad_action["error"]["details"]["valid_keys"]
    assert "quad" in bad_action["error"]["details"]["valid_keys"]
    assert "decimate" in bad_action["error"]["details"]["valid_keys"]
    assert "fix" in bad_action["error"]["details"]["valid_keys"]
    assert digest(client, "Topo") == kept
    assert epoch_of(client, "Topo") == 1

    predicate = client.python(
        "from blinder.sculpt.transfer import exceeds_transfer_limit\n"
        "result = {\n"
        "    'equal': exceeds_transfer_limit(0.25, 1.0),\n"
        "    'under': exceeds_transfer_limit(0.249, 1.0),\n"
        "    'over': exceeds_transfer_limit(0.3, 1.0),\n"
        "}\n"
    )
    assert predicate["equal"] is True and predicate["over"] is True and predicate["under"] is False

    client.python(
        "import bmesh\n"
        "import blinder\n"
        "from blinder import optimize\n"
        "def _shift(target, *, voxel_size=0.05, adaptivity=0.0, smooth_normals=True, project_uvs=True, copy_name=None):\n"
        "    obj = blinder.data.objects[target]\n"
        "    before_v = len(obj.data.vertices)\n"
        "    before_f = len(obj.data.polygons)\n"
        "    bm = bmesh.new()\n"
        "    bm.from_mesh(obj.data)\n"
        "    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)\n"
        "    for vert in bm.verts:\n"
        "        vert.co.x += 1.0\n"
        "    bm.to_mesh(obj.data)\n"
        "    bm.free()\n"
        "    obj.data.update()\n"
        "    return {\n"
        "        'before': {'vertices': before_v, 'faces': before_f},\n"
        "        'after': {'vertices': len(obj.data.vertices), 'faces': len(obj.data.polygons)},\n"
        "        'voxel_size': float(voxel_size),\n"
        "        'adaptivity': float(adaptivity),\n"
        "    }\n"
        "optimize._sculpt_topology_remesh_voxel = optimize.remesh_voxel\n"
        "optimize.remesh_voxel = _shift\n"
        "result = True\n"
    )
    try:
        tripped = client.tool(
            "blinder_sculpt_topology",
            {"object": "Topo", "action": "voxel", "voxel_size": 0.1, "smooth_normals": False},
        )
    finally:
        client.python(
            "from blinder import optimize\n"
            "optimize.remesh_voxel = optimize._sculpt_topology_remesh_voxel\n"
            "del optimize._sculpt_topology_remesh_voxel\n"
            "result = True\n"
        )
    assert tripped["ok"] is False and tripped["error"]["code"] == "TRANSFER_ERROR", tripped
    assert "not below" in tripped["error"]["message"], tripped
    assert "one quarter" in tripped["error"]["message"], tripped
    assert digest(client, "Topo") == kept
    assert epoch_of(client, "Topo") == 1
    print(
        f"[PASS] sculpt_topology edge {edge:.6f} transfer {float(remesh['transfer']['error_m']):.6f}"
        f" mask {before['mask']:.4f}->{after['mask']:.4f}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_topology_test.py <blinder>")
    run(sys.argv[1])

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for named sculpt layers.

Usage:
    python3 tests/blinder/sculpt_layers_test.py /path/to/blinder

Strength 0.5 is the float32 midpoint of the stored base and the strength-1
coordinates. Disable writes the stored base bytes back. Bake keeps those
evaluated coordinates and drops the layer attributes. Default GLB and USDZ
export carries the evaluated positions and no ``.sculpt_*`` data.

``to_shape_key`` is optional. Until it runs, export has no morph target and
no blend shape. After it runs, the reimported GLB morph target and USDZ blend
shape match the layer displacement within 1 µm. ``from_shape_key`` rebuilds
that layer from a Basis-relative shape key.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any


POSITION_TOLERANCE_M = 1e-6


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


def sculpt(client: McpClient, **arguments: Any) -> dict[str, Any]:
    return client.tool("blinder_sculpt", arguments)


def layers(client: McpClient, **arguments: Any) -> dict[str, Any]:
    return client.tool("blinder_sculpt_layers", arguments)


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def sculpt_marks(client: McpClient, name: str) -> dict[str, Any]:
    return client.python(
        "import blinder\n"
        f"mesh = blinder.data.objects[{name!r}].data\n"
        "names = sorted(attr.name for attr in mesh.attributes if attr.name.startswith('.sculpt'))\n"
        "result = {'attributes': names, 'property': 'blinder_sculpt_layers' in mesh.keys()}\n"
    )


def stash_positions(client: McpClient, name: str, prop: str) -> str:
    return client.python(
        "import base64\n"
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "raw = np.ascontiguousarray(coords).tobytes()\n"
        f"blinder.context.scene[{prop!r}] = base64.b64encode(raw).decode('ascii')\n"
        "result = hashlib.sha256(raw).hexdigest()\n"
    )


def layer_snapshot(client: McpClient, name: str) -> dict[str, Any]:
    return client.python(
        "import hashlib\n"
        "import json\n"
        "import numpy as np\n"
        "import blinder\n"
        f"mesh = blinder.data.objects[{name!r}].data\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "mesh.vertices.foreach_get('co', coords.ravel())\n"
        "def digest(array):\n"
        "    return hashlib.sha256(np.ascontiguousarray(array, dtype=np.float32).tobytes()).hexdigest()\n"
        "meta = json.loads(mesh['blinder_sculpt_layers'])\n"
        "rows = []\n"
        "for layer_name in meta['order']:\n"
        "    attr = mesh.attributes['.sculpt_layer_' + layer_name]\n"
        "    data = np.empty((count, 3), dtype=np.float32)\n"
        "    attr.data.foreach_get('vector', data.ravel())\n"
        "    info = meta['layers'][layer_name]\n"
        "    rows.append({\n"
        "        'name': layer_name,\n"
        "        'strength': info['strength'],\n"
        "        'enabled': info['enabled'],\n"
        "        'displacement': digest(data),\n"
        "    })\n"
        "base = mesh.attributes['.sculpt_base']\n"
        "base_data = np.empty((count, 3), dtype=np.float32)\n"
        "base.data.foreach_get('vector', base_data.ravel())\n"
        "result = {\n"
        "    'positions': digest(coords),\n"
        "    'base': digest(base_data),\n"
        "    'order': list(meta['order']),\n"
        "    'layers': rows,\n"
        "}\n"
    )


def _invalid(payload: dict[str, Any]) -> None:
    assert payload["ok"] is False, payload
    assert payload["error"]["code"] == "INVALID_PARAM", payload


def _roundtrip_code(glb: str, usdz: str) -> str:
    return f"""
import numpy as np
import blinder
from blinder.export import export_asset
from mathutils.kdtree import KDTree

def world_positions(obj):
    count = len(obj.data.vertices)
    local = np.empty((count, 3), dtype=np.float64)
    obj.data.vertices.foreach_get("co", local.ravel())
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    hom = np.concatenate([local, np.ones((count, 1))], axis=1)
    return (matrix @ hom.T).T[:, :3]

def marks(obj):
    mesh = obj.data
    names = sorted(attr.name for attr in mesh.attributes if attr.name.startswith(".sculpt"))
    return {{"attributes": names, "property": "blinder_sculpt_layers" in mesh.keys()}}

def reimport(path):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    imported = blinder.import_asset(path)
    meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
    assert meshes, [obj.name for obj in imported]
    return meshes

def compare(obj, positions):
    # glTF writes one vertex per corner when normals are split, so the
    # reimport can have more vertices than the source. Each one must still
    # sit on a source vertex, and every source vertex must come back.
    got = world_positions(obj)
    if len(got) == 0 or len(positions) == 0:
        raise AssertionError(f"empty mesh, got {{len(got)}} source {{len(positions)}}")
    tree = KDTree(len(positions))
    for index, point in enumerate(positions):
        tree.insert((float(point[0]), float(point[1]), float(point[2])), index)
    tree.balance()
    max_position = 0.0
    for point in got:
        _co, found, distance = tree.find((float(point[0]), float(point[1]), float(point[2])))
        if found is None:
            raise AssertionError("reimport vertex has no source neighbour")
        max_position = max(max_position, float(distance))
    back = KDTree(len(got))
    for index, point in enumerate(got):
        back.insert((float(point[0]), float(point[1]), float(point[2])), index)
    back.balance()
    for point in positions:
        _co, found, distance = back.find((float(point[0]), float(point[1]), float(point[2])))
        if found is None:
            raise AssertionError("source vertex missing from reimport")
        max_position = max(max_position, float(distance))
    return {{"vertices": int(len(got)), "position_m": max_position}}

source = blinder.data.objects["Export"]
source_positions = world_positions(source)
source_before = marks(source)
export_asset({glb!r}, targets=["Export"], qa_enabled=False, auto_uv=False)
export_asset({usdz!r}, targets=["Export"], qa_enabled=False, auto_uv=False)
source_after = marks(blinder.data.objects["Export"])
glb_meshes = reimport({glb!r})
glb_marks = [marks(obj) for obj in glb_meshes]
glb_stats = compare(max(glb_meshes, key=lambda obj: len(obj.data.vertices)), source_positions)
usdz_meshes = reimport({usdz!r})
usdz_marks = [marks(obj) for obj in usdz_meshes]
usdz_stats = compare(max(usdz_meshes, key=lambda obj: len(obj.data.vertices)), source_positions)
result = {{
    "source_before": source_before,
    "source_after": source_after,
    "glb": glb_stats,
    "glb_marks": glb_marks,
    "usdz": usdz_stats,
    "usdz_marks": usdz_marks,
}}
"""


def _shape_key_code(name: str, layer: str) -> str:
    return f"""
import numpy as np
import blinder
obj = blinder.data.objects[{name!r}]
mesh = obj.data
count = len(mesh.vertices)
base = np.empty((count, 3), dtype=np.float32)
disp = np.empty((count, 3), dtype=np.float32)
mesh.attributes[".sculpt_base"].data.foreach_get("vector", base.ravel())
mesh.attributes[".sculpt_layer_" + {layer!r}].data.foreach_get("vector", disp.ravel())
full = (base.astype(np.float64) + disp.astype(np.float64)).astype(np.float32)
keys = mesh.shape_keys
basis = keys.key_blocks["Basis"]
block = keys.key_blocks[{layer!r}]
basis_co = np.empty((count, 3), dtype=np.float32)
key_co = np.empty((count, 3), dtype=np.float32)
basis.data.foreach_get("co", basis_co.ravel())
block.data.foreach_get("co", key_co.ravel())
result = {{
    "basis_equal": bool(np.array_equal(basis_co, base)),
    "key_equal": bool(np.array_equal(key_co, full)),
    "value": float(block.value),
    "relative": block.relative_key.name,
    "names": [item.name for item in keys.key_blocks],
}}
"""


def _export_shape_code(name: str, layer: str, glb: str, usdz: str, npz: str, kind: str) -> str:
    return f"""
import numpy as np
import blinder
from blinder.export import export_asset

def world_points(obj, local):
    count = len(local)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    hom = np.concatenate([np.asarray(local, dtype=np.float64), np.ones((count, 1))], axis=1)
    return (matrix @ hom.T).T[:, :3]

def world_vectors(obj, local):
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    return np.asarray(local, dtype=np.float64) @ matrix[:3, :3].T

obj = blinder.data.objects[{name!r}]
mesh = obj.data
count = len(mesh.vertices)
coords = np.empty((count, 3), dtype=np.float32)
mesh.vertices.foreach_get("co", coords.ravel())
keys = mesh.shape_keys
names = [] if keys is None else [block.name for block in keys.key_blocks]
kind = {kind!r}
layer = {layer!r}
if kind == "baked":
    if names:
        raise AssertionError("baked export already has shape keys %s" % (names,))
    np.savez({npz!r}, positions=world_points(obj, coords), vertices=np.array([count], dtype=np.int64))
else:
    if layer not in names or "Basis" not in names:
        raise AssertionError("missing shape key in %s" % (names,))
    base = np.empty((count, 3), dtype=np.float32)
    disp = np.empty((count, 3), dtype=np.float32)
    mesh.attributes[".sculpt_base"].data.foreach_get("vector", base.ravel())
    mesh.attributes[".sculpt_layer_" + layer].data.foreach_get("vector", disp.ravel())
    np.savez(
        {npz!r},
        basis=world_points(obj, base),
        displacement=world_vectors(obj, disp),
        vertices=np.array([count], dtype=np.int64),
    )
export_asset({glb!r}, targets=[{name!r}], qa_enabled=False, auto_uv=False)
export_asset({usdz!r}, targets=[{name!r}], qa_enabled=False, auto_uv=False)
mesh = blinder.data.objects[{name!r}].data
after = [] if mesh.shape_keys is None else [block.name for block in mesh.shape_keys.key_blocks]
result = {{"before": names, "after": after, "vertices": int(count)}}
"""


def _mix_code(name: str, layer: str) -> str:
    return f"""
import numpy as np
import blinder
obj = blinder.data.objects[{name!r}]
mesh = obj.data
count = len(mesh.vertices)
keys = mesh.shape_keys
basis = np.empty((count, 3), dtype=np.float32)
shaped = np.empty((count, 3), dtype=np.float32)
co = np.empty((count, 3), dtype=np.float32)
keys.key_blocks["Basis"].data.foreach_get("co", basis.ravel())
keys.key_blocks[{layer!r}].data.foreach_get("co", shaped.ravel())
mesh.vertices.foreach_get("co", co.ravel())
value = float(keys.key_blocks[{layer!r}].value)
basis64 = basis.astype(np.float64)
shaped64 = shaped.astype(np.float64)
co64 = co.astype(np.float64)
mix = basis64 + value * (shaped64 - basis64)
result = {{
    "error_m": float(np.max(np.abs(co64 - mix))),
    "moved_m": float(np.max(np.abs(co64 - basis64))),
}}
"""


def _reimport_shape_code(
    before_glb: str,
    before_usdz: str,
    before_npz: str,
    after_glb: str,
    after_usdz: str,
    after_npz: str,
    layer: str,
) -> str:
    return f"""
import numpy as np
import blinder
from mathutils.kdtree import KDTree

def world_points(obj, local):
    count = len(local)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    hom = np.concatenate([np.asarray(local, dtype=np.float64), np.ones((count, 1))], axis=1)
    return (matrix @ hom.T).T[:, :3]

def world_vectors(obj, local):
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    return np.asarray(local, dtype=np.float64) @ matrix[:3, :3].T

def marks(obj):
    mesh = obj.data
    names = sorted(attr.name for attr in mesh.attributes if attr.name.startswith(".sculpt"))
    return {{"attributes": names, "property": "blinder_sculpt_layers" in mesh.keys()}}

def shape_names(obj):
    keys = obj.data.shape_keys
    if keys is None:
        return []
    return [block.name for block in keys.key_blocks]

def meshes_of(path):
    blinder.ops.wm.read_factory_settings(use_empty=True)
    imported = blinder.import_asset(path)
    found = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
    if not found:
        raise AssertionError("no mesh in %s" % (path,))
    return found

def match_positions(obj, positions):
    # glTF writes one vertex per corner when normals are split.
    got = world_points(obj, _co(obj))
    if len(got) == 0 or len(positions) == 0:
        raise AssertionError("empty mesh, got %s source %s" % (len(got), len(positions)))
    tree = KDTree(len(positions))
    for index, point in enumerate(positions):
        tree.insert((float(point[0]), float(point[1]), float(point[2])), index)
    tree.balance()
    worst = 0.0
    for point in got:
        _found, index, distance = tree.find((float(point[0]), float(point[1]), float(point[2])))
        if index is None or index < 0:
            raise AssertionError("reimport vertex has no source neighbour")
        worst = max(worst, float(distance))
    back = KDTree(len(got))
    for index, point in enumerate(got):
        back.insert((float(point[0]), float(point[1]), float(point[2])), index)
    back.balance()
    for point in positions:
        _found, index, distance = back.find((float(point[0]), float(point[1]), float(point[2])))
        if index is None or index < 0:
            raise AssertionError("source vertex missing from reimport")
        worst = max(worst, float(distance))
    return {{"vertices": int(len(got)), "position_m": worst}}

def match_deltas(obj, basis, displacement, key_name):
    mesh = obj.data
    count = len(mesh.vertices)
    basis_co = np.empty((count, 3), dtype=np.float32)
    key_co = np.empty((count, 3), dtype=np.float32)
    keys = mesh.shape_keys
    keys.key_blocks["Basis"].data.foreach_get("co", basis_co.ravel())
    keys.key_blocks[key_name].data.foreach_get("co", key_co.ravel())
    got_basis = world_points(obj, basis_co)
    got_delta = world_vectors(obj, key_co - basis_co)
    tree = KDTree(len(basis))
    for index, point in enumerate(basis):
        tree.insert((float(point[0]), float(point[1]), float(point[2])), index)
    tree.balance()
    seen = np.zeros(len(basis), dtype=bool)
    worst = 0.0
    for point, delta in zip(got_basis, got_delta):
        _found, index, distance = tree.find((float(point[0]), float(point[1]), float(point[2])))
        if index is None or index < 0:
            raise AssertionError("reimport vertex has no basis neighbour")
        seen[index] = True
        worst = max(worst, float(distance), float(np.linalg.norm(delta - displacement[index])))
    if not bool(seen.all()):
        raise AssertionError("reimport left a basis vertex unmatched")
    return {{"vertices": int(count), "delta_m": worst}}

def _co(obj):
    count = len(obj.data.vertices)
    local = np.empty((count, 3), dtype=np.float32)
    obj.data.vertices.foreach_get("co", local.ravel())
    return local

def baked_report(path, positions):
    found = meshes_of(path)
    obj = max(found, key=lambda item: len(item.data.vertices))
    return {{
        "stats": match_positions(obj, positions),
        "shape_keys": [shape_names(item) for item in found],
        "marks": [marks(item) for item in found],
    }}

def morph_report(path, basis, displacement, key_name):
    found = meshes_of(path)
    keyed = [
        obj for obj in found
        if obj.data.shape_keys is not None and key_name in obj.data.shape_keys.key_blocks
    ]
    if len(keyed) != 1:
        raise AssertionError("expected one %s shape key, found %s" % (key_name, [shape_names(obj) for obj in found]))
    obj = keyed[0]
    return {{
        "stats": match_deltas(obj, basis, displacement, key_name),
        "shape_keys": shape_names(obj),
        "marks": [marks(item) for item in found],
    }}

before = np.load({before_npz!r})
after = np.load({after_npz!r})
layer = {layer!r}
result = {{
    "before_glb": baked_report({before_glb!r}, before["positions"]),
    "before_usdz": baked_report({before_usdz!r}, before["positions"]),
    "after_glb": morph_report({after_glb!r}, after["basis"], after["displacement"], layer),
    "after_usdz": morph_report({after_usdz!r}, after["basis"], after["displacement"], layer),
    "before_vertices": int(before["vertices"][0]),
    "after_vertices": int(after["vertices"][0]),
}}
"""


def run(binary: str) -> None:
    client = McpClient(binary)
    tmp = tempfile.mkdtemp(prefix="blinder_sculpt_layers_")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt_layers")
        text = listed["description"]
        for phrase in ("layer", "strength", "bake", ".sculpt_layer_", "to_shape_key", "from_shape_key"):
            assert phrase in text, phrase
        action_text = listed["inputSchema"]["properties"]["action"]["description"]
        assert "to_shape_key" in action_text and "from_shape_key" in action_text, action_text
        assert ".sculpt_layer_" in listed["inputSchema"]["properties"]["layer"]["description"]
        assert listed["inputSchema"]["additionalProperties"] is False

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Mid', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Plain', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Dry', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Err', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Merge', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Scene', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Export', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
        )

        base_hash = stash_positions(client, "Mid", "mid_base_b64")
        inflated = sculpt(
            client,
            object="Mid",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="bulge",
            checkpoint=False,
        )
        assert inflated["ok"] is True and inflated["committed"] is True, inflated
        assert inflated["layer"] == "bulge"
        full_hash = stash_positions(client, "Mid", "mid_full_b64")
        assert full_hash != base_hash
        assert sculpt_marks(client, "Mid") == {
            "attributes": [".sculpt_base", ".sculpt_layer_bulge"],
            "property": True,
        }

        halved = layers(client, object="Mid", action="set", layer="bulge", strength=0.5)
        assert halved["ok"] is True, halved
        assert halved["layers"] == [{
            "name": "bulge",
            "strength": 0.5,
            "enabled": True,
            "attribute": ".sculpt_layer_bulge",
        }], halved
        midpoint = client.python(
            "import base64\n"
            "import numpy as np\n"
            "import blinder\n"
            "def load(prop):\n"
            "    raw = base64.b64decode(blinder.context.scene[prop])\n"
            "    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 3)\n"
            "base = load('mid_base_b64')\n"
            "full = load('mid_full_b64')\n"
            "obj = blinder.data.objects['Mid']\n"
            "half = np.empty((len(obj.data.vertices), 3), dtype=np.float32)\n"
            "obj.data.vertices.foreach_get('co', half.ravel())\n"
            "expected = ((base.astype(np.float64) + full.astype(np.float64)) * 0.5).astype(np.float32)\n"
            "result = {\n"
            "    'equal': bool(np.array_equal(half, expected)),\n"
            "    'is_base': bool(np.array_equal(half, base)),\n"
            "    'is_full': bool(np.array_equal(half, full)),\n"
            "}\n"
        )
        assert midpoint["equal"] is True, midpoint
        assert midpoint["is_base"] is False and midpoint["is_full"] is False, midpoint

        disabled = layers(client, object="Mid", action="set", layer="bulge", enabled=False)
        assert disabled["ok"] is True and disabled["layers"][0]["enabled"] is False, disabled
        assert digest(client, "Mid") == base_hash

        restored = layers(client, object="Mid", action="set", layer="bulge", strength=1, enabled=True)
        assert restored["ok"] is True, restored
        assert digest(client, "Mid") == full_hash
        baked_hash = digest(client, "Mid")
        baked = layers(client, object="Mid", action="bake")
        assert baked["ok"] is True and baked["layers"] == [], baked
        assert digest(client, "Mid") == baked_hash
        assert sculpt_marks(client, "Mid") == {"attributes": [], "property": False}

        plain_before = digest(client, "Plain")
        plain = sculpt(
            client,
            object="Plain",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            checkpoint=False,
        )
        assert plain["ok"] is True and plain["committed"] is True and "layer" not in plain, plain
        assert digest(client, "Plain") != plain_before
        assert sculpt_marks(client, "Plain") == {"attributes": [], "property": False}

        dry_before = digest(client, "Dry")
        dry = sculpt(
            client,
            object="Dry",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="ghost",
            dry_run=True,
        )
        assert dry["ok"] is True and dry["committed"] is False and dry["layer"] == "ghost", dry
        assert digest(client, "Dry") == dry_before
        assert sculpt_marks(client, "Dry") == {"attributes": [], "property": False}

        err_base = digest(client, "Err")
        gone = sculpt(
            client,
            object="Err",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="gone",
            checkpoint=False,
        )
        assert gone["ok"] is True and digest(client, "Err") != err_base, gone
        deleted = layers(client, object="Err", action="delete", layer="gone")
        assert deleted["ok"] is True and deleted["layers"] == [], deleted
        assert digest(client, "Err") == err_base
        assert sculpt_marks(client, "Err") == {"attributes": [], "property": False}

        kept = sculpt(
            client,
            object="Err",
            ops=[{"op": "inflate", "amount_m": 0.01}],
            layer="keep",
            checkpoint=False,
        )
        assert kept["ok"] is True, kept
        kept_hash = digest(client, "Err")
        kept_marks = sculpt_marks(client, "Err")

        def unchanged(payload: dict[str, Any]) -> None:
            _invalid(payload)
            assert digest(client, "Err") == kept_hash
            assert sculpt_marks(client, "Err") == kept_marks

        unchanged(sculpt(
            client,
            object="Err",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="",
            checkpoint=False,
        ))
        unchanged(sculpt(
            client,
            object="Err",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="a" * 50,
            checkpoint=False,
        ))
        unknown_layer = sculpt(
            client,
            object="Err",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer={"mode": "new"},
            checkpoint=False,
        )
        unchanged(unknown_layer)
        assert unknown_layer["error"]["details"]["valid_keys"] == []

        unknown_action = layers(client, object="Err", action="nope")
        unchanged(unknown_action)
        assert "list" in unknown_action["error"]["details"]["valid"]
        assert "bake" in unknown_action["error"]["details"]["valid"]
        assert "to_shape_key" in unknown_action["error"]["details"]["valid"]
        assert "from_shape_key" in unknown_action["error"]["details"]["valid"]

        unchanged(layers(client, object="Err", action="set", layer="missing", strength=0.5))
        unchanged(layers(client, object="Err", action="to_shape_key", layer="missing"))
        unchanged(layers(client, object="Err", action="from_shape_key", layer="missing"))
        unchanged(layers(client, object="Err", action="set", layer="keep", strength=1.5))
        unchanged(layers(client, object="Err", action="set", layer="keep", strength=-0.1))
        unchanged(layers(client, object="Err", action="set", layer="keep"))
        unchanged(layers(client, object="Err", action="list", strength=0.5))
        unchanged(layers(client, object="Err", action="reorder", order=["missing"]))
        unchanged(layers(client, object="Err", action="rename", layer="missing", name="other"))
        unchanged(layers(client, object="Err", action="delete", layer="missing"))
        unchanged(layers(client, object="Err", action="merge", layers=["keep", "missing"], name="joined"))
        unchanged(layers(client, object="Err", action="bake", layers=["missing"]))

        is_error, extra = client.tool_raw(
            "blinder_sculpt_layers",
            {"object": "Err", "action": "list", "nope": 1},
        )
        assert is_error is True and "nope" in extra["error"], extra
        assert digest(client, "Err") == kept_hash
        assert sculpt_marks(client, "Err") == kept_marks

        is_error, extra = client.tool_raw(
            "blinder_sculpt",
            {"object": "Err", "ops": [{"op": "inflate", "amount_m": 0.02}], "nope": 1},
        )
        assert is_error is True and "nope" in extra["error"], extra
        assert digest(client, "Err") == kept_hash

        sculpt(
            client,
            object="Merge",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="a",
            checkpoint=False,
        )
        sculpt(
            client,
            object="Merge",
            ops=[{"op": "inflate", "amount_m": 0.01, "region": {
                "volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}},
            }}],
            layer="b",
            checkpoint=False,
        )
        merged = layers(client, object="Merge", action="merge", layers=["a", "b"], name="c")
        assert merged["ok"] is True, merged
        assert merged["layers"] == [{
            "name": "c",
            "strength": 1.0,
            "enabled": True,
            "attribute": ".sculpt_layer_c",
        }], merged
        assert sculpt_marks(client, "Merge")["attributes"] == [".sculpt_base", ".sculpt_layer_c"]

        sculpt(
            client,
            object="Scene",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="wide",
            checkpoint=False,
        )
        sculpt(
            client,
            object="Scene",
            ops=[{"op": "inflate", "amount_m": 0.01, "region": {
                "volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}},
            }}],
            layer="soft",
            checkpoint=False,
        )
        layers(client, object="Scene", action="set", layer="soft", strength=0.25, enabled=False)
        layers(client, object="Scene", action="rename", layer="wide", name="broad")
        layers(client, object="Scene", action="rename", layer="soft", name="gentle")
        ordered = layers(client, object="Scene", action="reorder", order=["gentle", "broad"])
        assert ordered["ok"] is True, ordered
        assert [row["name"] for row in ordered["layers"]] == ["gentle", "broad"]
        assert ordered["layers"][0]["strength"] == 0.25 and ordered["layers"][0]["enabled"] is False
        assert ordered["layers"][1]["strength"] == 1.0 and ordered["layers"][1]["enabled"] is True
        before = layer_snapshot(client, "Scene")
        assert before["order"] == ["gentle", "broad"]

        sculpt(
            client,
            object="Export",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="shell",
            checkpoint=False,
        )
        layers(client, object="Export", action="set", layer="shell", strength=0.5)
        scene_path = os.path.join(tmp, "layers.blinder.json")
        saved = client.tool("blinder_save_scene", {"filepath": scene_path})
        assert saved["object_count"] >= 1 and os.path.isfile(scene_path), saved

        glb = os.path.join(tmp, "layers.glb")
        usdz = os.path.join(tmp, "layers.usdz")
        exported = client.python(_roundtrip_code(glb, usdz))
        assert exported["glb"]["vertices"] > 0 and exported["usdz"]["vertices"] > 0
        for label in ("glb", "usdz"):
            stats = exported[label]
            assert stats["position_m"] <= POSITION_TOLERANCE_M, (label, stats)
            assert exported[label + "_marks"], label
            for mark in exported[label + "_marks"]:
                assert mark["attributes"] == [] and mark["property"] is False, (label, mark)
        assert exported["source_before"]["property"] is True
        assert ".sculpt_layer_shell" in exported["source_before"]["attributes"]
        assert exported["source_after"] == exported["source_before"]

        loaded = client.tool("blinder_load_scene", {"filepath": scene_path})
        assert "Scene" in loaded["objects_created"], loaded
        after = layer_snapshot(client, "Scene")
        assert after == before, (after, before)
        listed_after = layers(client, object="Scene", action="list")
        assert [row["name"] for row in listed_after["layers"]] == ["gentle", "broad"]
        assert listed_after["layers"][0]["strength"] == 0.25 and listed_after["layers"][0]["enabled"] is False
        assert listed_after["layers"][1]["enabled"] is True

        client.python(
            "import blinder\n"
            "blinder.create_uv_sphere('Morph', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
        )
        morph_base = digest(client, "Morph")
        sculpt(
            client,
            object="Morph",
            ops=[{"op": "inflate", "amount_m": 0.02}],
            layer="ridge",
            checkpoint=False,
        )
        layers(client, object="Morph", action="set", layer="ridge", strength=0.5)
        morph_eval = digest(client, "Morph")
        assert morph_eval != morph_base

        before_npz = os.path.join(tmp, "morph_before.npz")
        before_glb = os.path.join(tmp, "morph_before.glb")
        before_usdz = os.path.join(tmp, "morph_before.usdz")
        baked_export = client.python(
            _export_shape_code("Morph", "ridge", before_glb, before_usdz, before_npz, "baked")
        )
        assert baked_export["before"] == [] and baked_export["after"] == [], baked_export
        assert digest(client, "Morph") == morph_eval

        converted = layers(client, object="Morph", action="to_shape_key", layer="ridge")
        assert converted["ok"] is True, converted
        assert converted["layers"] == [{
            "name": "ridge",
            "strength": 0.5,
            "enabled": True,
            "attribute": ".sculpt_layer_ridge",
        }], converted
        assert digest(client, "Morph") == morph_eval
        proof = client.python(_shape_key_code("Morph", "ridge"))
        assert proof["basis_equal"] is True and proof["key_equal"] is True, proof
        assert proof["relative"] == "Basis", proof
        assert abs(proof["value"] - 0.5) <= POSITION_TOLERANCE_M, proof
        assert sculpt_marks(client, "Morph")["property"] is True

        duplicate = layers(client, object="Morph", action="to_shape_key", layer="ridge")
        _invalid(duplicate)
        assert digest(client, "Morph") == morph_eval
        assert client.python(_shape_key_code("Morph", "ridge"))["key_equal"] is True

        after_npz = os.path.join(tmp, "morph_after.npz")
        after_glb = os.path.join(tmp, "morph_after.glb")
        after_usdz = os.path.join(tmp, "morph_after.usdz")
        morph_export = client.python(
            _export_shape_code("Morph", "ridge", after_glb, after_usdz, after_npz, "morph")
        )
        assert morph_export["before"] == ["Basis", "ridge"], morph_export
        assert morph_export["after"] == ["Basis", "ridge"], morph_export
        assert digest(client, "Morph") == morph_eval

        removed = layers(client, object="Morph", action="delete", layer="ridge")
        assert removed["ok"] is True and removed["layers"] == [], removed
        assert digest(client, "Morph") == morph_base
        rebuilt = layers(client, object="Morph", action="from_shape_key", layer="ridge")
        assert rebuilt["ok"] is True, rebuilt
        assert len(rebuilt["layers"]) == 1, rebuilt
        assert rebuilt["layers"][0]["name"] == "ridge", rebuilt
        assert rebuilt["layers"][0]["enabled"] is True, rebuilt
        assert rebuilt["layers"][0]["attribute"] == ".sculpt_layer_ridge", rebuilt
        assert abs(rebuilt["layers"][0]["strength"] - 0.5) <= POSITION_TOLERANCE_M, rebuilt
        mix = client.python(_mix_code("Morph", "ridge"))
        assert mix["error_m"] <= POSITION_TOLERANCE_M, mix
        assert mix["moved_m"] > 1e-4, mix
        disabled = layers(client, object="Morph", action="set", layer="ridge", enabled=False)
        assert disabled["ok"] is True and disabled["layers"][0]["enabled"] is False, disabled
        assert digest(client, "Morph") == morph_base

        roundtrip = client.python(_reimport_shape_code(
            before_glb, before_usdz, before_npz, after_glb, after_usdz, after_npz, "ridge",
        ))
        assert roundtrip["before_vertices"] == roundtrip["after_vertices"] > 0
        for label in ("before_glb", "before_usdz"):
            report = roundtrip[label]
            assert report["stats"]["vertices"] > 0, (label, report)
            assert report["stats"]["position_m"] <= POSITION_TOLERANCE_M, (label, report)
            assert report["shape_keys"], label
            for names in report["shape_keys"]:
                assert names == [], (label, names)
            for mark in report["marks"]:
                assert mark["attributes"] == [] and mark["property"] is False, (label, mark)
        for label in ("after_glb", "after_usdz"):
            report = roundtrip[label]
            assert report["stats"]["vertices"] > 0, (label, report)
            assert report["stats"]["delta_m"] <= POSITION_TOLERANCE_M, (label, report)
            assert report["shape_keys"][0] == "Basis" and "ridge" in report["shape_keys"], (label, report)
            for mark in report["marks"]:
                assert mark["attributes"] == [] and mark["property"] is False, (label, mark)

        print("sculpt_layers_test: PASS")
    finally:
        client.close()


def main() -> None:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        sys.exit(2)
    run(sys.argv[1])


if __name__ == "__main__":
    main()

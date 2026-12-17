#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt_mask.

Stored mask: float point attribute ``.sculpt_mask_<name>`` (weights 0..1).
Metadata: mesh custom property ``blinder_sculpt_masks`` (JSON order of names).
Face sets: integer face attribute ``.sculpt_face_set`` (0 means none; connected
components are 1..count).
Opt-in export attribute, present only for that call: ``_sculpt_mask_<name>``.
glTF writes the accessor ``_SCULPT_MASK_<NAME>`` because the exporter
uppercases custom attribute names. USD writes the primvar ``_sculpt_mask_<name>``.

Usage:
    python3 tests/blinder/sculpt_mask_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import zipfile
from typing import Any


HALF = {"volume": {"half_space": {"point": [0, 0, 0], "normal": [1, 0, 0]}}}
POS = {"volume": {"half_space": {"point": [0, 0, 0], "normal": [-1, 0, 0]}}}
SOFT = {
    "volume": {"sphere": {"center": [0.5, 0, 0], "radius": 0.25}},
    "falloff": {"curve": "linear", "hardness": 0.0},
}
MASK_ATTR = ".sculpt_mask_"
EXPORT_ATTR = "_sculpt_mask_"
FACE_ATTR = ".sculpt_face_set"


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


def mask(client: McpClient, **arguments: Any) -> dict[str, Any]:
    return client.tool("blinder_sculpt_mask", arguments)


def _invalid(payload: dict[str, Any]) -> None:
    assert payload["ok"] is False, payload
    assert payload["error"]["code"] == "INVALID_PARAM", payload


def _row(payload: dict[str, Any], name: str) -> dict[str, Any]:
    return next(item for item in payload["masks"] if item["name"] == name)


def snapshot(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import json\n"
        "import numpy as np\n"
        "import blinder\n"
        f"mesh = blinder.data.objects[{name!r}].data\n"
        "count = len(mesh.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "if count:\n"
        "    mesh.vertices.foreach_get('co', coords.ravel())\n"
        "parts = [np.ascontiguousarray(coords).tobytes()]\n"
        "prop = mesh['blinder_sculpt_masks'] if 'blinder_sculpt_masks' in mesh.keys() else ''\n"
        "parts.append(str(prop).encode('utf-8'))\n"
        "names = sorted(\n"
        "    attr.name for attr in mesh.attributes\n"
        "    if attr.name.startswith('.sculpt') or attr.name.startswith('_sculpt')\n"
        ")\n"
        "parts.append(json.dumps(names).encode('utf-8'))\n"
        "for attr_name in names:\n"
        "    attr = mesh.attributes[attr_name]\n"
        "    if attr.data_type == 'FLOAT' and attr.domain == 'POINT':\n"
        "        data = np.empty(len(mesh.vertices), dtype=np.float32)\n"
        "        if len(data):\n"
        "            attr.data.foreach_get('value', data)\n"
        "        parts.append(np.ascontiguousarray(data).tobytes())\n"
        "    elif attr.data_type == 'FLOAT_VECTOR' and attr.domain == 'POINT':\n"
        "        data = np.empty((len(mesh.vertices), 3), dtype=np.float32)\n"
        "        if len(mesh.vertices):\n"
        "            attr.data.foreach_get('vector', data.ravel())\n"
        "        parts.append(np.ascontiguousarray(data).tobytes())\n"
        "    elif attr.data_type == 'INT' and attr.domain == 'FACE':\n"
        "        data = np.empty(len(mesh.polygons), dtype=np.int32)\n"
        "        if len(data):\n"
        "            attr.data.foreach_get('value', data)\n"
        "        parts.append(np.ascontiguousarray(data).tobytes())\n"
        "result = hashlib.sha256(b''.join(parts)).hexdigest()\n"
    )


def field_delta(client: McpClient, obj: str, mask_name: str, region: dict[str, Any]) -> dict[str, Any]:
    return client.python(
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object\n"
        "from blinder.sculpt.regions import evaluate\n"
        f"obj = blinder.data.objects[{obj!r}]\n"
        "arrays = from_object(obj)\n"
        f"region = {region!r}\n"
        "inline = evaluate(region, arrays, obj, arrays.diagonal_m, 'region')\n"
        f"field = evaluate({{'field': {mask_name!r}}}, arrays, obj, arrays.diagonal_m, 'field')\n"
        "delta = np.abs(inline - field)\n"
        "result = {\n"
        "    'max_abs': float(delta.max()) if len(delta) else 0.0,\n"
        "    'equal': bool(np.array_equal(inline, field)),\n"
        "    'nonzero_inline': int(np.count_nonzero(inline > 0.0)),\n"
        "    'nonzero_field': int(np.count_nonzero(field > 0.0)),\n"
        "}\n"
    )


def file_contains(path: str, needle: bytes) -> bool:
    with open(path, "rb") as handle:
        data = handle.read()
    if needle in data:
        return True
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if needle in archive.read(info):
                    return True
    return False


def run(binary: str) -> None:
    client = McpClient(binary)
    tmp = tempfile.mkdtemp(prefix="blinder_sculpt_mask_")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt_mask")
        text = listed["description"]
        for phrase in (".sculpt_mask_", "field", "geodesic", "face set", "curvature", "_sculpt_mask_"):
            assert phrase in text, phrase
        assert listed["inputSchema"]["additionalProperties"] is False
        assert listed["inputSchema"]["required"] == ["object", "action"]

        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Weights', segments=32, rings=16, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Solid', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Err', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "blinder.create_uv_sphere('Export', segments=16, rings=8, radius=0.5, calc_uvs=False)\n"
            "blinder.create_mesh('Gap', [\n"
            "    [0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.0, 0.05, 0.0],\n"
            "    [0.052, 0.0, 0.0], [0.102, 0.0, 0.0], [0.052, 0.05, 0.0],\n"
            "], [[0, 1, 2], [3, 4, 5]])\n"
        )
        weights_before = snapshot(client, "Weights")

        created = mask(client, object="Weights", action="create", name="half", region=HALF)
        assert created["ok"] is True, created
        assert _row(created, "half")["attribute"] == ".sculpt_mask_half"
        half_field = field_delta(client, "Weights", "half", HALF)
        assert half_field["equal"] is True, half_field
        assert half_field["max_abs"] <= 1e-6
        assert half_field["nonzero_inline"] == half_field["nonzero_field"] > 0
        inline_stats = client.tool(
            "blinder_sculpt_measure", {"object": "Weights", "region_stats": [HALF]}
        )["region_stats"][0]
        field_stats = client.tool(
            "blinder_sculpt_measure",
            {"object": "Weights", "region_stats": [{"field": "half"}]},
        )["region_stats"][0]
        assert inline_stats["verts_nonzero"] == field_stats["verts_nonzero"] > 0
        assert inline_stats["verts_full"] == field_stats["verts_full"]

        soft = mask(client, object="Weights", action="create", name="soft", region=SOFT)
        assert soft["ok"] is True, soft
        soft_field = field_delta(client, "Weights", "soft", SOFT)
        assert soft_field["max_abs"] <= 1e-6, soft_field
        assert soft_field["nonzero_inline"] == soft_field["nonzero_field"] > 0
        assert snapshot(client, "Weights") != weights_before
        listed_masks = mask(client, object="Weights", action="list")
        assert listed_masks["ok"] is True, listed_masks
        assert listed_masks["masks"] == ["half", "soft"]
        empty = mask(client, object="Err", action="list")
        assert empty["ok"] is True and empty["masks"] == [], empty

        before_invert = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "count = len(mesh.vertices)\n"
            "data = np.empty(count, dtype=np.float32)\n"
            "mesh.attributes['.sculpt_mask_soft'].data.foreach_get('value', data)\n"
            "result = data.astype(float).tolist()\n"
        )
        inverted = mask(client, object="Weights", action="edit", name="soft", op="invert")
        assert inverted["ok"] is True, inverted
        after_invert = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "count = len(mesh.vertices)\n"
            "data = np.empty(count, dtype=np.float32)\n"
            "mesh.attributes['.sculpt_mask_soft'].data.foreach_get('value', data)\n"
            "result = data.astype(float).tolist()\n"
        )
        assert max(abs((1.0 - float(old)) - float(new)) for old, new in zip(before_invert, after_invert)) <= 1e-6

        mask(client, object="Weights", action="edit", name="soft", op="replace", region=SOFT)
        mask(client, object="Weights", action="create", name="pos", region=POS)
        combined = mask(
            client,
            object="Weights",
            action="combine",
            name="both",
            op="min",
            masks=["half", "pos"],
        )
        assert combined["ok"] is True and _row(combined, "both")["attribute"] == ".sculpt_mask_both"
        combine_check = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "count = len(mesh.vertices)\n"
            "def read(name):\n"
            "    data = np.empty(count, dtype=np.float32)\n"
            "    mesh.attributes[name].data.foreach_get('value', data)\n"
            "    return data\n"
            "half = read('.sculpt_mask_half')\n"
            "pos = read('.sculpt_mask_pos')\n"
            "both = read('.sculpt_mask_both')\n"
            "delta = np.abs(np.minimum(half, pos) - both)\n"
            "result = float(delta.max())\n"
        )
        assert combine_check <= 1e-6, combine_check

        attributes = mask(client, object="Weights", action="create", name="curve", region={"curvature": True})
        mask(client, object="Weights", action="create", name="cave", region={"cavity": True})
        mask(client, object="Weights", action="create", name="high", region={"height": True})
        mask(
            client,
            object="Weights",
            action="create",
            name="up",
            region={"normal_dir": {"direction": [0, 0, 1]}},
        )
        assert _row(attributes, "curve")["attribute"] == ".sculpt_mask_curve"
        poles = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "count = len(mesh.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "def read(name):\n"
            "    data = np.empty(count, dtype=np.float32)\n"
            "    mesh.attributes['.sculpt_mask_' + name].data.foreach_get('value', data)\n"
            "    return data.astype(np.float64)\n"
            "curve = read('curve')\n"
            "cave = read('cave')\n"
            "high = read('high')\n"
            "up = read('up')\n"
            "top = int(np.argmax(coords[:, 2]))\n"
            "bottom = int(np.argmin(coords[:, 2]))\n"
            "result = {\n"
            "    'finite': bool(np.isfinite(curve).all() and np.isfinite(cave).all() and np.isfinite(high).all() and np.isfinite(up).all()),\n"
            "    'curve_min': float(curve.min()),\n"
            "    'curve_max': float(curve.max()),\n"
            "    'curve_mean': float(curve.mean()),\n"
            "    'cave_mean': float(cave.mean()),\n"
            "    'high_top': float(high[top]),\n"
            "    'high_bottom': float(high[bottom]),\n"
            "    'up_top': float(up[top]),\n"
            "    'up_bottom': float(up[bottom]),\n"
            "}\n"
        )
        assert poles["finite"] is True, poles
        assert 0.0 <= poles["curve_min"] and poles["curve_max"] <= 1.0
        assert poles["curve_mean"] > 0.0
        assert poles["curve_mean"] > poles["cave_mean"]
        assert poles["high_top"] >= 0.999 and poles["high_bottom"] <= 0.001
        assert poles["up_top"] >= 0.9 and poles["up_bottom"] <= 0.1
        assert snapshot(client, "Weights") != weights_before
        position_hash = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "coords = np.empty((len(mesh.vertices), 3), dtype=np.float32)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
        )

        gap_before = snapshot(client, "Gap")
        geo = mask(
            client,
            object="Gap",
            action="create",
            name="geo",
            region={"geodesic": {"seeds": [[0.05, 0.0, 0.0]], "radius": 0.01}},
        )
        ball = mask(
            client,
            object="Gap",
            action="create",
            name="ball",
            region={"volume": {"sphere": {"center": [0.05, 0.0, 0.0], "radius": 0.01}}},
        )
        assert geo["ok"] is True and ball["ok"] is True
        assert _row(geo, "geo")["verts_nonzero"] == 1
        assert _row(ball, "ball")["verts_nonzero"] == 2
        gap = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "from blinder.sculpt.mesh import from_object\n"
            "from blinder.sculpt.regions import evaluate\n"
            "obj = blinder.data.objects['Gap']\n"
            "mesh = obj.data\n"
            "count = len(mesh.vertices)\n"
            "coords = np.empty((count, 3), dtype=np.float64)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "def read(name):\n"
            "    data = np.empty(count, dtype=np.float32)\n"
            "    mesh.attributes['.sculpt_mask_' + name].data.foreach_get('value', data)\n"
            "    return data.astype(np.float64)\n"
            "geo = read('geo')\n"
            "ball = read('ball')\n"
            "right = int(np.argmin(np.linalg.norm(coords - np.array([0.052, 0.0, 0.0]), axis=1)))\n"
            "seed = int(np.argmin(np.linalg.norm(coords - np.array([0.05, 0.0, 0.0]), axis=1)))\n"
            "arrays = from_object(obj)\n"
            "inline = evaluate({'geodesic': {'seeds': [[0.05, 0.0, 0.0]], 'radius': 0.01}}, arrays, obj, arrays.diagonal_m, 'region')\n"
            "field = evaluate({'field': 'geo'}, arrays, obj, arrays.diagonal_m, 'field')\n"
            "result = {\n"
            "    'gap_m': float(np.linalg.norm(coords[right] - coords[seed])),\n"
            "    'geo_right': float(geo[right]),\n"
            "    'ball_right': float(ball[right]),\n"
            "    'geo_seed': float(geo[seed]),\n"
            "    'ball_seed': float(ball[seed]),\n"
            "    'field_max_abs': float(np.max(np.abs(inline - field))),\n"
            "    'field_equal': bool(np.array_equal(inline, field)),\n"
            "}\n"
        )
        assert abs(gap["gap_m"] - 0.002) < 1e-6, gap
        assert gap["geo_seed"] == 1.0 and gap["ball_seed"] == 1.0
        assert gap["ball_right"] == 1.0 and gap["geo_right"] == 0.0
        assert gap["field_equal"] is True and gap["field_max_abs"] <= 1e-6

        faces = mask(client, object="Gap", action="face_sets")
        assert faces["ok"] is True, faces
        assert faces["face_sets"]["attribute"] == FACE_ATTR
        assert faces["face_sets"]["count"] == 2
        assert sorted(faces["face_sets"]["ids"]) == [1, 2]
        face_ids = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Gap'].data\n"
            "data = np.empty(len(mesh.polygons), dtype=np.int32)\n"
            "mesh.attributes['.sculpt_face_set'].data.foreach_get('value', data)\n"
            "result = [int(item) for item in data.tolist()]\n"
        )
        assert sorted(face_ids) == [1, 2] and face_ids[0] != face_ids[1]
        solid = mask(client, object="Solid", action="face_sets")
        assert solid["face_sets"]["count"] == 1 and solid["face_sets"]["ids"] == [1]
        solid_ids = client.python(
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Solid'].data\n"
            "data = np.empty(len(mesh.polygons), dtype=np.int32)\n"
            "mesh.attributes['.sculpt_face_set'].data.foreach_get('value', data)\n"
            "result = sorted(set(int(item) for item in data.tolist()))\n"
        )
        assert solid_ids == [1]
        assert snapshot(client, "Gap") != gap_before
        moved = client.python(
            "import hashlib\n"
            "import numpy as np\n"
            "import blinder\n"
            "mesh = blinder.data.objects['Weights'].data\n"
            "coords = np.empty((len(mesh.vertices), 3), dtype=np.float32)\n"
            "mesh.vertices.foreach_get('co', coords.ravel())\n"
            "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
        )
        assert moved == position_hash

        kept = mask(client, object="Err", action="create", name="keep", region={"all": True})
        assert kept["ok"] is True and _row(kept, "keep")["verts_full"] > 0
        kept_hash = snapshot(client, "Err")

        def unchanged(payload: dict[str, Any]) -> None:
            _invalid(payload)
            assert snapshot(client, "Err") == kept_hash

        unchanged(mask(client, object="Err", action="nope"))
        assert "create" in mask(client, object="Err", action="nope")["error"]["details"]["valid"]
        assert "face_sets" in mask(client, object="Err", action="nope")["error"]["details"]["valid"]
        assert "export" in mask(client, object="Err", action="nope")["error"]["details"]["valid"]
        assert "list" in mask(client, object="Err", action="nope")["error"]["details"]["valid"]
        unchanged(mask(client, object="Err", action="inspect", op="min"))
        unchanged(mask(client, object="Err", action="edit", name="missing", op="invert"))
        assert "keep" in mask(client, object="Err", action="edit", name="missing", op="invert")["error"]["details"]["masks"]
        missing_field = mask(client, object="Err", action="create", name="other", region={"field": "missing"})
        unchanged(missing_field)
        assert "keep" in missing_field["error"]["details"]["masks"]
        assert "missing" not in missing_field["error"]["details"]["masks"]
        unknown_region = mask(client, object="Err", action="create", name="other", region={"blob": True})
        unchanged(unknown_region)
        valid_region = unknown_region["error"]["details"]["valid_keys"]
        for key in ("field", "geodesic", "curvature", "cavity", "height", "normal_dir"):
            assert key in valid_region, valid_region
        unknown_geo = mask(
            client,
            object="Err",
            action="create",
            name="other",
            region={"geodesic": {"seeds": [{"vertex": 0}], "radius": 0.01, "nope": 1}},
        )
        unchanged(unknown_geo)
        assert "metric" in unknown_geo["error"]["details"]["valid_keys"]
        unknown_curve = mask(
            client,
            object="Err",
            action="create",
            name="other",
            region={"curvature": {"nope": 1}},
        )
        unchanged(unknown_curve)
        assert unknown_curve["error"]["details"]["valid_keys"] == ["scale"]
        unchanged(mask(client, object="Err", action="create", name="n" * 51, region={"all": True}))
        unchanged(mask(client, object="Err", action="edit", name="keep", op="nope"))
        is_error, extra = client.tool_raw(
            "blinder_sculpt_mask", {"object": "Err", "action": "inspect", "nope": 1}
        )
        assert is_error is True and "nope" in extra["error"], extra
        assert snapshot(client, "Err") == kept_hash

        client.tool(
            "blinder_sculpt",
            {
                "object": "Export",
                "ops": [{"op": "inflate", "amount_m": 0.01}],
                "layer": "keep",
                "checkpoint": False,
            },
        )
        exported_mask = mask(
            client,
            object="Export",
            action="create",
            name="cap",
            region=HALF,
        )
        assert exported_mask["ok"] is True
        assert _row(exported_mask, "cap")["attribute"] == ".sculpt_mask_cap"

        default_glb = os.path.join(tmp, "default.glb")
        default_usdz = os.path.join(tmp, "default.usdz")
        opt_glb = os.path.join(tmp, "opt.glb")
        opt_usdz = os.path.join(tmp, "opt.usdz")
        default_marks = client.python(
            "import blinder\n"
            "from blinder.export import export_asset\n"
            "def marks(obj):\n"
            "    mesh = obj.data\n"
            "    names = sorted(attr.name for attr in mesh.attributes if 'sculpt' in attr.name.casefold())\n"
            "    return {\n"
            "        'attributes': names,\n"
            "        'masks': 'blinder_sculpt_masks' in mesh.keys(),\n"
            "        'layers': 'blinder_sculpt_layers' in mesh.keys(),\n"
            "    }\n"
            "obj = blinder.data.objects['Export']\n"
            "before = marks(obj)\n"
            f"export_asset({default_glb!r}, targets=['Export'], qa_enabled=False, auto_uv=False)\n"
            f"export_asset({default_usdz!r}, targets=['Export'], qa_enabled=False, auto_uv=False)\n"
            "after = marks(blinder.data.objects['Export'])\n"
            "result = {'before': before, 'after': after}\n"
        )
        assert default_marks["before"] == default_marks["after"]
        assert ".sculpt_mask_cap" in default_marks["before"]["attributes"]
        assert ".sculpt_layer_keep" in default_marks["before"]["attributes"]
        assert default_marks["before"]["masks"] is True and default_marks["before"]["layers"] is True
        for path in (default_glb, default_usdz):
            assert os.path.isfile(path) and os.path.getsize(path) > 0
            assert not file_contains(path, b".sculpt_")
            assert not file_contains(path, b"_sculpt_mask_")
            assert not file_contains(path, b"_SCULPT_MASK_")

        opt_glb_report = mask(client, object="Export", action="export", filepath=opt_glb, masks=["cap"])
        opt_usdz_report = mask(client, object="Export", action="export", filepath=opt_usdz, masks=["cap"])
        assert opt_glb_report["export"]["attributes"] == ["_sculpt_mask_cap"], opt_glb_report
        assert opt_usdz_report["export"]["attributes"] == ["_sculpt_mask_cap"], opt_usdz_report
        assert opt_glb_report["export"]["format"] == "GLTF"
        assert opt_usdz_report["export"]["format"] == "USD"
        after_opt = client.python(
            "import blinder\n"
            "mesh = blinder.data.objects['Export'].data\n"
            "names = sorted(attr.name for attr in mesh.attributes if 'sculpt' in attr.name.casefold())\n"
            "result = {\n"
            "    'attributes': names,\n"
            "    'masks': 'blinder_sculpt_masks' in mesh.keys(),\n"
            "    'layers': 'blinder_sculpt_layers' in mesh.keys(),\n"
            "}\n"
        )
        assert after_opt == default_marks["before"]
        assert "_sculpt_mask_cap" not in after_opt["attributes"]
        assert file_contains(opt_glb, b"_SCULPT_MASK_CAP")
        assert not file_contains(opt_glb, b".sculpt_")
        assert file_contains(opt_usdz, b"_sculpt_mask_cap")
        assert not file_contains(opt_usdz, b".sculpt_")
        assert not file_contains(opt_usdz, b"_SCULPT_MASK_")

        reimported = client.python(
            "import blinder\n"
            "def marks(obj):\n"
            "    mesh = obj.data\n"
            "    names = sorted(attr.name for attr in mesh.attributes if 'sculpt' in attr.name.casefold())\n"
            "    return {\n"
            "        'attributes': names,\n"
            "        'masks': 'blinder_sculpt_masks' in mesh.keys(),\n"
            "        'layers': 'blinder_sculpt_layers' in mesh.keys(),\n"
            "    }\n"
            "def load(path):\n"
            "    blinder.ops.wm.read_factory_settings(use_empty=True)\n"
            "    imported = blinder.import_asset(path)\n"
            "    meshes = [obj for obj in imported if obj.type == 'MESH']\n"
            "    return [marks(obj) for obj in meshes]\n"
            f"result = {{'default_glb': load({default_glb!r}), 'default_usdz': load({default_usdz!r}),\n"
            f"    'opt_glb': load({opt_glb!r}), 'opt_usdz': load({opt_usdz!r})}}\n"
        )
        for label in ("default_glb", "default_usdz"):
            assert reimported[label], label
            for item in reimported[label]:
                assert item["attributes"] == [] and item["masks"] is False and item["layers"] is False, (label, item)
        assert any("_SCULPT_MASK_CAP" in item["attributes"] for item in reimported["opt_glb"]), reimported["opt_glb"]
        assert any("_sculpt_mask_cap" in item["attributes"] for item in reimported["opt_usdz"]), reimported["opt_usdz"]
        for label in ("opt_glb", "opt_usdz"):
            for item in reimported[label]:
                assert ".sculpt_mask_cap" not in item["attributes"]
                assert ".sculpt_layer_keep" not in item["attributes"]
                assert item["layers"] is False

        print("sculpt_mask_test: PASS")
    finally:
        client.close()


def main() -> None:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        sys.exit(2)
    run(sys.argv[1])


if __name__ == "__main__":
    main()

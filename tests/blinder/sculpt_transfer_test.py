#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt_transfer.

The fixture is a few thousand triangles, not a production sculpt.

project_detail uses two 48 by 48 grids (4608 fan triangles) on a 0.32 m plane.
A 4-edge ripple is the detail band and a 0.64 m wave is the form. The form,
measured with the same umbrella low-pass as detail_smooth, moves by less than
0.0001 m.

bake shoots a normal map from a 48 by 48 displaced grid onto a 24 by 24 grid,
then renders both through the same orthographic camera. The mean absolute
difference of the covered pixels is below 0.02.

apply_displacement moves an 8 by 8 grid by a known height along its normals
and leaves the edge pairs alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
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

    def python(self, code: str, timeout_s: float = 180) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s})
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


def edge_token(client: McpClient, name: str) -> dict[str, Any]:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"mesh = blinder.data.objects[{name!r}].data\n"
        "count = len(mesh.edges)\n"
        "raw = np.empty(count * 2, dtype=np.int32)\n"
        "if count:\n"
        "    mesh.edges.foreach_get('vertices', raw)\n"
        "pairs = np.sort(raw.reshape(-1, 2), axis=1)\n"
        "order = np.lexsort((pairs[:, 1], pairs[:, 0])) if count else np.zeros(0, dtype=np.int32)\n"
        "token = hashlib.sha256(np.ascontiguousarray(pairs[order]).tobytes()).hexdigest()\n"
        "result = {\n"
        "    'edges': token,\n"
        "    'vertices': len(mesh.vertices),\n"
        "    'polygons': len(mesh.polygons),\n"
        "    'edge_count': count,\n"
        "}\n"
    )


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        tool = next(item for item in tools if item["name"] == "blinder_sculpt_transfer")
        assert tool["inputSchema"]["additionalProperties"] is False
        for phrase in (
            "bake_pbr",
            "bake_geometry",
            "generate_bake_cage",
            "metres",
            "ambient occlusion",
            "cutoff_m",
            "detail_smooth",
            "band_energy",
            "INVALID_PARAM",
            "unchanged",
            "vertex normal",
            "project_detail",
            "apply_displacement",
        ):
            assert phrase in tool["description"], phrase
        registered = client.python(
            "from blinder.production import TOOLS\n"
            "from blinder.sculpt import transfer\n"
            "op = TOOLS['blinder_sculpt_transfer']\n"
            "result = {'method': op.method, 'callable': callable(transfer)}\n"
        )
        assert registered["callable"] is True
        assert registered["method"] == "sculpt.transfer", registered
        assert registered["method"].count(".") == 1
        with tempfile.TemporaryDirectory(prefix="sculpt-transfer-") as tmp:
            _prove_detail(client, tmp)
            _prove_bake(client, tmp)
            _prove_displacement(client, tmp)
    finally:
        client.close()


def _prove_detail(client: McpClient, tmp: str) -> None:
    before_path = os.path.join(tmp, "detail_before.npy")
    setup = client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object, smooth_iterations\n"
        "blinder.clear_scene()\n"
        "low = blinder.create_grid('DetailLow', x_segments=48, y_segments=48, size=0.32, calc_uvs=True)\n"
        "high = blinder.create_grid('DetailHigh', x_segments=48, y_segments=48, size=0.32, calc_uvs=True)\n"
        "def paint(obj, ripple):\n"
        "    mesh = obj.data\n"
        "    co = np.empty((len(mesh.vertices), 3), dtype=np.float64)\n"
        "    mesh.vertices.foreach_get('co', co.ravel())\n"
        "    xs = np.unique(np.round(co[:, 0], 8))\n"
        "    spacing = float(np.min(np.diff(np.sort(xs))))\n"
        "    form = 0.001 * np.sin((2.0 * np.pi * co[:, 0]) / 0.64)\n"
        "    wave = 0.002 * np.sin((2.0 * np.pi * co[:, 0]) / (4.0 * spacing))\n"
        "    co[:, 2] = form + (wave if ripple else 0.0)\n"
        "    mesh.vertices.foreach_set('co', np.ascontiguousarray(co, dtype=np.float32).ravel())\n"
        "    mesh.update()\n"
        "    return spacing\n"
        "spacing = paint(low, False)\n"
        "paint(high, True)\n"
        "arrays = from_object(low)\n"
        f"np.save({before_path!r}, arrays.positions)\n"
        "steps = smooth_iterations(0.04, arrays.mean_edge_m)\n"
        "high_co = np.empty(len(high.data.vertices) * 3, dtype=np.float32)\n"
        "high.data.vertices.foreach_get('co', high_co)\n"
        "edge_count = len(low.data.edges)\n"
        "raw = np.empty(edge_count * 2, dtype=np.int32)\n"
        "low.data.edges.foreach_get('vertices', raw)\n"
        "pairs = np.sort(raw.reshape(-1, 2), axis=1)\n"
        "order = np.lexsort((pairs[:, 1], pairs[:, 0]))\n"
        "result = {\n"
        "    'spacing_m': spacing,\n"
        "    'triangles': int(arrays.triangles.shape[0]),\n"
        "    'mean_edge_m': float(arrays.mean_edge_m),\n"
        "    'steps': int(steps),\n"
        "    'high_digest': hashlib.sha256(np.ascontiguousarray(high_co).tobytes()).hexdigest(),\n"
        "    'edges': hashlib.sha256(np.ascontiguousarray(pairs[order]).tobytes()).hexdigest(),\n"
        "    'vertices': len(low.data.vertices),\n"
        "    'polygons': len(low.data.polygons),\n"
        "}\n"
    )
    assert 2000 <= int(setup["triangles"]) <= 12000, setup
    low_before = digest(client, "DetailLow")
    foreign = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "DetailLow",
            "action": "project_detail",
            "source": "DetailHigh",
            "cutoff_m": 0.04,
            "filepath": os.path.join(tmp, "not-a-detail-key.png"),
        },
    )
    assert foreign["ok"] is False and foreign["error"]["code"] == "INVALID_PARAM", foreign
    assert "filepath" in foreign["error"]["message"]
    assert "cutoff_m" in foreign["error"]["details"]["valid_keys"], foreign
    assert "filepath" not in foreign["error"]["details"]["valid_keys"], foreign
    assert digest(client, "DetailLow") == low_before

    report = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "DetailLow",
            "action": "project_detail",
            "source": "DetailHigh",
            "cutoff_m": 0.04,
            "request_id": "detail-1",
        },
    )
    assert report["ok"] is True and report["committed"] is True, report
    assert report["request_id"] == "detail-1"
    assert report["action"] == "project_detail"
    assert report["epoch"] == 0, report
    assert report["detail"]["steps"]["object"] == setup["steps"], report
    assert not any(item.get("code") == "PROJECT_MISS" for item in report["warnings"]), report
    assert not any(item.get("code") == "SMOOTH_CAPPED" for item in report["warnings"]), report
    measured = client.python(
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object, lowpass, smooth_iterations\n"
        f"before = np.load({before_path!r})\n"
        "mesh = from_object(blinder.data.objects['DetailLow'])\n"
        f"steps = smooth_iterations(0.04, {float(setup['mean_edge_m'])!r})\n"
        "form0 = lowpass(before, mesh.offsets, mesh.neighbors, steps)\n"
        "form1 = lowpass(mesh.positions, mesh.offsets, mesh.neighbors, steps)\n"
        "delta = mesh.positions - before\n"
        f"spacing = {float(setup['spacing_m'])!r}\n"
        "expected = 0.002 * np.sin((2.0 * np.pi * before[:, 0]) / (4.0 * spacing))\n"
        "interior = (np.abs(before[:, 0]) < 0.12) & (np.abs(before[:, 1]) < 0.12)\n"
        "corr = float(np.corrcoef(delta[interior, 2], expected[interior])[0, 1])\n"
        "rms = float(np.sqrt(np.mean(np.square(delta[interior, 2]))))\n"
        "result = {\n"
        "    'form_move_m': float(np.max(np.linalg.norm(form1 - form0, axis=1))),\n"
        "    'correlation': corr,\n"
        "    'ripple_rms_m': rms,\n"
        "    'peak_z_m': float(np.max(np.abs(delta[:, 2]))),\n"
        "    'steps': int(steps),\n"
        "}\n"
    )
    assert measured["form_move_m"] < 0.0001, measured
    assert measured["correlation"] > 0.95, measured
    assert measured["peak_z_m"] > 0.0015, measured
    assert 0.0008 < measured["ripple_rms_m"] < 0.0022, measured
    high_after = digest(client, "DetailHigh")
    assert high_after == setup["high_digest"]
    after_edges = edge_token(client, "DetailLow")
    assert after_edges["edges"] == setup["edges"]
    assert after_edges["vertices"] == setup["vertices"]
    assert after_edges["polygons"] == setup["polygons"]
    kept = digest(client, "DetailLow")
    bad = client.tool(
        "blinder_sculpt_transfer",
        {"object": "DetailLow", "action": "heatmap"},
    )
    assert bad["ok"] is False and bad["error"]["code"] == "INVALID_PARAM", bad
    for name in ("bake", "project_detail", "apply_displacement"):
        assert name in bad["error"]["details"]["valid_keys"], bad
    assert digest(client, "DetailLow") == kept
    print(
        f"[PASS] sculpt_transfer project_detail tris {setup['triangles']}"
        f" form {measured['form_move_m']:.3e} m"
        f" ripple rms {measured['ripple_rms_m']:.6f} corr {measured['correlation']:.4f}"
    )


def _prove_bake(client: McpClient, tmp: str) -> None:
    out_dir = os.path.join(tmp, "bake")
    os.makedirs(out_dir, exist_ok=True)
    low_render = os.path.join(tmp, "bake_low.png")
    high_render = os.path.join(tmp, "bake_high.png")
    setup = client.python(
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object\n"
        "blinder.clear_scene()\n"
        "low = blinder.create_grid('BakeLow', x_segments=24, y_segments=24, size=1.0, calc_uvs=True)\n"
        "high = blinder.create_grid('BakeHigh', x_segments=48, y_segments=48, size=1.0, calc_uvs=True)\n"
        "mesh = high.data\n"
        "co = np.empty((len(mesh.vertices), 3), dtype=np.float64)\n"
        "mesh.vertices.foreach_get('co', co.ravel())\n"
        "co[:, 2] = 0.08 * np.sin(2.0 * np.pi * co[:, 0]) * np.sin(2.0 * np.pi * co[:, 1])\n"
        "mesh.vertices.foreach_set('co', np.ascontiguousarray(co, dtype=np.float32).ravel())\n"
        "mesh.update()\n"
        "blinder.shade_smooth([low, high])\n"
        "cam_data = blinder.data.cameras.new('TransferCam')\n"
        "cam_data.type = 'ORTHO'\n"
        "cam_data.ortho_scale = 1.15\n"
        "cam_data.clip_start = 0.01\n"
        "cam_data.clip_end = 100.0\n"
        "cam = blinder.data.objects.new('TransferCam', cam_data)\n"
        "blinder.context.scene.collection.objects.link(cam)\n"
        "cam.location = (0.0, 0.0, 2.0)\n"
        "cam.rotation_euler = (0.0, 0.0, 0.0)\n"
        "result = {\n"
        "    'low_triangles': int(from_object(low).triangles.shape[0]),\n"
        "    'high_triangles': int(from_object(high).triangles.shape[0]),\n"
        "    'uvs': len(low.data.uv_layers),\n"
        "}\n"
    )
    assert 500 <= int(setup["low_triangles"]) <= 4000, setup
    assert 2000 <= int(setup["high_triangles"]) <= 12000, setup
    assert int(setup["uvs"]) >= 1
    low_before = digest(client, "BakeLow")
    high_before = digest(client, "BakeHigh")
    unknown_map = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "BakeLow",
            "action": "bake",
            "source": "BakeHigh",
            "output_dir": out_dir,
            "maps": ["albedo"],
        },
    )
    assert unknown_map["ok"] is False and unknown_map["error"]["code"] == "INVALID_PARAM", unknown_map
    assert "normal" in unknown_map["error"]["details"]["valid_keys"], unknown_map
    assert digest(client, "BakeLow") == low_before
    baked = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "BakeLow",
            "action": "bake",
            "source": "BakeHigh",
            "output_dir": out_dir,
            "maps": ["normal"],
            "width": 128,
            "height": 128,
            "samples": 1,
            "margin": 4,
            "cage_extrusion": 0.2,
            "request_id": "bake-1",
            "timeout_s": 600,
        },
    )
    assert baked["ok"] is True and baked["committed"] is False, baked
    assert baked["request_id"] == "bake-1"
    assert baked["epoch"] == 0, baked
    normal_path = baked["maps"]["normal"]["filepath"]
    assert os.path.isfile(normal_path), baked
    assert int(baked["maps"]["normal"]["bytes"]) > 0
    assert digest(client, "BakeLow") == low_before
    assert digest(client, "BakeHigh") == high_before
    leaked = client.python(
        "import blinder\n"
        "names = [obj.name for obj in blinder.data.objects]\n"
        "mesh = blinder.data.objects['BakeLow'].data\n"
        "attrs = [item.name for item in mesh.color_attributes]\n"
        "result = {'names': names, 'colors': attrs}\n"
    )
    assert not any(name.startswith("__sculpt_cage_") for name in leaked["names"]), leaked
    assert "__sculpt_disp" not in leaked["colors"], leaked
    _assign_bake_material(client, "BakeLow", normal_path, tangent=True)
    _hide_except(client, "BakeLow")
    low_view = client.tool(
        "blinder_render_view",
        {
            "filepath": low_render,
            "camera": "TransferCam",
            "view": "top",
            "resolution": [64, 64],
            "samples": 1,
            "transparent": True,
            "auto_light": False,
            "device": "CPU",
            "use_denoising": False,
            "inline_image": False,
            "timeout_s": 600,
        },
    )
    low_png = low_view["view"]["filepath"]
    assert os.path.isfile(low_png), low_view
    _assign_bake_material(client, "BakeHigh", normal_path, tangent=False)
    _hide_except(client, "BakeHigh")
    high_view = client.tool(
        "blinder_render_view",
        {
            "filepath": high_render,
            "camera": "TransferCam",
            "view": "top",
            "resolution": [64, 64],
            "samples": 1,
            "transparent": True,
            "auto_light": False,
            "device": "CPU",
            "use_denoising": False,
            "inline_image": False,
            "timeout_s": 600,
        },
    )
    high_png = high_view["view"]["filepath"]
    assert os.path.isfile(high_png), high_view
    pixels = client.python(
        "import numpy as np\n"
        "import blinder\n"
        "def load_rgba(path):\n"
        "    img = blinder.data.images.load(path, check_existing=False)\n"
        "    img.colorspace_settings.name = 'Non-Color'\n"
        "    img.colorspace_settings.is_data = True\n"
        "    width, height = int(img.size[0]), int(img.size[1])\n"
        "    buf = np.empty(width * height * 4, dtype=np.float32)\n"
        "    img.pixels.foreach_get(buf)\n"
        "    blinder.data.images.remove(img)\n"
        "    return np.flipud(buf.reshape(height, width, 4))\n"
        f"low = load_rgba({low_png!r})\n"
        f"high = load_rgba({high_png!r})\n"
        "mask = high[:, :, 3] > 0.5\n"
        "err = np.abs(low[:, :, :3].astype(np.float64) - high[:, :, :3].astype(np.float64))\n"
        "result = {\n"
        "    'coverage': float(mask.mean()),\n"
        "    'opaque_mae': float(err[mask].mean()),\n"
        "    'full_mae': float(err.mean()),\n"
        "    'shape': [int(high.shape[0]), int(high.shape[1])],\n"
        "}\n"
    )
    assert pixels["shape"] == [64, 64], pixels
    assert pixels["coverage"] >= 0.40, pixels
    assert pixels["opaque_mae"] < 0.02, pixels
    print(
        f"[PASS] sculpt_transfer bake high {setup['high_triangles']} low {setup['low_triangles']}"
        f" opaque mae {pixels['opaque_mae']:.5f} coverage {pixels['coverage']:.3f}"
    )


def _encode_normal(prefix: str) -> str:
    return (
        f"{prefix}xform = nt.nodes.new('ShaderNodeVectorTransform')\n"
        f"{prefix}xform.vector_type = 'NORMAL'\n"
        f"{prefix}xform.convert_from = 'WORLD'\n"
        f"{prefix}xform.convert_to = 'CAMERA'\n"
        f"nt.links.new(normal_socket, {prefix}xform.inputs['Vector'])\n"
        f"{prefix}flip = nt.nodes.new('ShaderNodeVectorMath')\n"
        f"{prefix}flip.operation = 'MULTIPLY'\n"
        f"nt.links.new({prefix}xform.outputs['Vector'], {prefix}flip.inputs[0])\n"
        f"{prefix}flip.inputs[1].default_value = (1.0, 1.0, -1.0)\n"
        f"{prefix}scaled = nt.nodes.new('ShaderNodeVectorMath')\n"
        f"{prefix}scaled.operation = 'MULTIPLY'\n"
        f"nt.links.new({prefix}flip.outputs['Vector'], {prefix}scaled.inputs[0])\n"
        f"{prefix}scaled.inputs[1].default_value = (0.5, 0.5, 0.5)\n"
        f"{prefix}biased = nt.nodes.new('ShaderNodeVectorMath')\n"
        f"{prefix}biased.operation = 'ADD'\n"
        f"nt.links.new({prefix}scaled.outputs['Vector'], {prefix}biased.inputs[0])\n"
        f"{prefix}biased.inputs[1].default_value = (0.5, 0.5, 0.5)\n"
        f"color_socket = {prefix}biased.outputs['Vector']\n"
    )


def _assign_bake_material(client: McpClient, name: str, image_path: str, *, tangent: bool) -> None:
    if tangent:
        source = (
            "tex = nt.nodes.new('ShaderNodeTexImage')\n"
            f"image = blinder.data.images.load({image_path!r}, check_existing=False)\n"
            "image.colorspace_settings.name = 'Non-Color'\n"
            "image.colorspace_settings.is_data = True\n"
            "tex.image = image\n"
            "normal_map = nt.nodes.new('ShaderNodeNormalMap')\n"
            "normal_map.space = 'TANGENT'\n"
            "normal_map.uv_map = obj.data.uv_layers[0].name\n"
            "nt.links.new(tex.outputs['Color'], normal_map.inputs['Color'])\n"
            "normal_socket = normal_map.outputs['Normal']\n"
        )
    else:
        source = (
            "geom = nt.nodes.new('ShaderNodeNewGeometry')\n"
            "normal_socket = geom.outputs['Normal']\n"
        )
    client.python(
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "mat = blinder.data.materials.new(obj.name + '_EmitNormal')\n"
        "mat.use_nodes = True\n"
        "nt = mat.node_tree\n"
        "nt.nodes.clear()\n"
        "out = nt.nodes.new('ShaderNodeOutputMaterial')\n"
        "emit = nt.nodes.new('ShaderNodeEmission')\n"
        "emit.inputs['Strength'].default_value = 1.0\n"
        + source
        + _encode_normal("")
        + "nt.links.new(color_socket, emit.inputs['Color'])\n"
        "nt.links.new(emit.outputs['Emission'], out.inputs['Surface'])\n"
        "obj.data.materials.clear()\n"
        "obj.data.materials.append(mat)\n"
        "result = True\n"
    )


def _hide_except(client: McpClient, name: str) -> None:
    client.python(
        "import blinder\n"
        "for obj in blinder.data.objects:\n"
        "    if obj.type == 'MESH':\n"
        f"        obj.hide_render = obj.name != {name!r}\n"
        "result = True\n"
    )


def _prove_displacement(client: McpClient, tmp: str) -> None:
    image_path = os.path.join(tmp, "height.exr")
    before_path = os.path.join(tmp, "disp_before.npy")
    setup = client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object\n"
        "from blinder.sculpt.transfer import connectivity_token\n"
        "blinder.clear_scene()\n"
        "obj = blinder.create_grid('Disp', x_segments=8, y_segments=8, size=1.0, calc_uvs=True)\n"
        "mesh = obj.data\n"
        "image = blinder.data.images.new('DispWhite', width=4, height=4, alpha=True, float_buffer=True)\n"
        "image.colorspace_settings.name = 'Non-Color'\n"
        "image.pixels.foreach_set(np.ones(4 * 4 * 4, dtype=np.float32))\n"
        f"image.filepath_raw = {image_path!r}\n"
        "image.file_format = 'OPEN_EXR'\n"
        "image.save()\n"
        "blinder.data.images.remove(image)\n"
        "arrays = from_object(obj)\n"
        f"np.save({before_path!r}, arrays.positions)\n"
        "edge_count = len(mesh.edges)\n"
        "raw = np.empty(edge_count * 2, dtype=np.int32)\n"
        "mesh.edges.foreach_get('vertices', raw)\n"
        "pairs = np.sort(raw.reshape(-1, 2), axis=1)\n"
        "order = np.lexsort((pairs[:, 1], pairs[:, 0]))\n"
        "coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)\n"
        "mesh.vertices.foreach_get('co', coords)\n"
        "result = {\n"
        "    'edges': hashlib.sha256(np.ascontiguousarray(pairs[order]).tobytes()).hexdigest(),\n"
        "    'vertices': len(mesh.vertices),\n"
        "    'polygons': len(mesh.polygons),\n"
        "    'connectivity': connectivity_token(mesh).hex(),\n"
        "    'digest': hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest(),\n"
        "}\n"
    )
    missing = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "Disp",
            "action": "apply_displacement",
            "filepath": os.path.join(tmp, "missing-height.exr"),
            "scale_m": 0.003,
        },
    )
    assert missing["ok"] is False and missing["error"]["code"] == "INVALID_PARAM", missing
    assert digest(client, "Disp") == setup["digest"]
    foreign = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "Disp",
            "action": "apply_displacement",
            "filepath": image_path,
            "cutoff_m": 0.04,
        },
    )
    assert foreign["ok"] is False and foreign["error"]["code"] == "INVALID_PARAM", foreign
    assert "cutoff_m" in foreign["error"]["message"]
    assert "filepath" in foreign["error"]["details"]["valid_keys"], foreign
    assert "cutoff_m" not in foreign["error"]["details"]["valid_keys"], foreign
    unknown = client.python(
        "from blinder.sculpt.transfer import transfer\n"
        "result = transfer(object='Disp', action='apply_displacement', nope=1)\n"
    )
    assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
    assert "nope" in unknown["error"]["message"]
    valid = unknown["error"]["details"]["valid_keys"]
    for key in ("object", "action", "source", "maps", "cutoff_m", "filepath", "scale_m", "midlevel"):
        assert key in valid, unknown
    assert digest(client, "Disp") == setup["digest"]
    assert edge_token(client, "Disp")["edges"] == setup["edges"]

    applied = client.tool(
        "blinder_sculpt_transfer",
        {
            "object": "Disp",
            "action": "apply_displacement",
            "filepath": image_path,
            "scale_m": 0.003,
            "midlevel": 0.0,
            "request_id": "disp-1",
        },
    )
    assert applied["ok"] is True and applied["committed"] is True, applied
    assert applied["request_id"] == "disp-1"
    assert applied["epoch"] == 0, applied
    assert abs(float(applied["displacement"]["scale_m"]) - 0.003) < 1e-12
    measured = client.python(
        "import numpy as np\n"
        "import blinder\n"
        "from blinder.sculpt.mesh import from_object\n"
        "from blinder.sculpt.ops import vertex_normals\n"
        f"before = np.load({before_path!r})\n"
        "mesh = from_object(blinder.data.objects['Disp'])\n"
        "expected = vertex_normals(before, mesh.triangles) * 0.003\n"
        "delta = mesh.positions - before\n"
        "result = {\n"
        "    'max_error_m': float(np.max(np.linalg.norm(delta - expected, axis=1))),\n"
        "    'mean_height_m': float(np.mean(np.linalg.norm(delta, axis=1))),\n"
        "}\n"
    )
    assert measured["max_error_m"] < 1e-5, measured
    assert abs(measured["mean_height_m"] - 0.003) < 1e-5, measured
    after = edge_token(client, "Disp")
    assert after["edges"] == setup["edges"]
    assert after["vertices"] == setup["vertices"]
    assert after["polygons"] == setup["polygons"]
    connected = client.python(
        "import blinder\n"
        "from blinder.sculpt.transfer import connectivity_token\n"
        "result = connectivity_token(blinder.data.objects['Disp'].data).hex()\n"
    )
    assert connected == setup["connectivity"]
    kept = digest(client, "Disp")
    assert kept != setup["digest"]
    refused = client.tool(
        "blinder_sculpt_transfer",
        {"object": "Disp", "action": "apply_displacement", "filepath": os.path.join(tmp, "still-missing.exr")},
    )
    assert refused["ok"] is False and refused["error"]["code"] == "INVALID_PARAM", refused
    assert digest(client, "Disp") == kept
    print(
        f"[PASS] sculpt_transfer apply_displacement error {measured['max_error_m']:.3e} m"
        f" height {measured['mean_height_m']:.6f}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_transfer_test.py <blinder>")
    run(sys.argv[1])

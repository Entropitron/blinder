#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Registry, matcap, normal, and attribute render modes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any


OLD_MODES = ("beauty", "clay", "face_orientation", "uv_checker", "wireframe", "object_id")
NEW_MODES = ("matcap", "normal", "attribute")
ALL_MODES = OLD_MODES + NEW_MODES
REPORT_MODES = ("clay", "face_orientation", "uv_checker", "object_id")
RENDER_TOOLS = (
    "blinder_render_view",
    "blinder_render_multiview",
    "blinder_render_turntable",
    "blinder_render_video",
    "blinder_render_preview_arc",
)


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


def linear_to_display_u8(channel: float) -> int:
    """8-bit value this build's Standard view writes for one linear channel.

    The saved bytes are ``round(255 * x ** (1/2.4))``. Linear 0.5 is 191.
    The piecewise IEC sRGB curve would be 188; the render follows the pure
    2.4 power instead, so the normal check uses the power the file contains.
    """
    if channel <= 0.0:
        encoded = 0.0
    else:
        encoded = channel ** (1.0 / 2.4)
    return int(round(max(0.0, min(1.0, encoded)) * 255.0))


def near(pixel: list[int], expected: tuple[int, int, int], levels: int = 2) -> bool:
    return all(abs(int(pixel[index]) - expected[index]) <= levels for index in range(3))


def level_sum(pixel: list[int]) -> int:
    return int(pixel[0]) + int(pixel[1]) + int(pixel[2])


def opaque_span(inspected: dict[str, Any]) -> tuple[int, int]:
    """First and last opaque column on the centre row. The projected centre can sit between pixels."""
    columns = [index for index, alpha in enumerate(inspected["alpha"]) if alpha >= 250]
    assert len(columns) >= 8, len(columns)
    return columns[0], columns[-1]


INSPECT = r"""
import hashlib
import numpy as np
import blinder
path = {path!r}
image = blinder.data.images.load(path, check_existing=False)
width, height = int(image.size[0]), int(image.size[1])
buf = np.empty(width * height * 4, dtype=np.float32)
image.pixels.foreach_get(buf)
blinder.data.images.remove(image)
pixels = np.rint(np.clip(buf, 0.0, 1.0) * 255.0).astype(np.uint8).reshape(height, width, 4)
row = int(height // 2)
opaque = np.argwhere(pixels[:, :, 3] >= 250)
if len(opaque) == 0:
    bbox_centre = pixels[row, width // 2, :3].tolist()
else:
    y0, y1 = int(opaque[:, 0].min()), int(opaque[:, 0].max())
    x0, x1 = int(opaque[:, 1].min()), int(opaque[:, 1].max())
    cy = int(round((y0 + y1) / 2.0))
    cx = int(round((x0 + x1) / 2.0))
    bbox_centre = pixels[cy, cx, :3].tolist()
result = {{
    "width": width,
    "height": height,
    "centre": pixels[row, width // 2, :3].tolist(),
    "bbox_centre": bbox_centre,
    "left": pixels[row, width // 2 - {offset}, :3].tolist(),
    "right": pixels[row, width // 2 + {offset}, :3].tolist(),
    "hash": hashlib.sha256(pixels.tobytes()).hexdigest(),
    "row": pixels[row, :, :3].tolist(),
    "alpha": pixels[row, :, 3].tolist(),
}}
"""


def inspect(client: McpClient, path: str, offset: int = 10) -> dict[str, Any]:
    return client.python(INSPECT.format(path=path, offset=offset))


def render(client: McpClient, path: str, **arguments: Any) -> dict[str, Any]:
    payload = {
        "filepath": path,
        "resolution": [64, 64],
        "samples": 1,
        "use_denoising": False,
        "inline_image": False,
        "auto_light": False,
        "transparent": True,
    }
    payload.update(arguments)
    return client.tool("blinder_render_view", payload)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: render_modes_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = sys.argv[1]
    client = McpClient(blinder_bin)
    tmp = tempfile.mkdtemp(prefix="blinder_render_modes_")
    try:
        client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "render-modes", "version": "1"},
            },
        )
        client.notify("notifications/initialized")

        tools = {item["name"]: item for item in client.call("tools/list")["result"]["tools"]}
        registry = client.python(
            "from blinder.render_modes import RENDER_MODES, report_modes\n"
            "import blinder\n"
            "from blinder import report as report_mod\n"
            "result = {"
            "'modes': list(RENDER_MODES),"
            "'exported': list(blinder.RENDER_MODES),"
            "'report': list(report_modes()),"
            "'diagnostic': list(report_mod._DIAGNOSTIC_MODES),"
            "}"
        )
        assert tuple(registry["modes"]) == ALL_MODES, registry["modes"]
        assert registry["exported"] == registry["modes"]
        assert tuple(registry["report"]) == REPORT_MODES, registry["report"]
        assert tuple(registry["diagnostic"]) == REPORT_MODES
        for name in RENDER_TOOLS:
            tool = tools[name]
            enum = tool["inputSchema"]["properties"]["mode"]["enum"]
            assert enum == list(ALL_MODES), (name, enum)
            description = tool["description"]
            for mode_name in ALL_MODES:
                assert mode_name in description, (name, mode_name)
            for key in ("attribute", "attribute_range", "attribute_palette"):
                assert key in tool["inputSchema"]["properties"], (name, key)
            palette = tool["inputSchema"]["properties"]["attribute_palette"]["enum"]
            assert palette == ["gray", "turbo", "diverging"], palette
        print("[PASS] registry: nine modes, report set unchanged, five tool enums")

        client.python(
            "import blinder\n"
            "blinder.context.scene.render.filter_size = 0.01\n"
            "blinder.ops.mesh.primitive_uv_sphere_add(radius=0.5, segments=64, ring_count=32)\n"
            "blinder.context.active_object.name = 'Ball'\n"
            "result = 'Ball'\n"
        )
        beauty_before = os.path.join(tmp, "beauty_before.png")
        render(client, beauty_before, mode="beauty", view="front")
        before = inspect(client, beauty_before)
        for mode_name in NEW_MODES:
            if mode_name == "attribute":
                client.python(
                    "import numpy as np\n"
                    "import blinder\n"
                    "mesh = blinder.data.objects['Ball'].data\n"
                    "attr = mesh.attributes.new('shade', 'FLOAT', 'POINT')\n"
                    "attr.data.foreach_set('value', np.full(len(mesh.vertices), 0.5, dtype=np.float32))\n"
                    "result = len(mesh.vertices)\n"
                )
                render(
                    client,
                    os.path.join(tmp, "attr_ball.png"),
                    mode="attribute",
                    attribute="shade",
                    view="front",
                )
            else:
                render(client, os.path.join(tmp, f"{mode_name}_ball.png"), mode=mode_name, view="front")
            beauty_after = os.path.join(tmp, f"beauty_after_{mode_name}.png")
            render(client, beauty_after, mode="beauty", view="front")
            after = inspect(client, beauty_after)
            assert after["hash"] == before["hash"], mode_name
            leftover = client.python(
                "import blinder\n"
                "result = [mat.name for mat in blinder.data.materials if mat.name.startswith('__blinder_diag_')]\n"
            )
            assert leftover == [], leftover
        print("[PASS] restore: beauty pixels match and diagnostic materials are gone")

        matcap_a = os.path.join(tmp, "matcap_a.png")
        matcap_b = os.path.join(tmp, "matcap_b.png")
        render(client, matcap_a, mode="matcap", view="front", targets=["Ball"])
        render(client, matcap_b, mode="matcap", view="front", targets=["Ball"])
        first = inspect(client, matcap_a)
        second = inspect(client, matcap_b)
        assert first["hash"] == second["hash"]
        span_left, span_right = opaque_span(first)
        inset = 3
        rim_left = first["row"][span_left + inset]
        rim_right = first["row"][span_right - inset]
        mid = first["row"][(span_left + span_right) // 2]
        assert level_sum(mid) > level_sum(rim_left) + 4, (mid, rim_left, rim_right)
        for column in range(span_left, span_right + 1):
            mirror = first["row"][span_left + span_right - column]
            pixel = first["row"][column]
            assert all(abs(int(pixel[channel]) - int(mirror[channel])) <= 2 for channel in range(3)), (
                column,
                pixel,
                mirror,
            )
        print("[PASS] matcap: centre brighter, left/right within 2, two runs identical")

        normal_path = os.path.join(tmp, "normal.png")
        render(
            client,
            normal_path,
            mode="normal",
            view="front",
            targets=["Ball"],
            resolution=[256, 256],
        )
        normal = inspect(client, normal_path)
        expected = tuple(linear_to_display_u8(channel) for channel in (0.5, 0.5, 1.0))
        facing = normal["bbox_centre"]
        assert near(facing, expected), (facing, expected, normal["centre"])
        client.python(
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_plane_add(size=2)\n"
            "blinder.context.active_object.name = 'Flat'\n"
            "result = 'Flat'\n"
        )
        plane_path = os.path.join(tmp, "normal_plane.png")
        render(client, plane_path, mode="normal", view="top", targets=["Flat"])
        plane = inspect(client, plane_path, offset=4)
        opaque = [pixel for pixel, alpha in zip(plane["row"], plane["alpha"]) if alpha >= 250]
        assert len(opaque) >= 8, len(opaque)
        assert all(near(pixel, tuple(opaque[len(opaque) // 2]), levels=2) for pixel in opaque[2:-2])
        print("[PASS] normal: sphere centre matches n=(0,0,1); plane is uniform")

        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=1, size=2)\n"
            "obj = blinder.context.active_object\n"
            "obj.name = 'Ramp'\n"
            "mesh = obj.data\n"
            "coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)\n"
            "mesh.vertices.foreach_get('co', coords)\n"
            "xs = coords[0::3]\n"
            "span = float(xs.max() - xs.min()) or 1.0\n"
            "norm = (xs - float(xs.min())) / span\n"
            "values = np.where(norm <= 0.2, 0.0, np.where(norm >= 0.8, 1.0, (norm - 0.2) / 0.6))\n"
            "attr = mesh.attributes.new('grad', 'FLOAT', 'POINT')\n"
            "attr.data.foreach_set('value', values.astype(np.float32))\n"
            "result = {'verts': int(len(mesh.vertices)), 'min': float(values.min()), 'max': float(values.max())}\n"
        )
        ramp_path = os.path.join(tmp, "grad.png")
        ramp_result = render(
            client,
            ramp_path,
            mode="attribute",
            attribute="grad",
            attribute_range=[0, 1],
            attribute_palette="gray",
            view="top",
            targets=["Ramp"],
        )
        assert ramp_result["attribute_missing"] == []
        ramp = inspect(client, ramp_path)
        opaque_row = [pixel for pixel, alpha in zip(ramp["row"], ramp["alpha"]) if alpha >= 250]
        assert len(opaque_row) >= 16, len(opaque_row)
        edge = 2
        body = opaque_row[edge:-edge]
        luminance = [level_sum(pixel) for pixel in body]
        increasing = all(luminance[index] <= luminance[index + 1] + 2 for index in range(len(luminance) - 1))
        decreasing = all(luminance[index] >= luminance[index + 1] - 2 for index in range(len(luminance) - 1))
        assert increasing or decreasing, luminance
        inset = max(edge, len(opaque_row) // 16)
        ends = (opaque_row[inset], opaque_row[-1 - inset])
        dark, bright = (ends[0], ends[1]) if level_sum(ends[0]) < level_sum(ends[1]) else (ends[1], ends[0])
        assert near(dark, (0, 0, 0)), dark
        assert near(bright, (255, 255, 255)), bright
        print("[PASS] attribute gradient: monotone, palette ends within 2")

        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_plane_add(size=2)\n"
            "obj = blinder.context.active_object\n"
            "obj.name = 'Paint'\n"
            "mesh = obj.data\n"
            "attr = mesh.attributes.new('paint', 'FLOAT_COLOR', 'POINT')\n"
            "colors = np.tile(np.array([1.0, 0.0, 0.0, 1.0], dtype=np.float32), len(mesh.vertices))\n"
            "attr.data.foreach_set('color', colors)\n"
            "result = int(len(mesh.vertices))\n"
        )
        red_path = os.path.join(tmp, "red.png")
        render(client, red_path, mode="attribute", attribute="paint", view="top", targets=["Paint"])
        red = inspect(client, red_path)
        red_pixels = [pixel for pixel, alpha in zip(red["row"], red["alpha"]) if alpha >= 250]
        assert red_pixels and all(near(pixel, (255, 0, 0)) for pixel in red_pixels[2:-2]), red_pixels[len(red_pixels) // 2]
        print("[PASS] attribute colour: red mesh renders red")

        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_cube_add(size=1, location=(-1.2, 0, 0))\n"
            "missing = blinder.context.active_object\n"
            "missing.name = 'Missing'\n"
            "blinder.ops.mesh.primitive_cube_add(size=1, location=(1.2, 0, 0))\n"
            "present = blinder.context.active_object\n"
            "present.name = 'Present'\n"
            "attr = present.data.attributes.new('grad', 'FLOAT', 'POINT')\n"
            "attr.data.foreach_set('value', np.full(len(present.data.vertices), 0.5, dtype=np.float32))\n"
            "result = [missing.name, present.name]\n"
        )
        missing_path = os.path.join(tmp, "missing.png")
        missing_result = render(
            client,
            missing_path,
            mode="attribute",
            attribute="grad",
            view="front",
            targets=["Missing", "Present"],
        )
        assert missing_result["attribute_missing"] == ["Missing"], missing_result["attribute_missing"]
        missing_pixels = inspect(client, missing_path)
        magenta = [
            pixel
            for pixel in missing_pixels["row"]
            if pixel[0] >= 250 and pixel[1] <= 8 and pixel[2] >= 250
        ]
        assert magenta, missing_pixels["row"]
        print("[PASS] attribute missing: magenta and listed")

        client.python(
            "import numpy as np\n"
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_grid_add(x_subdivisions=2, y_subdivisions=1, size=2)\n"
            "obj = blinder.context.active_object\n"
            "obj.name = 'Faces'\n"
            "mesh = obj.data\n"
            "attr = mesh.attributes.new('face_id', 'FLOAT', 'FACE')\n"
            "values = np.linspace(0.0, 1.0, len(mesh.polygons), dtype=np.float32)\n"
            "attr.data.foreach_set('value', values)\n"
            "result = int(len(mesh.polygons))\n"
        )
        face_path = os.path.join(tmp, "faces.png")
        render(
            client,
            face_path,
            mode="attribute",
            attribute="face_id",
            attribute_range=[0, 1],
            view="top",
            targets=["Faces"],
        )
        faces = inspect(client, face_path)
        face_opaque = [pixel for pixel, alpha in zip(faces["row"], faces["alpha"]) if alpha >= 250]
        assert len(face_opaque) >= 8
        assert abs(level_sum(face_opaque[2]) - level_sum(face_opaque[-3])) > 20, (face_opaque[2], face_opaque[-3])
        print("[PASS] attribute face domain: the two faces differ")

        client.python(
            "import blinder\n"
            "for obj in list(blinder.data.objects):\n"
            "    blinder.data.objects.remove(obj, do_unlink=True)\n"
            "blinder.ops.mesh.primitive_plane_add(size=1)\n"
            "blinder.context.active_object.name = 'Only'\n"
            "mesh = blinder.context.active_object.data\n"
            "import numpy as np\n"
            "attr = mesh.attributes.new('grad', 'FLOAT', 'POINT')\n"
            "attr.data.foreach_set('value', np.zeros(len(mesh.vertices), dtype=np.float32))\n"
            "result = 'Only'\n"
        )
        unknown = client.tool_raw(
            "blinder_render_view",
            {"filepath": os.path.join(tmp, "bad.png"), "mode": "nope", "samples": 1, "inline_image": False},
        )
        assert unknown[0] is True
        unknown_text = str(unknown[1]["error"])
        for mode_name in ALL_MODES:
            assert mode_name in unknown_text, unknown_text
        bare = client.tool_raw(
            "blinder_render_view",
            {"filepath": os.path.join(tmp, "bare.png"), "mode": "attribute", "samples": 1, "inline_image": False, "targets": ["Only"]},
        )
        assert bare[0] is True and "attribute" in str(bare[1]["error"])
        nope = client.tool_raw(
            "blinder_render_view",
            {
                "filepath": os.path.join(tmp, "nope.png"),
                "mode": "attribute",
                "attribute": "nope",
                "samples": 1,
                "inline_image": False,
                "targets": ["Only"],
            },
        )
        assert nope[0] is True and "grad" in str(nope[1]["error"]), nope[1]
        rejected = client.tool_raw(
            "blinder_render_view",
            {
                "filepath": os.path.join(tmp, "clay.png"),
                "mode": "clay",
                "attribute": "grad",
                "samples": 1,
                "inline_image": False,
                "targets": ["Only"],
            },
        )
        assert rejected[0] is True and "attribute" in str(rejected[1]["error"]), rejected[1]
        print("[PASS] errors: unknown mode, missing name, unknown attribute, parameter on clay")
    finally:
        client.close()

    fixture = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "task_lamp.blinder.json")
    bogus = subprocess.run(
        [blinder_bin, "-c", "render", fixture, "-o", os.path.join(tmp, "cli.png"), "--mode", "bogus", "--json"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert bogus.returncode != 0, bogus.stdout
    bogus_text = bogus.stderr + bogus.stdout
    for mode_name in ALL_MODES:
        assert mode_name in bogus_text, bogus_text
    accepted = subprocess.run(
        [
            blinder_bin,
            "-c",
            "render",
            fixture,
            "-o",
            os.path.join(tmp, "cli_matcap.png"),
            "--mode",
            "matcap",
            "--resolution",
            "16x16",
            "--samples",
            "1",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert accepted.returncode == 0, accepted.stderr
    payload = json.loads(accepted.stdout)
    assert payload["mode"] == "matcap", payload
    print("[PASS] CLI: --mode matcap accepted, --mode bogus lists the modes")
    print("[PASS] render_modes_test")
    return 0


if __name__ == "__main__":
    sys.exit(main())

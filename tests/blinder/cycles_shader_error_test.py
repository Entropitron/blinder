#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cycles shader compile failures must not be reported as finished renders.

Usage:
    python3 tests/blinder/cycles_shader_error_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp_test import StdioJsonRpcClient  # noqa: E402


MATERIAL = "OverflowMat"
STACK_CAUSE = "out of SVM stack space"
CLOSURE_CAUSE = "Maximum number of closures exceeded"

# Keep many color values live at once. A long chain that frees each value
# stays inside the SVM stack; this graph does not. Node count alone is not
# the trigger.
_SCENE_SETUP = r'''
import blinder

MODE = {mode!r}
COUNT = {count}

blinder.ops.wm.read_factory_settings(use_empty=True)
scene = blinder.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 1
scene.render.resolution_x = 16
scene.render.resolution_y = 16

mesh = blinder.data.meshes.new("Cube")
mesh.from_pydata(
    [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
     (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
    [],
    [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
)
obj = blinder.data.objects.new("Cube", mesh)
scene.collection.objects.link(obj)
cam = blinder.data.objects.new("Cam", blinder.data.cameras.new("Cam"))
cam.location = (0.0, -4.0, 0.0)
cam.rotation_euler = (1.5708, 0.0, 0.0)
scene.collection.objects.link(cam)
scene.camera = cam

mat = blinder.data.materials.new({material!r})
mat.use_nodes = True
tree = mat.node_tree
tree.nodes.clear()
out_node = tree.nodes.new("ShaderNodeOutputMaterial")
bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
tree.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

if MODE == "stack":
    noises = []
    for i in range(COUNT):
        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 1.0 + i * 0.01
        noises.append(noise)
    level = noises[0].outputs["Color"]
    for noise in noises[1:]:
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 1.0
        tree.links.new(level, mix.inputs["A"])
        tree.links.new(noise.outputs["Color"], mix.inputs["B"])
        level = mix.outputs["Result"]
    acc = noises[0].outputs["Color"]
    for noise in noises[1:]:
        add = tree.nodes.new("ShaderNodeMix")
        add.data_type = "RGBA"
        add.blend_type = "ADD"
        add.inputs["Factor"].default_value = 1.0
        tree.links.new(acc, add.inputs["A"])
        tree.links.new(noise.outputs["Color"], add.inputs["B"])
        acc = add.outputs["Result"]
    tree.links.new(level, bsdf.inputs["Base Color"])
    tree.links.new(acc, bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 0.1
    light = blinder.data.objects.new("Light", blinder.data.lights.new("Light", "POINT"))
    light.location = (2.0, -2.0, 2.0)
    scene.collection.objects.link(light)
elif MODE == "closures":
    current = None
    for i in range(COUNT):
        diffuse = tree.nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (0.2, 0.4, 0.8, 1.0)
        if current is None:
            current = diffuse.outputs["BSDF"]
        else:
            mix = tree.nodes.new("ShaderNodeMixShader")
            mix.inputs["Fac"].default_value = 0.5
            tree.links.new(current, mix.inputs[1])
            tree.links.new(diffuse.outputs["BSDF"], mix.inputs[2])
            current = mix.outputs["Shader"]
    tree.links.new(current, out_node.inputs["Surface"])
    light = blinder.data.objects.new("Light", blinder.data.lights.new("Light", "POINT"))
    light.location = (2.0, -2.0, 2.0)
    scene.collection.objects.link(light)
elif MODE == "black":
    bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
elif MODE == "good":
    bsdf.inputs["Base Color"].default_value = (0.8, 0.2, 0.1, 1.0)
    light = blinder.data.objects.new("Light", blinder.data.lights.new("Light", "POINT"))
    light.location = (2.0, -2.0, 2.0)
    scene.collection.objects.link(light)
else:
    raise RuntimeError("unknown mode " + MODE)

obj.data.materials.append(mat)
print("ready", MODE, len(tree.nodes))
'''


def _initialize(client: StdioJsonRpcClient) -> None:
    init = client.call(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "blinder-cycles-shader-error-test", "version": "1.0"},
        },
    )
    assert "result" in init, init
    client.notify("notifications/initialized")


def _tool_payload(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content") or []
    text = ""
    if content and isinstance(content[0], dict):
        text = str(content[0].get("text") or "")
    if not text:
        return {"raw": result}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"text": text, "raw": result}
    if isinstance(parsed, dict):
        return parsed
    return {"value": parsed}


def _call(client: StdioJsonRpcClient, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    result = client.call_tool(name, arguments)
    payload = _tool_payload(result)
    blob = json.dumps(result)
    failed = bool(result.get("isError"))
    return failed, payload, blob


def _setup(client: StdioJsonRpcClient, mode: str, count: int = 90) -> None:
    code = _SCENE_SETUP.format(mode=mode, count=count, material=MATERIAL)
    failed, payload, blob = _call(client, "blinder_run_python", {"code": code, "timeout_s": 60})
    assert not failed, blob
    assert "ready" in json.dumps(payload), payload


def _assert_shader_error(blob: str, label: str) -> None:
    assert STACK_CAUSE in blob, f"{label} did not name the SVM stack failure: {blob}"
    assert MATERIAL in blob, f"{label} did not name the material: {blob}"
    assert '"filepath"' not in blob or "failed" in blob.lower() or "error" in blob.lower(), blob


def test_mcp_paths(blinder_bin: str, tmp: str) -> None:
    client = StdioJsonRpcClient(blinder_bin, "mcp")
    start = time.monotonic()
    try:
        _initialize(client)

        _setup(client, "stack")
        still = os.path.join(tmp, "stack.png")
        failed, payload, blob = _call(
            client,
            "blinder_render_view",
            {
                "filepath": still,
                "resolution": [16, 16],
                "samples": 1,
                "device": "CPU",
                "inline_image": False,
            },
        )
        assert failed, f"stack overflow render reported success: {blob}"
        _assert_shader_error(blob, "render_view")
        assert payload.get("filepath") in (None, ""), payload

        _setup(client, "stack")
        movie = os.path.join(tmp, "stack.mp4")
        failed, payload, blob = _call(
            client,
            "blinder_render_video",
            {
                "filepath": movie,
                "frames": 2,
                "resolution": [16, 16],
                "samples": 1,
                "device": "CPU",
            },
        )
        assert failed, f"stack overflow movie reported success: {blob}"
        _assert_shader_error(blob, "render_video")

        _setup(client, "stack")
        pipe_out = os.path.join(tmp, "stack_pipe.png")
        failed, payload, blob = _call(
            client,
            "blinder_run_pipeline",
            {
                "use_cache": False,
                "save_checkpoints": False,
                "steps": [
                    {
                        "id": "render",
                        "tool": "blinder_render_view",
                        "arguments": {
                            "filepath": pipe_out,
                            "resolution": [16, 16],
                            "samples": 1,
                            "device": "CPU",
                            "inline_image": False,
                        },
                    }
                ],
            },
        )
        pipeline_failed = failed or payload.get("ok") is False
        assert pipeline_failed, f"stack overflow pipeline reported success: {blob}"
        _assert_shader_error(blob, "pipeline")

        _setup(client, "black")
        black = os.path.join(tmp, "black.png")
        failed, payload, blob = _call(
            client,
            "blinder_render_view",
            {
                "filepath": black,
                "resolution": [16, 16],
                "samples": 1,
                "device": "CPU",
                "auto_light": False,
                "inline_image": False,
            },
        )
        assert not failed, f"valid black scene failed: {blob}"
        assert os.path.isfile(black), black

        _setup(client, "closures", count=80)
        closure = os.path.join(tmp, "closures.png")
        failed, payload, blob = _call(
            client,
            "blinder_render_view",
            {
                "filepath": closure,
                "resolution": [16, 16],
                "samples": 1,
                "device": "CPU",
                "inline_image": False,
            },
        )
        assert not failed, f"closure overflow should still render: {blob}"
        assert os.path.isfile(closure), closure
        assert CLOSURE_CAUSE in blob, f"closure render omitted the warning: {blob}"
        assert MATERIAL in blob, f"closure warning omitted the material name: {blob}"

        _setup(client, "good")
        good = os.path.join(tmp, "good.png")
        failed, payload, blob = _call(
            client,
            "blinder_render_view",
            {
                "filepath": good,
                "resolution": [16, 16],
                "samples": 1,
                "device": "CPU",
                "inline_image": False,
            },
        )
        assert not failed, f"good render after a shader failure failed: {blob}"
        assert STACK_CAUSE not in blob, f"stale SVM error on a good render: {blob}"
        assert os.path.isfile(good), good
        print(f"[PASS] test_mcp_paths ({time.monotonic() - start:.3f}s)")
    finally:
        client.force_close()


def test_background_script_exits_nonzero(blinder_bin: str, tmp: str) -> None:
    script = os.path.join(tmp, "stack_render.py")
    still = os.path.join(tmp, "background.png")
    setup = _SCENE_SETUP.format(mode="stack", count=90, material=MATERIAL)
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(setup)
        handle.write("\nfrom blinder.render import render_view\n")
        handle.write(
            "render_view(%r, resolution=(16, 16), samples=1, device='CPU')\n" % still
        )
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "--background", "--python", script],
        capture_output=True,
        text=True,
        timeout=180,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"background stack render exited 0:\n{combined}"
    assert STACK_CAUSE in combined, combined
    assert MATERIAL in combined, combined
    print(f"[PASS] test_background_script_exits_nonzero ({time.monotonic() - start:.3f}s)")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: cycles_shader_error_test.py /path/to/blinder")
    blinder_bin = sys.argv[1]
    tmp = tempfile.mkdtemp(prefix="blinder_shader_error_")
    test_mcp_paths(blinder_bin, tmp)
    test_background_script_exits_nonzero(blinder_bin, tmp)


if __name__ == "__main__":
    main()

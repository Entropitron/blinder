#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene IR diff and visual QA coverage for blinder_diff_scene and blinder_visual_qa.

Usage:
    python3 tests/blinder/scene_diff_visual_qa_test.py /path/to/blinder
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


MARKER = "BLINDER_SCENE_DIFF_VISUAL_QA_JSON:"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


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
        response = json.loads(line)
        assert response.get("id") == self._id, response
        return response

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in response, response
        result = response["result"]
        assert result.get("isError") is False, f"Tool {name} failed: {result}"
        return json.loads(result["content"][0]["text"])

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)

    def force_close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_scene_diff_qa_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_SCENE_AND_IMAGE_SCRIPT = r'''
import json
import os
import tempfile

import blinder
import numpy as np

from blinder.scene_diff import diff_scene
from blinder.scene_ir import compile_scene_ir, extract_scene_ir, patch_scene_ir, save_scene_ir
from blinder.visual_qa import visual_qa

MARKER = "BLINDER_SCENE_DIFF_VISUAL_QA_JSON:"
workdir = tempfile.mkdtemp(prefix="blinder_diff_qa_inner_")

before_path = os.path.join(workdir, "before.blinder.json")
after_path = os.path.join(workdir, "after.blinder.json")
ref_path = os.path.join(workdir, "reference.png")
same_path = os.path.join(workdir, "same.png")
shifted_path = os.path.join(workdir, "shifted.png")
small_path = os.path.join(workdir, "small.png")
heat_path = os.path.join(workdir, "diff.png")

spec = {
    "schema_version": "1.0",
    "name": "DiffStudio",
    "units": "meters",
    "materials": {
        "Clay": {"pbr": {"base_color": [0.7, 0.7, 0.72, 1.0], "metallic": 0.0, "roughness": 0.45}},
        "Accent": {"pbr": {"base_color": [0.8, 0.2, 0.15, 1.0], "metallic": 0.1, "roughness": 0.3}},
    },
    "objects": [
        {
            "name": "Hero",
            "kind": "cube",
            "params": {"size": 1.0},
            "location": [0.0, 0.0, 0.5],
            "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "material": "Clay",
        },
        {
            "name": "Prop",
            "kind": "uv_sphere",
            "params": {"radius": 0.25, "segments": 12, "rings": 8},
            "location": [1.5, 0.0, 0.25],
            "material": "Accent",
        },
        {
            "name": "Cam",
            "kind": "camera",
            "params": {"lens": 50.0, "clip_start": 0.1, "clip_end": 100.0},
            "location": [4.0, -4.0, 3.0],
            "rotation": [1.1, 0.0, 0.8],
        },
        {
            "name": "Key",
            "kind": "light",
            "params": {"light_type": "SUN", "energy": 3.0, "color": [1.0, 1.0, 1.0]},
            "location": [2.0, -2.0, 5.0],
        },
    ],
}

compile_scene_ir(spec, clear=True)
save_scene_ir(before_path)
live_before = extract_scene_ir()
hero_location_before = list(blinder.data.objects["Hero"].location)

identical_files = diff_scene(before_path=before_path, after_path=before_path)
identical_live = diff_scene(before_path=before_path)
identical_inline = diff_scene(before=live_before, after=extract_scene_ir())

hero_location_after_identical = list(blinder.data.objects["Hero"].location)

hero = blinder.data.objects["Hero"]
hero.location = (0.4, -0.2, 0.5)
prop = blinder.data.objects["Prop"]
blinder.data.objects.remove(prop, do_unlink=True)
mesh = blinder.data.meshes.new("AddedMesh")
added = blinder.data.objects.new("Added", mesh)
blinder.context.scene.collection.objects.link(added)
added.location = (-1.0, 0.5, 0.2)
patch_scene_ir(
    None,
    {
        "upsert_materials": {
            "Clay": {"pbr": {"base_color": [0.2, 0.55, 0.9, 1.0], "metallic": 0.0, "roughness": 0.2}},
        },
        "upsert_objects": [
            {"name": "Hero", "location": [0.4, -0.2, 0.5]},
        ],
        "remove_objects": ["Prop"],
    },
    save=False,
    recompile=True,
    clear=True,
)

save_scene_ir(after_path)
live_after = extract_scene_ir()

modified_files = diff_scene(before_path=before_path, after_path=after_path)
modified_live = diff_scene(before_path=before_path)
modified_inline = diff_scene(before=live_before, after=live_after)

hero_location_after_diff = list(blinder.data.objects["Hero"].location)


def write_plate(path, width, height, rgba):
    image = blinder.data.images.new(os.path.basename(path), width=width, height=height, alpha=True)
    try:
        image.colorspace_settings.name = "Non-Color"
        stored = np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0), dtype=np.float32)
        image.pixels.foreach_set(stored.ravel())
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def make_subject(width, height, *, shift=(0, 0), color=(0.85, 0.18, 0.12, 1.0)):
    plate = np.zeros((height, width, 4), dtype=np.float32)
    plate[:, :, 3] = 1.0
    x0 = width // 4 + int(shift[0])
    y0 = height // 4 + int(shift[1])
    x1 = min(width, x0 + width // 2)
    y1 = min(height, y0 + height // 2)
    x0 = max(0, x0)
    y0 = max(0, y0)
    plate[y0:y1, x0:x1, :] = color
    return plate

write_plate(ref_path, 64, 64, make_subject(64, 64))
write_plate(same_path, 64, 64, make_subject(64, 64))
write_plate(shifted_path, 64, 64, make_subject(64, 64, shift=(10, 8), color=(0.12, 0.25, 0.9, 1.0)))
write_plate(small_path, 32, 32, make_subject(32, 32))

identical_qa = visual_qa(ref_path, same_path)
shifted_qa = visual_qa(
    ref_path,
    shifted_path,
    thresholds={
        "min_ssim": 0.95,
        "min_edge_alignment": 0.95,
        "min_silhouette_iou": 0.90,
        "max_color_distance": 0.05,
    },
    diff_output_path=heat_path,
)
resized_qa = visual_qa(ref_path, small_path)

print(MARKER + json.dumps({
    "ok": True,
    "identical_files": identical_files,
    "identical_live": identical_live,
    "identical_inline": identical_inline,
    "modified_files": modified_files,
    "modified_live": modified_live,
    "modified_inline": modified_inline,
    "hero_location_before": hero_location_before,
    "hero_location_after_identical": hero_location_after_identical,
    "hero_location_after_diff": hero_location_after_diff,
    "identical_qa": identical_qa,
    "shifted_qa": shifted_qa,
    "resized_qa": resized_qa,
    "heat_exists": os.path.isfile(heat_path),
    "heat_size": os.path.getsize(heat_path) if os.path.isfile(heat_path) else 0,
    "paths": {
        "before": before_path,
        "after": after_path,
        "reference": ref_path,
        "same": same_path,
        "shifted": shifted_path,
        "small": small_path,
        "heat": heat_path,
        "workdir": workdir,
    },
}))
'''


def _assert_identical(report: dict[str, Any], label: str) -> None:
    summary = report["summary"]
    assert summary["identical"] is True, f"{label} expected identical, got {summary}"
    assert summary["total_changes"] == 0, f"{label} expected 0 changes, got {summary}"
    for section in ("objects", "materials", "cameras", "lights", "constraints", "exports", "solids"):
        assert section in report, f"{label} missing {section}"
        assert report[section]["added"] == []
        assert report[section]["removed"] == []
        assert report[section]["modified"] == []


def _assert_modified(report: dict[str, Any], label: str) -> None:
    summary = report["summary"]
    assert summary["identical"] is False, f"{label} expected differences, got {summary}"
    assert summary["total_changes"] > 0, f"{label} expected changes, got {summary}"
    object_names_added = {item["name"] for item in report["objects"]["added"]}
    object_names_removed = {item["name"] for item in report["objects"]["removed"]}
    modified_objects = {item["name"]: item["changes"] for item in report["objects"]["modified"]}
    assert "Added" in object_names_added, f"{label} missing added object: {report['objects']}"
    assert "Prop" in object_names_removed, f"{label} missing removed object: {report['objects']}"
    assert "Hero" in modified_objects, f"{label} missing moved Hero: {report['objects']}"
    location = modified_objects["Hero"].get("location")
    assert location is not None, f"{label} Hero location delta missing: {modified_objects['Hero']}"
    assert location["distance"] > 0.1, location
    material_modified = {item["name"]: item["changes"] for item in report["materials"]["modified"]}
    assert "Clay" in material_modified, f"{label} missing Clay material edit: {report['materials']}"


def test_python_api(blinder_bin: str) -> dict[str, Any]:
    start = time.monotonic()
    report = launch_script(blinder_bin, _SCENE_AND_IMAGE_SCRIPT)
    assert report["ok"] is True
    _assert_identical(report["identical_files"], "identical files")
    _assert_identical(report["identical_live"], "identical live")
    _assert_identical(report["identical_inline"], "identical inline")
    _assert_modified(report["modified_files"], "modified files")
    _assert_modified(report["modified_live"], "modified live")
    _assert_modified(report["modified_inline"], "modified inline")
    assert report["hero_location_before"] == report["hero_location_after_identical"]
    assert report["identical_live"]["sources"]["after"]["kind"] == "live_scene"

    identical_qa = report["identical_qa"]
    assert identical_qa["ssim"] > 0.99, identical_qa
    assert identical_qa["silhouette_iou"] > 0.99, identical_qa
    assert identical_qa["edge_alignment"] > 0.99, identical_qa
    assert identical_qa["color_distance"] < 0.01, identical_qa
    assert identical_qa["passed"] is True

    shifted_qa = report["shifted_qa"]
    assert shifted_qa["ssim"] < identical_qa["ssim"], shifted_qa
    assert shifted_qa["silhouette_iou"] < identical_qa["silhouette_iou"], shifted_qa
    assert shifted_qa["edge_alignment"] < identical_qa["edge_alignment"], shifted_qa
    assert shifted_qa["color_distance"] > identical_qa["color_distance"], shifted_qa
    assert shifted_qa["passed"] is False, shifted_qa
    assert shifted_qa["issues"], shifted_qa
    assert any("silhouette IoU" in issue or "SSIM" in issue or "color distance" in issue for issue in shifted_qa["issues"])
    assert report["heat_exists"] is True
    assert report["heat_size"] > 32

    resized_qa = report["resized_qa"]
    assert resized_qa["render"]["resampled"] is True, resized_qa
    assert resized_qa["reference"]["width"] == 64 and resized_qa["render"]["width"] == 64, resized_qa
    assert resized_qa["ssim"] > 0.90, resized_qa
    assert resized_qa["silhouette_iou"] > 0.85, resized_qa
    assert resized_qa["edge_alignment"] > 0.90, resized_qa

    print(
        f"[PASS] test_python_api ({time.monotonic() - start:.3f}s): "
        f"identical ssim={identical_qa['ssim']:.4f}, shifted passed={shifted_qa['passed']}"
    )
    return report


def test_mcp_end_to_end(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_diff_qa_mcp_")
    client = McpClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-scene-diff-visual-qa", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
        assert "blinder_diff_scene" in names
        assert "blinder_visual_qa" in names

        before_path = os.path.join(tmp, "before.blinder.json")
        after_path = os.path.join(tmp, "after.blinder.json")
        ref_path = os.path.join(tmp, "reference.png")
        render_path = os.path.join(tmp, "render.png")
        heat_path = os.path.join(tmp, "heatmap.png")

        spec = {
            "schema_version": "1.0",
            "name": "McpDiff",
            "materials": {
                "Clay": {"pbr": {"base_color": [0.6, 0.6, 0.6, 1.0], "metallic": 0.0, "roughness": 0.4}},
            },
            "objects": [
                {
                    "name": "Block",
                    "kind": "cube",
                    "params": {"size": 1.0},
                    "location": [0.0, 0.0, 0.5],
                    "material": "Clay",
                }
            ],
        }
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        client.tool("blinder_save_scene", {"filepath": before_path})

        identical = client.tool("blinder_diff_scene", {"before_path": before_path})
        _assert_identical(identical, "mcp identical live")

        client.tool(
            "blinder_patch_scene",
            {
                "patch": {
                    "upsert_objects": [{"name": "Block", "location": [0.75, 0.0, 0.5]}],
                    "upsert_materials": {
                        "Clay": {
                            "pbr": {
                                "base_color": [0.1, 0.8, 0.2, 1.0],
                                "metallic": 0.0,
                                "roughness": 0.4,
                            }
                        }
                    },
                },
                "save": False,
            },
        )
        client.tool("blinder_save_scene", {"filepath": after_path})
        modified = client.tool(
            "blinder_diff_scene",
            {"before_path": before_path, "after_path": after_path},
        )
        assert modified["summary"]["identical"] is False, modified
        hero = next(item for item in modified["objects"]["modified"] if item["name"] == "Block")
        assert hero["changes"]["location"]["distance"] > 0.5, hero

        inline = client.tool(
            "blinder_diff_scene",
            {
                "before": spec,
                "after": {
                    **spec,
                    "objects": [
                        {
                            "name": "Block",
                            "kind": "cube",
                            "params": {"size": 1.0},
                            "location": [1.0, 0.0, 0.5],
                            "material": "Clay",
                        }
                    ],
                },
            },
        )
        assert inline["summary"]["identical"] is False, inline

        write_images = (
            "import os\n"
            "import blinder\n"
            "import numpy as np\n"
            f"ref_path = {ref_path!r}\n"
            f"render_path = {render_path!r}\n"
            "def write_plate(path, color):\n"
            "    width = 48\n"
            "    height = 48\n"
            "    plate = np.zeros((height, width, 4), dtype=np.float32)\n"
            "    plate[:, :, 3] = 1.0\n"
            "    plate[12:36, 12:36, :] = color\n"
            "    image = blinder.data.images.new(os.path.basename(path), width=width, height=height, alpha=True)\n"
            "    try:\n"
            "        image.colorspace_settings.name = 'Non-Color'\n"
            "        stored = np.ascontiguousarray(plate[::-1], dtype=np.float32)\n"
            "        image.pixels.foreach_set(stored.ravel())\n"
            "        image.filepath_raw = path\n"
            "        image.file_format = 'PNG'\n"
            "        image.save()\n"
            "    finally:\n"
            "        blinder.data.images.remove(image)\n"
            "write_plate(ref_path, (0.9, 0.2, 0.1, 1.0))\n"
            "write_plate(render_path, (0.9, 0.2, 0.1, 1.0))\n"
            "result = {'ref': ref_path, 'render': render_path}\n"
        )
        client.tool("blinder_run_python", {"code": write_images})
        qa = client.tool(
            "blinder_visual_qa",
            {
                "reference_path": ref_path,
                "render_path": render_path,
                "diff_output_path": heat_path,
            },
        )
        assert qa["ssim"] > 0.99, qa
        assert qa["silhouette_iou"] > 0.99, qa
        assert qa["passed"] is True, qa
        assert os.path.isfile(heat_path), heat_path
        with open(heat_path, "rb") as handle:
            assert handle.read(8) == PNG_SIGNATURE

        print(
            f"[PASS] test_mcp_end_to_end ({time.monotonic() - start:.3f}s): "
            f"diff changes={modified['summary']['total_changes']}, ssim={qa['ssim']:.4f}"
        )
    finally:
        client.force_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Scene IR diff and visual QA tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    test_python_api(args.blinder_bin)
    test_mcp_end_to_end(args.blinder_bin)
    print("All scene diff and visual QA tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

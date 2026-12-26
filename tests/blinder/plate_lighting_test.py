#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synthetic-plate checks for blinder_match_plate_lighting.

System Python can run these checks when numpy is installed. The Linux suite
uses ``/usr/bin/python3``, which has no numpy, and passes the Blinder binary
as the last argument. In that case the test re-enters Blinder's Python.

Usage:
    python3 tests/blinder/plate_lighting_test.py
    python3 tests/blinder/plate_lighting_test.py /path/to/blinder
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
np = None
MODULE_PATH = ROOT / "scripts" / "modules" / "blinder" / "plate_lighting.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("blinder_plate_lighting", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_png(path: Path, rgb: np.ndarray) -> None:
    height, width = rgb.shape[:2]
    raw = bytearray()
    pixels = np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8)
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y].reshape(-1).tobytes())

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    )


def _plate_with_blob(path: Path, *, u: float, v: float, size: int = 64) -> None:
    rgb = np.full((size, size, 3), 0.12, dtype=np.float64)
    yy, xx = np.mgrid[0:size, 0:size]
    blob = np.exp(-((xx - u) ** 2 + (yy - v) ** 2) / (2.0 * 3.2 ** 2))
    rgb += blob[:, :, None] * np.array([0.95, 0.82, 0.55], dtype=np.float64)
    _write_png(path, np.clip(rgb, 0.0, 1.0))


def _current_blinder_can_apply(binary: str) -> bool:
    probe = (
        "import json\n"
        "from blinder.plate_lighting import match_plate_lighting\n"
        "from blinder.ops_registry.lookdev_video import TOOLS\n"
        "print('PLATE_LIGHTING_PROBE:' + json.dumps({"
        "'ok': callable(match_plate_lighting), "
        "'registered': 'blinder_match_plate_lighting' in TOOLS}))\n"
    )
    try:
        proc = subprocess.run(
            [binary, "--python-expr", probe],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and "PLATE_LIGHTING_PROBE:" in proc.stdout and '"registered": true' in proc.stdout.replace("True", "true")


def _apply_with_blinder(binary: str, plate: Path, output_dir: Path) -> dict:
    script = f"""
import json
from blinder.plate_lighting import match_plate_lighting
import blinder
result = match_plate_lighting({str(plate)!r}, {str(output_dir)!r}, apply=True)
world = blinder.context.scene.world
preset = None if world is None else world.get("blinder_lighting_preset")
print("PLATE_LIGHTING_APPLY:" + json.dumps({{
    "result": result,
    "world_name": None if world is None else world.name,
    "preset": preset,
    "hdri_nodes": 0 if world is None or world.node_tree is None else sum(
        1 for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT"
    ),
}}))
"""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        script_path = handle.name
    try:
        proc = subprocess.run(
            [binary, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=120,
        )
    finally:
        os.unlink(script_path)
    if proc.returncode != 0:
        raise AssertionError(f"apply failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    for line in proc.stdout.splitlines():
        if line.startswith("PLATE_LIGHTING_APPLY:"):
            return json.loads(line[len("PLATE_LIGHTING_APPLY:") :])
    raise AssertionError(f"apply marker missing:\n{proc.stdout}\n{proc.stderr}")


def _numpy_available() -> bool:
    try:
        import numpy  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


def _inside_blinder() -> bool:
    try:
        import blinder
    except ModuleNotFoundError:
        return False
    return hasattr(blinder, "data")


def _binary_arg() -> str:
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        return sys.argv[1]
    env = os.environ.get("BLINDER_BIN", "")
    if env and os.path.isfile(env):
        return env
    return ""


def _run_under_blinder(binary: str) -> int:
    env = os.environ.copy()
    env["BLINDER_BIN"] = binary
    proc = subprocess.run(
        [binary, "--background", "--python", str(Path(__file__).resolve())],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )
    if proc.stdout:
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    if proc.returncode != 0 or "[PASS] plate lighting estimate:" not in proc.stdout:
        if proc.stderr:
            print(proc.stderr, file=sys.stderr, end="" if proc.stderr.endswith("\n") else "\n")
        raise AssertionError(
            f"Blinder re-entry failed ({proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return 0


def main() -> int:
    global np
    if not _inside_blinder():
        binary = _binary_arg()
        if not _numpy_available():
            if binary:
                return _run_under_blinder(binary)
            print(
                "plate_lighting_test needs numpy or a Blinder binary",
                file=sys.stderr,
            )
            return 1
    import numpy as numpy_module

    np = numpy_module
    module = _load_module()
    binary = _binary_arg()

    with tempfile.TemporaryDirectory(prefix="blinder_plate_lighting_") as tmp:
        root = Path(tmp)
        left = root / "left.png"
        right = root / "right.png"
        _plate_with_blob(left, u=12.0, v=28.0)
        _plate_with_blob(right, u=52.0, v=28.0)

        left_est = module.estimate_plate_lighting(module._load_plate_rgb(str(left)))
        right_est = module.estimate_plate_lighting(module._load_plate_rgb(str(right)))
        assert left_est["bright_pixel"][0] < 24.0, left_est
        assert right_est["bright_pixel"][0] > 40.0, right_est
        # Default camera looks along +Y, image right is +X. HDRI yaw is
        # atan2(-dir.y, dir.x), so a right-hand blob has a larger yaw.
        assert left_est["rotation_deg"] < right_est["rotation_deg"], (left_est, right_est)
        assert abs(left_est["rotation_deg"] - right_est["rotation_deg"]) > 15.0
        assert left_est["color"][0] > left_est["color"][2]
        assert left_est["strength"] > 0.15

        # A blob that moves across the plate must move yaw with it.
        yaws = []
        for u in (10.0, 32.0, 54.0):
            plate = root / f"sweep_{int(u)}.png"
            _plate_with_blob(plate, u=u, v=32.0)
            estimate = module.estimate_plate_lighting(module._load_plate_rgb(str(plate)))
            yaws.append(estimate["rotation_deg"])
        assert yaws[0] < yaws[1] < yaws[2], yaws

        out = root / "out"
        matched = module.match_plate_lighting(str(left), str(out), apply=False)
        assert matched["applied"] is False
        assert matched["inverse_rendering"] is False
        assert matched["method"] == "brightest_region"
        assert os.path.isfile(matched["generated_hdri"])
        assert matched["generated_hdri"].endswith(".hdr")
        header = Path(matched["generated_hdri"]).read_bytes()[:10]
        assert header.startswith(b"#?RADIANCE")
        assert matched["world"] is None
        report = json.loads(Path(matched["files"]["report"]).read_text(encoding="utf-8"))
        assert report["rotation_deg"] == matched["rotation_deg"]

        # Landmark calibration uses the same world/pixel arrays as blinder_calibrate_camera.
        world = []
        pixels = []
        for x in (-1.0, 1.0):
            for y in (-1.0, 1.0):
                for z in (-1.0, 1.0):
                    world.append([x, y, z])
                    pixels.append([32.0 + x * 18.0 / (z + 4.0), 32.0 - y * 18.0 / (z + 4.0)])
        calibrated = module.match_plate_lighting(
            str(right),
            str(root / "calibrated"),
            world=world,
            pixels=pixels,
            apply=False,
        )
        assert calibrated["used_calibration"] is True
        assert math.isfinite(calibrated["rotation_deg"])

        if (not _inside_blinder()) and binary and os.path.isfile(binary):
            cam_script = root / "camera_bind.py"
            cam_script.write_text(
                "import json, sys\n"
                f"sys.path.insert(0, {str(ROOT / 'scripts' / 'modules')!r})\n"
                "from blinder.plate_lighting import match_plate_lighting, mark_shadow_catcher\n"
                "import blinder\n"
                "cam_data = blinder.data.cameras.new('PlateCam')\n"
                "cam = blinder.data.objects.new('PlateCam', cam_data)\n"
                "blinder.context.scene.collection.objects.link(cam)\n"
                "cam.location = (0.0, -4.0, 1.5)\n"
                "cam.rotation_euler = (1.2, 0.0, 0.0)\n"
                "blinder.context.scene.camera = cam\n"
                f"bound = match_plate_lighting({str(left)!r}, {str(root / 'scene_cam')!r}, apply=False)\n"
                "ground = blinder.data.meshes.new('Ground')\n"
                "ground.from_pydata([(-2,-2,0),(2,-2,0),(2,2,0),(-2,2,0)], [], [(0,1,2,3)])\n"
                "obj = blinder.data.objects.new('Ground', ground)\n"
                "blinder.context.scene.collection.objects.link(obj)\n"
                "catcher = mark_shadow_catcher('Ground')\n"
                "print('PLATE_CAMERA:' + json.dumps({'bound': bound, 'catcher': catcher}))\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [binary, "--python", str(cam_script)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0 or "PLATE_CAMERA:" not in proc.stdout:
                raise AssertionError(f"scene camera bind failed:\n{proc.stdout}\n{proc.stderr}")
            payload = json.loads(proc.stdout.split("PLATE_CAMERA:", 1)[1].splitlines()[0])
            assert payload["bound"]["used_calibration"] is True, payload
            assert payload["bound"]["calibration_source"] == "scene_camera", payload
            assert payload["catcher"]["is_shadow_catcher"] is True, payload
            print("[PASS] scene camera bind and shadow catcher")
        elif _inside_blinder():
            import blinder

            cam_data = blinder.data.cameras.new("PlateCam")
            cam = blinder.data.objects.new("PlateCam", cam_data)
            blinder.context.scene.collection.objects.link(cam)
            cam.location = (0.0, -4.0, 1.5)
            cam.rotation_euler = (1.2, 0.0, 0.0)
            blinder.context.scene.camera = cam
            bound = module.match_plate_lighting(str(left), str(root / "scene_cam"), apply=False)
            assert bound["used_calibration"] is True, bound
            assert bound["calibration_source"] == "scene_camera", bound
            assert bound["scene_camera"] == "PlateCam", bound
            ground = blinder.data.meshes.new("Ground")
            ground.from_pydata(
                [(-2.0, -2.0, 0.0), (2.0, -2.0, 0.0), (2.0, 2.0, 0.0), (-2.0, 2.0, 0.0)],
                [],
                [(0, 1, 2, 3)],
            )
            ground_obj = blinder.data.objects.new("Ground", ground)
            blinder.context.scene.collection.objects.link(ground_obj)
            catcher = module.mark_shadow_catcher("Ground")
            assert catcher["is_shadow_catcher"] is True, catcher
            plated = module.match_plate_lighting(
                str(left),
                str(root / "catcher"),
                apply=False,
                shadow_catcher="Ground",
            )
            assert plated["shadow_catcher"]["is_shadow_catcher"] is True, plated
            print("[PASS] scene camera bind and shadow catcher")

        applied = False
        if binary and os.path.isfile(binary) and _current_blinder_can_apply(binary):
            apply_dir = root / "applied"
            payload = _apply_with_blinder(binary, left, apply_dir)
            result = payload["result"]
            assert result["applied"] is True, result
            assert result["lighting"]["preset"] == "hdri_environment", result
            assert result["world"]["preset"] == "hdri_environment", result
            assert payload["preset"] == "hdri_environment", payload
            assert payload["hdri_nodes"] >= 1, payload
            assert os.path.isfile(result["hdri_path"])
            applied = True
            print("[PASS] apply used hdri_environment world path")
        else:
            print("[SKIP] apply step was not run: no current Blinder binary with this tool")

        print(
            "[PASS] plate lighting estimate: "
            f"left_yaw={left_est['rotation_deg']} right_yaw={right_est['rotation_deg']} "
            f"applied={applied}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opt-in GNM prediction check. Skips unless /etc/blinder/gnm_predict.json exists.

The default CI suite runs this file and expects a skip. A SteamBox run needs
the prediction venv, local shape weights, and a portrait plus a short clip
named by the config keys ``live_image`` and ``live_video``.

    python3 tests/blinder/gnm_predict_live_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = Path("/etc/blinder/gnm_predict.json")
ADAPTER = Path(__file__).resolve().parents[2] / "scripts/blinder_agent_kit/providers/gnm_predict.py"
VRAM_LIMIT_MIB = 10 * 1024


def main() -> int:
    if not CONFIG.is_file():
        print("gnm_predict_live_test: skipped (no /etc/blinder/gnm_predict.json)")
        return 0
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    image = Path(str(config.get("live_image") or ""))
    video = Path(str(config.get("live_video") or ""))
    if not image.is_file():
        raise SystemExit("gnm_predict_live_test: config live_image is not a file")
    work = Path(tempfile.mkdtemp(prefix="blinder_gnm_live_"))
    request = {
        "version": 1,
        "provider": "gnm_predict",
        "provider_version": "1.0.0",
        "task": "fit_image",
        "parameters": {"import_to_scene": False, "run_fitter": True, "map_openxr": True},
        "inputs": [{"path": str(image.resolve()), "sha256": "0" * 64}],
    }
    (work / "request.json").write_text(json.dumps(request), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ADAPTER), "--config", str(CONFIG)],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    if proc.returncode != 0:
        raise SystemExit(f"live fit failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    summary = json.loads((work / "fit_summary.json").read_text(encoding="utf-8"))
    peak = summary.get("peak_vram_mib")
    if peak is not None and float(peak) > VRAM_LIMIT_MIB:
        raise SystemExit(f"peak VRAM {peak} MiB exceeds {VRAM_LIMIT_MIB} MiB")
    error = summary.get("mean_reprojection_px")
    if error is not None and float(error) > 25.0:
        raise SystemExit(f"mean reprojection error {error} px is above 25")
    if video.is_file():
        video_dir = work / "video"
        video_dir.mkdir()
        request["task"] = "fit_video"
        request["inputs"] = [{"path": str(video.resolve()), "sha256": "0" * 64}]
        request["parameters"] = {"import_to_scene": False, "max_frames": 8, "max_chunk_frames": 8}
        (video_dir / "request.json").write_text(json.dumps(request), encoding="utf-8")
        video_proc = subprocess.run(
            [sys.executable, str(ADAPTER), "--config", str(CONFIG)],
            cwd=video_dir,
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if video_proc.returncode != 0:
            raise SystemExit(f"live video fit failed ({video_proc.returncode}):\n{video_proc.stderr}")
    if binary:
        _scene_check(binary, work, image)
    print(
        "gnm_predict_live_test: "
        f"peak_vram_mib={peak} mean_reprojection_px={error} frames={summary.get('frames')}"
    )
    return 0


def _scene_check(binary: str, work: Path, image: Path) -> None:
    """Build the fitted head, project the portrait, and render a contact sheet."""
    script = work / "scene.py"
    sheet = work / "sheet.png"
    bake = work / "bake"
    script.write_text(
        "\n".join([
            "import json",
            "from pathlib import Path",
            "import blinder",
            "from blinder.gnm.ingest import import_prediction",
            "from blinder.reference_project import project_gnm_skin",
            f"imported = import_prediction({str(work)!r}, {{'name': 'LiveHead', 'import_to_scene': True}})",
            "assert imported['objects'], imported",
            f"baked = project_gnm_skin('LiveHead', {str(image)!r}, {str(bake)!r}, resolution=64)",
            "assert baked['observed'] > 0, baked",
            "scene = blinder.context.scene",
            "scene.render.engine = 'CYCLES'",
            "scene.render.resolution_x = 64",
            "scene.render.resolution_y = 64",
            "scene.cycles.samples = 4",
            f"scene.render.filepath = {str(sheet)!r}",
            "blinder.ops.render.render(write_still=True)",
            f"assert Path({str(sheet)!r}).is_file()",
            "print('gnm_predict_live_scene', json.dumps({'observed': baked['observed']}))",
        ]),
        encoding="utf-8",
    )
    env = os.environ.copy()
    proc = subprocess.run([binary, "--python", str(script)], capture_output=True, text=True, timeout=300, env=env)
    if proc.returncode != 0 or "gnm_predict_live_scene" not in proc.stdout:
        raise SystemExit(f"live scene check failed:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise generated Godot resources, not just shader text, under a moving light."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROFILES = ("cel", "toon", "ink", "painterly")


def compare(root):
    from blinder import textures
    import numpy as np

    for profile in PROFILES:
        def frame(i):
            return textures._read_png(str(root / f"{profile}_{i:02d}.png"))[..., :3]

        style = json.loads((root / f"{profile}.style.json").read_text())
        params = style["parameters"]
        # Predict the band at each pixel on a unit sphere under a white sun.
        # Exclude the silhouette and the subpixel band transitions, where
        # tessellation and normal precision affect which side gets sampled.
        y, x = (np.indices((384, 384)) + .5 - 192) / 160
        z = np.sqrt(np.maximum(0, 1 - x*x - y*y))
        angle = np.deg2rad(-55)
        cosine = x * np.sin(angle) + z * np.cos(angle)
        wrapped = np.clip((cosine + params["wrap"]) / (1 + params["wrap"]), 0, 1)
        level = wrapped * params["bands"]
        indices = np.minimum(level.astype(int), params["bands"] - 1)
        inside = (z > .2) & ((abs(level - np.round(level)) > .04) | (level == 0))
        assert inside.sum() > 60000 and len(np.unique(indices[inside])) == params["bands"]
        expected = np.asarray(style["bands_u8"])[indices[inside]]
        drift = abs(frame(0)[inside] * 255 - expected).max()
        first = frame(1)
        motion = max(abs(first - frame(i)).mean() for i in range(2, 12))
        effects = abs(first - frame(0)).mean()
        repeat = abs(first - frame(12)).max()
        print(profile, "max sRGB drift", drift, "motion", motion, "rim + spark", effects, "loop", repeat)
        # Painterly ramp texels have deliberate deviations of up to 18 * amount.
        assert drift <= 2 + np.ceil(18 * params["painterly"])
        assert motion > .10 and effects > .005 and repeat <= 1/255


def check(binary, root, godot, renderer):
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        for profile in PROFILES:
            client.tool("blinder_generate_style", {
                "name": profile, "profile": profile, "size": 65, "output_dir": str(root),
            })
    finally:
        client.close()
    (root / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Style"\n')
    common = [godot, "--path", root, "--rendering-method", renderer, "--audio-driver", "Dummy"]
    for args in (["--headless", "--import"], ["--quit-after", "100", "--script", HERE / "consumers/style.gd"]):
        proc = subprocess.run(common + args, timeout=90, capture_output=True, text=True)
        if proc.returncode or "ERROR:" in proc.stderr:
            raise AssertionError(proc.stdout + proc.stderr)
    assert "STYLE " in proc.stdout, proc.stdout
    print(proc.stdout)
    code = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
            f"['compare'](pathlib.Path({str(root)!r}))")
    subprocess.run([binary, "--python-expr", code], check=True, timeout=45)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot", required=True)
    parser.add_argument("--renderer", choices=["gl_compatibility", "forward_plus", "mobile"],
                        default="gl_compatibility")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        check(args.binary, args.output.resolve(), args.godot, args.renderer)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args.binary, Path(tmp), args.godot, args.renderer)

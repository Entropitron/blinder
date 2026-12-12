#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise generated Godot resources, not just shader text, under a moving light."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROFILES = ("cel", "toon", "ink", "painterly")


def compare(root, renderer):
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
        portable = textures._read_png(str(root / f"{profile}_baked.png"))[..., :3]
        relit = textures._read_png(str(root / f"{profile}_relit.png"))[..., :3]
        baked_drift = abs(portable[inside] * 255 - expected).max()
        print(profile, "baked palette error", baked_drift, "unlit response", abs(portable - relit).max())
        # Compatibility's stock material and Mobile's render target lose
        # precision in dark bands. Bound both color spaces, without changing
        # the original palette for renderers that reproduce it exactly.
        def linear(c):
            return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)

        assert baked_drift <= {"gl_compatibility": 5, "mobile": 3, "forward_plus": 1}[renderer]
        assert abs(linear(portable[inside]) - linear(expected / 255)).max() < .004
        assert abs(portable - relit).max() <= 1/255
        first = frame(1)
        motion = max(abs(first - frame(i)).mean() for i in range(2, 12))
        effects = abs(first - frame(0)).mean()
        repeat = abs(first - frame(12)).max()
        print(profile, "max sRGB drift", drift, "motion", motion, "rim + spark", effects, "loop", repeat)
        # Painterly ramp texels have deliberate deviations of up to 18 * amount.
        assert drift <= (3 if renderer == "mobile" else 2) + np.ceil(18 * params["painterly"])
        assert motion > .10 and effects > .005 and repeat <= 1/255


def check(binary, root, godot, renderer):
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_compile_scene", {"clear": True, "spec": {
            "schema_version": "1.0", "name": "Swatch", "units": "meters",
            "materials": {"Ink": {"pbr": {"base_color": [.25, .5, 1, 1]}}},
            "objects": [{"name": "Globe", "kind": "uv_sphere", "material": "Ink", "shade_smooth": True,
                         "params": {"radius": 1, "segments": 128, "rings": 64}}],
        }})
        angle = math.radians(-55)
        for profile in PROFILES:
            style, _ = client.tool("blinder_generate_style", {
                "name": profile, "profile": profile, "size": 65, "output_dir": str(root),
            })
            client.tool("blinder_publish_asset", {
                "output_dir": str(root / profile), "profile": "gltf_game",
                "style_bakes": {"Ink": {"style_path": style["files"]["document"],
                                        "light_local": [math.sin(angle), 0, math.cos(angle)]}},
                "budgets": {"max_draws": 1, "max_textures": 1},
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
            f"['compare'](pathlib.Path({str(root)!r}), {renderer!r})")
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

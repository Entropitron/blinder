#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish one animated character with portable bands and switchable engine passes."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient
from courier_test import CLIPS, GENERATOR, HERE


def publish(binary, root, generator):
    recipe = root / "courier.blinder.json"
    recipe.write_bytes(subprocess.check_output([sys.executable, generator]))
    finishes = json.loads(subprocess.check_output([sys.executable, generator, "--styles", root / "ramps"]))
    assert finishes.keys() == json.loads(recipe.read_text())["materials"].keys()
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(recipe)})
        request = {"profile": "gltf_game", "batch_rigid": True, "clips": CLIPS,
                   "required": ["animation", "morphs"], "budgets": {
                       "max_draws": 8, "max_visible_triangles": 5000, "max_textures": 7}}
        client.tool("blinder_publish_asset", {**request, "output_dir": str(root / "base")})
        styles = {}
        for name, params in finishes.items():
            style, _ = client.tool("blinder_generate_style", params)
            styles[name] = {"style_path": style["files"]["document"], "light_local": [-.6, .75, -.65],
                            "godot_material": True}
            if name in {"Wool", "Leather", "Poppy", "Paper"}:
                styles[name]["outline"] = {"width_px": 1.8, "color": [.075, .063, .129]}
        target = root / "styled"
        for change in ({"godot_material": False}, {"outline": {"width_px": 10, "color": [0, 0, 0]}}):
            failure = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": {
                **request, "output_dir": str(target), "style_bakes": {"Wool": {**styles["Wool"], **change}},
            }})["result"]
            assert failure["isError"] and not target.exists(), failure
        report, _ = client.tool("blinder_publish_asset", {
            **request, "output_dir": str(target), "style_bakes": styles,
        })
        assert report["realtime"]["geometry"]["draws"] == 8
        assert sum(name.startswith("godot/") for name in report["sha256"]) == 21
        assert any("outside GLB budgets" in warning for warning in report["warnings"])
        for name, description in report["style_bakes"].items():
            text = (target / description["godot_path"]).read_text()
            expected = "outline" in styles[name]
            assert ("next_pass =" in text) == ("outline" in description["lost"]) == expected
            if expected:
                assert description["outline"] == styles[name]["outline"]
        runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(target / "asset.glb")})
        assert runtime["ok"]
    finally:
        client.close()


def render(godot, root, generator):
    project = root / "project"
    for folder in ("courier", "missing", "wrong", "unresolved", "duplicate"):
        shutil.copytree(root / "styled", project / folder)
    for folder in ("unresolved", "duplicate"):
        manifest = project / folder / "delivery.json"
        data = json.loads(manifest.read_text())
        styles = data["style_bakes"]
        if folder == "unresolved":
            styles["Absent"] = styles.pop("Ink")
        else:
            styles["Ink"] = styles["Clay"]
        manifest.write_text(json.dumps(data))
    shutil.copyfile(generator.with_name("blinder_styles.gd"), project / "blinder_styles.gd")
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Sable"\n')
    for mode in ("portable", "dynamic"):
        (root / mode).mkdir()
    common = [godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy"]

    def run(command):
        proc = subprocess.run(common + command, timeout=90, capture_output=True, text=True)
        if proc.returncode or "ERROR:" in proc.stderr:
            raise AssertionError(proc.stdout + proc.stderr)
        return proc

    run(["--headless", "--import"])
    # Modify sources *after* import: cached resources alone cannot prove package integrity.
    (project / "missing/godot/material_6.ramp.png").unlink()
    with (project / "wrong/godot/material_6.gdshader").open("a") as shader:
        shader.write("// changed after publication\n")
    proc = run(["--quit-after", "340", "--script", HERE / "consumers/courier_style.gd",
                "--", root / "styled/asset.glb", root])
    assert proc.stdout.count("COURIER ") == 4, proc.stdout
    print(proc.stdout)


def check(args, root):
    generator = Path(args.binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
    publish(args.binary, root, generator)
    if args.consumers:
        subprocess.run(["node", HERE / "consumers/courier_style.mjs", root / "base/asset.glb",
                        root / "styled/asset.glb"], check=True, timeout=60)
    if args.godot:
        render(args.godot, root, generator)
        subprocess.run([args.binary, "--python-exit-code", "1", "--python",
                        HERE / "consumers/compare_style.py", "--", root], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        check(args, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args, Path(tmp))

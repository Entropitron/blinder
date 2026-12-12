#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise generated Godot resources, not just shader text, under a moving light."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient

HERE = Path(__file__).resolve().parent
PROFILES = ("cel", "toon", "ink", "painterly")


def check(binary, root, godot):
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
    common = [godot, "--path", root, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy"]
    for args in (["--headless", "--import"], ["--quit-after", "100", "--script", HERE / "consumers/style.gd"]):
        proc = subprocess.run(common + args, timeout=90, capture_output=True, text=True)
        if proc.returncode or "ERROR:" in proc.stderr:
            raise AssertionError(proc.stdout + proc.stderr)
    assert "STYLE " in proc.stdout, proc.stdout
    print(proc.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.godot:
        parser.exit(message="Pass --godot PATH and provide an OpenGL display for style playback.\n")
    if args.output:
        args.output.mkdir(parents=True)
        check(args.binary, args.output.resolve(), args.godot)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args.binary, Path(tmp), args.godot)

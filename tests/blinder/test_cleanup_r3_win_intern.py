#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-8 regression: Windows-only utfconv and uriconvert are gone.

Checks the directories are absent, then saves and loads an image through a
UTF-8 path and runs the headless smoke test.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

INNER_SCRIPT = r"""
import os
import tempfile
import blinder as bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "r3_utf8_路径.png")
    img = bpy.data.images.new("R3Utf8", width=4, height=4)
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    assert os.path.isfile(path) and os.path.getsize(path) > 20
    loaded = bpy.data.images.load(path)
    assert loaded.size[0] == 4 and loaded.size[1] == 4
print("[PASS] utf8_image_io")
print("ALL R3-8 WIN INTERN REGRESSION TESTS PASSED")
"""


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        return 2
    for rel in ("intern/utfconv", "intern/uriconvert"):
        if os.path.exists(os.path.join(REPO_ROOT, rel)):
            print(f"Error: {rel} still exists", file=sys.stderr)
            return 1
    print("[PASS] win_intern_dirs_absent")

    blinder_bin = os.path.abspath(sys.argv[1])
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(INNER_SCRIPT)
        script_path = tf.name
    try:
        proc = subprocess.run(
            [
                blinder_bin,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                script_path,
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if (
            proc.returncode != 0
            or "ALL R3-8 WIN INTERN REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)

    smoke = os.path.join(os.path.dirname(__file__), "smoke_test.py")
    smoke_proc = subprocess.run([sys.executable, smoke, blinder_bin], check=False)
    if smoke_proc.returncode != 0:
        return smoke_proc.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

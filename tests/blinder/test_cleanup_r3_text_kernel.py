#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-7 regression: Text ID lifecycle and script execution still work.

Creates a text block, roundtrips write/as_string, runs a text via
BPY-style --python execution of an internal script, and saves/loads a blend
that contains a text block.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

INNER_SCRIPT = r"""
import os
import tempfile
import blinder as bpy

bpy.ops.wm.read_factory_settings(use_empty=True)

text = bpy.data.texts.new("R3Text")
text.write("alpha\n")
text.write("beta")
assert text.as_string() == "alpha\nbeta", text.as_string()
text.clear()
text.from_string("roundtrip")
assert text.as_string() == "roundtrip"
print("[PASS] text_write_as_string")

# select_set / cursor_set still reach txt_sel_set and txt_move_to.
text.select_set(0, 0, 0, 5)
assert text.as_string() == "roundtrip"
print("[PASS] text_select_set")

marker = os.path.join(tempfile.gettempdir(), "r3_text_kernel_ran.txt")
if os.path.exists(marker):
    os.unlink(marker)
runner = bpy.data.texts.new("R3Runner")
runner.from_string(
    "open(%r, 'w', encoding='utf-8').write('ran')\n" % marker
)
# Execute the text datablock contents. --python-text below covers BPY_run_text.
code = compile(runner.as_string(), runner.name, "exec")
exec(code, {"__name__": "__main__"})
assert os.path.isfile(marker)
print("[PASS] text_execute")

with tempfile.TemporaryDirectory() as td:
    blend = os.path.join(td, "r3_text.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert bpy.data.texts.get("R3Text") is None
    bpy.ops.wm.open_mainfile(filepath=blend)
    loaded = bpy.data.texts.get("R3Text")
    assert loaded is not None
    assert loaded.as_string() == "roundtrip"
print("[PASS] text_blend_roundtrip")

print("ALL R3-7 TEXT KERNEL REGRESSION TESTS PASSED")
"""


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        return 2
    blinder_bin = sys.argv[1]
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
            or "ALL R3-7 TEXT KERNEL REGRESSION TESTS PASSED" not in proc.stdout
        ):
            return proc.returncode or 1

        # --python-text looks up a text datablock by name and runs BPY_run_text.
        with tempfile.TemporaryDirectory() as td:
            blend = os.path.join(td, "r3_python_text.blend")
            setup = os.path.join(td, "setup_python_text.py")
            with open(setup, "w", encoding="utf-8") as fh:
                fh.write(
                    "import blinder as bpy\n"
                    "text = bpy.data.texts.new('R3Runner')\n"
                    "text.from_string(\"print('R3_PYTHON_TEXT_OK')\\n\")\n"
                    f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\n"
                )
            setup_proc = subprocess.run(
                [
                    blinder_bin,
                    "--background",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "--python",
                    setup,
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if setup_proc.returncode != 0 or not os.path.isfile(blend):
                sys.stdout.write(setup_proc.stdout)
                sys.stderr.write(setup_proc.stderr)
                return setup_proc.returncode or 1
            proc2 = subprocess.run(
                [
                    blinder_bin,
                    "--background",
                    blend,
                    "--python-exit-code",
                    "1",
                    "--python-text",
                    "R3Runner",
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            sys.stdout.write(proc2.stdout)
            if proc2.stderr:
                sys.stderr.write(proc2.stderr)
            if proc2.returncode != 0 or "R3_PYTHON_TEXT_OK" not in proc2.stdout:
                return proc2.returncode or 1
        return 0
    finally:
        if os.path.exists(script_path):
            os.unlink(script_path)


if __name__ == "__main__":
    raise SystemExit(main())

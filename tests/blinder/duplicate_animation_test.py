#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Duplicate keeps the source action unless animation='clear'.

Usage:
    python3 tests/blinder/duplicate_animation_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap


SCRIPT = textwrap.dedent(
    """
    import blinder
    from blinder.api import duplicate

    blinder.ops.wm.read_factory_settings(use_empty=True)
    mesh = blinder.data.meshes.new("Mesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    src = blinder.data.objects.new("Src", mesh)
    blinder.context.scene.collection.objects.link(src)
    src.hide_render = False
    src.keyframe_insert("hide_render", frame=1)
    src.hide_render = True
    src.keyframe_insert("hide_render", frame=10)

    kept = duplicate(src, name="Kept")
    assert kept.animation_data is not None
    assert kept.animation_data.action == src.animation_data.action
    kept.hide_render = True
    blinder.context.scene.frame_set(1)
    assert src.hide_render is False
    assert kept.hide_render is False, kept.hide_render

    cleared = duplicate(src, name="Cleared", animation="clear")
    assert cleared.animation_data is None
    assert src.animation_data is not None and src.animation_data.action is not None
    cleared.hide_render = True
    blinder.context.scene.frame_set(1)
    assert cleared.hide_render is True, cleared.hide_render
    blinder.context.scene.frame_set(10)
    assert src.hide_render is True
    assert cleared.hide_render is True, cleared.hide_render

    try:
        duplicate(src, animation="drop")
    except ValueError as exc:
        assert "keep" in str(exc) and "clear" in str(exc)
    else:
        raise AssertionError("invalid animation value must fail")

    print("duplicate_animation_test: keep shares action, clear keeps hide_render")
    """
)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("duplicate_animation_test needs a Blinder binary", file=sys.stderr)
        return 2
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", SCRIPT],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "duplicate_animation_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

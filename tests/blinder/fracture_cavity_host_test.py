#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A cavity belongs to the solid whose wall it is, not to a loose solid in the void.

    python3 tests/blinder/fracture_cavity_host_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_cavity_host() -> None:
    import bmesh
    from mathutils import Vector

    from blinder.fracture import _group_closed_shells

    bm = bmesh.new()
    try:
        def add_cube(center, size, reverse=False):
            before = set(bm.faces)
            geom = bmesh.ops.create_cube(bm, size=size)
            for vert in geom["verts"]:
                vert.co += Vector(center)
            faces = [face for face in bm.faces if face not in before]
            if reverse:
                bmesh.ops.reverse_faces(bm, faces=faces)
            return faces

        outer = add_cube((0.0, 0.0, 0.0), 4.0)
        cavity = add_cube((0.0, 0.0, 0.0), 2.0, reverse=True)
        inner = add_cube((0.0, 0.0, 0.0), 0.4)
        bm.faces.ensure_lookup_table()
        bm.faces.index_update()
        outer_ids = {face.index for face in outer}
        cavity_ids = {face.index for face in cavity}
        inner_ids = {face.index for face in inner}
        shells = []
        remaining = set(bm.faces)
        while remaining:
            start = remaining.pop()
            stack = [start]
            faces = [start]
            while stack:
                face = stack.pop()
                for edge in face.edges:
                    for other in edge.link_faces:
                        if other in remaining:
                            remaining.remove(other)
                            stack.append(other)
                            faces.append(other)
            shells.append(faces)
        groups = _group_closed_shells(shells)
        sizes = sorted(len(group) for group in groups)
        # Outer cube plus its cavity is 12 faces. The loose solid stays 6.
        assert sizes == [6, 12], sizes
        host = next(group for group in groups if group & cavity_ids)
        # Size alone cannot tell the hosts apart: attaching the cavity to the
        # loose inner solid also yields groups of 6 and 12 faces.
        assert host & outer_ids, groups
        assert not (host & inner_ids), groups
    finally:
        bm.free()


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_cavity_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0 or "fracture_cavity_host_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("fracture_cavity_host_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fracture_cavity_host_test: cavity stays with the outer solid")
        return 0
    test_cavity_host()
    print("fracture_cavity_host_test: cavity stays with the outer solid")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fracture_cavity_host_test FAILED: {exc}", file=sys.stderr)
        raise

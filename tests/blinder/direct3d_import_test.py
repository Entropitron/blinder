#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import Direct3D-V3 style GLB, OBJ, and PLY meshes, with an optional MP4 sidecar.

The meshes are cubes built in the test. No generator weights are used.

Usage:
    python3 tests/blinder/direct3d_import_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_DIRECT3D_JSON:"
CUBE_VERTS = [
    (-1.0, -1.0, -1.0),
    (1.0, -1.0, -1.0),
    (1.0, 1.0, -1.0),
    (-1.0, 1.0, -1.0),
    (-1.0, -1.0, 1.0),
    (1.0, -1.0, 1.0),
    (1.0, 1.0, 1.0),
    (-1.0, 1.0, 1.0),
]
CUBE_FACES = [
    (0, 1, 2, 3),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (2, 3, 7, 6),
    (0, 3, 7, 4),
    (1, 2, 6, 5),
]


def write_obj(path: str) -> None:
    lines = [f"v {x} {y} {z}" for x, y, z in CUBE_VERTS]
    for face in CUBE_FACES[:-1]:
        lines.append("f " + " ".join(str(index + 1) for index in face))
    # The last face uses negative indices so the reader is checked without duplicating a face.
    lines.append("f " + " ".join(str(index - len(CUBE_VERTS)) for index in CUBE_FACES[-1]))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def write_ply(path: str, *, binary: bool) -> None:
    header = [
        "ply",
        "format binary_little_endian 1.0" if binary else "format ascii 1.0",
        f"element vertex {len(CUBE_VERTS)}",
        "property float x",
        "property float y",
        "property float z",
        f"element face {len(CUBE_FACES)}",
        "property list uchar int vertex_indices",
        "end_header",
    ]
    if binary:
        body = bytearray()
        for vert in CUBE_VERTS:
            body += struct.pack("<3f", *vert)
        for face in CUBE_FACES:
            body += struct.pack("<B4i", 4, *face)
        payload = ("\n".join(header) + "\n").encode("ascii") + bytes(body)
    else:
        rows = [" ".join(str(value) for value in vert) for vert in CUBE_VERTS]
        rows.extend("4 " + " ".join(str(index) for index in face) for face in CUBE_FACES)
        payload = ("\n".join(header + rows) + "\n").encode("ascii")
    with open(path, "wb") as handle:
        handle.write(payload)


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def test_direct3d_import(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_direct3d_")
    try:
        obj_path = os.path.join(tmp, "output.obj")
        ply_path = os.path.join(tmp, "ascii.ply")
        binary_path = os.path.join(tmp, "binary.ply")
        glb_path = os.path.join(tmp, "source.glb")
        preview_path = os.path.join(tmp, "output.mp4")
        write_obj(obj_path)
        write_ply(ply_path, binary=False)
        write_ply(binary_path, binary=True)
        with open(preview_path, "wb") as handle:
            handle.write(b"\x00\x00\x00\x18ftypisom")
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import blinder

            blinder.clear_scene()
            cube = blinder.create_cube("SourceCube", size=2.0)
            blinder.export_gltf({glb_path!r}, targets=cube)
            blinder.clear_scene()

            glb_objects = blinder.import_asset({glb_path!r}, generator="direct3d")
            glb = glb_objects[0]
            ply_objects = blinder.import_asset({ply_path!r}, generator="direct3d-v3")
            ply = ply_objects[0]
            bin_objects = blinder.import_asset({binary_path!r}, generator="direct3d")
            binary = bin_objects[0]
            obj_objects = blinder.import_asset({obj_path!r}, generator="direct3d")
            obj = obj_objects[0]
            plain = blinder.import_asset({ply_path!r})[0]

            missing = None
            try:
                blinder.import_asset({os.path.join(tmp, "missing.glb")!r}, generator="direct3d")
            except FileNotFoundError as exc:
                missing = str(exc)

            print({MARKER!r} + json.dumps({{
                "glb_faces": len(glb.data.polygons),
                "glb_verts": len(glb.data.vertices),
                "glb_generator": glb.get("blinder_generator"),
                "glb_preview": glb.get("blinder_generator_preview"),
                "ply_faces": len(ply.data.polygons),
                "ply_verts": len(ply.data.vertices),
                "ply_smooth": all(poly.use_smooth for poly in ply.data.polygons),
                "ply_material": ply.data.materials[0].name if ply.data.materials else "",
                "ply_preview": ply.get("blinder_generator_preview"),
                "binary_faces": len(binary.data.polygons),
                "binary_verts": len(binary.data.vertices),
                "obj_faces": len(obj.data.polygons),
                "obj_verts": len(obj.data.vertices),
                "obj_preview": obj.get("blinder_generator_preview"),
                "obj_material": obj.data.materials[0].name if obj.data.materials else "",
                "plain_generator": plain.get("blinder_generator") or "",
                "missing": missing or "",
            }}))
            """
        )
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        assert data["glb_faces"] >= 6, data
        assert data["glb_verts"] >= 8, data
        assert data["glb_generator"] == "direct3d-v3", data
        assert data["glb_preview"] == "", data
        assert data["ply_faces"] == 6 and data["ply_verts"] == 8, data
        assert data["ply_smooth"] is True, data
        assert data["ply_material"] == "Direct3DClay", data
        assert data["ply_preview"] == "", data
        assert data["binary_faces"] == 6 and data["binary_verts"] == 8, data
        assert data["obj_faces"] == 6 and data["obj_verts"] == 8, data
        assert data["obj_preview"] == preview_path, data
        assert data["obj_material"] == "Direct3DClay", data
        assert data["plain_generator"] == "", data
        assert "missing.glb" in data["missing"], data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Direct3D-V3 import test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_direct3d_import(args.blinder_bin)
    print("[PASS] direct3d_import_test")


if __name__ == "__main__":
    main()

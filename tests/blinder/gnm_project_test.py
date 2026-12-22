#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Project a portrait onto GNM skin tile 1001 and check the default shaders.

The shape archive is synthetic. This test does not download weights.

    python3 tests/blinder/gnm_project_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import zlib
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]
MARKER = "BLINDER_GNM_PROJECT_JSON:"


def write_head(path: Path) -> None:
    template = np.array(
        [
            [0.0, 0.2, 0.1],
            [0.05, 0.2, 0.1],
            [0.05, 0.2, 0.15],
            [0.0, 0.2, 0.15],
            [0.0, 0.0, 0.0],
            [0.05, 0.0, 0.0],
            [0.05, 0.05, 0.0],
            [0.0, 0.05, 0.0],
        ],
        dtype=np.float64,
    )
    identity = np.zeros((1, 8, 3), dtype=np.float64)
    expression = np.zeros((1, 8, 3), dtype=np.float64)
    weights = np.zeros((2, 8), dtype=np.float64)
    weights[1, :4] = 1.0
    weights[0, 4:] = 1.0
    groups = np.zeros((2, 8), dtype=np.float64)
    groups[0, :4] = 1.0
    groups[1, 4:] = 1.0
    corner = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    np.savez(
        path,
        version=np.array("4.0"),
        variant=np.array("head"),
        template_vertex_positions=template,
        template_joint_positions=np.array([[0.0, 0.0, 0.0], [0.0, 0.2, 0.0]]),
        vertex_identity_basis=identity,
        joint_identity_basis=np.zeros((1, 2, 3)),
        expression_basis=expression,
        skinning_weights=weights,
        joint_parent_indices=np.array([0, 0], dtype=np.int32),
        quads=np.array([[0, 1, 2, 3], [4, 5, 6, 7]], dtype=np.int32),
        quad_uvs=np.stack([corner, corner]),
        joint_names=np.array(["neck", "head"]),
        expression_names=np.array(["smile"]),
        vertex_group_names=np.array(["skin", "left_eye_interior"]),
        vertex_groups=groups,
        pose_correctives_regressor=np.zeros((18, 24), dtype=np.float64),
    )


def write_png(path: Path, width: int = 64, height: int = 64) -> None:
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    row = b"\0" + bytes([200, 40, 30]) * width
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def _install_file(source: Path, destination: Path) -> None:
    """Replace one installed file without exposing a partial write to other tests."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    if destination.is_file() and destination.read_bytes() == data:
        return
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.installing")
    temporary.write_bytes(data)
    os.replace(temporary, destination)


def install_scripts(binary: str) -> None:
    root = Path(binary).resolve().parent / "resources" / "scripts" / "modules" / "blinder"
    if not root.is_dir():
        return
    source = ROOT / "scripts" / "modules" / "blinder"
    target = root / "gnm"
    target.mkdir(parents=True, exist_ok=True)
    for path in (source / "gnm").rglob("*"):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        installed = target / path.relative_to(source / "gnm")
        if path.is_dir():
            installed.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            _install_file(path, installed)
    _install_file(source / "reference_project.py", root / "reference_project.py")
    _install_file(source / "production.py", root / "production.py")


def run_scene(binary: str) -> None:
    install_scripts(binary)
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_project_"))
    try:
        model = directory / "synthetic_head.npz"
        image = directory / "portrait.png"
        output = directory / "bake"
        write_head(model)
        write_png(image)
        script = directory / "script.py"
        script.write_text(textwrap.dedent(f"""
            import json
            import blinder
            from mathutils import Matrix
            from blinder.gnm.builder import create_head
            from blinder.gnm.ingest import _camera_matrix
            from blinder.reference_project import project_gnm_skin

            report = create_head(
                name="SkinHead",
                model={str(model)!r},
                identity=[0.0],
                expression=[0.0],
                rotations=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                translation=[0.0, 0.0, 0.0],
                materials=True,
            )
            assert report.get("ok"), report
            skin = blinder.data.objects["SkinHead"].data.materials[0]
            bsdf = next(node for node in skin.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
            eye = blinder.data.objects["SkinHead"].data.materials[1]
            eye_bsdf = next(node for node in eye.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
            camera_data = blinder.data.cameras.new("SkinHeadCamera_Data")
            camera_data.lens = 27.0
            camera = blinder.data.objects.new("SkinHeadCamera", camera_data)
            blinder.context.scene.collection.objects.link(camera)
            # The synthetic skin faces GNM -Y. Look along +Y from in front of it.
            rotation = [1.5707963267948966, 0.0, 0.0]
            position = [0.025, -0.25, 0.125]
            camera.matrix_world = Matrix(_camera_matrix(rotation, position).tolist())
            camera["blinder_gnm_camera"] = json.dumps({{
                "intrinsics": [[48.0, 0.0, 32.0], [0.0, 48.0, 32.0], [0.0, 0.0, 1.0]],
                "image_size": [64, 64],
                "rotation": rotation,
                "position": position,
            }})
            baked = project_gnm_skin("SkinHead", {str(image)!r}, {str(output)!r}, resolution=32)
            print({MARKER!r} + json.dumps({{
                "observed": baked["observed"],
                "coverage": baked["coverage"],
                "tile": baked["tile"],
                "camera": baked["camera"],
                "skin_sss": float(bsdf.inputs["Subsurface Weight"].default_value),
                "eye_sss": float(eye_bsdf.inputs["Subsurface Weight"].default_value),
                "color": baked["paths"]["color"],
            }}))
        """).lstrip(), encoding="utf-8")
        proc = subprocess.run([binary, "--python", str(script)], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(f"scene failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        found = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER):])
        if found is None:
            raise AssertionError(f"missing marker\n{proc.stdout}\n{proc.stderr}")
        assert found["tile"] == 1001, found
        assert found["camera"] == "SkinHeadCamera", found
        assert found["observed"] > 0, found
        assert found["coverage"] > 0.0, found
        assert found["skin_sss"] > 0.0, found
        assert found["eye_sss"] == 0.0, found
        print(
            "gnm_project_test: "
            f"observed={found['observed']} coverage={found['coverage']:.3f} skin_sss={found['skin_sss']}"
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_project_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run([binary, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_project_test:" not in proc.stdout:
            raise AssertionError(f"Blender re-entry did not finish.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        sys.stdout.write(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("gnm_project_test needs a Blinder binary", file=sys.stderr)
        return 1
    if np is None:
        _run_under_blinder(binary)
        return 0
    run_scene(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_project_test FAILED: {exc}", file=sys.stderr)
        raise

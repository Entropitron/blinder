#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM head math and, when a Blinder binary is passed, the datablock builder.

The fixture is a synthetic archive. This test does not download weights.

    python3 tests/blinder/gnm_head_test.py
    python3 tests/blinder/gnm_head_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

ROOT = Path(__file__).resolve().parents[2]
MARKER = "BLINDER_GNM_HEAD_JSON:"


def load_gnm():
    """Import the package without executing Blinder's ``_bpy`` startup."""
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    from blinder.gnm import math_core, model, registry, sampler
    from blinder.gnm.builder import create_head

    return math_core, model, registry, sampler, create_head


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
    identity[0, 0, 0] = 0.01
    expression = np.zeros((1, 8, 3), dtype=np.float64)
    expression[0, 0, 1] = 0.05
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


def write_decoder(path: Path, condition_dim: int) -> None:
    latent_dim = 2
    kernel = np.zeros((latent_dim + condition_dim, 3), dtype=np.float64)
    kernel[0, 0] = 1.0
    kernel[1, 1] = 1.0
    kernel[2, 2] = 1.0
    np.savez(
        path,
        latent_dim=np.int32(latent_dim),
        condition_dim=np.int32(condition_dim),
        activations=np.array(["linear"]),
        kernel_0=kernel,
        bias_0=np.zeros((3,), dtype=np.float64),
    )


def test_math(math_core, model) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_math_"))
    try:
        path = directory / "synthetic_head.npz"
        write_head(path)
        head = model.load_model(path)
        rotation = np.zeros((2, 3))
        rotation[1, 0] = np.pi / 2.0
        posed = model.posed_vertices(
            head,
            np.zeros(1),
            np.zeros(1),
            rotation,
            np.zeros(3),
        )
        np.testing.assert_allclose(posed[0], [0.0, 0.1, 0.0], atol=1e-8)
        identity = model.posed_vertices(head, np.array([1.0]), np.zeros(1), np.zeros((2, 3)), np.zeros(3))
        np.testing.assert_allclose(identity[0], [0.01, 0.2, 0.1], atol=1e-8)
        smile = model.posed_vertices(head, np.zeros(1), np.array([1.0]), np.zeros((2, 3)), np.zeros(3))
        np.testing.assert_allclose(smile[0], [0.0, 0.25, 0.1], atol=1e-8)
        blender = math_core.to_blender(posed[0])
        np.testing.assert_allclose(blender, [0.0, 0.0, 0.1], atol=1e-8)
        features = math_core.pose_correctives(
            np.array([[np.pi / 2.0, 0.0, 0.0]]),
            np.ones((9, 3)),
            1,
        )
        np.testing.assert_allclose(features[0], [-2.0, -2.0, -2.0], atol=1e-8)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_sampler(sampler) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_sampler_"))
    try:
        path = directory / "identity_decoder_model.npz"
        write_decoder(path, 6)
        drawn = sampler.sample_identity(path, "Female", "middle eastern", 0)
        latent = np.random.default_rng(0).normal(size=(2,))
        np.testing.assert_allclose(drawn, [latent[0], latent[1], 1.0], atol=1e-8)
        expression_path = directory / "expression_decoder_model.npz"
        write_decoder(expression_path, 20)
        named = sampler.sample_expression(expression_path, "happy", 1)
        latent = np.random.default_rng(1).normal(size=(2,))
        np.testing.assert_allclose(named[:2], latent, atol=1e-8)
        assert named[2] == 0.0
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_registry(registry, create_head) -> None:
    missing = create_head(model="/tmp/blinder-gnm-missing.npz", name="Missing")
    assert missing["code"] == "DEPENDENCY_MISSING", missing
    assert missing["ok"] is False
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_hash_"))
    try:
        forged = directory / "gnm_head.npz"
        np.savez(forged, version=np.array("4.0"))
        try:
            registry.verify_archive(forged)
        except ValueError as exc:
            assert "published archive" in str(exc)
        else:
            raise AssertionError("a renamed synthetic archive matched the published sha256")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def launch_script(blinder_bin: str, source: str) -> dict:
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_script_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run([blinder_bin, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        found = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER):])
        if found is None:
            raise AssertionError(f"missing marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return found
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _install_file(source: Path, destination: Path) -> None:
    """Replace one installed file without exposing a partial write to other tests."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    if destination.is_file() and destination.read_bytes() == data:
        return
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.installing")
    temporary.write_bytes(data)
    os.replace(temporary, destination)


def install_package(blinder_bin: str) -> None:
    """Copy this worktree's package next to a binary that was built earlier."""
    binary = Path(blinder_bin).resolve()
    candidates = [
        binary.parent / "resources" / "scripts" / "modules" / "blinder",
        binary.parent.parent / "resources" / "scripts" / "modules" / "blinder",
    ]
    destination = next((path for path in candidates if path.is_dir()), None)
    if destination is None:
        return
    target = destination / "gnm"
    source = ROOT / "scripts" / "modules" / "blinder" / "gnm"
    target.mkdir(parents=True, exist_ok=True)
    for path in source.rglob("*"):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        installed = target / path.relative_to(source)
        if path.is_dir():
            installed.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            _install_file(path, installed)


def test_scene(blinder_bin: str, math_core, model) -> None:
    install_package(blinder_bin)
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_scene_"))
    try:
        path = directory / "synthetic_head.npz"
        write_head(path)
        head = model.load_model(path)
        expression = np.array([1.0])
        rotation = np.zeros((2, 3))
        rotation[1, 0] = np.pi / 2.0
        translation = np.array([0.0, 0.02, 0.0])
        expected = math_core.to_blender(
            model.posed_vertices(head, np.zeros(1), expression, rotation, translation)[0]
        )
        neutral = math_core.to_blender(
            model.posed_vertices(head, np.zeros(1), np.zeros(1), rotation, translation)[0]
        )
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import blinder
            import numpy as np
            from blinder.gnm.builder import create_head, update_head

            MARKER = {MARKER!r}
            report = create_head(
                name="Synthetic",
                model={str(path)!r},
                variant="head",
                version="4.0",
                expression=[1.0],
                rotations=[0.0, 0.0, 0.0, {np.pi / 2.0}, 0.0, 0.0],
                translation=[0.0, 0.02, 0.0],
                materials=True,
                build_rig=True,
            )
            obj = blinder.data.objects["Synthetic"]
            mesh = obj.data
            assert report["ok"] is True
            assert report["vertices"] == 8
            assert report["shape_keys"] is True
            assert [group.name for group in obj.vertex_groups if group.name in ("neck", "head")] == ["neck", "head"]
            weights = []
            for vertex in mesh.vertices:
                total = 0.0
                for group in obj.vertex_groups:
                    if group.name not in ("neck", "head"):
                        continue
                    try:
                        total += group.weight(vertex.index)
                    except RuntimeError:
                        pass
                weights.append(total)
            assert max(abs(value - 1.0) for value in weights) < 1e-5
            smile = mesh.shape_keys.key_blocks["smile"]
            basis = mesh.shape_keys.key_blocks["Basis"]
            assert abs(smile.value - 1.0) < 1e-6
            delta = np.array(smile.data[0].co) - np.array(basis.data[0].co)
            assert abs(delta[2] - 0.05) < 1e-5
            loops = mesh.uv_layers["UVMap"].data
            second = np.array(loops[4].uv)
            assert second[0] >= 1.0
            assert len(mesh.materials) == 2
            deps = blinder.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(deps)
            shaped = evaluated.to_mesh()
            world = np.array(evaluated.matrix_world @ shaped.vertices[0].co)
            evaluated.to_mesh_clear()
            updated = update_head(name="Synthetic", expression=[0.0])
            deps = blinder.context.evaluated_depsgraph_get()
            evaluated = obj.evaluated_get(deps)
            shaped = evaluated.to_mesh()
            neutral = np.array(evaluated.matrix_world @ shaped.vertices[0].co)
            evaluated.to_mesh_clear()
            print(MARKER + json.dumps({{
                "report": report,
                "updated": updated["ok"],
                "world": world.tolist(),
                "neutral": neutral.tolist(),
                "same_object": obj.name,
            }}))
            """,
        )
        assert result["updated"] is True
        assert result["same_object"] == "Synthetic"
        np.testing.assert_allclose(result["world"], expected, atol=1e-4)
        np.testing.assert_allclose(result["neutral"], neutral, atol=1e-4)
        print(
            "gnm_head_test: "
            f"world={result['world']} expected={expected.tolist()} "
            f"neutral={result['neutral']}"
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _run_under_blinder(binary: str) -> None:
    """Re-enter this file with Blender's Python, which provides NumPy."""
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_host_")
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
        proc = subprocess.run([binary, "--python", script_path], capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_head_test:" not in proc.stdout:
            raise AssertionError(f"Blender re-entry did not finish the scene check.\nSTDOUT:\n{proc.stdout}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if np is None:
        if not binary:
            print("gnm_head_test needs NumPy, or a Blinder binary whose Python has it", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    math_core, model, registry, sampler, create_head = load_gnm()
    test_math(math_core, model)
    test_sampler(sampler)
    test_registry(registry, create_head)
    if binary:
        test_scene(binary, math_core, model)
    else:
        print("gnm_head_test: math, sampler, and registry passed (no Blinder binary)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_head_test FAILED: {exc}", file=sys.stderr)
        raise

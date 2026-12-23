#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM v3/v4 archive compatibility and prediction-adapter API checks.

The fixtures are synthetic archives. Published hashes are accepted by mocking
the digest of a file named like the official archive. This test does not
download weights.

The outer driver uses only the Python standard library. NumPy, the GNM
package, and ``gnm_predict.py`` run inside Blinder's bundled Python:

    python3 tests/blinder/gnm_v3_v4_compat_test.py
    python3 tests/blinder/gnm_v3_v4_compat_test.py /path/to/blinder
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import types
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "scripts" / "blinder_agent_kit" / "providers" / "gnm_predict.py"
INNER_ENV = "BLINDER_GNM_V3_V4_COMPAT_INNER"

V3_HEAD = "2c2a86cfcc511bc636af4f1b5467b36c78fc0af36f9d65f72e28bb69ae62159d"
V4_HEAD = "89bfb586614cf9baf7afbbe552877d6e96ea9d1877117fb8d01ebca0b0a2fc44"
V3_OPENXR = "3c48cc404448da815d8df0efe518777d6a6678ef15354e17a1f49b2ec8d63800"
V4_BODY = "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353"

# Bound by ``_run_unit_tests`` after NumPy is imported inside Blinder's Python.
np = None


def load_gnm():
    """Import the package without executing Blinder's ``_bpy`` startup."""
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    from blinder.gnm import math_core, model, registry
    from blinder.gnm.builder import _children, _hierarchy

    return math_core, model, registry, _children, _hierarchy


def load_adapter():
    spec = importlib.util.spec_from_file_location("gnm_predict_compat", ADAPTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_archive(path: Path, parents, *, joints: int, variant: str, version: str | None) -> None:
    vertices = 4
    template = np.array(
        [[0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.05, 0.05, 0.0], [0.0, 0.05, 0.0]],
        dtype=np.float64,
    )
    joint_positions = np.zeros((joints, 3), dtype=np.float64)
    for index in range(joints):
        joint_positions[index] = (0.0, 0.05 * index, 0.0)
    weights = np.zeros((joints, vertices), dtype=np.float64)
    weights[0] = 1.0
    corner = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    payload = dict(
        variant=np.array(variant),
        template_vertex_positions=template,
        template_joint_positions=joint_positions,
        vertex_identity_basis=np.zeros((1, vertices, 3), dtype=np.float64),
        joint_identity_basis=np.zeros((1, joints, 3), dtype=np.float64),
        expression_basis=np.zeros((1, vertices, 3), dtype=np.float64),
        skinning_weights=weights,
        joint_parent_indices=np.asarray(parents, dtype=np.int32),
        quads=np.array([[0, 1, 2, 3]], dtype=np.int32),
        quad_uvs=corner[None, ...],
        joint_names=np.array([f"joint_{index}" for index in range(joints)]),
        expression_names=np.array(["smile"]),
    )
    if version is not None:
        payload["version"] = np.array(version)
    np.savez(path, **payload)


def test_root_parent(model, math_core, children_fn, hierarchy_fn) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_parent_"))
    try:
        head_path = directory / "synthetic_head.npz"
        write_archive(head_path, [-1, 0, 1, 1], joints=4, variant="head", version="3.0")
        with np.load(head_path, allow_pickle=False) as archive:
            stored = np.array(archive["joint_parent_indices"], dtype=np.int32)
        assert stored[0] == -1
        head = model.load_model(head_path)
        assert int(head.parents[0]) == 0
        np.testing.assert_array_equal(head.parents, np.array([0, 0, 1, 1], dtype=np.int32))
        with np.load(head_path, allow_pickle=False) as archive:
            assert int(archive["joint_parent_indices"][0]) == -1
        transforms = math_core.joint_transforms(
            head.template_joints,
            np.zeros((4, 3)),
            np.zeros(3),
            head.parents,
        )
        assert transforms.shape == (4, 4, 4)
        kids = children_fn(head.parents)
        assert kids[0] == [1]
        assert hierarchy_fn(head.parents)[0] == 0

        body_path = directory / "synthetic_body.npz"
        write_archive(body_path, [-1, 0, 1, 2], joints=4, variant="body", version="4.0")
        body = model.load_model(body_path)
        assert int(body.parents[0]) == 0
        np.testing.assert_array_equal(body.parents, np.array([0, 0, 1, 2], dtype=np.int32))

        bad_nonroot = directory / "bad_nonroot.npz"
        write_archive(bad_nonroot, [0, -1], joints=2, variant="head", version="4.0")
        try:
            model.load_model(bad_nonroot)
        except ValueError as exc:
            assert "parent index is outside the joint list" in str(exc)
        else:
            raise AssertionError("non-root parent -1 was accepted")

        bad_range = directory / "bad_range.npz"
        write_archive(bad_range, [0, 2], joints=2, variant="head", version="4.0")
        try:
            model.load_model(bad_range)
        except ValueError as exc:
            assert "parent index is outside the joint list" in str(exc)
        else:
            raise AssertionError("parent index >= n_joints was accepted")
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_hashes_and_version(model, registry) -> None:
    assert registry.known_hashes("gnm_head.npz") == (V3_HEAD, V4_HEAD)
    assert registry.version_for_digest("gnm_head.npz", V3_HEAD) == "3.0"
    assert registry.version_for_digest("gnm_head.npz", V4_HEAD) == "4.0"
    assert registry.version_for_digest("gnm_openxr_head.npz", V3_OPENXR) == "3.0"
    assert registry.version_for_digest("gnm_body.npz", V4_BODY) == "4.0"

    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_hash_compat_"))
    original = registry.sha256_file
    try:
        path = directory / "gnm_head.npz"
        write_archive(path, [-1, 0], joints=2, variant="head", version=None)

        registry.sha256_file = lambda _path: V3_HEAD
        assert registry.verify_archive(path) == V3_HEAD
        loaded = model.load_model(path)
        assert loaded.sha256 == V3_HEAD
        assert loaded.version == "3.0"
        assert int(loaded.parents[0]) == 0

        registry.sha256_file = lambda _path: V4_HEAD
        assert registry.verify_archive(path) == V4_HEAD
        loaded = model.load_model(path)
        assert loaded.sha256 == V4_HEAD
        assert loaded.version == "4.0"

        registry.sha256_file = lambda _path: "0" * 64
        try:
            registry.verify_archive(path)
        except ValueError as exc:
            assert "published archive" in str(exc)
        else:
            raise AssertionError("mismatched gnm_head.npz hash was accepted")
    finally:
        registry.sha256_file = original
        shutil.rmtree(directory, ignore_errors=True)


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"placeholder")


def test_search_roots(registry) -> None:
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_search_"))
    previous = {
        "BLINDER_GNM_DIR": os.environ.get("BLINDER_GNM_DIR"),
        "BLINDER_GNM_MODEL": os.environ.get("BLINDER_GNM_MODEL"),
    }
    try:
        os.environ.pop("BLINDER_GNM_MODEL", None)
        os.environ["BLINDER_GNM_DIR"] = str(directory)
        roots = registry.search_roots()
        assert roots[0] == directory

        v3 = directory / "v3_0" / "gnm_head.npz"
        _touch(v3)
        found = registry.resolve_model(None, "head")
        assert found == v3

        v4 = directory / "v4_0" / "gnm_head.npz"
        _touch(v4)
        found = registry.resolve_model(None, "head")
        assert found == v4
        found = registry.resolve_model(None, "head", version="3.0")
        assert found == v3
        found = registry.resolve_model(None, "head", version="4.0")
        assert found == v4

        bare = directory / "gnm_head.npz"
        _touch(bare)
        found = registry.resolve_model(None, "head")
        assert found == bare
        found = registry.resolve_model(None, "head", version="3.0")
        assert found == v3

        override = directory / "override.npz"
        _touch(override)
        os.environ["BLINDER_GNM_MODEL"] = str(override)
        found = registry.resolve_model(None, "head")
        assert found == override

        os.environ.pop("BLINDER_GNM_MODEL", None)
        found = registry.resolve_model(str(directory), "head")
        assert found == bare
        found = registry.resolve_model(str(directory / "v3_0"), "head")
        assert found == v3
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(directory, ignore_errors=True)


@dataclass(frozen=True)
class FrozenParameter:
    value: object


class Landmarks:
    def __init__(self, points, sigmas=None):
        self.points = points
        self.sigmas = sigmas


def test_adapter_allocator(adapter) -> None:
    keys = (
        "XLA_PYTHON_CLIENT_ALLOCATOR",
        "XLA_PYTHON_CLIENT_PREALLOCATE",
        "JAX_PLATFORMS",
        "CUDA_VISIBLE_DEVICES",
    )
    previous = {key: os.environ.get(key) for key in keys}
    try:
        os.environ.pop("XLA_PYTHON_CLIENT_ALLOCATOR", None)
        adapter._prepare_runtime({"cache_dir": ""}, "cuda")
        assert os.environ["XLA_PYTHON_CLIENT_ALLOCATOR"] == "cuda_async"
        os.environ["XLA_PYTHON_CLIENT_ALLOCATOR"] = "platform"
        adapter._prepare_runtime({"cache_dir": ""}, "cuda")
        assert os.environ["XLA_PYTHON_CLIENT_ALLOCATOR"] == "platform"
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_landmarks_unwrap(adapter) -> None:
    frames = 2
    count = 4
    points = np.zeros((1, frames, 1, count, 2), dtype=np.float64)
    points[0, 1, 0, 2] = (3.0, 4.0)
    container = Landmarks(points)
    unwrapped = adapter._value(container)
    np.testing.assert_array_equal(unwrapped, points)
    framed = adapter._landmark_frames(unwrapped, frames)
    assert framed.shape == (frames, count, 2)
    np.testing.assert_allclose(framed[1, 2], [3.0, 4.0])

    plain = np.arange(frames * count * 2, dtype=np.float64).reshape(frames, count, 2)
    np.testing.assert_array_equal(adapter._value(plain), plain)

    class Observations:
        landmarks = container

    class Gnm:
        identity = FrozenParameter(np.array([1.0, 0.0]))
        expression = FrozenParameter(np.zeros((frames, 1)))
        rotations = FrozenParameter(np.zeros((frames, 2, 3)))
        translation = FrozenParameter(np.zeros((frames, 3)))

    class Camera:
        rotation = FrozenParameter(np.zeros((frames, 3)))
        position = FrozenParameter(np.zeros((frames, 3)))
        focal_length = FrozenParameter(np.array([[40.0, 40.0], [41.0, 41.0]]))
        principal_point = FrozenParameter(np.array([[8.0, 8.0], [8.0, 8.0]]))
        image_size = FrozenParameter(np.array([[16.0, 16.0], [16.0, 16.0]]))

    class Fitted:
        gnm = Gnm()
        camera = Camera()

    extracted = adapter._extract_fit(Fitted(), Observations(), frames)
    assert extracted["landmarks_2d"].shape[0] == frames
    np.testing.assert_allclose(extracted["landmarks_2d"][1, 2], [3.0, 4.0])


def test_frozen_shared_camera(adapter) -> None:
    frames = 3
    width_rotation = np.array([0.1, 0.2, 0.3], dtype=np.float64)
    parameter = FrozenParameter(width_rotation.copy())
    try:
        parameter.value = np.zeros(3)
    except Exception:
        pass
    else:
        raise AssertionError("frozen Parameter accepted mutation")

    class Gnm:
        identity = FrozenParameter(np.array([0.5]))
        expression = FrozenParameter(np.zeros((frames, 2)))
        rotations = FrozenParameter(np.zeros((frames, 2, 3)))
        translation = FrozenParameter(np.zeros((frames, 3)))

    class Camera:
        rotation = FrozenParameter(width_rotation)
        position = FrozenParameter(np.array([[0.0, 0.1, 0.6]]))
        focal_length = FrozenParameter(np.array([48.0, 48.0]))
        principal_point = FrozenParameter(np.array([[32.0, 32.0]]))
        image_size = FrozenParameter(np.array([64.0, 64.0]))

    class Fitted:
        gnm = Gnm()
        camera = Camera()

    class Observations:
        landmarks = np.zeros((frames, 4, 2), dtype=np.float64)

    extracted = adapter._extract_fit(Fitted(), Observations(), frames)
    assert extracted["camera_rotation"].shape == (frames, 3)
    np.testing.assert_allclose(extracted["camera_rotation"][2], width_rotation)
    assert extracted["camera_position"].shape == (frames, 3)
    np.testing.assert_allclose(extracted["camera_position"][1], [0.0, 0.1, 0.6])
    assert extracted["camera_intrinsics"].shape == (frames, 3, 3)
    np.testing.assert_allclose(extracted["camera_intrinsics"][0, 0, 0], 48.0)
    np.testing.assert_array_equal(extracted["image_sizes"][2], [64, 64])
    np.testing.assert_array_equal(Camera.rotation.value, width_rotation)


def _install_gnm_modules(landmark_model, tracker_module, tracker_where: str) -> list[str]:
    names = [
        "gnm",
        "gnm.prediction",
        "gnm.prediction.models",
        "gnm.prediction.models.catalog",
        "gnm.prediction.predictors",
        "gnm.prediction.predictors.landmarks",
        "gnm.prediction.predictors.landmark_tracker",
        "gnm.prediction.predictors.trackers",
        "gnm.prediction.predictors.trackers.landmark_tracker",
        "gnm.shape",
        "gnm.shape.gnm_numpy",
    ]
    created = []
    for name in names:
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            created.append(name)
    catalog = sys.modules["gnm.prediction.models.catalog"]
    catalog.LandmarkModelPreset = lambda value: value
    landmarks = sys.modules["gnm.prediction.predictors.landmarks"]
    landmarks.LandmarkModel = landmark_model
    gnm_numpy = sys.modules["gnm.shape.gnm_numpy"]
    gnm_numpy.GNMMajorVersion = types.SimpleNamespace(V3="v3", V4="v4")
    gnm_numpy.GNMVariant = types.SimpleNamespace(HEAD="head")
    if tracker_where == "trackers":
        sys.modules["gnm.prediction.predictors.trackers.landmark_tracker"] = tracker_module
        sys.modules["gnm.prediction.predictors.trackers"].landmark_tracker = tracker_module
        sys.modules.pop("gnm.prediction.predictors.landmark_tracker", None)
    else:
        sys.modules.pop("gnm.prediction.predictors.trackers.landmark_tracker", None)
        sys.modules["gnm.prediction.predictors.landmark_tracker"] = tracker_module
        sys.modules["gnm.prediction.predictors"].landmark_tracker = tracker_module
    return created


def _drop_modules(created: list[str]) -> None:
    for name in created:
        sys.modules.pop(name, None)


class _FakeOpenedImage:
    """Stand-in for ``PIL.Image.Image`` used by ``gnm_predict._rgb_uint8``."""

    def __init__(self, array):
        self._array = array

    def convert(self, _mode):
        return self._array

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _install_fake_pil(array) -> dict[str, object]:
    """Install a stdlib ``PIL.Image`` mock. Blinder's bundled Python has no Pillow."""
    previous = {name: sys.modules.get(name) for name in ("PIL", "PIL.Image")}
    image_module = types.ModuleType("PIL.Image")
    image_module.open = lambda _path: _FakeOpenedImage(array)
    pil_module = types.ModuleType("PIL")
    pil_module.Image = image_module
    sys.modules["PIL"] = pil_module
    sys.modules["PIL.Image"] = image_module
    return previous


def _restore_modules(previous: dict[str, object]) -> None:
    for name, module in previous.items():
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module


def test_predict_landmarks_only(adapter) -> None:
    seen = {}

    class Output:
        image_coordinates = np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float64)
        image_sigmas = np.array([0.5, 0.25], dtype=np.float64)

    class LandmarkModel:
        @staticmethod
        def from_remote(**_kwargs):
            return LandmarkModel()

        def predict_from_image(self, image):
            seen["dtype"] = image.dtype
            seen["shape"] = image.shape
            seen["api"] = "predict_from_image"
            return Output()

    created = _install_gnm_modules(LandmarkModel, types.ModuleType("tracker"), "trackers")
    rgb = np.zeros((6, 8, 3), dtype=np.uint8)
    previous_pil = _install_fake_pil(rgb)
    directory = Path(tempfile.mkdtemp(prefix="blinder_gnm_landmarks_"))
    try:
        image_path = directory / "face.png"
        image_path.write_bytes(b"fake-png")
        payload = adapter._predict_landmarks_only(
            [image_path],
            {"landmark_preset": "vit_large"},
            {"version": "4.0"},
        )
        assert seen["api"] == "predict_from_image"
        assert seen["dtype"] == np.uint8
        assert seen["shape"] == (6, 8, 3)
        np.testing.assert_allclose(payload["landmarks_2d"][0, 0], [1.0, 2.0])
        np.testing.assert_allclose(payload["landmarks_sigmas"][0, 1, 0], 0.25)

        class FallbackOutput:
            coordinates = np.array([[5.0, 6.0]], dtype=np.float64)
            sigmas = np.array([0.75], dtype=np.float64)

        class FallbackModel:
            @staticmethod
            def from_remote(**_kwargs):
                return FallbackModel()

            def predict(self, image):
                seen["fallback"] = getattr(image, "shape", None)
                return FallbackOutput()

        sys.modules["gnm.prediction.predictors.landmarks"].LandmarkModel = FallbackModel
        payload = adapter._predict_landmarks_only(
            [image_path],
            {"landmark_preset": "vit_large"},
            {"version": "3.0"},
        )
        assert seen["fallback"] == (6, 8, 3)
        np.testing.assert_allclose(payload["landmarks_2d"][0, 0], [5.0, 6.0])
        np.testing.assert_allclose(payload["landmarks_sigmas"][0, 0, 0], 0.75)
    finally:
        _restore_modules(previous_pil)
        _drop_modules(created)
        shutil.rmtree(directory, ignore_errors=True)


def test_tracker_import(adapter) -> None:
    modern = types.ModuleType("gnm.prediction.predictors.trackers.landmark_tracker")
    modern.LandmarkTracker = object
    created = _install_gnm_modules(object, modern, "trackers")
    try:
        loaded = adapter._import_landmark_tracker()
        assert loaded is modern
    finally:
        _drop_modules(created)

    legacy = types.ModuleType("gnm.prediction.predictors.landmark_tracker")
    legacy.LandmarkTracker = object
    created = _install_gnm_modules(object, legacy, "legacy")
    # Force the modern import to fail so the fallback path runs.
    sys.modules["gnm.prediction.predictors.trackers"] = types.ModuleType(
        "gnm.prediction.predictors.trackers"
    )
    try:
        loaded = adapter._import_landmark_tracker()
        assert loaded is legacy
    finally:
        _drop_modules(created)
        sys.modules.pop("gnm.prediction.predictors.trackers", None)
        sys.modules.pop("gnm.prediction.predictors.landmark_tracker", None)


def _run_under_blinder(binary: str) -> None:
    """Re-enter this file with Blinder's Python, which provides NumPy."""
    tmp = tempfile.mkdtemp(prefix="blinder_gnm_compat_host_")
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
        env = os.environ.copy()
        env[INNER_ENV] = "1"
        proc = subprocess.run(
            [binary, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blinder re-entry failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "gnm_v3_v4_compat_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry did not finish the v3/v4 compatibility check.\nSTDOUT:\n{proc.stdout}"
            )
        print(proc.stdout, end="")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_unit_tests() -> int:
    global np
    try:
        import numpy as numpy_module
    except ModuleNotFoundError:
        print(
            "gnm_v3_v4_compat_test needs NumPy, or a Blinder binary whose Python has it",
            file=sys.stderr,
        )
        return 1
    np = numpy_module
    math_core, model, registry, children_fn, hierarchy_fn = load_gnm()
    adapter = load_adapter()
    test_root_parent(model, math_core, children_fn, hierarchy_fn)
    test_hashes_and_version(model, registry)
    test_search_roots(registry)
    test_adapter_allocator(adapter)
    test_landmarks_unwrap(adapter)
    test_frozen_shared_camera(adapter)
    test_predict_landmarks_only(adapter)
    test_tracker_import(adapter)
    print("gnm_v3_v4_compat_test: parents, hashes, search roots, and predict adapter passed")
    return 0


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if binary and os.environ.get(INNER_ENV) != "1":
        _run_under_blinder(binary)
        return 0
    return _run_unit_tests()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"gnm_v3_v4_compat_test FAILED: {exc}", file=sys.stderr)
        raise

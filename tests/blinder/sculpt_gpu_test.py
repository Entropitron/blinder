#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opt-in CUDA/MPS comparison for the sculpt accelerator. Off by default.

CI runs this file with no flag. That path does not import torch, does not
read the helper config, and does not download anything. It runs every op
branch — smooth, detail_smooth, inflate, clay, crease, pinch,
offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill,
scrape, relax, blob, noise_displace, scatter_stamp, wear, pattern, fit_mesh, stroke, and
fit_silhouette — against a stub helper that writes the CPU positions back,
then prints the same comparison lines. A NameError in any branch fails CI.
The Linux runner's Python has no numpy, so that path re-execs with the
interpreter beside the blinder binary.

On SteamBox, from a plain checkout, with the helper venv on ``PATH`` only
through the config file:

    BLINDER_SCULPT_GPU=1 /opt/blinder-sculpt-accel/bin/python tests/blinder/sculpt_gpu_test.py

``--gpu`` is the same switch. The command needs numpy (the helper venv has
it). It does not need a Blinder binary, a C++ build, or a Cycles GPU kernel.

What it does need:

- This checkout, so ``sculpt_accel.py`` and the sculpt numpy modules import.
- ``/etc/blinder/sculpt_accel.json`` with ``python`` set to the helper venv.
- ``BLINDER_PROVIDERS`` pointing at a providers registry whose ``sculpt_accel``
  command is that adapter plus ``--config /etc/blinder/sculpt_accel.json``,
  and whose ``hardware`` is ``cuda`` or ``mps``.
- The venv from the requirements file, and a GPU that venv can see.

The test runs the providers.json command in a job directory, the same way
the provider pool starts the adapter. smooth, detail_smooth, and inflate
must match the CPU ops within spec §24 (single-pass 1e-6 × bbox diagonal,
iterative 1e-5 × bbox diagonal). fit_silhouette is not bit-stable: the torch
result's mean hard IoU must be at least the CPU distance-field IoU minus
``FIT_IOU_GAP`` (0.05), and the symmetric vertex-to-mesh Hausdorff must be
at most ``FIT_HAUSDORFF_OF_DIAGONAL`` (0.10) times the starting bbox diagonal.
Each op prints device seconds and wall seconds.
"""

from __future__ import annotations

import ast
import builtins
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONFIG_PATH = "/etc/blinder/sculpt_accel.json"
DIFF_TEST = REPO / "tests/blinder/sculpt_fit_diff_test.py"
# fit_silhouette bounds. Stated here and in SCULPT_ACCEL.md. Not spec §24.
FIT_IOU_GAP = 0.05
FIT_HAUSDORFF_OF_DIAGONAL = 0.10


def _enabled() -> bool:
    if "--gpu" in sys.argv[1:]:
        return True
    return os.environ.get("BLINDER_SCULPT_GPU", "").strip().lower() in ("1", "true", "yes")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fail(message: str) -> None:
    print(f"sculpt_gpu FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def _registry():
    raw = os.environ.get("BLINDER_PROVIDERS", "").strip()
    if not raw:
        _fail(
            "BLINDER_PROVIDERS is unset. Point it at the providers.json in "
            "scripts/blinder_agent_kit/providers/SCULPT_ACCEL.md."
        )
    path = Path(raw)
    if not path.is_file():
        _fail(f"BLINDER_PROVIDERS is not a file ({path})")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail(f"providers.json is not JSON ({exc})")
    providers = document.get("providers") if isinstance(document, dict) else None
    spec = providers.get("sculpt_accel") if isinstance(providers, dict) else None
    if not isinstance(spec, dict):
        _fail("providers.json has no sculpt_accel provider")
    command = spec.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(part, str) and part for part in command):
        _fail("sculpt_accel command must be a nonempty list of strings")
    if not Path(command[0]).is_absolute():
        _fail("sculpt_accel command[0] must be an absolute path")
    if not any(part.endswith("sculpt_accel.py") for part in command):
        _fail("sculpt_accel command must run sculpt_accel.py")
    if "--config" not in command or CONFIG_PATH not in command:
        _fail(f"sculpt_accel command must include --config {CONFIG_PATH}")
    if "sculpt" not in (spec.get("tasks") or []):
        _fail("sculpt_accel tasks must include sculpt")
    hardware = spec.get("hardware")
    if hardware not in ("cuda", "mps"):
        _fail(f"sculpt_accel hardware must be cuda or mps, got {hardware!r}")
    return command, hardware


def _helper():
    path = Path(CONFIG_PATH)
    if not path.is_file():
        _fail(f"Missing {CONFIG_PATH}. The install doc shows the exact object.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail(f"{CONFIG_PATH} is not JSON ({exc})")
    if not isinstance(payload, dict) or not isinstance(payload.get("python"), str) or not payload["python"].strip():
        _fail(f"{CONFIG_PATH} needs a python string")
    python = payload["python"].strip()
    if not Path(python).is_file():
        _fail(f"helper python is not a file ({python})")
    device = payload.get("device", "cuda")
    if device not in ("cuda", "mps"):
        _fail(f"{CONFIG_PATH} device must be cuda or mps, got {device!r}")
    return python, device


def _mesh(mesh_mod, positions, triangles):
    import numpy as np

    offsets, neighbors, lengths, closed = mesh_mod._build_adjacency(positions, triangles)
    low, high, diagonal = mesh_mod.bbox_of(positions)
    return mesh_mod.MeshArrays(
        positions=np.ascontiguousarray(positions, dtype=np.float64),
        triangles=np.ascontiguousarray(triangles, dtype=np.int32),
        offsets=offsets,
        neighbors=neighbors,
        edge_lengths=lengths,
        closed=closed,
        mean_edge_m=mesh_mod.mean_edge_length(positions, triangles),
        bbox_min=low,
        bbox_max=high,
        diagonal_m=diagonal,
    )


def _save_arrays(directory: Path, arrays, weights) -> list[dict]:
    import numpy as np

    names = {
        "positions.npy": np.ascontiguousarray(arrays.positions, dtype=np.float64),
        "offsets.npy": np.ascontiguousarray(arrays.offsets),
        "neighbors.npy": np.ascontiguousarray(arrays.neighbors),
        "triangles.npy": np.ascontiguousarray(arrays.triangles),
        "weights.npy": np.ascontiguousarray(weights, dtype=np.float64),
    }
    inputs = []
    for name, value in names.items():
        path = directory / name
        np.save(path, value)
        inputs.append({"path": str(path)})
    return inputs


def _plant_reference(directory: Path, positions) -> None:
    import numpy as np

    np.save(directory / "reference.npy", np.ascontiguousarray(positions, dtype=np.float64))


def _run(command, directory: Path, params: dict, inputs: list[dict], runtime: str = "torch") -> tuple[dict, float]:
    import numpy as np

    request = {
        "version": 1,
        "provider": "sculpt_accel",
        "provider_version": "1.0.0",
        "task": "sculpt",
        "parameters": params,
        "inputs": inputs,
    }
    (directory / "request.json").write_text(json.dumps(request), encoding="utf-8")
    started = time.perf_counter()
    completed = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=600, check=False)
    wall = time.perf_counter() - started
    if completed.returncode != 0:
        _fail(
            f"{params.get('op')} helper exited {completed.returncode}: "
            f"{completed.stderr.strip() or completed.stdout.strip()}"
        )
    result_path = directory / "result.json"
    positions_path = directory / "positions.npy"
    if not result_path.is_file() or not positions_path.is_file():
        _fail(f"{params.get('op')} helper did not write result.json and positions.npy")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    metadata = result.get("metadata") if isinstance(result, dict) else None
    if not isinstance(metadata, dict) or metadata.get("runtime") != runtime:
        _fail(f"{params.get('op')} metadata runtime is not {runtime}: {metadata!r}")
    positions = np.load(positions_path)
    return {"positions": positions, "metadata": metadata}, wall


_STUB_HELPER = textwrap.dedent(
    """\
    import json
    import shutil
    from pathlib import Path

    request = json.loads(Path("request.json").read_text(encoding="utf-8"))
    op = request.get("parameters", {}).get("op", "")
    source = Path("reference.npy")
    if not source.is_file():
        raise SystemExit("reference.npy is missing")
    shutil.copyfile(source, "positions.npy")
    Path("result.json").write_text(
        json.dumps(
            {
                "version": 1,
                "artifacts": [{"type": "mesh", "path": "positions.npy"}],
                "metadata": {"runtime": "stub", "op": op, "seconds": 0.0},
            }
        )
        + "\\n",
        encoding="utf-8",
    )
    """
)


def _stub_command() -> list[str]:
    directory = Path(tempfile.mkdtemp(prefix="blinder-sculpt-gpu-stub-"))
    script = directory / "stub_helper.py"
    script.write_text(_STUB_HELPER, encoding="utf-8")
    return [sys.executable, str(script)]


def _limit(accel, op: str, diagonal: float) -> float:
    return float(accel.parity_limit(op, diagonal))


def _compare_positions(op: str, gpu, cpu, diagonal: float, limit: float, wall: float) -> None:
    import numpy as np

    delta = float(np.max(np.abs(np.asarray(gpu["positions"], dtype=np.float64) - np.asarray(cpu, dtype=np.float64))))
    seconds = gpu["metadata"].get("seconds")
    print(
        f"sculpt_gpu {op}: max_abs={delta:.3e} limit={limit:.3e} "
        f"diagonal={diagonal:.6f} device_s={seconds} wall_s={wall:.4f}"
    )
    if not np.isfinite(delta) or delta > limit:
        _fail(f"{op} |GPU-CPU| {delta} exceeds {limit} (spec §24, diagonal {diagonal})")


def _hausdorff(fit, gpu, cpu, triangles) -> float:
    import numpy as np

    left = np.asarray(gpu, dtype=np.float64)
    right = np.asarray(cpu, dtype=np.float64)
    forward = float(np.max(fit._distances_to_mesh(left, right, triangles)))
    backward = float(np.max(fit._distances_to_mesh(right, left, triangles)))
    return max(forward, backward)


def _deterministic(command, device: str, ops, mesh_mod, arrays, weights, runtime: str = "torch") -> None:
    import numpy as np

    cases = [
        (
            "smooth",
            {"op": "smooth", "device": device, "method": "laplacian", "iterations": 4, "lambda": 0.5, "strength": 1.0},
            lambda: ops._smooth(
                {"op": "smooth", "method": "laplacian", "iterations": 4, "lambda": 0.5, "strength": 1.0},
                arrays.positions,
                arrays,
                weights,
                "smooth",
            ),
        ),
        (
            "smooth taubin",
            {
                "op": "smooth",
                "device": device,
                "method": "taubin",
                "iterations": 2,
                "lambda": 0.5,
                "mu": -0.53,
                "strength": 1.0,
            },
            lambda: ops._smooth(
                {"op": "smooth", "method": "taubin", "iterations": 2, "lambda": 0.5, "mu": -0.53, "strength": 1.0},
                arrays.positions,
                arrays,
                weights,
                "smooth",
            ),
        ),
        (
            "detail_smooth",
            {
                "op": "detail_smooth",
                "device": device,
                "method": "frequency_split",
                "steps": mesh_mod.smooth_iterations(4.0 * arrays.mean_edge_m, arrays.mean_edge_m),
                "strength": 0.5,
            },
            lambda: ops._detail(
                {"op": "detail_smooth", "cutoff": 4.0 * arrays.mean_edge_m, "strength": 0.5},
                arrays.positions,
                arrays,
                weights,
                "detail_smooth",
            )[0],
        ),
        (
            "inflate",
            {"op": "inflate", "device": device, "amount_m": 0.01, "strength": 1.0},
            lambda: ops._inflate(
                {"op": "inflate", "amount_m": 0.01, "strength": 1.0},
                arrays.positions,
                arrays,
                weights,
                "inflate",
            ),
        ),
        (
            "inflate volume_pct",
            {
                "op": "inflate",
                "device": device,
                "volume_pct": 5.0,
                "strength": 1.0,
                "diagonal_m": arrays.diagonal_m,
            },
            lambda: ops._inflate(
                {"op": "inflate", "volume_pct": 5.0, "strength": 1.0},
                arrays.positions,
                arrays,
                weights,
                "inflate",
            ),
        ),
    ]
    for label, params, cpu_fn in cases:
        cpu = cpu_fn()
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, weights)
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        op = params["op"]
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, _limit(ops_accel(ops), op, arrays.diagonal_m), wall)
        if not np.isfinite(gpu["positions"]).all():
            _fail(f"{label} produced a non-finite mesh")


def ops_accel(ops):
    """Parity limits live on the provider module. Importing ops already loaded the package."""
    import blinder.sculpt.accel as accel

    return accel


def _fit(command, device: str, diff_test, fit, diff, mesh_mod, positions, triangles, weights, runtime: str = "torch") -> None:
    import numpy as np

    views = diff_test._views(diff, positions, triangles)
    cpu_positions, cpu_iou = diff_test._replay_cpu(fit, diff, positions, triangles, weights, views)
    if cpu_iou is None:
        _fail("CPU distance-field fit did not score")
    params = {
        "op": "fit_silhouette",
        "device": device,
        "iterations": 30,
        "allow_worse": False,
        "strength": 1.0,
        "views": [
            {"mask": f"view_{index}.npy", "projection": view["projection"].tolist()}
            for index, view in enumerate(views)
        ],
    }
    with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-fit-") as name:
        directory = Path(name)
        arrays = _mesh(mesh_mod, positions, triangles)
        inputs = _save_arrays(directory, arrays, weights)
        _plant_reference(directory, cpu_positions)
        for index, view in enumerate(views):
            mask_path = directory / f"view_{index}.npy"
            np.save(mask_path, np.ascontiguousarray(view["mask"]))
            inputs.append({"path": str(mask_path)})
        gpu, wall = _run(command, directory, params, inputs, runtime)
    gpu_positions = np.asarray(gpu["positions"], dtype=np.float64)
    gpu_iou = diff.mean_hard_iou(gpu_positions, triangles, views)
    if gpu_iou is None:
        _fail("GPU fit_silhouette left the mesh off the silhouette views")
    diagonal = float(np.linalg.norm(positions.max(axis=0) - positions.min(axis=0)))
    hausdorff = _hausdorff(fit, gpu_positions, cpu_positions, triangles)
    hausdorff_limit = FIT_HAUSDORFF_OF_DIAGONAL * diagonal
    seconds = gpu["metadata"].get("seconds")
    print(
        f"sculpt_gpu fit_silhouette: gpu_iou={gpu_iou:.6f} cpu_iou={cpu_iou:.6f} "
        f"iou_gap={FIT_IOU_GAP} hausdorff={hausdorff:.6e} hausdorff_limit={hausdorff_limit:.6e} "
        f"device_s={seconds} wall_s={wall:.4f}"
    )
    if gpu["metadata"].get("runtime") != runtime:
        _fail(f"fit_silhouette did not report runtime {runtime}")
    if gpu_iou + FIT_IOU_GAP < cpu_iou:
        _fail(
            f"fit_silhouette GPU IoU {gpu_iou} is more than {FIT_IOU_GAP} below the CPU IoU {cpu_iou}"
        )
    if not np.isfinite(hausdorff) or hausdorff > hausdorff_limit:
        _fail(
            f"fit_silhouette Hausdorff {hausdorff} exceeds {FIT_HAUSDORFF_OF_DIAGONAL} × diagonal ({hausdorff_limit})"
        )


def _grid(mesh_mod, numpy):
    side = 6
    coords = numpy.linspace(-0.5, 0.5, side)
    positions = numpy.array([(x, y, 0.02 * numpy.sin(x * 3.0) * numpy.cos(y * 3.0)) for y in coords for x in coords], dtype=numpy.float64)
    faces = []
    for row in range(side - 1):
        for col in range(side - 1):
            index = row * side + col
            faces.append((index, index + 1, index + side))
            faces.append((index + 1, index + side + 1, index + side))
    triangles = numpy.array(faces, dtype=numpy.int32)
    return _mesh(mesh_mod, positions, triangles), triangles


def _brush_case(mesh_mod, numpy):
    """Grid, plus one weight-0 vertex. Shared by the stub path and the GPU run."""
    arrays, _triangles = _grid(mesh_mod, numpy)
    weights = numpy.ones(len(arrays.positions), dtype=numpy.float64)
    weights[0] = 0.0
    return arrays, weights


def _bundled_python(blinder: Path) -> Path | None:
    """Python next to an installed ``blinder`` binary. That interpreter has numpy."""
    root = blinder.resolve().parent
    directories = [root / "resources" / "python" / "bin", root / "python" / "bin"]
    for directory in directories:
        for name in ("python3.13", "python3"):
            candidate = directory / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        if directory.is_dir():
            found = [
                path for path in sorted(directory.glob("python3*"))
                if path.is_file() and os.access(path, os.X_OK)
            ]
            if found:
                return found[-1]
    return None


def _ensure_numpy() -> None:
    """Use this Python when it has numpy. Otherwise re-exec with Blender's.

    ``run_suite.py`` launches this file with the host interpreter and passes
    the ``blinder`` binary. That host Python has no numpy. The stub path still
    builds the comparison inputs, so it needs the bundled interpreter.
    """
    try:
        importlib.import_module("numpy")
    except ImportError:
        pass
    else:
        return
    if len(sys.argv) < 2:
        _fail(
            "numpy is not installed for this Python. "
            "Pass the blinder binary so the test can use its bundled interpreter."
        )
    python = _bundled_python(Path(sys.argv[1]))
    if python is None:
        _fail(f"numpy is missing and no bundled Python was found beside {sys.argv[1]}")
    script = str(Path(__file__).resolve())
    os.execv(str(python), [str(python), script, *sys.argv[1:]])


def _case_inputs():
    """Meshes the helper comparison uses. No torch, no config, no device.

    The skipped CI path calls this. ``numpy.random.default_rng`` is the call
    SteamBox hit; building the inputs here fails that mistake before a GPU run.
    """
    import numpy as np

    diff_test = _load(DIFF_TEST, "sculpt_fit_diff_for_gpu")
    fit, accel, _run_mod = diff_test._install_blinder()
    import blinder.sculpt.mesh as mesh_mod
    import blinder.sculpt.ops as ops
    import blinder.sculpt.strokes as strokes

    if "torch" in sys.modules:
        _fail("the comparison driver imported torch; only the helper process may import it")
    positions, triangles = diff_test._icosphere()
    rng = np.random.default_rng(0)
    noisy = positions + rng.normal(0.0, 0.01, positions.shape)
    weights = np.ones(len(noisy), dtype=np.float64)
    arrays = _mesh(mesh_mod, noisy, triangles)
    brush_arrays, brush_weights = _brush_case(mesh_mod, np)
    fit_weights = np.ones(len(positions), dtype=np.float64)
    for label, block in (("deformed", arrays.positions), ("brush", brush_arrays.positions)):
        if not np.isfinite(block).all():
            _fail(f"{label} GPU inputs are not finite")
    if len(arrays.positions) != len(weights) or len(brush_arrays.positions) != len(brush_weights):
        _fail("GPU inputs dropped vertices")
    return {
        "diff_test": diff_test,
        "fit": fit,
        "accel": accel,
        "mesh_mod": mesh_mod,
        "ops": ops,
        "strokes": strokes,
        "positions": positions,
        "triangles": triangles,
        "arrays": arrays,
        "weights": weights,
        "fit_weights": fit_weights,
        "brush_arrays": brush_arrays,
        "brush_weights": brush_weights,
    }


def _brushes(command, device: str, ops, strokes, arrays, weights, runtime: str = "torch") -> None:
    import numpy as np
    path = [[-0.4, 0.0, 0.1], [0.0, 0.0, 0.1], [0.4, 0.15, 0.1]]
    cases = [
        (
            "clay",
            {"op": "clay", "amount_m": 0.02, "plane": "local_avg", "accumulate": False, "strength": 1.0},
        ),
        (
            "clay path",
            {
                "op": "clay",
                "amount_m": 0.015,
                "path": path,
                "radius_m": 0.25,
                "plane": "local_avg",
                "accumulate": True,
                "falloff": {"curve": "smooth", "hardness": 0.2},
                "strength": 0.8,
            },
        ),
        (
            "crease",
            {
                "op": "crease",
                "path": path,
                "radius_m": 0.3,
                "depth_m": 0.02,
                "profile": "round",
                "sharp_edge": False,
                "strength": 1.0,
            },
        ),
        (
            "pinch",
            {
                "op": "pinch",
                "path": path,
                "radius_m": 0.45,
                "pinch": 0.4,
                "depth_m": 0.005,
                "profile": "v",
                "sharp_edge": False,
                "strength": 1.0,
            },
        ),
    ]
    for label, spec in cases:
        packed = strokes.helper_parameters(spec, label)
        params = dict(packed)
        params["device"] = device
        if spec["op"] == "clay":
            cpu = strokes.apply_clay(spec, arrays.positions, arrays, weights, label)
        else:
            cpu = strokes.apply_crease(spec, arrays.positions, arrays, weights, label, kind=spec["op"])
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-brush-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, weights)
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), spec["op"], arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][0], arrays.positions[0]):
            _fail(f"{label} moved the weight-0 vertex")


def _shape_cloud(mesh_mod, numpy):
    corners = [(x, y, z) for x in (0.0, 2.0) for y in (0.1, 0.6) for z in (-0.05, 0.15)]
    corners.append((5.0, 5.0, 5.0))
    positions = numpy.array(corners, dtype=numpy.float64)
    triangles = numpy.array([[0, 1, 2], [0, 2, 3]], dtype=numpy.int32)
    arrays = _mesh(mesh_mod, positions, triangles)
    weights = numpy.ones(len(positions), dtype=numpy.float64)
    weights[3] = 0.5
    weights[-1] = 0.0
    return arrays, weights


def _shapes(command, device: str, ops, mesh_mod, runtime: str = "torch") -> None:
    import numpy as np

    import blinder.sculpt.shape as shape

    arrays, weights = _shape_cloud(mesh_mod, np)
    cases = [
        {"op": "offset", "vector": [0, 2, 0], "amount_m": 0.02, "strength": 1.0},
        {"op": "grab", "delta": [0.1, -0.02, 0.0], "mode": "rigid", "strength": 1.0},
        {"op": "grab", "from": [0, 0, 0], "to": [0.05, 0.0, -0.02], "mode": "elastic", "strength": 0.8},
        {"op": "scale_region", "pivot": "centroid", "scale": 1.25, "frame": "object", "strength": 1.0},
        {"op": "scale_region", "pivot": [1.0, 0.3, 0.05], "scale": [1.0, 0.5, 2.0], "frame": "region_pca", "strength": 0.6},
        {"op": "rotate", "axis": [0, 0, 1], "pivot": "centroid", "angle_deg": 30, "strength": 1.0},
        {"op": "twist", "axis": [1, 0, 0], "pivot": "centroid", "angle_deg": 45, "strength": 1.0},
        {"op": "twist", "axis": [0, 1, 0], "pivot": [1, 0.35, 0.05], "angle_deg": -20, "profile": {"curve": "smooth", "hardness": 0.25}, "strength": 1.0},
        {"op": "bend", "axis": [0, 1, 0], "pivot": "centroid", "angle_deg": 40, "strength": 1.0},
        {"op": "flatten", "plane": "fit", "amount": 0.5, "strength": 1.0},
        {"op": "flatten", "plane": {"point": [0, 0, 0], "normal": [0, 0, 2]}, "amount": 1.0, "strength": 1.0},
    ]
    for spec in cases:
        label = spec["op"]
        packed = shape.helper_parameters(spec, label)
        params = dict(packed)
        params["device"] = device
        cpu = shape.apply_shape(label, spec, arrays.positions, arrays, weights, label)
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-shape-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, weights)
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), label, arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][-1], arrays.positions[-1]):
            _fail(f"{label} moved the weight-0 vertex")


def _neighborhood_weights(numpy, weights):
    local = numpy.array(weights, dtype=numpy.float64, copy=True)
    local[0] = 0.0
    if len(local) > 2:
        local[1] = 0.4
    return local


def _neighborhood_cases(command, device: str, ops, arrays, weights, cases, runtime: str) -> None:
    import numpy as np

    import blinder.sculpt.shape as shape

    for spec in cases:
        label = spec["op"]
        packed = shape.helper_parameters(spec, label)
        params = dict(packed)
        params["device"] = device
        cpu = shape.apply_shape(label, spec, arrays.positions, arrays, weights, label)
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-neighborhood-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, weights)
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), label, arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][0], arrays.positions[0]):
            _fail(f"{label} moved the weight-0 vertex")


def _neighborhood(command, device: str, ops, grid, grid_weights, sphere, sphere_weights, runtime: str = "torch") -> None:
    """Neighborhood ops. Fill needs the wavy grid; blob needs a closed volume."""
    import numpy as np

    surface = [
        {"op": "draw", "amount_m": 0.02, "dir": "normal", "strength": 1.0},
        {"op": "draw", "amount_m": -0.01, "dir": "avg_normal", "strength": 0.5},
        {"op": "draw", "amount_m": 0.015, "dir": [0.0, 0.0, 1.0], "strength": 1.0},
        {"op": "fill", "level": "surround", "strength": 1.0},
        {"op": "fill", "level": "surround", "max_depth_m": 0.001, "strength": 1.0},
        {"op": "scrape", "plane": "surround", "strength": 1.0},
        {
            "op": "scrape",
            "plane": {"point": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, 1.0]},
            "max_depth_m": 0.002,
            "strength": 0.8,
        },
        {"op": "relax", "mode": "tangential", "iterations": 4, "strength": 0.6},
    ]
    volume = [
        {"op": "blob", "amount_m": 0.01, "roundness": 0.0, "strength": 1.0},
        {"op": "blob", "amount_m": 0.008, "roundness": 1.0, "strength": 1.0},
        {"op": "blob", "amount_m": 0.006, "roundness": 0.35, "strength": 0.7},
    ]
    _neighborhood_cases(command, device, ops, grid, _neighborhood_weights(np, grid_weights), surface, runtime)
    _neighborhood_cases(command, device, ops, sphere, _neighborhood_weights(np, sphere_weights), volume, runtime)


def _detail(command, device: str, ops, arrays, weights, runtime: str = "torch") -> None:
    """Noise, stamps, wear, and pattern. The hash is SplitMix64 on both sides."""
    import numpy as np

    import blinder.sculpt.detail as detail

    local = np.array(weights, dtype=np.float64, copy=True)
    local[0] = 0.0
    if len(local) > 2:
        local[1] = 0.35
    cases = [
        {"op": "noise_displace", "amplitude_m": 0.01, "wavelength_m": 0.2, "seed": 7, "strength": 1.0},
        {"op": "noise_displace", "amplitude_m": -0.004, "wavelength_m": 0.05, "seed": -3, "strength": 0.5},
        {"op": "scatter_stamp", "count": 4, "radius_m": 0.18, "amount_m": 0.01, "seed": 3, "strength": 1.0},
        {"op": "scatter_stamp", "count": 8, "radius_m": 0.35, "amount_m": -0.006, "seed": 11, "strength": 0.8},
        {"op": "wear", "depth_m": 0.004, "strength": 1.0},
        {"op": "wear", "depth_m": 0.002, "strength": 0.4},
        {"op": "pattern", "kind": "stripes", "amplitude_m": 0.008, "wavelength_m": 0.25, "axis": "z", "strength": 1.0},
        {"op": "pattern", "kind": "checker", "amplitude_m": 0.005, "wavelength_m": 0.23, "axis": "x", "strength": 1.0},
    ]
    for spec in cases:
        label = spec["op"]
        packed = detail.helper_parameters(spec, label)
        params = dict(packed)
        params["device"] = device
        cpu = detail.apply_detail(label, spec, arrays.positions, arrays, local, label)
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-detail-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, local)
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), label, arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][0], arrays.positions[0]):
            _fail(f"{label} moved the weight-0 vertex")


def _fit_mesh(command, device: str, ops, mesh_mod, positions, triangles, runtime: str = "torch") -> None:
    """fit_mesh closest-point. Same vertex count copies the target; a different count searches."""
    import numpy as np
    import blinder.sculpt.fit as fit

    extra = np.array([[0.8, 0.1, -0.2], [-0.4, 0.7, 0.2], [0.0, -0.9, 0.3], [0.2, 0.2, 0.9]], dtype=np.float64)
    cases = (
        ("fit_mesh same", positions * 1.08, triangles, 0, positions, triangles, 4, 1.0),
        ("fit_mesh closest", extra, np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32), 1, positions, triangles, 3, 0.6),
    )
    for label, source, source_tri, held, target, target_tri, iterations, strength in cases:
        arrays = _mesh(mesh_mod, source, source_tri)
        weights = np.ones(len(source), dtype=np.float64)
        weights[held] = 0.0
        cpu, _warning, _info = fit._solve_fit_mesh(
            source, source_tri, target, target_tri, weights, iterations, False, strength, "fit"
        )
        params = {
            "op": "fit_mesh",
            "device": device,
            "iterations": iterations,
            "allow_worse": False,
            "strength": strength,
            "target_positions": "target_positions.npy",
            "target_triangles": "target_triangles.npy",
        }
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-fit-mesh-") as name:
            directory = Path(name)
            inputs = _save_arrays(directory, arrays, weights)
            target_positions = directory / "target_positions.npy"
            target_triangles = directory / "target_triangles.npy"
            np.save(target_positions, np.ascontiguousarray(target, dtype=np.float64))
            np.save(target_triangles, np.ascontiguousarray(target_tri, dtype=np.int32))
            inputs.append({"path": str(target_positions)})
            inputs.append({"path": str(target_triangles)})
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), "fit_mesh", arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][held], arrays.positions[held]):
            _fail(f"{label} moved the weight-0 vertex")


def _write_stroke_brush(folder: Path, payload: dict, alpha) -> None:
    import json

    import blinder.sculpt.brushes as brushes

    body = dict(payload)
    if alpha is None:
        body["alpha"] = {}
    else:
        (folder / "alpha.png").write_bytes(brushes.encode_png(alpha))
        body["alpha"] = {"image": "alpha.png"}
    (folder / "dab.json").write_text(json.dumps(body), encoding="utf-8")


def _stroke(command, device: str, ops, arrays, weights, runtime: str = "torch") -> None:
    """Stamp and tube strokes. The host writes the brush image; the helper builds the dabs."""
    import numpy as np
    import blinder.sculpt.strokes as strokes

    stroke_path = [[-0.35, 0.0, 0.05], [0.35, 0.1, 0.05]]
    alpha = np.array(
        [
            [0.0, 0.2, 0.8, 1.0],
            [0.1, 0.4, 0.6, 0.9],
            [0.0, 0.5, 0.5, 0.2],
            [1.0, 0.7, 0.3, 0.0],
        ],
        dtype=np.float64,
    )
    cases = (
        (
            "stroke stamp",
            {
                "base": {"op": "clay", "amount_m": 0.02, "plane": "local_avg", "accumulate": False},
                "falloff": {"curve": "constant", "hardness": 0},
                "mapping": {"mode": "stamp"},
                "noise": {"kind": "none", "amplitude_m": 0, "scale_m": 0.05, "seed": 0},
            },
            None,
            0.28,
            0.5,
            1.0,
        ),
        (
            "stroke alpha",
            {
                "base": {"op": "clay", "amount_m": 0.015, "plane": "local_avg", "accumulate": True},
                "falloff": {"curve": "smooth", "hardness": 0.2},
                "mapping": {"mode": "stamp"},
                "noise": {"kind": "none", "amplitude_m": 0, "scale_m": 0.05, "seed": 1},
            },
            alpha,
            0.34,
            0.35,
            0.8,
        ),
        (
            "stroke tube",
            {
                "base": {"op": "clay", "amount_m": -0.01, "plane": "local_avg", "accumulate": False},
                "falloff": {"curve": "linear", "hardness": 0},
                "mapping": {"mode": "tube"},
                "noise": {"kind": "none", "amplitude_m": 0, "scale_m": 0.05, "seed": 0},
            },
            alpha,
            0.22,
            0.25,
            1.0,
        ),
        (
            "stroke pinch",
            {
                "base": {"op": "pinch", "pinch": 0.4, "depth_m": 0.004, "profile": "round", "sharp_edge": False},
                "falloff": {"curve": "smooth", "hardness": 0},
                "mapping": {"mode": "stamp"},
                "noise": {"kind": "value", "amplitude_m": 0.002, "scale_m": 0.07, "seed": 7},
            },
            None,
            0.3,
            0.6,
            1.0,
        ),
    )
    for label, payload, image, radius, spacing, strength in cases:
        with tempfile.TemporaryDirectory(prefix="blinder-sculpt-gpu-stroke-") as name:
            directory = Path(name)
            _write_stroke_brush(directory, payload, image)
            spec = {
                "op": "stroke",
                "brush": "dab",
                "directory": str(directory),
                "path": stroke_path,
                "radius_m": radius,
                "spacing": spacing,
                "strength": strength,
            }
            cpu = strokes.apply_stroke(spec, arrays.positions, arrays, weights, label)
            params = strokes.pack_stroke(spec, label, directory)
            params["device"] = device
            inputs = _save_arrays(directory, arrays, weights)
            if isinstance(params.get("alpha"), str):
                inputs.append({"path": str(directory / params["alpha"])})
            _plant_reference(directory, cpu)
            gpu, wall = _run(command, directory, params, inputs, runtime)
        limit = _limit(ops_accel(ops), "stroke", arrays.diagonal_m)
        _compare_positions(label, gpu, cpu, arrays.diagonal_m, limit, wall)
        if float(np.max(np.abs(cpu - arrays.positions))) < 1e-8:
            _fail(f"{label} CPU reference did not move the mesh")
        if not np.allclose(gpu["positions"][0], arrays.positions[0]):
            _fail(f"{label} moved the weight-0 vertex")


def run() -> None:
    try:
        importlib.import_module("numpy")
    except ImportError:
        _fail(
            "This command needs numpy. Run it with the helper venv: "
            "BLINDER_SCULPT_GPU=1 /opt/blinder-sculpt-accel/bin/python tests/blinder/sculpt_gpu_test.py"
        )
    command, hardware = _registry()
    python, device = _helper()
    if device != hardware:
        _fail(f"{CONFIG_PATH} device is {device} but providers.json hardware is {hardware}")
    print(f"sculpt_gpu: command={' '.join(command)}")
    print(f"sculpt_gpu: helper={python} device={device}")
    built = _case_inputs()
    diff_test = built["diff_test"]
    accel = built["accel"]
    mesh_mod = built["mesh_mod"]
    ops = built["ops"]
    strokes = built["strokes"]
    _deterministic(command, device, ops, mesh_mod, built["arrays"], built["weights"], "torch")
    _brushes(command, device, ops, strokes, built["brush_arrays"], built["brush_weights"], "torch")
    _shapes(command, device, ops, mesh_mod, "torch")
    _neighborhood(
        command,
        device,
        ops,
        built["brush_arrays"],
        built["brush_weights"],
        built["arrays"],
        built["weights"],
        "torch",
    )
    _detail(command, device, ops, built["arrays"], built["weights"], "torch")
    _fit_mesh(command, device, ops, mesh_mod, built["arrays"].positions, built["arrays"].triangles, "torch")
    _stroke(command, device, ops, built["brush_arrays"], built["brush_weights"], "torch")
    diff = diff_test._load(diff_test.DIFF, "fit_silhouette_diff_gpu")
    _fit(
        command,
        device,
        diff_test,
        built["fit"],
        diff,
        mesh_mod,
        built["positions"],
        built["triangles"],
        built["fit_weights"],
        "torch",
    )
    if accel.PARITY_SINGLE_PASS != 1e-6 or accel.PARITY_ITERATIVE != 1e-5:
        _fail("spec §24 constants changed")
    print("sculpt_gpu: passed")


def _bindings(node, found: set[str]) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        found.add(node.name)
        return
    if isinstance(node, ast.Lambda):
        return
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        for child in ast.walk(node):
            if isinstance(child, ast.NamedExpr) and isinstance(child.target, ast.Name):
                found.add(child.target.id)
        return
    if isinstance(node, ast.ExceptHandler):
        if node.name:
            found.add(node.name)
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        found.add(node.id)
        return
    if isinstance(node, ast.Import):
        for alias in node.names:
            found.add(alias.asname or alias.name.split(".")[0])
        return
    if isinstance(node, ast.ImportFrom):
        for alias in node.names:
            if alias.name != "*":
                found.add(alias.asname or alias.name)
        return
    for child in ast.iter_child_nodes(node):
        _bindings(child, found)


def _loads(node, scope: set[str], problems: list[str]) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        _check_function(node, scope, problems)
        return
    if isinstance(node, ast.Lambda):
        inner = set(scope)
        for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
            inner.add(arg.arg)
        _loads(node.body, inner, problems)
        return
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        _check_comp(node, scope, problems)
        return
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        if node.id not in scope:
            problems.append(f"line {node.lineno}: undefined name {node.id!r}")
        return
    for child in ast.iter_child_nodes(node):
        _loads(child, scope, problems)


def _check_comp(node, scope: set[str], problems: list[str]) -> None:
    current = set(scope)
    for generator in node.generators:
        _loads(generator.iter, current, problems)
        bound: set[str] = set()
        _bindings(generator.target, bound)
        current |= bound
        for test in generator.ifs:
            _loads(test, current, problems)
    if isinstance(node, ast.DictComp):
        _loads(node.key, current, problems)
        _loads(node.value, current, problems)
        return
    _loads(node.elt, current, problems)


def _check_function(node, parent: set[str], problems: list[str]) -> None:
    scope = set(parent)
    scope.add(node.name)
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        scope.add(arg.arg)
    if node.args.vararg is not None:
        scope.add(node.args.vararg.arg)
    if node.args.kwarg is not None:
        scope.add(node.args.kwarg.arg)
    for default in [*node.args.defaults, *node.args.kw_defaults]:
        if default is not None:
            _loads(default, parent, problems)
    bound: set[str] = set()
    for stmt in node.body:
        _bindings(stmt, bound)
    scope |= bound
    for stmt in node.body:
        _loads(stmt, scope, problems)


def _undefined_names() -> None:
    """Fail CI on an undefined name in this file. No third-party checker."""
    source = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    builtins_ok = set(dir(builtins)) | {"__name__", "__file__"}
    module: set[str] = set(builtins_ok)
    for stmt in tree.body:
        _bindings(stmt, module)
    problems: list[str] = []
    for stmt in tree.body:
        _loads(stmt, module, problems)
    if problems:
        _fail("undefined names in sculpt_gpu_test.py: " + "; ".join(problems))


def _stub() -> None:
    command = _stub_command()
    print(f"sculpt_gpu: stub={' '.join(command)}")
    built = _case_inputs()
    diff_test = built["diff_test"]
    accel = built["accel"]
    mesh_mod = built["mesh_mod"]
    ops = built["ops"]
    strokes = built["strokes"]
    runtime = "stub"
    _deterministic(command, "cpu", ops, mesh_mod, built["arrays"], built["weights"], runtime)
    _brushes(command, "cpu", ops, strokes, built["brush_arrays"], built["brush_weights"], runtime)
    _shapes(command, "cpu", ops, mesh_mod, runtime)
    _neighborhood(
        command,
        "cpu",
        ops,
        built["brush_arrays"],
        built["brush_weights"],
        built["arrays"],
        built["weights"],
        runtime,
    )
    _detail(command, "cpu", ops, built["arrays"], built["weights"], runtime)
    _fit_mesh(command, "cpu", ops, mesh_mod, built["arrays"].positions, built["arrays"].triangles, runtime)
    _stroke(command, "cpu", ops, built["brush_arrays"], built["brush_weights"], runtime)
    diff = diff_test._load(diff_test.DIFF, "fit_silhouette_diff_stub")
    _fit(
        command,
        "cpu",
        diff_test,
        built["fit"],
        diff,
        mesh_mod,
        built["positions"],
        built["triangles"],
        built["fit_weights"],
        runtime,
    )
    if accel.PARITY_SINGLE_PASS != 1e-6 or accel.PARITY_ITERATIVE != 1e-5:
        _fail("spec §24 constants changed")
    if "torch" in sys.modules:
        _fail("the stub comparison imported torch")
    print(
        "sculpt_gpu: stub passed. Set BLINDER_SCULPT_GPU=1 to compare a real "
        "cuda or mps helper. See scripts/blinder_agent_kit/providers/SCULPT_ACCEL.md."
    )


def main() -> None:
    _undefined_names()
    _ensure_numpy()
    if not _enabled():
        _stub()
        return
    run()


if __name__ == "__main__":
    main()

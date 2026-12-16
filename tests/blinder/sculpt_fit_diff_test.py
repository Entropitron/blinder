#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Differentiable fit_silhouette, proven with numpy. No torch and no GPU.

``--contract`` compares the helper's numpy soft-IoU step with the CPU
distance-field ``fit_silhouette`` on one coarse mesh and two masks. The
differentiable step's hard silhouette IoU must match or beat the CPU step.
Iterations stay capped at 30. A worse CPU re-score is ``GOAL_WORSE``.

CUDA versus this numpy step is a manual SteamBox comparison. This file does
not download torch and does not import it.

    python3 tests/blinder/sculpt_fit_diff_test.py --contract
    python3 tests/blinder/sculpt_fit_diff_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DIFF = REPO / "scripts/blinder_agent_kit/providers/fit_silhouette_diff.py"
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/sculpt_accel.py"
MODULES = REPO / "scripts" / "modules"
CONFIG_PATH = "/etc/blinder/sculpt_accel.json"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_blinder():
    """Import sculpt without executing blinder/__init__.py (that needs _bpy)."""
    if "blinder.sculpt.fit" in sys.modules and "blinder.sculpt.run" in sys.modules:
        return (
            sys.modules["blinder.sculpt.fit"],
            sys.modules["blinder.sculpt.accel"],
            sys.modules["blinder.sculpt.run"],
        )
    sys.path.insert(0, str(MODULES))
    blinder = sys.modules.get("blinder")
    if blinder is None:
        blinder = types.ModuleType("blinder")
        blinder.__path__ = [str(MODULES / "blinder")]
        blinder.__package__ = "blinder"
        sys.modules["blinder"] = blinder
    reconstruct = types.ModuleType("blinder.reconstruct")

    def _project(points, matrix):
        import numpy as np

        matrix = np.asarray(matrix, dtype=np.float64)
        projected = np.asarray(points, dtype=np.float64) @ matrix[:, :3].T + matrix[:, 3]
        depth = projected[:, 2]
        uv = projected[:, :2] / np.where(depth > 0.0, depth, 1.0)[:, None]
        return uv, depth > 0.0

    reconstruct._project = _project
    sys.modules["blinder.reconstruct"] = reconstruct
    import blinder.sculpt.accel as accel
    import blinder.sculpt.fit as fit

    return fit, accel, sys.modules["blinder.sculpt.run"]


def _icosphere(radius: float = 0.5):
    import numpy as np

    phi = (1.0 + 5.0 ** 0.5) / 2.0
    verts = np.array(
        [
            [-1, phi, 0],
            [1, phi, 0],
            [-1, -phi, 0],
            [1, -phi, 0],
            [0, -1, phi],
            [0, 1, phi],
            [0, -1, -phi],
            [0, 1, -phi],
            [phi, 0, -1],
            [phi, 0, 1],
            [-phi, 0, -1],
            [-phi, 0, 1],
        ],
        dtype=np.float64,
    )
    verts *= radius / np.linalg.norm(verts, axis=1)[:, None]
    faces = [
        [0, 11, 5],
        [0, 5, 1],
        [0, 1, 7],
        [0, 7, 10],
        [0, 10, 11],
        [1, 5, 9],
        [5, 11, 4],
        [11, 10, 2],
        [10, 7, 6],
        [7, 1, 8],
        [3, 9, 4],
        [3, 4, 2],
        [3, 2, 6],
        [3, 6, 8],
        [3, 8, 9],
        [4, 9, 5],
        [2, 4, 11],
        [6, 2, 10],
        [8, 6, 7],
        [9, 8, 1],
    ]
    cache = {}
    out = [row.tolist() for row in verts]

    def mid(i, j):
        key = (i, j) if i < j else (j, i)
        if key not in cache:
            point = 0.5 * (np.array(out[i]) + np.array(out[j]))
            point *= radius / np.linalg.norm(point)
            cache[key] = len(out)
            out.append(point.tolist())
        return cache[key]

    divided = []
    for a, b, c in faces:
        ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
        divided.extend(((a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)))
    return np.asarray(out, dtype=np.float64), np.asarray(divided, dtype=np.int32)


def _projection(axis: int, scale: float, center: float):
    import numpy as np

    matrix = np.zeros((3, 4), dtype=np.float64)
    free = [index for index in range(3) if index != axis]
    matrix[0, free[0]] = scale
    matrix[1, free[1]] = -scale
    matrix[0, 3] = center
    matrix[1, 3] = center
    matrix[2, 3] = 1.0
    return matrix


def _views(diff, positions, triangles):
    target = positions * __import__("numpy").array([1.22, 0.84, 1.08])
    views = []
    for axis in (0, 1):
        camera = _projection(axis, 40.0, 32.0)
        uv, front = diff.project(target, camera)
        if not bool(front.all()):
            raise AssertionError("target left the camera")
        mask = diff.rasterize_mask(uv, triangles, 64, 64)
        if int(mask.sum()) < 10:
            raise AssertionError("mask is empty")
        views.append({"mask": mask, "projection": camera})
    return views


def _view_ious(diff, positions, triangles, views):
    scores = []
    for view in views:
        uv, front = diff.project(positions, view["projection"])
        if not bool(front.all()):
            return None
        rendered = diff.rasterize_mask(uv, triangles, int(view["mask"].shape[0]), int(view["mask"].shape[1]))
        scores.append(diff.silhouette_iou(rendered, view["mask"]))
    return scores


def _replay_cpu(fit, diff, positions, triangles, weights, views):
    """The CPU distance-field loop, scored with the same hard IoU."""
    import numpy as np

    fields = []
    matrices = []
    for view in views:
        distance = fit._signed_distance(view["mask"])
        gradient_v, gradient_u = np.gradient(distance)
        fields.append({
            "distance": distance,
            "gradient_u": gradient_u,
            "gradient_v": gradient_v,
            "width": int(view["mask"].shape[1]),
            "height": int(view["mask"].shape[0]),
        })
        matrices.append(view["projection"])
    current = np.array(positions, dtype=np.float64, copy=True)
    scores = _view_ious(diff, current, triangles, views)
    best = float(sum(scores) / len(scores))
    for _ in range(fit.MAX_ITERATIONS):
        delta = fit._displacement(current, triangles, fields, matrices, weights, 1.0)
        chosen = None
        for scale in fit._SCALES:
            proposed = fit._candidate(current, delta, scale)
            trial = _view_ious(diff, proposed, triangles, views)
            if trial is None:
                continue
            mean = float(sum(trial) / len(trial))
            if mean > best + fit._BETTER:
                chosen = (mean, proposed, trial)
                if scale == 1.0:
                    break
        if chosen is None:
            break
        mean, proposed, trial = chosen
        current = proposed
        best = mean
        if min(trial) >= fit._STOP_IOU:
            break
    return current, best


def _gradient_matches(diff, positions, triangles, view) -> float:
    import numpy as np

    uv, front = diff.project(positions, view["projection"])
    if not bool(front.all()):
        raise AssertionError("gradient view is behind the camera")
    analytic = diff._view_gradient(uv, triangles, view["mask"])
    index = int(np.argmax(np.linalg.norm(analytic, axis=1)))
    eps = 1e-2
    numeric = np.zeros(2, dtype=np.float64)
    for axis in range(2):
        plus = uv.copy()
        minus = uv.copy()
        plus[index, axis] += eps
        minus[index, axis] -= eps
        numeric[axis] = (
            diff.soft_loss(plus, triangles, view["mask"]) - diff.soft_loss(minus, triangles, view["mask"])
        ) / (2.0 * eps)
    scale = max(float(np.linalg.norm(numeric)), 1e-12)
    return float(np.linalg.norm(numeric - analytic[index]) / scale)


def _gate(fit) -> None:
    import numpy as np

    start = np.zeros((2, 3), dtype=np.float64)
    moved = np.ones((2, 3), dtype=np.float64)
    helper = {
        "loss": [0.2],
        "silhouette_iou": [0.8],
        "goal": {"allow_worse": False, "committed_iterations": 3, "iterations": 4},
        "warning": {"code": "GOAL_WORSE", "message": "later step"},
    }
    kept, warning, info = fit.gate_helper_score(0.5, 0.8, False, helper, start, moved)
    if not np.array_equal(kept, moved) or warning["code"] != "GOAL_WORSE":
        raise AssertionError((warning, info))
    if info["goal"]["committed_iterations"] != 3 or info["goal"]["cpu_silhouette_iou"] != 0.8:
        raise AssertionError(info["goal"])
    refused, warning, info = fit.gate_helper_score(0.5, 0.4, False, helper, start, moved)
    if not np.array_equal(refused, start) or warning["code"] != "GOAL_WORSE":
        raise AssertionError(warning)
    if info["goal"]["committed_iterations"] != 0 or info["silhouette_iou"][-1] != 0.4:
        raise AssertionError(info)
    allowed, warning, info = fit.gate_helper_score(0.5, 0.4, True, None, start, moved)
    if warning is not None or not np.array_equal(allowed, moved):
        raise AssertionError((warning, info))
    missed, warning, _info = fit.gate_helper_score(0.5, None, False, None, start, moved)
    if not np.array_equal(missed, start) or warning["code"] != "GOAL_WORSE":
        raise AssertionError(warning)


def _missing_helper(accel, sculpt_run) -> None:
    class Empty:
        def catalog(self):
            return {"providers": {}}

    class Worker:
        providers = Empty()

    cpu = accel.plan_device("cpu", Empty())
    if cpu.hardware is not None or cpu.error is not None:
        raise AssertionError("cpu selected the helper")
    auto = accel.plan_device("auto", Empty())
    if auto.hardware is not None or auto.warning["code"] != "DEVICE_FALLBACK":
        raise AssertionError(auto.warning)
    for name in ("cuda", "mps"):
        ran = sculpt_run.run(
            Worker(),
            object="NotLookedUp",
            ops=[{"op": "fit_silhouette", "iterations": 1, "views": []}],
            device=name,
        )
        if ran.get("ok") is not False or ran["error"]["code"] != "DEPENDENCY_MISSING":
            raise AssertionError(ran)
        if "not moved" not in ran["error"]["message"] or CONFIG_PATH not in ran["error"]["message"]:
            raise AssertionError(ran["error"])
    if "fit_silhouette" not in accel.ACCEL_OPS:
        raise AssertionError(accel.ACCEL_OPS)


def _schema(adapter) -> None:
    schema_path = MODULES / "blinder" / "scene_ir_schema.py"
    schema = _load(schema_path, "scene_ir_schema_fit_diff")
    sample = {
        "op": "fit_silhouette",
        "device": "cuda",
        "iterations": 30,
        "allow_worse": False,
        "strength": 1.0,
        "views": [{
            "mask": "view_0.npy",
            "projection": [
                [40.0, 0.0, 0.0, 32.0],
                [0.0, -40.0, 0.0, 32.0],
                [0.0, 0.0, 0.0, 1.0],
            ],
        }],
    }
    schema.validate_instance(sample, adapter.PARAMETER_SCHEMA)
    schema.validate_instance(
        {"op": "smooth", "device": "cuda", "method": "laplacian", "iterations": 2, "lambda": 0.5},
        adapter.PARAMETER_SCHEMA,
    )


def contract() -> None:
    import numpy as np

    if "torch" in sys.modules:
        raise AssertionError("torch is already imported")
    diff = _load(DIFF, "fit_silhouette_diff")
    adapter = _load(ADAPTER, "sculpt_accel_adapter_fit_diff")
    if "torch" in sys.modules:
        raise AssertionError("loading the helper imported torch")
    if "fit_silhouette" not in adapter.PARAMETER_SCHEMA["properties"]["op"]["enum"]:
        raise AssertionError(adapter.PARAMETER_SCHEMA["properties"]["op"]["enum"])
    source = ADAPTER.read_text(encoding="utf-8")
    if "SteamBox" not in source or "fit_silhouette_diff" not in source:
        raise AssertionError("helper is missing the SteamBox note")
    if ".fit_torch(" not in source or "runtime" not in source:
        raise AssertionError("cuda/mps fit_silhouette must call fit_torch")
    if "numeric step is the numpy reference" in source:
        raise AssertionError("the device step is still described as numpy")
    tree = ast.parse(DIFF.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import) and any(alias.name == "torch" or alias.name.startswith("torch.") for alias in node.names):
            raise AssertionError("fit_silhouette_diff imports torch at module level")
        if isinstance(node, ast.ImportFrom) and node.module == "torch":
            raise AssertionError("fit_silhouette_diff imports torch at module level")
    if not any(isinstance(node, ast.FunctionDef) and node.name == "fit_torch" for node in tree.body):
        raise AssertionError("fit_torch is missing")
    _schema(adapter)
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("BLINDER_SCULPT_ACCEL") or key in ("BLINDER_PROVIDER_CACHE", "BLINDER_PROVIDERS"):
            del env[key]
    printed = subprocess.run(
        [sys.executable, str(ADAPTER), "--print-registry"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if printed.returncode != 0 or "fit_silhouette" not in printed.stdout or "torch" in printed.stdout:
        raise AssertionError(printed.stderr or printed.stdout)

    fit, accel, sculpt_run = _install_blinder()
    text = sculpt_run.DESCRIPTION
    for phrase in (
        "differentiable",
        "GOAL_WORSE",
        "distance-field fit_silhouette",
        "project_silhouette",
        "symmetrize, match_measurements, and match_volume stay on cpu",
    ):
        if phrase not in text:
            raise AssertionError(phrase)
    if "fit_silhouette, match_measurements, match_volume, and fit_mesh stay on cpu" in text:
        raise AssertionError("fit_silhouette is still described as cpu-only")
    if "and fit_mesh stay on cpu" in text:
        raise AssertionError("fit_mesh is still described as cpu-only")

    positions, triangles = _icosphere()
    if not 24 <= len(positions) <= 64:
        raise AssertionError(len(positions))
    views = _views(diff, positions, triangles)
    if len(views) != 2:
        raise AssertionError(len(views))
    weights = np.ones(len(positions), dtype=np.float64)
    params = {
        "op": "fit_silhouette",
        "iterations": 30,
        "allow_worse": False,
        "strength": 1.0,
        "views": [
            {"mask": f"view_{index}.npy", "projection": view["projection"].tolist()}
            for index, view in enumerate(views)
        ],
    }
    masks = {f"view_{index}.npy": view["mask"] for index, view in enumerate(views)}
    updated, info = diff.fit_request(positions, triangles, weights, params, masks)
    diff_iou = diff.mean_hard_iou(updated, triangles, views)
    _cpu_positions, cpu_iou = _replay_cpu(fit, diff, positions, triangles, weights, views)
    if diff_iou is None or cpu_iou is None:
        raise AssertionError((diff_iou, cpu_iou))
    if diff_iou + 1e-9 < cpu_iou:
        raise AssertionError(f"differentiable IoU {diff_iou} is below CPU IoU {cpu_iou}")
    if info["goal"]["iterations"] > 30 or info["goal"]["committed_iterations"] > 30:
        raise AssertionError(info["goal"])
    if abs(diff_iou - max(info["silhouette_iou"])) > 1e-9:
        raise AssertionError((diff_iou, info["silhouette_iou"]))
    if float(np.max(np.linalg.norm(updated - positions, axis=1))) <= 1e-4:
        raise AssertionError("differentiable step did not move the mesh")
    rel = _gradient_matches(diff, positions, triangles, views[0])
    if rel > 0.05:
        raise AssertionError(f"soft-IoU gradient relative error {rel}")

    held = weights.copy()
    held[0] = 0.0
    held_out, _held_info = diff.fit_differentiable(positions, triangles, held, views, iterations=2)
    if not np.array_equal(held_out[0], positions[0]):
        raise AssertionError("weight 0 vertex moved")
    frozen, frozen_info = diff.fit_differentiable(
        positions, triangles, weights, views, iterations=1, strength=0.0
    )
    if not np.array_equal(frozen, positions) or frozen_info.get("warning") is not None:
        raise AssertionError(frozen_info)
    try:
        diff.fit_differentiable(positions, triangles, weights, views, iterations=31)
    except diff.FitDiffError as exc:
        if "30" not in str(exc):
            raise AssertionError(str(exc)) from exc
    else:
        raise AssertionError("iterations above 30 were accepted")
    try:
        diff.fit_request(positions, triangles, weights, {"op": "fit_silhouette", "iterations": 1}, {})
    except diff.FitDiffError as exc:
        if "views" not in str(exc):
            raise AssertionError(str(exc)) from exc
    else:
        raise AssertionError("fit_silhouette without views was accepted")

    _gate(fit)
    _missing_helper(accel, sculpt_run)
    print(
        "sculpt_fit_diff contract: "
        f"verts={len(positions)} tris={len(triangles)} masks={len(views)} "
        f"diff_iou={diff_iou:.6f} cpu_iou={cpu_iou:.6f} "
        f"committed={info['goal']['committed_iterations']} grad_rel={rel:.4f}"
    )


def _ensure_numpy() -> None:
    try:
        import numpy  # noqa: F401
    except ImportError:
        pass
    else:
        return
    if len(sys.argv) < 2:
        raise SystemExit(
            "numpy is not installed for this Python. "
            "Pass the blinder binary so the test can use its bundled interpreter."
        )
    root = Path(sys.argv[-1]).resolve().parent
    candidates = []
    for directory in (root / "resources" / "python" / "bin", root / "python" / "bin"):
        if directory.is_dir():
            candidates.extend(sorted(directory.glob("python3*")))
    python = next((path for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)
    if python is None:
        raise SystemExit(f"numpy is missing and no bundled Python was found beside {sys.argv[-1]}")
    script = str(Path(__file__).resolve())
    os.execv(str(python), [str(python), script, *sys.argv[1:]])


def test_missing_helper(blinder: str) -> None:
    """cuda/mps with no helper returns DEPENDENCY_MISSING and does not move the mesh."""
    import sculpt_fit_test

    client = sculpt_fit_test.McpClient(blinder)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        sculpt = next(item for item in tools if item["name"] == "blinder_sculpt")
        if "differentiable" not in sculpt["description"] or "GOAL_WORSE" not in sculpt["description"]:
            raise AssertionError("sculpt tool description is missing the helper fit step")
        client.python(
            "import blinder\n"
            "blinder.clear_scene()\n"
            "blinder.create_uv_sphere('Sphere', segments=8, rings=4, radius=0.5, calc_uvs=False)\n"
            "result = True\n"
        )
        before = sculpt_fit_test.digest(client, "Sphere")
        camera = sculpt_fit_test.projection(0, 40.0, 32.0)
        for device in ("cuda", "mps"):
            result = client.tool(
                "blinder_sculpt",
                {
                    "object": "Sphere",
                    "device": device,
                    "checkpoint": False,
                    "ops": [{
                        "op": "fit_silhouette",
                        "iterations": 1,
                        "views": [{"mask": "unused.png", "projection": camera}],
                    }],
                },
            )
            if result.get("ok") is not False or result["error"]["code"] != "DEPENDENCY_MISSING":
                raise AssertionError(result)
            if sculpt_fit_test.digest(client, "Sphere") != before:
                raise AssertionError(f"{device} moved the mesh")
        cpu = client.tool(
            "blinder_sculpt",
            {
                "object": "Sphere",
                "device": "cpu",
                "checkpoint": False,
                "ops": [{
                    "op": "fit_silhouette",
                    "iterations": 1,
                    "views": [{"mask": "missing-mask.png", "projection": camera}],
                }],
            },
        )
        if cpu.get("ok") is not False or cpu["error"]["code"] != "INVALID_PARAM":
            raise AssertionError(cpu)
        if "DEPENDENCY_MISSING" in json.dumps(cpu):
            raise AssertionError(cpu)
        if sculpt_fit_test.digest(client, "Sphere") != before:
            raise AssertionError("cpu fit moved the mesh on a missing mask")
    finally:
        client.close()
    print("[PASS] sculpt_fit_diff missing helper leaves the mesh unmoved")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", nargs="?")
    parser.add_argument("--contract", action="store_true")
    args = parser.parse_args()
    if not args.contract:
        _ensure_numpy()
    contract()
    if args.contract:
        return
    if not args.blinder:
        parser.error("blinder binary is required unless --contract is set")
    test_missing_helper(args.blinder)


if __name__ == "__main__":
    main()

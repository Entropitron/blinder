#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sculpt accelerator provider. Blinder Provider Protocol v1.

The host runs this executable in a fresh working directory that already
contains request.json. Mesh arrays arrive as inputs. This script writes
new positions and result.json. It does not vendor torch and it does not
import torch unless a configured helper actually runs (``--worker``).

The only config file is ``/etc/blinder/sculpt_accel.json``. It points at
this helper's own venv under ``/opt`` (for example ``/opt/blinder-sculpt-accel``),
independent of the Direct3D venv. ``--print-registry`` does not need that
file and does not need torch.

Spec §24 parity is not a CI gate. ``tests/blinder/sculpt_gpu_test.py``
with ``BLINDER_SCULPT_GPU=1`` runs it on SteamBox: single-pass ops
(inflate, clay, crease, pinch, offset, grab, scale_region, rotate, twist,
bend, flatten, draw, fill, scrape, blob, noise_displace, scatter_stamp,
wear, pattern, stroke) max |GPU-CPU| < 1e-6 × bbox diagonal;
iterative ops (smooth, detail_smooth, relax, fit_mesh) < 1e-5 × bbox diagonal.
CUDA ``detail_smooth`` runs its low-pass in float32. A 5070's float64
rate is 1/64 of float32, which turned 64 umbrella steps into about 102 s
against a 4 s CPU run. Float32 stays inside the iterative parity band.
``fit_silhouette`` on cuda and mps
runs the torch soft silhouette, loss, backward, and SGD steps in
``fit_silhouette_diff.fit_torch``. The numpy reference stays for cpu and for
CI. CI does not download torch.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONFIG_PATH = "/etc/blinder/sculpt_accel.json"
PROVIDER = "sculpt_accel"
TASK = "sculpt"
VERSION = "1.0.0"
DEFAULT_DEVICE = "cuda"
DEVICES = ("cuda", "mps")
ARRAYS = ("positions.npy", "offsets.npy", "neighbors.npy", "triangles.npy", "weights.npy")
# Spec §24. Compared on SteamBox against the numpy path. Not a CI gate.
PARITY_SINGLE_PASS = 1e-6
PARITY_ITERATIVE = 1e-5
SINGLE_PASS_OPS = (
    "inflate",
    "clay",
    "crease",
    "pinch",
    "offset",
    "grab",
    "scale_region",
    "rotate",
    "twist",
    "bend",
    "flatten",
    "draw",
    "fill",
    "scrape",
    "blob",
    "noise_displace",
    "scatter_stamp",
    "wear",
    "pattern",
    "stroke",
)
ITERATIVE_OPS = ("smooth", "detail_smooth", "relax", "fit_mesh")

_ENV_FROM_CONFIG = {
    "python": "BLINDER_SCULPT_ACCEL_PYTHON",
    "device": "BLINDER_SCULPT_ACCEL_DEVICE",
}

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["op", "device"],
    "properties": {
        "op": {
            "type": "string",
            "enum": [
                "smooth",
                "detail_smooth",
                "inflate",
                "fit_silhouette",
                "clay",
                "crease",
                "pinch",
                "offset",
                "grab",
                "scale_region",
                "rotate",
                "twist",
                "bend",
                "flatten",
                "draw",
                "fill",
                "scrape",
                "relax",
                "blob",
                "noise_displace",
                "scatter_stamp",
                "wear",
                "pattern",
                "fit_mesh",
                "stroke",
            ],
        },
        "device": {"type": "string", "enum": ["cuda", "mps"]},
        "method": {"type": "string"},
        "iterations": {"type": "integer", "minimum": 1, "maximum": 64},
        "lambda": {"type": "number", "minimum": -1, "maximum": 1},
        "mu": {"type": "number", "minimum": -1, "maximum": 1},
        "strength": {"type": "number", "minimum": 0, "maximum": 1},
        "steps": {"type": "integer", "minimum": 0, "maximum": 64},
        "amount_m": {"type": "number"},
        "radius_m": {"type": "number", "exclusiveMinimum": 0},
        "depth_m": {"type": "number"},
        "pinch": {"type": "number"},
        "accumulate": {"type": "boolean"},
        "sharp_edge": {"type": "boolean"},
        "plane": {
            "oneOf": [
                {"type": "string"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["point", "normal"],
                    "properties": {
                        "point": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
                        "normal": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
                    },
                },
            ]
        },
        "profile": {
            "oneOf": [
                {"type": "string"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["points"],
                    "properties": {
                        "points": {
                            "type": "array",
                            "minItems": 2,
                            "items": {
                                "type": "array",
                                "minItems": 2,
                                "maxItems": 2,
                                "items": {"type": "number"},
                            },
                        }
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["kind"],
                    "properties": {
                        "kind": {"type": "string"},
                        "hardness": {"type": "number", "minimum": 0, "maximum": 1},
                        "points": {
                            "type": "array",
                            "minItems": 2,
                            "items": {
                                "type": "array",
                                "minItems": 2,
                                "maxItems": 2,
                                "items": {"type": "number"},
                            },
                        },
                    },
                },
            ]
        },
        "vector": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
        "delta": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
        "mode": {"type": "string"},
        "pivot": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            ]
        },
        "scale": {
            "oneOf": [
                {"type": "number"},
                {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            ]
        },
        "frame": {"type": "string"},
        "axis": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            ]
        },
        "kind": {"type": "string"},
        "seed": {"type": "integer"},
        "count": {"type": "integer", "minimum": 1},
        "amplitude_m": {"type": "number"},
        "wavelength_m": {"type": "number", "exclusiveMinimum": 0},
        "angle_deg": {"type": "number"},
        "amount": {"type": "number", "minimum": 0, "maximum": 1},
        "dir": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            ]
        },
        "level": {"type": "string"},
        "max_depth_m": {"type": "number", "minimum": 0},
        "roundness": {"type": "number", "minimum": 0, "maximum": 1},
        "falloff": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "curve": {"type": "string"},
                "hardness": {"type": "number", "minimum": 0, "maximum": 1},
            },
        },
        "path": {
            "type": "array",
            "minItems": 1,
            "maxItems": 256,
            "items": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
        },
        "volume_pct": {"type": "number"},
        "diagonal_m": {"type": "number", "minimum": 0},
        "allow_worse": {"type": "boolean"},
        "target_positions": {"type": "string"},
        "target_triangles": {"type": "string"},
        "spacing": {"type": "number", "exclusiveMinimum": 0, "maximum": 8},
        "base": {"type": "string"},
        "noise": {"type": "string"},
        "scale_m": {"type": "number", "exclusiveMinimum": 0},
        "alpha": {"type": "string"},
        "views": {
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["mask", "projection"],
                "properties": {
                    "mask": {"type": "string", "minLength": 1},
                    "projection": {
                        "type": "array",
                        "minItems": 3,
                        "maxItems": 3,
                        "items": {
                            "type": "array",
                            "minItems": 4,
                            "maxItems": 4,
                            "items": {"type": "number"},
                        },
                    },
                },
            },
        },
    },
}


def parity_limit(op: str, diagonal_m: float) -> float:
    """Maximum |GPU-CPU| in metres for one op. SteamBox uses this. CI does not."""
    if op in SINGLE_PASS_OPS:
        return PARITY_SINGLE_PASS * float(diagonal_m)
    if op in ITERATIVE_OPS:
        return PARITY_ITERATIVE * float(diagonal_m)
    raise ValueError(f"No parity limit for {op!r}")


def detail_lowpass_float32(device_type: str, float64: bool) -> bool:
    """True when the detail_smooth low-pass should leave CUDA float64.

    Consumer CUDA float64 is a small fraction of float32 throughput. The
    low-pass is up to 64 umbrella steps, so that rate dominates the call.
    MPS is already float32. Single-pass ops stay on the incoming dtype.
    """
    return device_type == "cuda" and float64


def fail(message: str, code: int = 1) -> None:
    text = " ".join(str(message).split()) or "Sculpt accelerator failed"
    try:
        Path("error.json").write_text(json.dumps({"error": text}) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(text, file=sys.stderr, flush=True)
    raise SystemExit(code)


def _env_value(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    text = raw.strip()
    return text or None


def parse_cli(argv: list[str]) -> tuple[bool, bool]:
    """Return ``(print_registry, worker)``. ``--config`` may only name CONFIG_PATH."""
    print_registry = False
    worker = False
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--print-registry":
            print_registry = True
            index += 1
            continue
        if item == "--worker":
            worker = True
            index += 1
            continue
        if item == "--config":
            index += 1
            if index >= len(argv) or not argv[index] or argv[index].startswith("--"):
                fail(f"--config requires {CONFIG_PATH}")
            given = argv[index]
            if Path(given).resolve() != Path(CONFIG_PATH).resolve():
                fail(f"Config path must be {CONFIG_PATH}")
            index += 1
            continue
        fail(f"Unknown argument {item!r}. Expected --config {CONFIG_PATH} or --print-registry.")
    return print_registry, worker


def load_config(path: Path) -> dict[str, str]:
    """Read the helper config. A missing file is an empty config, not an error."""
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"Config file is not JSON: {path} ({exc})")
    if not isinstance(payload, dict):
        fail(f"Config file must be a JSON object: {path}")
    unknown = sorted(set(payload) - set(_ENV_FROM_CONFIG))
    if unknown:
        fail(
            "Unknown config keys "
            + ", ".join(unknown)
            + ". Expected "
            + ", ".join(sorted(_ENV_FROM_CONFIG))
            + f". Config file is {CONFIG_PATH}."
        )
    loaded: dict[str, str] = {}
    for key in _ENV_FROM_CONFIG:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if not isinstance(value, str) or not value.strip():
            fail(f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from() -> dict[str, str]:
    """Environment variables override the same fields in CONFIG_PATH."""
    file_cfg = load_config(Path(CONFIG_PATH))
    resolved: dict[str, str] = {}
    for key, env_name in _ENV_FROM_CONFIG.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    device = resolved.get("device", DEFAULT_DEVICE)
    if device not in DEVICES:
        fail(
            f"device must be cuda or mps, got {device!r}. "
            f"Set it in {CONFIG_PATH} or BLINDER_SCULPT_ACCEL_DEVICE."
        )
    resolved["device"] = device
    return resolved


def install_error(settings: dict[str, str]) -> str | None:
    python = settings.get("python")
    if not python:
        return (
            "Sculpt accelerator is not configured for Blinder. "
            f"Set python in {CONFIG_PATH} to the helper venv "
            "(for example /opt/blinder-sculpt-accel/bin/python), "
            "independent of the Direct3D venv. "
            "BLINDER_SCULPT_ACCEL_PYTHON overrides that file. "
            "BLINDER_SCULPT_ACCEL_DEVICE is cuda or mps."
        )
    executable = Path(python)
    problems: list[str] = []
    if not executable.is_file():
        problems.append(f"BLINDER_SCULPT_ACCEL_PYTHON is not a file ({python})")
    elif not os.access(executable, os.X_OK):
        problems.append(f"BLINDER_SCULPT_ACCEL_PYTHON is not executable ({python})")
    if not problems:
        return None
    return (
        "Sculpt accelerator is not configured for Blinder. "
        + "; ".join(problems)
        + f". Config file is {CONFIG_PATH}."
    )


def registry_document() -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--config", CONFIG_PATH]
    cache = _env_value("BLINDER_PROVIDER_CACHE") or str(Path(tempfile.gettempdir()) / "blinder-provider-cache")
    device = settings_from()["device"]
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            PROVIDER: {
                "command": command,
                "version": VERSION,
                "tasks": [TASK],
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 600,
                "hardware": device,
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def _read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("Provider request.json is missing. Blinder writes it before starting this command.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not valid JSON ({exc})")
    if not isinstance(payload, dict) or payload.get("version") != 1:
        fail("request.json must be a version 1 object")
    if payload.get("task") != TASK:
        fail(f"Unsupported task {payload.get('task')!r}. Expected {TASK}.")
    return payload


def _import_runtime():
    """Import numpy and torch. Called only from the worker process."""
    try:
        import numpy as np
    except ImportError as exc:
        fail(
            "numpy is not installed in the sculpt accelerator Python "
            f"({exc}). Config file is {CONFIG_PATH}."
        )
    try:
        import torch
    except ImportError as exc:
        fail(
            "torch is not installed in the sculpt accelerator Python "
            f"({exc}). Config file is {CONFIG_PATH}. "
            "Point python at /opt/blinder-sculpt-accel, not the Direct3D venv."
        )
    return np, torch


def _place(torch, device_name: str):
    if device_name == "cuda":
        if not torch.cuda.is_available():
            fail("CUDA is not available to the sculpt accelerator.")
        return torch.device("cuda"), torch.float64
    if device_name == "mps":
        backend = getattr(torch.backends, "mps", None)
        if backend is None or not backend.is_available():
            fail("MPS is not available to the sculpt accelerator.")
        # MPS has no float64 kernels. float32 is what that device can run.
        return torch.device("mps"), torch.float32
    fail(f"device {device_name!r} is not cuda or mps")
    raise AssertionError("unreachable")


def _tensor(torch, array, device, dtype):
    holder = torch.as_tensor(array)
    return holder.to(device=device, dtype=dtype)


def _umbrella(torch, positions, offsets, neighbors):
    """Uniform umbrella. Segment sums follow neighbor order, with no atomics."""
    counts = offsets[1:] - offsets[:-1]
    out = positions.clone()
    if int(neighbors.numel()) == 0:
        return out
    gathered = positions.index_select(0, neighbors)
    csum = torch.cumsum(gathered, dim=0)
    ends = offsets[1:] - 1
    starts = offsets[:-1]
    mask = counts > 0
    if not bool(torch.any(mask)):
        return out
    total = csum.index_select(0, ends[mask])
    start_index = starts[mask]
    has_prev = start_index > 0
    prev = torch.zeros_like(total)
    if bool(torch.any(has_prev)):
        prev[has_prev] = csum.index_select(0, start_index[has_prev] - 1)
    total = total - prev
    denom = counts[mask].to(dtype=positions.dtype).unsqueeze(1)
    out[mask] = total / denom
    return out


def _signed_volume(torch, positions, triangles) -> float:
    if int(triangles.numel()) == 0 or int(positions.shape[0]) == 0:
        return 0.0
    a = positions.index_select(0, triangles[:, 0])
    b = positions.index_select(0, triangles[:, 1])
    c = positions.index_select(0, triangles[:, 2])
    return float(torch.sum(a * torch.linalg.cross(b, c)).item()) / 6.0


def _vertex_normals(torch, positions, triangles):
    normals = torch.zeros_like(positions)
    if int(triangles.numel()) == 0 or int(positions.shape[0]) == 0:
        return normals
    a = positions.index_select(0, triangles[:, 0])
    b = positions.index_select(0, triangles[:, 1])
    c = positions.index_select(0, triangles[:, 2])
    face = torch.linalg.cross(b - a, c - a)
    for column in range(3):
        normals.index_add_(0, triangles[:, column], face)
    lengths = torch.linalg.norm(normals, dim=1)
    mask = lengths > 0
    normals[mask] = normals[mask] / lengths[mask].unsqueeze(1)
    return normals


def _smoothed_normals(torch, positions, offsets, neighbors, triangles):
    averaged = _umbrella(torch, _vertex_normals(torch, positions, triangles), offsets, neighbors)
    lengths = torch.linalg.norm(averaged, dim=1)
    normals = torch.zeros_like(averaged)
    mask = lengths > 1e-12
    normals[mask] = averaged[mask] / lengths[mask].unsqueeze(1)
    if _signed_volume(torch, positions, triangles) < 0.0:
        normals = -normals
    return normals


def _blend(torch, positions, target, weights, strength: float):
    result = positions.clone()
    mask = weights > 0
    if not bool(torch.any(mask)) or strength == 0.0:
        return result
    scale = (weights * strength).unsqueeze(1)
    result[mask] = positions[mask] + (target[mask] - positions[mask]) * scale[mask]
    return result


def _laplacian(torch, positions, offsets, neighbors, lam: float, iterations: int):
    current = positions.clone()
    for _ in range(iterations):
        average = _umbrella(torch, current, offsets, neighbors)
        current = current + lam * (average - current)
    return current


def _smooth(torch, positions, offsets, neighbors, weights, params: dict):
    method = params.get("method", "laplacian")
    iterations = int(params.get("iterations", 1))
    lam = float(params.get("lambda", 0.5))
    strength = float(params.get("strength", 1.0))
    if method == "taubin":
        mu = float(params.get("mu", -0.53))
        current = positions.clone()
        for _ in range(iterations):
            current = _laplacian(torch, current, offsets, neighbors, lam, 1)
            current = _laplacian(torch, current, offsets, neighbors, mu, 1)
        target = current
    else:
        target = _laplacian(torch, positions, offsets, neighbors, lam, iterations)
    return _blend(torch, positions, target, weights, strength)


def _detail(torch, positions, offsets, neighbors, weights, params: dict):
    strength = float(params.get("strength", 1.0))
    if strength == 0.0:
        return positions.clone()
    steps = int(params.get("steps", 0))
    low = positions
    if steps > 0 and detail_lowpass_float32(positions.device.type, positions.dtype == torch.float64):
        low = positions.to(dtype=torch.float32)
    else:
        low = positions.clone()
    for _ in range(max(0, steps)):
        low = _umbrella(torch, low, offsets, neighbors)
    if low.dtype != positions.dtype:
        low = low.to(dtype=positions.dtype)
    target = low + (positions - low) * (1.0 - strength)
    return _blend(torch, positions, target, weights, 1.0)


def _displace(torch, positions, normals, amount: float, weights, strength: float):
    result = positions.clone()
    mask = weights > 0
    if not bool(torch.any(mask)) or amount == 0.0 or strength == 0.0:
        return result
    step = amount * strength
    result[mask] = positions[mask] + normals[mask] * (weights[mask].unsqueeze(1) * step)
    return result


def _amount_for_volume(torch, positions, triangles, normals, weights, strength: float, target: float, diagonal: float) -> float:
    base = _signed_volume(torch, positions, triangles)
    if abs(target - base) <= max(1e-18, abs(base) * 1e-9):
        return 0.0
    sign = 1.0 if target >= base else -1.0
    reach = max(float(diagonal), 1e-4)

    def volume_at(amount: float) -> float:
        moved = _displace(torch, positions, normals, amount, weights, strength)
        return _signed_volume(torch, moved, triangles)

    hi = sign * reach
    bracketed = False
    for _ in range(12):
        vol = volume_at(hi)
        if (sign > 0.0 and vol >= target) or (sign < 0.0 and vol <= target):
            bracketed = True
            break
        hi *= 2.0
    if not bracketed:
        fail(
            "INVALID_PARAM: volume_pct target is outside the range this inflate can reach. "
            f"before_m3={base} target_m3={target}"
        )
    lo = 0.0
    best = hi
    best_gap = abs(volume_at(hi) - target)
    for _ in range(40):
        mid = (lo + hi) * 0.5
        vol = volume_at(mid)
        gap = abs(vol - target)
        if gap < best_gap:
            best = mid
            best_gap = gap
        if (sign > 0.0 and vol < target) or (sign < 0.0 and vol > target):
            lo = mid
        else:
            hi = mid
    return best


def _inflate(torch, positions, offsets, neighbors, triangles, weights, params: dict):
    strength = float(params.get("strength", 1.0))
    normals = _smoothed_normals(torch, positions, offsets, neighbors, triangles)
    if "amount_m" in params:
        return _displace(torch, positions, normals, float(params["amount_m"]), weights, strength)
    if "volume_pct" not in params:
        fail("INVALID_PARAM: inflate requires exactly one of amount_m or volume_pct.")
    base = _signed_volume(torch, positions, triangles)
    target = base * (1.0 + float(params["volume_pct"]) / 100.0)
    amount = _amount_for_volume(
        torch, positions, triangles, normals, weights, strength, target, float(params.get("diagonal_m", 0.0))
    )
    return _displace(torch, positions, normals, amount, weights, strength)


def _shape_module():
    """Device shape ops: analytic and neighborhood.

    Imported only when one of those ops runs.
    """
    import importlib.util

    path = Path(__file__).resolve().parent / "shape_torch.py"
    spec = importlib.util.spec_from_file_location("shape_torch", path)
    if spec is None or spec.loader is None:
        fail(f"Shape step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _detail_module():
    """Device noise_displace, scatter_stamp, wear, and pattern.

    Imported only when one of those ops runs.
    """
    import importlib.util

    path = Path(__file__).resolve().parent / "detail_torch.py"
    spec = importlib.util.spec_from_file_location("detail_step", path)
    if spec is None or spec.loader is None:
        fail(f"Detail step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _brush_module():
    """Device clay, crease, and pinch. Imported only when one of those ops runs."""
    import importlib.util

    path = Path(__file__).resolve().parent / "brush_torch.py"
    spec = importlib.util.spec_from_file_location("brush_torch", path)
    if spec is None or spec.loader is None:
        fail(f"Brush step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _diff_module():
    """Numpy differentiable step. Imported only when a fit actually runs."""
    import importlib.util

    path = Path(__file__).resolve().parent / "fit_silhouette_diff.py"
    spec = importlib.util.spec_from_file_location("fit_silhouette_diff", path)
    if spec is None or spec.loader is None:
        fail(f"Differentiable fit step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fit_views(np, params: dict, found: dict) -> list[dict]:
    views = params.get("views")
    if not isinstance(views, list):
        fail("INVALID_PARAM: fit_silhouette requires views.")
    prepared = []
    for view in views:
        if not isinstance(view, dict) or not isinstance(view.get("mask"), str):
            fail("INVALID_PARAM: fit_silhouette views require a mask file name.")
        name = view["mask"]
        if name not in found:
            fail(f"INVALID_PARAM: Missing mask array {name}.")
        prepared.append({"mask": np.load(found[name]), "projection": view.get("projection")})
    return prepared


def _fit_on_device(np, torch, positions_np, triangles_np, weights_np, params: dict, found: dict, device_name: str):
    """Run the soft silhouette, the loss, backward, and SGD on cuda or mps.

    The tensors stay on the device selected by ``_place`` until the positions
    are copied back for ``positions.npy``. Hard IoU for the commit check uses
    the numpy rasterizer after each step. CI does not call this: it has no
    torch and proves the numpy reference with ``sculpt_fit_diff_test.py
    --contract``.
    """
    device, dtype = _place(torch, device_name)
    probe = _tensor(torch, np.ascontiguousarray(positions_np, dtype=np.float64), device, dtype)
    if probe.device.type != device.type:
        fail(f"fit_silhouette did not place tensors on {device_name}.")
    if int(probe.numel()):
        # A missing CUDA or MPS backend fails on this read.
        float(probe.reshape(-1)[0].detach().item())
    views = _fit_views(np, params, found)
    iterations = params.get("iterations", 30)
    allow_worse = params.get("allow_worse", False)
    strength = params.get("strength", 1.0)
    try:
        updated, info = _diff_module().fit_torch(
            torch,
            device,
            dtype,
            positions_np,
            triangles_np,
            weights_np,
            views,
            iterations,
            allow_worse,
            strength,
        )
    except ValueError as exc:
        fail(str(exc))
    if info.get("runtime") != "torch":
        fail("fit_silhouette device step did not run in torch.")
    metadata = {
        "device": device_name,
        "op": "fit_silhouette",
        "runtime": "torch",
        "loss": info["loss"],
        "silhouette_iou": info["silhouette_iou"],
        "goal": info["goal"],
        "seconds": info.get("seconds"),
    }
    warning = info.get("warning")
    if isinstance(warning, dict):
        metadata["warning"] = warning
    return np.ascontiguousarray(updated, dtype=np.float64), metadata


def _closest_module():
    """Device closest-point for fit_mesh. Imported only when that op runs."""
    import importlib.util

    path = Path(__file__).resolve().parent / "closest_torch.py"
    spec = importlib.util.spec_from_file_location("closest_step", path)
    if spec is None or spec.loader is None:
        fail(f"Closest-point step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fit_mesh_on_device(np, torch, positions, weights, triangles, params, found, device_name, device):
    """Closest-point search and the chamfer goal loop, on the placed device."""
    pos_name = params.get("target_positions")
    tri_name = params.get("target_triangles")
    if not isinstance(pos_name, str) or not isinstance(tri_name, str) or pos_name not in found or tri_name not in found:
        fail("INVALID_PARAM: fit_mesh requires the target mesh arrays.")
    target_positions = _tensor(
        torch, np.ascontiguousarray(np.load(found[pos_name]), dtype=np.float64), device, positions.dtype
    )
    target_triangles = torch.as_tensor(
        np.ascontiguousarray(np.load(found[tri_name]), dtype=np.int64), dtype=torch.long, device=device
    )
    if target_positions.device.type != device.type:
        fail(f"fit_mesh did not place tensors on {device_name}.")
    started = time.perf_counter()
    try:
        updated, info = _closest_module().run(
            torch, positions, weights, params, triangles, target_positions, target_triangles
        )
    except ValueError as exc:
        fail(str(exc))
    if info.get("runtime") != "torch":
        fail("fit_mesh closest-point did not run in torch.")
    if updated.device.type != device.type:
        fail(f"fit_mesh did not stay on {device_name}.")
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    elif device.type == "mps" and hasattr(torch, "mps"):
        torch.mps.synchronize()
    metadata = {
        "device": device_name,
        "op": "fit_mesh",
        "runtime": "torch",
        "loss": info["loss"],
        "goal": info["goal"],
        "chamfer_m": info["chamfer_m"],
        "seconds": time.perf_counter() - started,
    }
    warning = info.get("warning")
    if isinstance(warning, dict):
        metadata["warning"] = warning
    return updated.detach().to(device="cpu", dtype=torch.float64).numpy(), metadata


def _stroke_module():
    """Device stroke dabs. Imported only when that op runs."""
    import importlib.util

    path = Path(__file__).resolve().parent / "stroke_torch.py"
    spec = importlib.util.spec_from_file_location("stroke_step", path)
    if spec is None or spec.loader is None:
        fail(f"Stroke step is missing ({path}).")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stroke_on_device(np, torch, positions, weights, triangles, params, found, device_name, device):
    """Stamp or tube dabs, then the brush move, on the placed device."""
    alpha = None
    alpha_name = params.get("alpha")
    if isinstance(alpha_name, str):
        if alpha_name not in found:
            fail(f"INVALID_PARAM: Missing stroke alpha {alpha_name}.")
        alpha = _tensor(
            torch, np.ascontiguousarray(np.load(found[alpha_name]), dtype=np.float64), device, positions.dtype
        )
    if positions.device.type != device.type:
        fail(f"stroke did not place tensors on {device_name}.")
    started = time.perf_counter()
    try:
        updated = _stroke_module().run(
            torch, positions, triangles, weights, params, alpha, _brush_module()
        )
    except ValueError as exc:
        fail(str(exc))
    if updated.device.type != device.type:
        fail(f"stroke did not stay on {device_name}.")
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    elif device.type == "mps" and hasattr(torch, "mps"):
        torch.mps.synchronize()
    metadata = {
        "device": device_name,
        "op": "stroke",
        "runtime": "torch",
        "seconds": time.perf_counter() - started,
    }
    return updated.detach().to(device="cpu", dtype=torch.float64).numpy(), metadata


def run_worker() -> None:
    np, torch = _import_runtime()
    request = _read_request()
    params = request.get("parameters")
    if not isinstance(params, dict):
        fail("parameters must be an object")
    op = params.get("op")
    device_name = params.get("device")
    if op not in (
        "smooth",
        "detail_smooth",
        "inflate",
        "fit_silhouette",
        "clay",
        "crease",
        "pinch",
        "offset",
        "grab",
        "scale_region",
        "rotate",
        "twist",
        "bend",
        "flatten",
        "draw",
        "fill",
        "scrape",
        "relax",
        "blob",
        "noise_displace",
        "scatter_stamp",
        "wear",
        "pattern",
        "fit_mesh",
        "stroke",
    ):
        fail(f"Unsupported op {op!r}")
    if device_name not in DEVICES:
        fail(f"device {device_name!r} is not cuda or mps")
    found = {}
    for item in request.get("inputs") or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("inputs must be path objects")
        found[Path(item["path"]).name] = Path(item["path"])
    missing = [name for name in ARRAYS if name not in found]
    if missing:
        fail("Missing mesh arrays: " + ", ".join(missing))
    device, dtype = _place(torch, device_name)
    positions_np = np.load(found["positions.npy"])
    offsets_np = np.ascontiguousarray(np.load(found["offsets.npy"]), dtype=np.int64)
    neighbors_np = np.ascontiguousarray(np.load(found["neighbors.npy"]), dtype=np.int64)
    triangles_np = np.ascontiguousarray(np.load(found["triangles.npy"]), dtype=np.int64)
    weights_np = np.load(found["weights.npy"])
    positions = _tensor(torch, np.ascontiguousarray(positions_np, dtype=np.float64), device, dtype)
    weights = _tensor(torch, np.ascontiguousarray(weights_np, dtype=np.float64), device, dtype)
    index = torch.long
    offsets = torch.as_tensor(offsets_np, dtype=index, device=device)
    neighbors = torch.as_tensor(neighbors_np, dtype=index, device=device)
    triangles = torch.as_tensor(triangles_np, dtype=index, device=device)
    metadata = {"device": device_name, "op": op, "runtime": "torch"}
    started = time.perf_counter()
    if op == "fit_silhouette":
        out, metadata = _fit_on_device(np, torch, positions_np, triangles_np, weights_np, params, found, device_name)
    elif op == "fit_mesh":
        out, metadata = _fit_mesh_on_device(
            np, torch, positions, weights, triangles, params, found, device_name, device
        )
    elif op == "stroke":
        out, metadata = _stroke_on_device(
            np, torch, positions, weights, triangles, params, found, device_name, device
        )
    else:
        if op == "smooth":
            updated = _smooth(torch, positions, offsets, neighbors, weights, params)
        elif op == "detail_smooth":
            updated = _detail(torch, positions, offsets, neighbors, weights, params)
        elif op == "inflate":
            updated = _inflate(torch, positions, offsets, neighbors, triangles, weights, params)
        elif op in ("noise_displace", "scatter_stamp", "wear", "pattern"):
            try:
                updated = _detail_module().run(torch, positions, weights, params, offsets, neighbors, triangles)
            except ValueError as exc:
                fail(str(exc))
        elif op in (
            "offset",
            "grab",
            "scale_region",
            "rotate",
            "twist",
            "bend",
            "flatten",
            "draw",
            "fill",
            "scrape",
            "relax",
            "blob",
        ):
            try:
                updated = _shape_module().run(torch, positions, weights, params, offsets, neighbors, triangles)
            except ValueError as exc:
                fail(str(exc))
        else:
            try:
                updated = _brush_module().run(torch, positions, triangles, weights, params)
            except ValueError as exc:
                fail(str(exc))
        if updated.device.type != device.type:
            fail(f"{op} did not stay on {device_name}.")
        if device.type == "cuda":
            torch.cuda.synchronize(device)
        elif device.type == "mps" and hasattr(torch, "mps"):
            torch.mps.synchronize()
        metadata["seconds"] = time.perf_counter() - started
        out = updated.detach().to(device="cpu", dtype=torch.float64).numpy()
    np.save("positions.npy", np.ascontiguousarray(out, dtype=np.float64))
    result = {
        "version": 1,
        "artifacts": [{"type": "mesh", "path": "positions.npy"}],
        "metadata": metadata,
    }
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    print_registry, worker = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(), sys.stdout)
        sys.stdout.write("\n")
        return
    if worker:
        run_worker()
        return
    configured = settings_from()
    problem = install_error(configured)
    if problem:
        fail(problem)
    python = configured["python"]
    if Path(python).resolve() == Path(sys.executable).resolve():
        run_worker()
        return
    completed = subprocess.run([python, str(Path(__file__).resolve()), "--worker"], cwd=os.getcwd())
    raise SystemExit(completed.returncode)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(str(exc))

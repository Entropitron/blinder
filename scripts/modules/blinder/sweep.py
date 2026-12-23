# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sweep``: a grid of provider jobs through the existing pool.

``plan`` expands a grid and writes nothing. ``start`` submits through
``ProviderPool.submit``, the same call ``blinder_submit_job`` uses. There is
no second job runner. GPU hardware (gpu, cuda, mps) takes the pool lease, so
two of those jobs never run together. CPU hardware does not.

A job id is the first 12 hex characters of SHA-256 over a canonical JSON array
``[provider id, provider version, params, input hashes, seed]``. Object keys
are sorted, separators are ``(",", ":")``. The same point hashes to the same
id. ``seed`` is the seeds-axis value, or the derived seed when that axis is
absent.

Resume reads ``jobs.jsonl``. A cell with a finished record whose output file
is still there and still hashes is skipped and not submitted. Anything else
is requeued. Both facts are lines in ``jobs.jsonl``.

Submissions stay within ``providers._MAX_JOBS`` (128). The sweep submits at
most that many jobs that have not finished, then submits the next only after
an earlier job has finished. Each queued or requeued line carries ``ordinal``
and ``in_flight``. ``in_flight`` is the count of jobs submitted and not yet
finished, and it is never above the cap. A grid larger than the cap therefore
writes the next ``queued`` line only after a ``finished`` line.

When ``nvidia-smi`` cannot be read, the probe returns None, the same result
as ``direct3d_v3._nvidia_vram_mib``. The sweep adds warning ``VRAM_UNKNOWN``
and still runs.

``rank`` uses one mesh stat when the output parses as a mesh: ``scale_m``,
the mean edge length in metres from ``meshtools.stats.curvature_report``.
Otherwise it uses a numeric ``score`` field in the provider JSON. Lengths in
the report are metres. This version does not render a contact sheet.

``random``, ``lhs``, and ``sobol`` draw ``samples`` points from the same
axes. ``seed`` fixes the draw. ``lhs`` visits each stratum once per axis.
``sobol`` is a scrambled Joe-Kuo sequence, up to 21 axes.
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

DESCRIPTION = (
    "Run a grid of parameters through one registered provider. Jobs go through "
    "ProviderPool.submit, the same path as blinder_submit_job. There is no second runner. "
    "design grid, random, lhs, and sobol are implemented. random, lhs, and sobol need samples. "
    "The same seed expands the same points. lhs visits each stratum once per axis. "
    "sobol is a seeded scrambled Joe-Kuo sequence. "
    "plan validates and expands the design and creates nothing: no directory, no provider jobs, "
    "and the scene mesh is left unchanged. "
    "start writes sweep.json, jobs.jsonl, and results.jsonl, then submits the grid. "
    "resume, or start with resume_from, replays jobs.jsonl. A finished cell whose output file "
    "is still present and still hashes is skipped and is not submitted again. Other cells are "
    "requeued. The skip and the requeue are lines in jobs.jsonl. "
    "Providers whose hardware is gpu, cuda, or mps take the ProviderPool GPU lease, so two of "
    "those jobs never run at the same time. CPU jobs do not take that lease. "
    "When nvidia-smi cannot be read (the same None result as direct3d_v3._nvidia_vram_mib), "
    "the sweep warns VRAM_UNKNOWN and still runs. "
    "At most 128 provider jobs are in flight, the provider pool handle cap. The next job is "
    "submitted only after an earlier job has finished once that many are in flight. jobs.jsonl "
    "records ordinal and in_flight on each queued or requeued line, and in_flight never exceeds 128. "
    "rank orders finished jobs by one mesh stat when the output is a mesh: scale_m, the mean edge "
    "length in metres from meshtools.stats.curvature_report. Otherwise it uses a numeric score "
    "field written by the provider. Lengths in the report are metres. "
    "This version does not render a contact sheet, because a sheet needs a scene render. "
    "rank still returns the ordered rows and writes no sheet image. "
    "Unknown action names and unknown keys return INVALID_PARAM and list the valid keys."
)

_ACTIONS = ("plan", "start", "status", "resume", "rank")
_PLAN_KEYS = (
    "cache",
    "design",
    "inputs",
    "limit",
    "name",
    "notes",
    "output_dir",
    "params",
    "provider",
    "resources",
    "samples",
    "seed",
    "seed_policy",
    "seeds",
    "task",
)
_START_KEYS = _PLAN_KEYS + ("resume_from",)
_STATUS_KEYS = ("collect", "max_collect", "sweep", "wait_s")
_RESUME_KEYS = ("sweep", "wait_s")
_RANK_KEYS = ("sweep", "top")
_LIMIT_KEYS = ("max_jobs",)
_RESOURCE_KEYS = ("gpu",)
_GPU_KEYS = ("device", "lease", "vram_budget_mb", "vram_estimate_mb")
_RANGE_KEYS = ("count", "from", "max", "min", "scale", "step", "to")
_DESIGNS = ("grid", "random", "lhs", "sobol")
_SOBOL_MAX_DIM = 21
# Joe-Kuo new-joe-kuo-6.21201 rows for dimensions 2..21: (s, a, m_i).
_JOE_KUO = (
    (1, 0, (1,)),
    (2, 1, (1, 3)),
    (3, 1, (1, 3, 1)),
    (3, 2, (1, 1, 1)),
    (4, 1, (1, 1, 3, 3)),
    (4, 4, (1, 3, 5, 13)),
    (5, 2, (1, 1, 5, 5, 17)),
    (5, 4, (1, 1, 5, 5, 5)),
    (5, 7, (1, 1, 7, 11, 19)),
    (5, 11, (1, 1, 5, 1, 1)),
    (5, 13, (1, 1, 1, 3, 11)),
    (5, 14, (1, 3, 5, 5, 31)),
    (6, 1, (1, 3, 3, 9, 7, 49)),
    (6, 13, (1, 1, 1, 15, 21, 21)),
    (6, 16, (1, 3, 1, 13, 27, 49)),
    (6, 19, (1, 1, 1, 15, 7, 5)),
    (6, 22, (1, 3, 1, 15, 13, 25)),
    (6, 25, (1, 1, 5, 5, 19, 61)),
    (7, 1, (1, 3, 7, 11, 23, 15, 103)),
    (7, 4, (1, 3, 7, 13, 13, 15, 69)),
)
_SEED_POLICIES = ("derived", "per_axis")
_DEFAULT_MAX_JOBS = 64
_HARD_CAP = 500
_NAME_MAX = 64
_TERMINAL = frozenset({"completed", "failed", "cancelled"})


class _Invalid(Exception):
    def __init__(self, code, message, path, details=None, hint=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}
        self.hint = hint


def _fail(code, message, path, details=None, hint=""):
    raise _Invalid(code, message, path, details, hint)


def _as_error(exc: _Invalid, request_id: str) -> dict:
    error = {
        "code": exc.code,
        "message": exc.message,
        "path": exc.path,
        "details": exc.details,
    }
    if exc.hint:
        error["hint"] = exc.hint
    return {"ok": False, "committed": False, "request_id": request_id, "error": error}


def _keys(path, value, valid):
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", f"{path} must be an object.", path, {"valid_keys": list(valid)})
    unknown = sorted(set(value) - set(valid))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r} at {path}.",
            path + "." + unknown[0],
            {"valid_keys": list(valid)},
            "Remove the unknown key.",
        )


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _encode(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def job_id(provider, version, params, input_hashes, seed) -> str:
    """First 12 hex chars of SHA-256 of the five identity fields, in that order."""
    payload = _encode([provider, version, params, input_hashes, seed])
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def _derived_seed(sweep_seed: int, point: dict) -> int:
    digest = hashlib.sha256(_encode(["derived", sweep_seed, point]).encode()).digest()
    return int.from_bytes(digest[:4], "big")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nvidia_vram_mib() -> int | None:
    """Device-wide memory.used, in MiB. None when nvidia-smi is missing or silent."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    values = []
    for line in proc.stdout.splitlines():
        token = line.strip().split(" ", 1)[0] if line.strip() else ""
        if token.isdigit():
            values.append(int(token))
    if not values:
        return None
    return max(values)


def _vram_warning():
    if _nvidia_vram_mib() is None:
        return {
            "code": "VRAM_UNKNOWN",
            "message": "nvidia-smi did not report device memory. The VRAM check was skipped and the sweep continues.",
            "path": "resources.gpu",
        }
    return None


def _check_json_value(value, path: str):
    if value is None or isinstance(value, str) or isinstance(value, bool) or _is_number(value):
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                _fail("INVALID_PARAM", f"JSON object keys at {path} must be strings.", path, {})
            _check_json_value(item, f"{path}.{key}")
        return
    _fail("INVALID_PARAM", f"Value at {path} is not JSON.", path, {})


def _axis_values(path: str, spec: dict) -> list:
    if "values" in spec and "range" in spec:
        _fail(
            "INVALID_PARAM",
            f"{path} has both values and range.",
            path,
            {"valid_keys": ["values", "range"]},
        )
    if "values" in spec:
        _keys(path, spec, ("values",))
        values = spec["values"]
        if not isinstance(values, list) or not values:
            _fail("INVALID_PARAM", f"{path}.values must be a non-empty list.", path + ".values", {})
        for index, item in enumerate(values):
            if isinstance(item, dict):
                _fail("INVALID_PARAM", f"{path}.values[{index}] must not be an object.", path, {})
            _check_json_value(item, f"{path}.values[{index}]")
        return list(values)
    if "range" not in spec:
        _fail("INVALID_PARAM", f"{path} is not an axis.", path, {"valid_keys": ["values", "range"]})
    _keys(path, spec, ("range",))
    _keys(path + ".range", spec["range"], _RANGE_KEYS)
    return _range_values(path + ".range", spec["range"])


def _range_bounds(path: str, spec: dict) -> tuple:
    start = spec["from"] if "from" in spec else spec.get("min")
    end = spec["to"] if "to" in spec else spec.get("max")
    if start is None or end is None:
        _fail("INVALID_PARAM", f"{path} requires from/to or min/max.", path, {"valid_keys": list(_RANGE_KEYS)})
    if "from" in spec and "min" in spec and spec["from"] != spec["min"]:
        _fail("INVALID_PARAM", f"{path} has both from and min.", path, {})
    if "to" in spec and "max" in spec and spec["to"] != spec["max"]:
        _fail("INVALID_PARAM", f"{path} has both to and max.", path, {})
    return start, end


def _range_values(path: str, spec: dict) -> list:
    start, end = _range_bounds(path, spec)
    if not _is_number(start) or not _is_number(end):
        _fail("INVALID_PARAM", f"{path}.from and to must be finite numbers.", path, {})
    spec = dict(spec)
    spec["from"] = start
    spec["to"] = end
    if "step" in spec and "count" in spec:
        _fail("INVALID_PARAM", f"{path} accepts step or count, not both.", path, {"valid_keys": ["step", "count"]})
    scale = spec.get("scale", "linear")
    if scale not in ("linear", "log"):
        _fail("INVALID_PARAM", f"{path}.scale must be linear or log.", path + ".scale", {"valid_keys": ["linear", "log"]})
    if "count" in spec:
        count = spec["count"]
        if not _is_int(count) or count < 1 or count > _HARD_CAP:
            _fail("INVALID_PARAM", f"{path}.count must be an integer from 1 to {_HARD_CAP}.", path + ".count", {})
        if count == 1:
            return [start]
        if scale == "log":
            if start <= 0 or end <= 0:
                _fail("INVALID_PARAM", f"{path} log range needs from and to above 0.", path, {})
            log_start = math.log(float(start))
            log_end = math.log(float(end))
            return [math.exp(log_start + (log_end - log_start) * i / (count - 1)) for i in range(count)]
        return [start + (end - start) * i / (count - 1) for i in range(count)]
    step = spec.get("step", 1)
    if not _is_number(step) or step == 0:
        _fail("INVALID_PARAM", f"{path}.step must be a non-zero finite number.", path + ".step", {})
    if (end - start) * step < 0:
        _fail("INVALID_PARAM", f"{path}.step points away from to.", path + ".step", {})
    if _is_int(start) and _is_int(end) and _is_int(step):
        return list(range(int(start), int(end) + (1 if step > 0 else -1), int(step)))
    values = []
    cursor = float(start)
    guard = 0
    while (step > 0 and cursor <= float(end) + abs(float(step)) * 1e-9) or (
        step < 0 and cursor >= float(end) - abs(float(step)) * 1e-9
    ):
        values.append(cursor)
        cursor += float(step)
        guard += 1
        if guard > _HARD_CAP:
            _fail("PLAN_TOO_LARGE", f"{path} expands past {_HARD_CAP} values.", path, {"count": guard})
        if abs(cursor - float(start)) < abs(float(step)) * 1e-12:
            break
    if not values:
        _fail("INVALID_PARAM", f"{path} produced no values.", path, {})
    return values


def _parse_axes(params: dict) -> tuple[dict, list]:
    if not isinstance(params, dict):
        _fail("INVALID_PARAM", "params must be an object.", "params", {})
    constants = {}
    axes = []
    for key, value in params.items():
        if not isinstance(key, str) or not key:
            _fail("INVALID_PARAM", "params keys must be non-empty strings.", "params", {})
        path = "params." + key
        if isinstance(value, dict) and ("values" in value or "range" in value):
            axes.append((key, value, path))
        else:
            _check_json_value(value, path)
            constants[key] = value
    return constants, axes


def _axis_kind(path: str, spec: dict) -> dict:
    """Classify one sampler axis as discrete values or a numeric range."""
    if "values" in spec and "range" in spec:
        _fail(
            "INVALID_PARAM",
            f"{path} has both values and range.",
            path,
            {"valid_keys": ["values", "range"]},
        )
    if "values" in spec:
        values = _axis_values(path, spec)
        return {"kind": "discrete", "values": values}
    if "range" not in spec:
        _fail("INVALID_PARAM", f"{path} is not an axis.", path, {"valid_keys": ["values", "range"]})
    _keys(path, spec, ("range",))
    range_spec = spec["range"]
    _keys(path + ".range", range_spec, _RANGE_KEYS)
    start, end = _range_bounds(path + ".range", range_spec)
    if not _is_number(start) or not _is_number(end):
        _fail("INVALID_PARAM", f"{path}.range.from and to must be finite numbers.", path + ".range", {})
    scale = range_spec.get("scale", "linear")
    if scale not in ("linear", "log"):
        _fail(
            "INVALID_PARAM",
            f"{path}.range.scale must be linear or log.",
            path + ".range.scale",
            {"valid_keys": ["linear", "log"]},
        )
    if scale == "log" and (start <= 0 or end <= 0):
        _fail("INVALID_PARAM", f"{path}.range log range needs from and to above 0.", path + ".range", {})
    if "count" in range_spec:
        return {"kind": "discrete", "values": _range_values(path + ".range", range_spec)}
    step = range_spec.get("step")
    integer = _is_int(start) and _is_int(end) and (step is None or _is_int(step))
    if integer:
        return {"kind": "discrete", "values": _range_values(path + ".range", range_spec)}
    if step is not None:
        if not _is_number(step) or step == 0:
            _fail("INVALID_PARAM", f"{path}.range.step must be a non-zero finite number.", path + ".range.step", {})
        if (end - start) * step < 0:
            _fail("INVALID_PARAM", f"{path}.range.step points away from to.", path + ".range.step", {})
    lo = float(start)
    hi = float(end)
    if hi < lo:
        lo, hi = hi, lo
    return {"kind": "continuous", "from": lo, "to": hi, "scale": scale, "integer": False}


def _map_unit(axis: dict, unit: float):
    clipped = 0.0 if unit <= 0.0 else (1.0 - 1e-15 if unit >= 1.0 else float(unit))
    if axis["kind"] == "discrete":
        values = axis["values"]
        index = min(int(clipped * len(values)), len(values) - 1)
        return values[index]
    lo = axis["from"]
    hi = axis["to"]
    if axis["scale"] == "log":
        mapped = math.exp(math.log(lo) + clipped * (math.log(hi) - math.log(lo)))
    else:
        mapped = lo + clipped * (hi - lo)
    if mapped < lo:
        return lo
    if mapped > hi:
        return hi
    return mapped


def _unit_random(samples: int, dims: int, seed: int):
    import numpy as np

    rng = np.random.default_rng(seed)
    if dims == 0:
        return np.zeros((samples, 0), dtype=np.float64)
    return rng.random((samples, dims))


def _unit_lhs(samples: int, dims: int, seed: int):
    import numpy as np

    rng = np.random.default_rng(seed)
    if dims == 0:
        return np.zeros((samples, 0), dtype=np.float64)
    out = np.empty((samples, dims), dtype=np.float64)
    for dim in range(dims):
        order = rng.permutation(samples)
        jitter = rng.random(samples)
        out[:, dim] = (order + jitter) / float(samples)
    return out


def _sobol_direction_numbers(dim: int, bits: int) -> list[list[int]]:
    directions = []
    first = [0] + [1 << (bits - index) for index in range(1, bits + 1)]
    directions.append(first)
    for axis in range(1, dim):
        degree, coeff, initial = _JOE_KUO[axis - 1]
        vector = [0] * (bits + 1)
        for index in range(1, min(degree, bits) + 1):
            vector[index] = int(initial[index - 1]) << (bits - index)
        for index in range(degree + 1, bits + 1):
            value = vector[index - degree] ^ (vector[index - degree] >> degree)
            for bit in range(1, degree):
                if (coeff >> (degree - 1 - bit)) & 1:
                    value ^= vector[index - bit]
            vector[index] = value
        directions.append(vector)
    return directions


def _unit_sobol(samples: int, dims: int, seed: int):
    import numpy as np

    if dims > _SOBOL_MAX_DIM:
        _fail(
            "INVALID_PARAM",
            f"sobol supports at most {_SOBOL_MAX_DIM} axes.",
            "params",
            {"axes": dims, "max": _SOBOL_MAX_DIM},
        )
    if dims == 0:
        return np.zeros((samples, 0), dtype=np.float64)
    bits = 32
    directions = _sobol_direction_numbers(dims, bits)
    rng = np.random.default_rng(seed)
    shifts = [int(value) for value in rng.integers(0, 1 << bits, size=dims, dtype=np.uint32)]
    state = [0] * dims
    scale = float(1 << bits)
    out = np.empty((samples, dims), dtype=np.float64)
    for row in range(samples):
        if row == 0:
            for dim in range(dims):
                out[row, dim] = ((state[dim] ^ shifts[dim]) & ((1 << bits) - 1)) / scale
            continue
        cursor = row - 1
        bit = 1
        while cursor & 1:
            bit += 1
            cursor >>= 1
        for dim in range(dims):
            state[dim] ^= directions[dim][bit]
            out[row, dim] = ((state[dim] ^ shifts[dim]) & ((1 << bits) - 1)) / scale
    return out


def expand_sampled(params: dict, design: str, samples: int, seed: int) -> list:
    constants, raw_axes = _parse_axes(params)
    axes = [(name, _axis_kind(path, spec)) for name, spec, path in raw_axes]
    if design == "random":
        unit = _unit_random(samples, len(axes), seed)
    elif design == "lhs":
        unit = _unit_lhs(samples, len(axes), seed)
    elif design == "sobol":
        unit = _unit_sobol(samples, len(axes), seed)
    else:
        _fail("INVALID_PARAM", f"design {design!r} is not implemented.", "design", {"valid_keys": list(_DESIGNS)})
    points = []
    for row in range(samples):
        point = dict(constants)
        for index, (name, axis) in enumerate(axes):
            point[name] = _map_unit(axis, float(unit[row, index]) if len(axes) else 0.0)
        points.append(point)
    return points


def expand_points(params: dict) -> list:
    """Grid points. The first axis is slowest. Constants are copied onto every point."""
    if not isinstance(params, dict):
        _fail("INVALID_PARAM", "params must be an object.", "params", {})
    constants = {}
    axes = []
    for key, value in params.items():
        if not isinstance(key, str) or not key:
            _fail("INVALID_PARAM", "params keys must be non-empty strings.", "params", {})
        path = "params." + key
        if isinstance(value, dict) and ("values" in value or "range" in value):
            axes.append((key, _axis_values(path, value)))
        else:
            _check_json_value(value, path)
            constants[key] = value
    size = 1
    for _name, values in axes:
        size *= len(values)
        if size > _HARD_CAP:
            _fail(
                "PLAN_TOO_LARGE",
                f"The grid has more than {_HARD_CAP} points.",
                "params",
                {"count": size, "max_jobs": _HARD_CAP},
                "Use fewer axis values. The hard cap is 500.",
            )
    points = [dict(constants)]
    for name, values in axes:
        points = [{**point, name: item} for point in points for item in values]
    return points


def _seed_values(seeds) -> list:
    if isinstance(seeds, list):
        values = seeds
    elif isinstance(seeds, dict):
        _keys("seeds", seeds, ("values",))
        values = seeds.get("values")
    else:
        _fail("INVALID_PARAM", "seeds must be a list of integers or {values: [...]} .", "seeds", {"valid_keys": ["values"]})
    if not isinstance(values, list) or not values or not all(_is_int(item) for item in values):
        _fail("INVALID_PARAM", "seeds must be a non-empty list of integers.", "seeds", {})
    return list(values)


def _input_records(inputs) -> list:
    if inputs is None:
        return []
    raw = []
    if isinstance(inputs, list):
        raw = inputs
    elif isinstance(inputs, dict):
        for key, item in inputs.items():
            if isinstance(item, str):
                raw.append(item)
            elif isinstance(item, list) and all(isinstance(part, str) for part in item):
                raw.extend(item)
            else:
                _fail("INVALID_PARAM", f"inputs.{key} must be a path or a list of paths.", "inputs." + str(key), {})
    else:
        _fail("INVALID_PARAM", "inputs must be a list of paths or an object of paths.", "inputs", {})
    records = []
    for item in raw:
        if not isinstance(item, str) or not item:
            _fail("INVALID_PARAM", "Each input must be a non-empty path.", "inputs", {})
        path = Path(item).expanduser().resolve()
        if not path.is_file():
            _fail("INVALID_PARAM", f"Input is not a file: {item}", "inputs", {})
        records.append({"path": str(path), "sha256": _sha256_file(path)})
    records.sort(key=lambda row: row["path"])
    return records


def _name_ok(name: str) -> bool:
    if not isinstance(name, str) or not name or len(name) > _NAME_MAX:
        return False
    if not name[0].isalnum():
        return False
    return all(char.isalnum() or char in "_-" for char in name)


def _directory_for(body: dict, name: str, resume_from):
    if resume_from is not None:
        if not isinstance(resume_from, str) or not resume_from:
            _fail("INVALID_PARAM", "resume_from must be the sweep directory.", "resume_from", {})
        directory = Path(resume_from).expanduser().resolve()
        output_dir = body.get("output_dir")
        if output_dir is not None:
            other = Path(output_dir).expanduser().resolve()
            if other != directory:
                _fail(
                    "INVALID_PARAM",
                    "output_dir and resume_from point at different directories.",
                    "output_dir",
                    {},
                )
        return directory
    output_dir = body.get("output_dir")
    if output_dir is not None:
        if not isinstance(output_dir, str) or not output_dir:
            _fail("INVALID_PARAM", "output_dir must be a path.", "output_dir", {})
        return Path(output_dir).expanduser().resolve()
    base = Path.cwd() / "blinder_out" / "sweeps"
    candidate = base / name
    if not candidate.exists():
        return candidate
    for suffix in range(2, 1000):
        alt = base / f"{name}-{suffix}"
        if not alt.exists():
            return alt
    _fail("INVALID_PARAM", "No free sweep directory for this name.", "name", {})


def _parse_resources(resources):
    if resources is None:
        return {}
    _keys("resources", resources, _RESOURCE_KEYS)
    gpu = resources.get("gpu")
    if gpu is None:
        return {}
    _keys("resources.gpu", gpu, _GPU_KEYS)
    parsed = {}
    if "device" in gpu:
        device = gpu["device"]
        if not (_is_int(device) and device >= 0) and not (isinstance(device, str) and device):
            _fail("INVALID_PARAM", "resources.gpu.device must be a non-negative integer or a string.", "resources.gpu.device", {})
        parsed["device"] = device
    if "lease" in gpu:
        if gpu["lease"] is not True:
            _fail(
                "INVALID_PARAM",
                "ProviderPool keeps the GPU lease for hardware gpu, cuda, and mps. Omit lease or set it true.",
                "resources.gpu.lease",
                {"valid_keys": [True]},
            )
        parsed["lease"] = True
    for key in ("vram_budget_mb", "vram_estimate_mb"):
        if key in gpu:
            if not _is_number(gpu[key]) or gpu[key] < 0:
                _fail("INVALID_PARAM", f"resources.gpu.{key} must be a finite number of MiB >= 0.", "resources.gpu." + key, {})
            parsed[key] = gpu[key]
    return {"gpu": parsed} if parsed else {"gpu": {}}


def _parse_limit(limit) -> int:
    if limit is None:
        return _DEFAULT_MAX_JOBS
    _keys("limit", limit, _LIMIT_KEYS)
    if "max_jobs" not in limit:
        return _DEFAULT_MAX_JOBS
    max_jobs = limit["max_jobs"]
    if not _is_int(max_jobs) or max_jobs < 1 or max_jobs > _HARD_CAP:
        _fail(
            "INVALID_PARAM",
            f"limit.max_jobs must be an integer from 1 to {_HARD_CAP}.",
            "limit.max_jobs",
            {"max": _HARD_CAP},
        )
    return max_jobs


def _provider_info(worker, provider: str) -> dict:
    catalog = worker.providers.catalog().get("providers", {})
    info = catalog.get(provider)
    if not isinstance(info, dict):
        _fail(
            "PROVIDER_NOT_FOUND",
            f"Unknown provider {provider!r}.",
            "provider",
            {"providers": sorted(catalog)},
            "Call blinder_providers and use one of the listed ids.",
        )
    return info


def _resolve(worker, body: dict, *, allow_resume: bool) -> dict:
    valid = _START_KEYS if allow_resume else _PLAN_KEYS
    _keys("action", body, valid)
    name = body.get("name")
    if not _name_ok(name):
        _fail(
            "INVALID_PARAM",
            "name must be 1 to 64 characters, start with a letter or digit, and use only letters, digits, '_' and '-'.",
            "name",
            {},
        )
    provider = body.get("provider")
    if not isinstance(provider, str) or not provider:
        _fail("INVALID_PARAM", "provider must be a registered provider id.", "provider", {})
    info = _provider_info(worker, provider)
    tasks = info.get("tasks") or []
    task = body.get("task")
    if task is None:
        if len(tasks) != 1:
            _fail("INVALID_PARAM", "task is required when the provider has more than one task.", "task", {"valid_keys": list(tasks)})
        task = tasks[0]
    elif task not in tasks:
        _fail("INVALID_PARAM", f"Unknown task {task!r}.", "task", {"valid_keys": list(tasks)})
    design = body.get("design", "grid")
    if design not in _DESIGNS:
        _fail(
            "INVALID_PARAM",
            f"design {design!r} is not implemented.",
            "design",
            {"valid_keys": list(_DESIGNS)},
            "Use design grid, random, lhs, or sobol.",
        )
    if "params" not in body:
        _fail("INVALID_PARAM", "params is required.", "params", {"valid_keys": list(valid)})
    policy = body.get("seed_policy", "derived")
    if policy not in _SEED_POLICIES:
        _fail("INVALID_PARAM", f"Unknown seed_policy {policy!r}.", "seed_policy", {"valid_keys": list(_SEED_POLICIES)})
    sweep_seed = body.get("seed", 0)
    if not _is_int(sweep_seed):
        _fail("INVALID_PARAM", "seed must be an integer.", "seed", {})
    seeds = body.get("seeds")
    seed_axis = _seed_values(seeds) if seeds is not None else None
    if policy == "per_axis" and seed_axis is None:
        _fail("INVALID_PARAM", "seed_policy per_axis requires seeds.", "seed_policy", {})
    samples = body.get("samples")
    if design == "grid":
        points = expand_points(body["params"])
    else:
        if not _is_int(samples) or samples < 1 or samples > _HARD_CAP:
            _fail(
                "INVALID_PARAM",
                f"samples must be an integer from 1 to {_HARD_CAP} for design {design}.",
                "samples",
                {"max": _HARD_CAP},
            )
        points = expand_sampled(body["params"], design, samples, sweep_seed)
    if seed_axis is not None:
        if any("seed" in point for point in points):
            _fail("INVALID_PARAM", "seed is both a params axis and seeds.", "seeds", {})
        points = [{**point, "seed": value} for point in points for value in seed_axis]
    max_jobs = _parse_limit(body.get("limit"))
    if len(points) > max_jobs:
        _fail(
            "PLAN_TOO_LARGE",
            f"The design has {len(points)} points and limit.max_jobs is {max_jobs}.",
            "limit.max_jobs",
            {"count": len(points), "max_jobs": max_jobs},
            "Raise limit.max_jobs (hard cap 500) or drop an axis value.",
        )
    cache = body.get("cache", True)
    if not isinstance(cache, bool):
        _fail("INVALID_PARAM", "cache must be a boolean.", "cache", {})
    notes = body.get("notes")
    if notes is not None and not isinstance(notes, str):
        _fail("INVALID_PARAM", "notes must be a string.", "notes", {})
    resources = _parse_resources(body.get("resources"))
    input_hashes = _input_records(body.get("inputs"))
    input_paths = [row["path"] for row in input_hashes]
    resume_from = body.get("resume_from") if allow_resume else None
    directory = _directory_for(body, name, resume_from)
    version = info.get("version")
    if not isinstance(version, str) or not version:
        _fail("PROVIDER_NOT_FOUND", f"Provider {provider!r} has no version.", "provider", {})
    jobs = []
    for index, point in enumerate(points):
        if "seed" in point and seed_axis is not None:
            seed = point["seed"]
        else:
            seed = _derived_seed(sweep_seed, point)
        jobs.append({
            "job_id": job_id(provider, version, point, input_hashes, seed),
            "index": index,
            "params": point,
            "seed": seed,
            "input_hashes": input_hashes,
        })
    resolved = {
        "cache": cache,
        "design": design,
        "inputs": input_hashes,
        "limit": {"max_jobs": max_jobs},
        "name": name,
        "params": body["params"],
        "provider": provider,
        "provider_version": version,
        "resources": resources,
        "seed": sweep_seed,
        "seed_policy": policy,
        "seeds": seeds,
        "task": task,
    }
    if design != "grid":
        resolved["samples"] = samples
    warning = _vram_warning()
    return {
        "name": name,
        "provider": provider,
        "version": version,
        "task": task,
        "directory": directory,
        "jobs": jobs,
        "resolved": resolved,
        "spec_hash": hashlib.sha256(_encode(resolved).encode()).hexdigest(),
        "input_paths": input_paths,
        "notes": notes,
        "warnings": [warning] if warning else [],
        "vram_used_mib": _nvidia_vram_mib(),
        "resume_from": resume_from,
        "cache": cache,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail("SWEEP_CORRUPT", f"Could not read {path.name}.", path.name, {})
    if not isinstance(payload, dict):
        _fail("SWEEP_CORRUPT", f"{path.name} is not an object.", path.name, {})
    return payload


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(_encode(record) + "\n")
        handle.flush()


def _read_jsonl(path: Path) -> list:
    if not path.is_file():
        return []
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            _fail("SWEEP_CORRUPT", f"{path.name} line {line_number} is not JSON.", path.name, {})
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _resume_decision(events: list, job_id: str):
    """Return ``(skip|requeue, reason)`` from the job's events and its output file."""
    finished = None
    for event in events:
        if event.get("job_id") != job_id:
            continue
        kind = event.get("event")
        if kind in ("queued", "requeued", "failed"):
            finished = None
        elif kind == "finished":
            finished = event
    if not isinstance(finished, dict):
        return "requeue", "not_finished"
    output = finished.get("output")
    digest = finished.get("output_sha256")
    if not isinstance(output, str) or not output:
        return "requeue", "output_missing"
    path = Path(output)
    if not path.is_file():
        return "requeue", "output_missing"
    if not isinstance(digest, str) or _sha256_file(path) != digest:
        return "requeue", "output_hash_mismatch"
    return "skip", "finished"


def _open_provider_id(events: list, job_id: str):
    provider_id = None
    for event in events:
        if event.get("job_id") != job_id:
            continue
        kind = event.get("event")
        if kind in ("queued", "requeued") and isinstance(event.get("provider_job_id"), str):
            provider_id = event["provider_job_id"]
        elif kind in ("finished", "failed"):
            provider_id = None
    return provider_id


def _seen(events: list, job_id: str) -> bool:
    return any(event.get("job_id") == job_id for event in events)


def _parse_mesh(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    stripped = text.lstrip()
    if path.suffix.lower() == ".json" or stripped.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict):
            return None
        raw = payload.get("vertices", payload.get("verts"))
        if not isinstance(raw, list) or not raw:
            return None
        positions = []
        for item in raw:
            if not isinstance(item, list) or len(item) < 3 or not all(_is_number(part) for part in item[:3]):
                return None
            positions.append([float(item[0]), float(item[1]), float(item[2])])
        faces = payload.get("faces") or []
        triangles = _faces_to_triangles(faces, len(positions))
        if triangles is None:
            return None
        return positions, triangles
    if path.suffix.lower() != ".obj" and not any(line.startswith("v ") for line in text.splitlines()):
        return None
    positions = []
    faces = []
    for line in text.splitlines():
        if line.startswith("v "):
            parts = line.split()
            if len(parts) < 4:
                return None
            try:
                positions.append([float(parts[1]), float(parts[2]), float(parts[3])])
            except ValueError:
                return None
        elif line.startswith("f "):
            corners = []
            for token in line.split()[1:]:
                piece = token.split("/")[0]
                if not piece:
                    return None
                try:
                    corners.append(int(piece))
                except ValueError:
                    return None
            faces.append(corners)
    if not positions:
        return None
    triangles = []
    for face in faces:
        zero = []
        for corner in face:
            index = corner - 1 if corner > 0 else len(positions) + corner
            if index < 0 or index >= len(positions):
                return None
            zero.append(index)
        if len(zero) < 3:
            continue
        for offset in range(1, len(zero) - 1):
            triangles.append([zero[0], zero[offset], zero[offset + 1]])
    return positions, triangles


def _faces_to_triangles(faces, count: int):
    if not isinstance(faces, list):
        return None
    triangles = []
    for face in faces:
        if not isinstance(face, list) or len(face) < 3:
            return None
        if not all(_is_int(index) and 0 <= index < count for index in face):
            return None
        for offset in range(1, len(face) - 1):
            triangles.append([face[0], face[offset], face[offset + 1]])
    return triangles


def _parse_score(path: Path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("score")
    if _is_number(value):
        return float(value)
    return None


def _score_path(path: Path):
    parsed = _parse_mesh(path)
    if parsed is not None:
        positions, triangles = parsed
        import numpy as np

        from .meshtools.stats import curvature_report

        array = np.asarray(positions, dtype=np.float64)
        faces = np.asarray(triangles, dtype=np.int32) if triangles else np.zeros((0, 3), dtype=np.int32)
        value = float(curvature_report(array, faces)[0]["scale_m"])
        if not math.isfinite(value):
            value = 0.0
        return {"scale_m": value}, value, "mesh"
    score = _parse_score(path)
    if score is not None:
        return {"score": score}, score, "field"
    return {}, None, "none"


def _pool_cap() -> int:
    from .providers import _MAX_JOBS

    return _MAX_JOBS


def _job_map(jobs: list) -> dict:
    return {job["job_id"]: job for job in jobs}


def _drive(worker, ctx: dict, *, wait_s, collect_limit):
    from .providers import _MAX_JOBS

    directory = ctx["directory"]
    jobs_path = directory / "jobs.jsonl"
    results_path = directory / "results.jsonl"
    events = _read_jsonl(jobs_path)
    jobs = ctx["jobs"]
    by_id = _job_map(jobs)
    pending = []
    inflight = {}
    skipped = 0
    for job in jobs:
        provider_id = _open_provider_id(events, job["job_id"])
        if provider_id:
            inflight[job["job_id"]] = provider_id
            continue
        action, reason = _resume_decision(events, job["job_id"])
        if action == "skip" and ctx["cache"]:
            _append_jsonl(jobs_path, {
                "event": "skipped",
                "index": job["index"],
                "job_id": job["job_id"],
                "output": _finished_output(events, job["job_id"]),
                "reason": reason,
            })
            skipped += 1
            continue
        kind = "requeued" if _seen(events, job["job_id"]) else "queued"
        pending.append((job, kind, reason if kind == "requeued" else "new"))
    submitted_now = set()
    collected_now = 0
    ordinal = 0
    deadline = None if wait_s is None else time.monotonic() + float(wait_s)
    started = set()

    def record_terminal(job, provider_id, report):
        nonlocal collected_now
        state = report.get("state")
        if state != "completed":
            _append_jsonl(jobs_path, {
                "event": "failed",
                "index": job["index"],
                "job_id": job["job_id"],
                "provider_job_id": provider_id,
                "reason": state or "failed",
                "error": report.get("error", ""),
            })
            _append_jsonl(results_path, {
                "index": job["index"],
                "job_id": job["job_id"],
                "metrics": {},
                "paths": {},
                "point": job["params"],
                "score": None,
                "seed": job["seed"],
                "status": state or "failed",
                "timings": {"queued_ms": report.get("queued_ms", 0)},
                "vram_peak_mb": None,
            })
            return
        artifacts = []
        result = report.get("result") if isinstance(report.get("result"), dict) else {}
        for item in result.get("artifacts") or []:
            if isinstance(item, dict) and isinstance(item.get("absolute_path"), str):
                artifacts.append(Path(item["absolute_path"]))
        if not artifacts:
            _append_jsonl(jobs_path, {
                "event": "failed",
                "index": job["index"],
                "job_id": job["job_id"],
                "provider_job_id": provider_id,
                "reason": "no_artifact",
            })
            return
        dest_dir = directory / "jobs" / job["job_id"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        chosen = None
        metrics = {}
        score = None
        kind = "none"
        for source in artifacts:
            if not source.is_file():
                continue
            dest = dest_dir / source.name
            shutil.copyfile(source, dest)
            trial_metrics, trial_score, trial_kind = _score_path(dest)
            if chosen is None:
                chosen = dest
                metrics, score, kind = trial_metrics, trial_score, trial_kind
            if trial_score is not None and kind == "none":
                chosen = dest
                metrics, score, kind = trial_metrics, trial_score, trial_kind
            if trial_kind == "mesh":
                chosen = dest
                metrics, score, kind = trial_metrics, trial_score, trial_kind
                break
        if chosen is None:
            _append_jsonl(jobs_path, {
                "event": "failed",
                "index": job["index"],
                "job_id": job["job_id"],
                "provider_job_id": provider_id,
                "reason": "no_artifact",
            })
            return
        digest = _sha256_file(chosen)
        (dest_dir / "stats.json").write_text(
            json.dumps({"kind": kind, "metrics": metrics, "score": score}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        _append_jsonl(results_path, {
            "index": job["index"],
            "job_id": job["job_id"],
            "kind": kind,
            "metrics": metrics,
            "output_sha256": digest,
            "paths": {"output": str(chosen)},
            "point": job["params"],
            "score": score,
            "seed": job["seed"],
            "status": "finished",
            "timings": {"queued_ms": report.get("queued_ms", 0)},
            "vram_peak_mb": None,
        })
        _append_jsonl(jobs_path, {
            "event": "finished",
            "index": job["index"],
            "job_id": job["job_id"],
            "kind": kind,
            "output": str(chosen),
            "output_sha256": digest,
            "provider_job_id": provider_id,
        })
        collected_now += 1

    def poll():
        progressed = False
        for job_id, provider_id in list(inflight.items()):
            job = by_id.get(job_id)
            if job is None:
                del inflight[job_id]
                continue
            try:
                report = worker.providers.status(provider_id)
            except ValueError:
                del inflight[job_id]
                if job_id in submitted_now:
                    _append_jsonl(jobs_path, {
                        "event": "failed",
                        "index": job["index"],
                        "job_id": job_id,
                        "provider_job_id": provider_id,
                        "reason": "lost",
                    })
                else:
                    pending.append((job, "requeued", "not_finished"))
                progressed = True
                continue
            state = report.get("state")
            if state == "running" and job_id not in started:
                started.add(job_id)
                _append_jsonl(jobs_path, {
                    "event": "started",
                    "index": job["index"],
                    "job_id": job_id,
                    "lease": report.get("lease"),
                    "provider_job_id": provider_id,
                })
            if state in _TERMINAL:
                del inflight[job_id]
                record_terminal(job, provider_id, report)
                progressed = True
                if collect_limit is not None and collected_now >= collect_limit:
                    return True
        return progressed

    while pending or inflight:
        if deadline is not None and time.monotonic() >= deadline:
            break
        if collect_limit is not None and collected_now >= collect_limit:
            break
        while pending and len(inflight) < _MAX_JOBS:
            if deadline is not None and time.monotonic() >= deadline:
                break
            job, kind, reason = pending.pop(0)
            try:
                report = worker.providers.submit(
                    ctx["provider"],
                    ctx["task"],
                    parameters=job["params"],
                    inputs=ctx["input_paths"] or None,
                )
            except ValueError as exc:
                if "queue is full" in str(exc):
                    _fail(
                        "PLAN_TOO_LARGE",
                        "The provider pool refused a job because 128 handles were still in use.",
                        "params",
                        {"max_in_flight": _MAX_JOBS},
                        "The sweep windows at the pool cap. This submission exceeded it.",
                    )
                _append_jsonl(jobs_path, {
                    "event": "failed",
                    "index": job["index"],
                    "job_id": job["job_id"],
                    "error": str(exc),
                    "reason": "submit",
                })
                continue
            ordinal += 1
            provider_id = report.get("job_id")
            state = report.get("state")
            if state not in _TERMINAL:
                inflight[job["job_id"]] = provider_id
            in_flight = len(inflight)
            line = {
                "event": kind,
                "in_flight": in_flight,
                "index": job["index"],
                "job_id": job["job_id"],
                "ordinal": ordinal,
                "provider_job_id": provider_id,
                "reason": reason,
            }
            _append_jsonl(jobs_path, line)
            submitted_now.add(job["job_id"])
            if state in _TERMINAL:
                record_terminal(job, provider_id, report)
            if collect_limit is not None and collected_now >= collect_limit:
                break
        if not inflight:
            if not pending:
                break
            continue
        if not poll():
            if deadline is not None and time.monotonic() >= deadline:
                break
            time.sleep(0.02)
    return skipped


def _finished_output(events: list, job_id: str):
    output = None
    for event in events:
        if event.get("job_id") == job_id and event.get("event") == "finished":
            output = event.get("output")
    return output


def _latest_results(path: Path) -> list:
    latest = {}
    order = []
    for row in _read_jsonl(path):
        job_id = row.get("job_id")
        if not isinstance(job_id, str):
            continue
        if job_id not in latest:
            order.append(job_id)
        latest[job_id] = row
    rows = [latest[job_id] for job_id in order]
    rows.sort(key=lambda row: row.get("index", 0))
    return rows


def _counts(jobs: list, events: list, results: list, skipped: int) -> dict:
    state = {job["job_id"]: "queued" for job in jobs}
    for event in events:
        job_id = event.get("job_id")
        if job_id not in state:
            continue
        kind = event.get("event")
        if kind in ("queued", "requeued"):
            state[job_id] = "queued"
        elif kind == "started":
            if state[job_id] != "finished":
                state[job_id] = "running"
        elif kind == "finished":
            state[job_id] = "finished"
        elif kind == "failed":
            state[job_id] = "failed"
        elif kind == "skipped":
            state[job_id] = "finished"
    values = list(state.values())
    collected = sum(1 for row in results if row.get("status") == "finished")
    return {
        "cached": skipped,
        "collected": collected,
        "failed": values.count("failed"),
        "finished": values.count("finished"),
        "queued": values.count("queued"),
        "running": values.count("running"),
        "total": len(jobs),
    }


def _rank_rows(results: list, top):
    finished = [row for row in results if row.get("status") == "finished"]

    def sort_key(row):
        score = row.get("score")
        if not _is_number(score):
            return (1, 0.0, row.get("job_id", ""))
        return (0, -float(score), row.get("job_id", ""))

    finished.sort(key=sort_key)
    if _is_int(top) and top >= 0:
        finished = finished[:top]
    rows = []
    ranges = {}
    for index, row in enumerate(finished, start=1):
        metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        for key, value in metrics.items():
            if _is_number(value):
                slot = ranges.setdefault(key, {"max": float(value), "min": float(value)})
                slot["min"] = min(slot["min"], float(value))
                slot["max"] = max(slot["max"], float(value))
        score = row.get("score")
        rows.append({
            "flags": [row.get("kind")] if isinstance(row.get("kind"), str) else [],
            "job": row.get("job_id"),
            "metrics": metrics,
            "point": row.get("point"),
            "rank": index,
            "score": float(score) if _is_number(score) else None,
        })
    return rows, ranges


def _paths(directory: Path) -> dict:
    return {
        "dir": str(directory),
        "jobs_jsonl": str(directory / "jobs.jsonl"),
        "results_jsonl": str(directory / "results.jsonl"),
        "sweep_json": str(directory / "sweep.json"),
    }


def _state_name(counts: dict) -> str:
    if counts["running"] or counts["queued"]:
        return "running"
    return "finished"


def _envelope(ctx, request_id, started, *, state, counts, results, skipped, plan_jobs=None):
    rows, ranges = _rank_rows(results, 3)
    body = {
        "best": rows[:3],
        "committed": False,
        "contact_sheet": False,
        "counts": counts,
        "elapsed_s": round(time.monotonic() - started, 6),
        "lengths": "metres",
        "norm_ranges": ranges,
        "ok": True,
        "request_id": request_id,
        "state": state,
        "sweep": ctx["name"],
        "warnings": list(ctx["warnings"]),
    }
    if plan_jobs is not None:
        body["plan"] = {
            "estimated_disk_mb": 0,
            "estimated_gpu_s": 0,
            "jobs": plan_jobs,
            "points": len(plan_jobs),
            "vram_ok": True,
            "warnings": list(ctx["warnings"]),
        }
        body["created"] = False
        body["provider"] = ctx["provider"]
        body["provider_version"] = ctx["version"]
        body["output_dir"] = str(ctx["directory"])
    else:
        body["paths"] = _paths(ctx["directory"])
        body["results"] = results
        body["cached"] = skipped
    return body


def _plan_jobs(ctx) -> list:
    return [
        {
            "index": job["index"],
            "input_hashes": job["input_hashes"],
            "job_id": job["job_id"],
            "params": job["params"],
            "point": job["params"],
            "seed": job["seed"],
        }
        for job in ctx["jobs"]
    ]


def _manifest(ctx, state: str, created: str, finished) -> dict:
    return {
        "contact_sheet": False,
        "created": created,
        "finished": finished,
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "vram_used_mib": ctx["vram_used_mib"],
        },
        "jobs": ctx["jobs"],
        "lengths": "metres",
        "name": ctx["name"],
        "notes": ctx["notes"],
        "spec": ctx["resolved"],
        "spec_hash": ctx["spec_hash"],
        "state": state,
        "version": 1,
        "warnings": ctx["warnings"],
        "window": _pool_cap(),
    }


def _load_sweep(directory: Path) -> dict:
    path = directory / "sweep.json"
    if not path.is_file():
        _fail("INVALID_PARAM", f"No sweep.json in {directory}.", "sweep", {})
    payload = _read_json(path)
    jobs = payload.get("jobs")
    spec = payload.get("spec")
    if not isinstance(jobs, list) or not isinstance(spec, dict):
        _fail("SWEEP_CORRUPT", "sweep.json is missing jobs or spec.", "sweep", {})
    warnings = payload.get("warnings")
    return {
        "name": payload.get("name") or spec.get("name"),
        "provider": spec.get("provider"),
        "version": spec.get("provider_version"),
        "task": spec.get("task"),
        "directory": directory,
        "jobs": jobs,
        "resolved": spec,
        "spec_hash": payload.get("spec_hash"),
        "input_paths": [row["path"] for row in spec.get("inputs") or [] if isinstance(row, dict) and isinstance(row.get("path"), str)],
        "notes": payload.get("notes"),
        "warnings": warnings if isinstance(warnings, list) else [],
        "vram_used_mib": (payload.get("host") or {}).get("vram_used_mib") if isinstance(payload.get("host"), dict) else None,
        "cache": spec.get("cache", True) is not False,
        "created": payload.get("created"),
    }


def _finish_manifest(ctx, created: str):
    events = _read_jsonl(ctx["directory"] / "jobs.jsonl")
    results = _latest_results(ctx["directory"] / "results.jsonl")
    counts = _counts(ctx["jobs"], events, results, 0)
    state = _state_name(counts)
    _write_json(ctx["directory"] / "sweep.json", _manifest(ctx, state, created, _now() if state == "finished" else None))
    return state, counts, results


def _execute(worker, ctx: dict, request_id: str, started: float, *, wait_s, collect_limit, skipped_base: int):
    skipped = _drive(worker, ctx, wait_s=wait_s, collect_limit=collect_limit)
    state, counts, results = _finish_manifest(ctx, ctx.get("created") or _now())
    counts["cached"] = skipped_base + skipped
    return _envelope(ctx, request_id, started, state=state, counts=counts, results=results, skipped=counts["cached"])


def _begin(worker, ctx: dict, request_id: str, started: float):
    directory = ctx["directory"]
    if ctx["resume_from"] is None:
        if directory.exists():
            _fail("INVALID_PARAM", f"output directory already exists: {directory}", "output_dir", {}, "Pass resume_from to continue it.")
        directory.mkdir(parents=True, exist_ok=False)
        created = _now()
        ctx["created"] = created
        _write_json(directory / "sweep.json", _manifest(ctx, "running", created, None))
        return _execute(worker, ctx, request_id, started, wait_s=None, collect_limit=None, skipped_base=0)
    if not directory.is_dir():
        _fail("INVALID_PARAM", f"resume_from is not a directory: {directory}", "resume_from", {})
    stored = _load_sweep(directory)
    if stored["spec_hash"] != ctx["spec_hash"]:
        _fail(
            "SPEC_MISMATCH",
            "resume_from was written with a different spec_hash.",
            "resume_from",
            {"got": ctx["spec_hash"], "stored": stored["spec_hash"]},
            "Pass the original provider, params, seeds, and inputs, or start a new directory.",
        )
    stored["warnings"] = list(ctx["warnings"]) or list(stored["warnings"])
    stored["vram_used_mib"] = ctx["vram_used_mib"]
    ctx = stored
    created = ctx.get("created") or _now()
    ctx["created"] = created
    _write_json(directory / "sweep.json", _manifest(ctx, "running", created, None))
    return _execute(worker, ctx, request_id, started, wait_s=None, collect_limit=None, skipped_base=0)


def _status(worker, body: dict, request_id: str, started: float):
    _keys("status", body, _STATUS_KEYS)
    sweep = body.get("sweep")
    if not isinstance(sweep, str) or not sweep:
        _fail("INVALID_PARAM", "status.sweep must be the sweep directory.", "status.sweep", {})
    directory = Path(sweep).expanduser().resolve()
    ctx = _load_sweep(directory)
    collect = body.get("collect", True)
    if not isinstance(collect, bool):
        _fail("INVALID_PARAM", "collect must be a boolean.", "status.collect", {})
    wait_s = body.get("wait_s")
    if wait_s is not None and (not _is_number(wait_s) or wait_s < 0):
        _fail("INVALID_PARAM", "wait_s must be a finite number of seconds >= 0.", "status.wait_s", {})
    max_collect = body.get("max_collect", 4)
    if not _is_int(max_collect) or max_collect < 1:
        _fail("INVALID_PARAM", "max_collect must be an integer >= 1.", "status.max_collect", {})
    if collect and (wait_s is not None or _open_any(ctx)):
        ctx["created"] = ctx.get("created") or _now()
        return _execute(
            worker,
            ctx,
            request_id,
            started,
            wait_s=wait_s,
            collect_limit=max_collect,
            skipped_base=0,
        )
    events = _read_jsonl(directory / "jobs.jsonl")
    results = _latest_results(directory / "results.jsonl")
    counts = _counts(ctx["jobs"], events, results, 0)
    return _envelope(ctx, request_id, started, state=_state_name(counts), counts=counts, results=results, skipped=0)


def _open_any(ctx) -> bool:
    events = _read_jsonl(ctx["directory"] / "jobs.jsonl")
    for job in ctx["jobs"]:
        if _open_provider_id(events, job["job_id"]):
            return True
        action, _reason = _resume_decision(events, job["job_id"])
        if action != "skip":
            return True
    return False


def _resume(worker, body: dict, request_id: str, started: float):
    _keys("resume", body, _RESUME_KEYS)
    sweep = body.get("sweep")
    if not isinstance(sweep, str) or not sweep:
        _fail("INVALID_PARAM", "resume.sweep must be the sweep directory.", "resume.sweep", {})
    wait_s = body.get("wait_s")
    if wait_s is not None and (not _is_number(wait_s) or wait_s < 0):
        _fail("INVALID_PARAM", "wait_s must be a finite number of seconds >= 0.", "resume.wait_s", {})
    directory = Path(sweep).expanduser().resolve()
    ctx = _load_sweep(directory)
    warning = _vram_warning()
    if warning and not any(item.get("code") == "VRAM_UNKNOWN" for item in ctx["warnings"] if isinstance(item, dict)):
        ctx["warnings"] = [*ctx["warnings"], warning]
    ctx["vram_used_mib"] = _nvidia_vram_mib()
    created = ctx.get("created") or _now()
    ctx["created"] = created
    _write_json(directory / "sweep.json", _manifest(ctx, "running", created, None))
    return _execute(worker, ctx, request_id, started, wait_s=wait_s, collect_limit=None, skipped_base=0)


def _rank(body: dict, request_id: str, started: float):
    _keys("rank", body, _RANK_KEYS)
    sweep = body.get("sweep")
    if not isinstance(sweep, str) or not sweep:
        _fail("INVALID_PARAM", "rank.sweep must be the sweep directory.", "rank.sweep", {})
    top = body.get("top")
    if top is not None and (not _is_int(top) or top < 0):
        _fail("INVALID_PARAM", "top must be an integer >= 0.", "rank.top", {})
    directory = Path(sweep).expanduser().resolve()
    ctx = _load_sweep(directory)
    results = _latest_results(directory / "results.jsonl")
    rows, ranges = _rank_rows(results, top)
    return {
        "committed": False,
        "contact_sheet": False,
        "elapsed_s": round(time.monotonic() - started, 6),
        "lengths": "metres",
        "norm_ranges": ranges,
        "ok": True,
        "paths": _paths(directory),
        "request_id": request_id,
        "rows": rows,
        "sheet": None,
        "sweep": ctx["name"],
        "warnings": list(ctx["warnings"]),
    }


def _dispatch(worker, action, dry_run: bool, request_id: str):
    started = time.monotonic()
    if not isinstance(action, dict) or len(action) != 1:
        present = sorted(action) if isinstance(action, dict) else []
        _fail(
            "INVALID_PARAM",
            "action must be an object with exactly one of plan, start, status, resume, or rank.",
            "action",
            {"valid_keys": list(_ACTIONS), "got": present},
            "Pass one action key.",
        )
    name = next(iter(action))
    if name not in _ACTIONS:
        _fail(
            "INVALID_PARAM",
            f"Unknown action {name!r}.",
            "action." + name,
            {"valid_keys": list(_ACTIONS)},
            "Use plan, start, status, resume, or rank.",
        )
    body = action[name]
    if not isinstance(body, dict):
        _fail("INVALID_PARAM", f"action.{name} must be an object.", "action." + name, {"valid_keys": list(_ACTIONS)})
    if name == "plan" or (name == "start" and dry_run):
        ctx = _resolve(worker, body, allow_resume=False)
        counts = {
            "cached": 0,
            "collected": 0,
            "failed": 0,
            "finished": 0,
            "queued": len(ctx["jobs"]),
            "running": 0,
            "total": len(ctx["jobs"]),
        }
        return _envelope(
            ctx,
            request_id,
            started,
            state="planned",
            counts=counts,
            results=[],
            skipped=0,
            plan_jobs=_plan_jobs(ctx),
        )
    if name == "start":
        ctx = _resolve(worker, body, allow_resume=True)
        return _begin(worker, ctx, request_id, started)
    if name == "status":
        return _status(worker, body, request_id, started)
    if name == "resume":
        return _resume(worker, body, request_id, started)
    return _rank(body, request_id, started)


def run(worker, action=None, dry_run=False, request_id=""):
    if not isinstance(request_id, str):
        return _as_error(_Invalid("INVALID_PARAM", "request_id must be a string.", "request_id", {}), "")
    if not isinstance(dry_run, bool):
        return _as_error(_Invalid("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {}), request_id)
    try:
        return _dispatch(worker, action, dry_run, request_id)
    except _Invalid as exc:
        return _as_error(exc, request_id)

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Direct3D-V3 provider adapter. Blinder Provider Protocol v1.

The host runs this executable in a fresh working directory that already
contains request.json. This script does not vendor weights. It shells out to
infer.py from a clone the host configured. The child counts marching-cubes
faces on ``direct3d.pipeline.export_mesh`` before that function simplifies,
and records stage wall time and peak GPU memory while infer.py runs.

Configuration comes from the environment or from ``--config path.json`` on
this command. Request parameters never carry paths to the install.

``DreamTechAI/Direct3D-V3`` conditions on one reference image per mesh.
``--image`` as a directory is an independent batch (one ``{stem}.glb`` per
image), not multi-view fusion.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RESOLUTIONS = (512, 1024, 1536)
DEFAULT_RESOLUTION = 1024
DEFAULT_TARGET_FACES = 4_000_000
MIN_TARGET_FACES = 10_000
DEFAULT_SEED = 2026
DEFAULT_DEVICE = "cuda"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MESH_EXTS = {".obj", ".glb", ".ply"}
OUTPUT_FORMATS = ("glb", "obj", "ply")
TASKS = ("generate_mesh", "direct3d")

_ENV_FROM_CONFIG = {
    "direct3d_dir": "BLINDER_DIRECT3D_DIR",
    "python": "BLINDER_DIRECT3D_PYTHON",
    "model": "BLINDER_DIRECT3D_MODEL",
    "vecshape_model": "BLINDER_DIRECT3D_VECSHAPE_MODEL",
    "device": "BLINDER_DIRECT3D_DEVICE",
}

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "resolution": {
            "type": "integer",
            "enum": list(RESOLUTIONS),
            "default": DEFAULT_RESOLUTION,
            "description": "infer.py --resolution / --voxel_size. 1536 runs the 512, 1024, 1536 cascade.",
        },
        "target_faces": {
            "type": "integer",
            "minimum": MIN_TARGET_FACES,
            "maximum": DEFAULT_TARGET_FACES,
            "default": DEFAULT_TARGET_FACES,
            "description": "infer.py --target-faces. Mutually exclusive with simplify false.",
        },
        "simplify": {
            "type": "boolean",
            "default": True,
            "description": "false passes infer.py --no-simplify and keeps every triangle.",
        },
        "seed": {
            "type": "integer",
            "default": DEFAULT_SEED,
            "description": "infer.py --seed. Drives Qwen enhancement and the Direct3D pass. Also drives VecShape when coarse_seed is omitted.",
        },
        "coarse_seed": {
            "type": "integer",
            "description": "VecShape coarse-mesh seed. When omitted, seed is used for VecShape as well, which is the previous single-seed call.",
        },
        "steps": {
            "anyOf": [
                {"type": "integer", "minimum": 1},
                {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": len(RESOLUTIONS),
                    "items": {"type": "integer", "minimum": 1},
                },
            ],
            "description": "infer.py --steps. One value for every active stage, or one per stage in ascending resolution.",
        },
        "cfg": {
            "anyOf": [
                {"type": "number", "minimum": 0},
                {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": len(RESOLUTIONS),
                    "items": {"type": "number", "minimum": 0},
                },
            ],
            "description": "infer.py --cfg. One value for every active stage, or one per stage in ascending resolution.",
        },
        "max_tokens": {
            "type": "integer",
            "minimum": 1,
            "default": 180000,
            "description": "infer.py --max-tokens.",
        },
        "mc_threshold": {"type": "number", "description": "infer.py --mc-threshold."},
        "no_enhance": {
            "type": "boolean",
            "default": False,
            "description": (
                "infer.py --no-enhance. When false, infer.py runs Qwen-Image-2.1-Turbo "
                "under the non-commercial Qwen Research License. Mutually exclusive with "
                "enhance_strength except when that strength is 0."
            ),
        },
        "enhance_strength": {
            "type": "number",
            "minimum": 0,
            "maximum": 1,
            "description": (
                "How far the Qwen surface normal tilts away from straight up. "
                "1 is the current full Qwen normal. 0 skips Qwen, the same as no_enhance. "
                "Values between decode that normal and use "
                "n = normalize(flat + strength * (qwen - flat)), where flat is (0, 0, 1). "
                "Omit to keep the previous behavior."
            ),
        },
        "output_format": {
            "type": "string",
            "enum": list(OUTPUT_FORMATS),
            "default": "glb",
            "description": "Single-mesh suffix. Batch mode always writes {stem}.glb.",
        },
        "output_path": {
            "type": "string",
            "minLength": 1,
            "description": (
                "Absolute destination outside the provider cache. "
                "A single mesh is copied to this file. Batch mode copies each {stem}.glb into this existing directory. "
                "Refuses to overwrite."
            ),
        },
        "import_mesh": {
            "type": "boolean",
            "default": False,
            "description": (
                "When true, the first completed blinder_job_status imports the mesh into the current scene. "
                "The provider process does not modify the scene."
            ),
        },
        "batch": {
            "type": "boolean",
            "default": False,
            "description": "Run infer.py on an image directory: one independent mesh per image, no view fusion.",
        },
    },
}


def fail(message: str, code: int = 1) -> None:
    text = " ".join(str(message).split()) or "Direct3D-V3 provider failed"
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


def parse_cli(argv: list[str]) -> tuple[Path | None, bool]:
    config_path = None
    print_registry = False
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--print-registry":
            print_registry = True
            index += 1
            continue
        if item == "--config":
            index += 1
            if index >= len(argv) or not argv[index] or argv[index].startswith("--"):
                fail("--config requires a JSON file path")
            config_path = Path(argv[index])
            index += 1
            continue
        fail(f"Unknown argument {item!r}. Expected --config <path.json> or --print-registry.")
    return config_path, print_registry


def load_config(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    if not path.is_file():
        fail(f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"Config file is not JSON: {path} ({exc})")
    if not isinstance(payload, dict):
        fail("Config file must be a JSON object")
    unknown = sorted(set(payload) - set(_ENV_FROM_CONFIG))
    if unknown:
        fail(
            "Unknown config keys "
            + ", ".join(unknown)
            + ". Expected "
            + ", ".join(sorted(_ENV_FROM_CONFIG))
            + "."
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


def settings_from(config_path: Path | None) -> dict[str, str]:
    """Environment variables override the same fields in ``--config``."""
    file_cfg = load_config(config_path)
    resolved: dict[str, str] = {}
    for key, env_name in _ENV_FROM_CONFIG.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    resolved.setdefault("device", DEFAULT_DEVICE)
    return resolved


def install_error(settings: dict[str, str]) -> str | None:
    problems: list[str] = []
    directory = settings.get("direct3d_dir")
    python = settings.get("python")
    if not directory:
        problems.append("BLINDER_DIRECT3D_DIR is not set")
    else:
        root = Path(directory)
        infer = root / "infer.py"
        if not root.is_dir():
            problems.append(f"BLINDER_DIRECT3D_DIR is not a directory ({directory})")
        elif not infer.is_file():
            problems.append(f"BLINDER_DIRECT3D_DIR has no infer.py ({directory})")
    if not python:
        problems.append("BLINDER_DIRECT3D_PYTHON is not set")
    else:
        executable = Path(python)
        if not executable.is_file():
            problems.append(f"BLINDER_DIRECT3D_PYTHON is not a file ({python})")
        elif not os.access(executable, os.X_OK):
            problems.append(f"BLINDER_DIRECT3D_PYTHON is not executable ({python})")
    if not problems:
        return None
    return (
        "Direct3D-V3 is not configured for Blinder. "
        + "; ".join(problems)
        + ". Set BLINDER_DIRECT3D_DIR to a clone of DreamTechAI/Direct3D-V3 that contains infer.py, "
        "and set BLINDER_DIRECT3D_PYTHON to that environment's Python executable. "
        "Optional settings: BLINDER_DIRECT3D_MODEL, BLINDER_DIRECT3D_VECSHAPE_MODEL, "
        "BLINDER_DIRECT3D_DEVICE, or --config <path.json> on the provider command."
    )


def registry_document(config_path: Path | None) -> dict:
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path.resolve())])
    cache = _env_value("BLINDER_PROVIDER_CACHE") or str(Path(tempfile.gettempdir()) / "blinder-provider-cache")
    device = settings_from(config_path).get("device", DEFAULT_DEVICE)
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "direct3d_v3": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 3600,
                "hardware": device,
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def active_stages(resolution: int) -> tuple[int, ...]:
    return tuple(stage for stage in RESOLUTIONS if stage <= resolution)


def _require_int(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        fail(f"{label} must be an integer")
    return value


def _stage_values(value, label: str, stages: tuple[int, ...], *, integer: bool) -> list[str]:
    if isinstance(value, list):
        values = value
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        fail(f"{label} must be a number or an array of numbers")
    else:
        values = [value]
    if not values or len(values) not in (1, len(stages)):
        fail(
            f"{label} expects one value or one per active stage {list(stages)}. "
            "Resolution uses the Direct3D-V3 cascade of every stage at or below it."
        )
    rendered: list[str] = []
    for item in values:
        if integer:
            if isinstance(item, bool) or not isinstance(item, int) or item < 1:
                fail(f"{label} values must be positive integers")
            rendered.append(str(item))
            continue
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            fail(f"{label} values must be numbers")
        number = float(item)
        if number < 0 or number != number or number in (float("inf"), float("-inf")):
            fail(f"{label} values must be finite and >= 0")
        rendered.append(format(number, ".12g"))
    return rendered


# infer.py prints VecShape and Qwen lines, then tqdm bars from sample_x0:
# "Sampling 512³ shape=(...):  40%| | 6/15 [00:40<01:00, 6.67s/it]"
# Those bars redraw with a carriage return. Text-mode pipes turn each redraw
# into its own line. The cascade is the long part of a 1024 or 1536 run.
_SAMPLING_RESOLUTION = re.compile(r"sampling\s+(\d+)", re.IGNORECASE)
_MARCHING_CUBES = re.compile(r"blinder_marching_cubes_triangles\s+(\d+)\b")
_SAMPLING_STEP = re.compile(r"(\d+)\s*/\s*(\d+)")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_SAMPLING_START = 0.32
_SAMPLING_END = 0.92


def _write_progress(
    fraction: float,
    stage: str,
    *,
    step: int | None = None,
    steps: int | None = None,
) -> None:
    payload: dict = {"fraction": round(float(fraction), 4), "stage": stage}
    if step is not None:
        payload["step"] = int(step)
    if steps is not None:
        payload["steps"] = int(steps)
    temporary = Path("progress.json.tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    temporary.replace(Path("progress.json"))


def _sampling_bounds(stages: tuple[int, ...]) -> dict[int, tuple[float, float]]:
    if not stages:
        return {}
    width = (_SAMPLING_END - _SAMPLING_START) / len(stages)
    return {
        stage: (_SAMPLING_START + index * width, _SAMPLING_START + (index + 1) * width)
        for index, stage in enumerate(stages)
    }


def _progress_event(line: str, stages: tuple[int, ...]) -> dict | None:
    """Map one infer.py line to a progress snapshot. Unrelated bars are ignored."""
    text = _ANSI.sub("", line).strip()
    if not text:
        return None
    low = text.lower()
    if "vecshape" in low:
        return {"fraction": 0.15, "stage": "vecshape"}
    if "qwen" in low:
        return {"fraction": 0.28, "stage": "enhance"}
    if "sampling" in low:
        match = _SAMPLING_RESOLUTION.search(text)
        if match is None:
            return None
        resolution = int(match.group(1))
        bounds = _sampling_bounds(stages)
        if resolution not in bounds:
            return None
        step_match = _SAMPLING_STEP.search(text)
        done = 0
        total = 1
        if step_match is not None:
            done = int(step_match.group(1))
            total = int(step_match.group(2))
            if total < 1 or done < 0:
                return None
            done = min(done, total)
        start, end = bounds[resolution]
        fraction = start + (end - start) * (done / total)
        return {
            "fraction": fraction,
            "stage": f"sampling-{resolution}",
            "step": done,
            "steps": total,
        }
    if "triangles" in low or low.endswith((".glb", ".obj", ".ply")):
        return {"fraction": 0.96, "stage": "export"}
    return None


def _note_progress(seen: dict, event: dict) -> dict:
    fraction = float(event["fraction"])
    if fraction < float(seen["fraction"]) - 1e-6:
        return seen
    rounded = round(fraction, 4)
    step = event.get("step")
    if rounded == seen["rounded"] and event["stage"] == seen["stage"] and step == seen["step"]:
        return seen
    raw_steps = event.get("steps")
    _write_progress(
        fraction,
        event["stage"],
        step=step if isinstance(step, int) else None,
        steps=raw_steps if isinstance(raw_steps, int) else None,
    )
    return {
        "fraction": max(float(seen["fraction"]), fraction),
        "rounded": rounded,
        "stage": event["stage"],
        "step": step,
    }


def _read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("Provider request.json is missing. Blinder writes it before starting this command.")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not valid JSON ({exc})")
    if not isinstance(request, dict) or request.get("version") != 1:
        fail("Expected provider request version 1")
    if request.get("task") not in TASKS:
        fail(f"Unsupported task {request.get('task')!r}. Expected one of {list(TASKS)}.")
    parameters = request.get("parameters") or {}
    inputs = request.get("inputs") or []
    if not isinstance(parameters, dict):
        fail("parameters must be an object")
    if not isinstance(inputs, list):
        fail("inputs must be an array")
    return request


def _classify_inputs(inputs: list) -> tuple[list[Path], list[Path]]:
    images: list[Path] = []
    meshes: list[Path] = []
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("Each input must be an object with a path")
        path = Path(item["path"])
        if not path.is_file():
            fail(f"Input is not a file: {item['path']}")
        ext = path.suffix.lower()
        if ext in IMAGE_EXTS:
            images.append(path)
        elif ext in MESH_EXTS:
            meshes.append(path)
        else:
            fail(
                f"Unsupported input {path.name!r}. Expected a reference image "
                "(.png, .jpg, .jpeg, .webp) and an optional coarse mesh (.obj, .glb, .ply)."
            )
    return images, meshes


def _reject_multi_image() -> None:
    fail(
        "DreamTechAI/Direct3D-V3 infer.py conditions on a single reference image per mesh "
        "and does not fuse multiple views into one mesh. Pass a single image, set batch: true "
        "for one independent mesh per image, or supply an aligned coarse mesh."
    )


def _stage_files(paths: list[Path], directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for source in paths:
        dest = directory / source.name
        if dest.exists():
            fail(f"Duplicate input filename {source.name!r}")
        try:
            dest.symlink_to(source)
        except OSError:
            shutil.copy2(source, dest)


def _resolve_parameters(parameters: dict) -> dict:
    if "resolution" in parameters:
        resolution = _require_int(parameters["resolution"], "resolution")
        if resolution not in RESOLUTIONS:
            fail(f"resolution must be one of {list(RESOLUTIONS)}")
    else:
        resolution = DEFAULT_RESOLUTION
    simplify = parameters.get("simplify", True)
    if not isinstance(simplify, bool):
        fail("simplify must be a boolean")
    no_simplify = simplify is False
    if no_simplify and "target_faces" in parameters:
        fail(
            "target_faces and simplify: false are mutually exclusive. "
            "infer.py accepts --target-faces or --no-simplify, not both."
        )
    if no_simplify:
        target_faces = None
    elif "target_faces" in parameters:
        target_faces = _require_int(parameters["target_faces"], "target_faces")
        if not MIN_TARGET_FACES <= target_faces <= DEFAULT_TARGET_FACES:
            fail(f"target_faces must be an integer from {MIN_TARGET_FACES} to {DEFAULT_TARGET_FACES}")
    else:
        target_faces = DEFAULT_TARGET_FACES
    if "seed" in parameters:
        seed = _require_int(parameters["seed"], "seed")
    else:
        seed = DEFAULT_SEED
    if "coarse_seed" in parameters:
        coarse_seed = _require_int(parameters["coarse_seed"], "coarse_seed")
    else:
        coarse_seed = None
    batch = parameters.get("batch", False)
    if not isinstance(batch, bool):
        fail("batch must be a boolean")
    no_enhance = parameters.get("no_enhance", False)
    if not isinstance(no_enhance, bool):
        fail("no_enhance must be a boolean")
    if "enhance_strength" in parameters:
        raw_strength = parameters["enhance_strength"]
        if isinstance(raw_strength, bool) or not isinstance(raw_strength, (int, float)):
            fail("enhance_strength must be a number from 0 to 1")
        enhance_strength = float(raw_strength)
        if enhance_strength != enhance_strength or enhance_strength in (float("inf"), float("-inf")):
            fail("enhance_strength must be a number from 0 to 1")
        if not 0.0 <= enhance_strength <= 1.0:
            fail("enhance_strength must be a number from 0 to 1")
    else:
        enhance_strength = None
    if no_enhance and enhance_strength not in (None, 0.0):
        fail("no_enhance and enhance_strength are mutually exclusive unless enhance_strength is 0")
    if enhance_strength == 0.0:
        no_enhance = True
    output_format = parameters.get("output_format", "glb")
    if not isinstance(output_format, str) or output_format.lower() not in OUTPUT_FORMATS:
        fail(f"output_format must be one of {list(OUTPUT_FORMATS)}")
    output_format = output_format.lower()
    output_path = parameters.get("output_path")
    if output_path is not None:
        if not isinstance(output_path, str) or not output_path.strip():
            fail("output_path must be an absolute path")
        output_path = str(Path(output_path))
        if not Path(output_path).is_absolute():
            fail("output_path must be an absolute path")
    import_mesh = parameters.get("import_mesh", False)
    if not isinstance(import_mesh, bool):
        fail("import_mesh must be a boolean")
    if batch and output_format != "glb":
        fail("Direct3D-V3 batch mode writes {stem}.glb for each image. output_format must be \"glb\" when batch is true.")
    stages = active_stages(resolution)
    steps = None
    if "steps" in parameters:
        steps = _stage_values(parameters["steps"], "steps", stages, integer=True)
    cfg = None
    if "cfg" in parameters:
        cfg = _stage_values(parameters["cfg"], "cfg", stages, integer=False)
    max_tokens = None
    if "max_tokens" in parameters:
        max_tokens = _require_int(parameters["max_tokens"], "max_tokens")
        if max_tokens < 1:
            fail("max_tokens must be a positive integer")
    mc_threshold = None
    if "mc_threshold" in parameters:
        raw_threshold = parameters["mc_threshold"]
        if isinstance(raw_threshold, bool) or not isinstance(raw_threshold, (int, float)):
            fail("mc_threshold must be a number")
        mc_threshold = float(raw_threshold)
        if mc_threshold != mc_threshold or mc_threshold in (float("inf"), float("-inf")):
            fail("mc_threshold must be finite")
    return {
        "resolution": resolution,
        "target_faces": target_faces,
        "no_simplify": no_simplify,
        "seed": seed,
        "coarse_seed": coarse_seed,
        "batch": batch,
        "no_enhance": no_enhance,
        "enhance_strength": enhance_strength,
        "output_format": output_format,
        "output_path": output_path,
        "import_mesh": import_mesh,
        "steps": steps,
        "cfg": cfg,
        "max_tokens": max_tokens,
        "mc_threshold": mc_threshold,
    }


def _build_flags(
    settings: dict[str, str],
    resolved: dict,
    *,
    image: Path,
    output: Path,
    coarse: Path | None,
) -> list[str]:
    flags = ["--image", str(image), "--output", str(output), "--resolution", str(resolved["resolution"])]
    if resolved["no_simplify"]:
        flags.append("--no-simplify")
    else:
        flags.extend(["--target-faces", str(resolved["target_faces"])])
    if coarse is not None:
        flags.extend(["--coarse-mesh", str(coarse)])
    if resolved["no_enhance"]:
        flags.append("--no-enhance")
    model = settings.get("model")
    if model:
        flags.extend(["--model", model])
    vecshape = settings.get("vecshape_model")
    if vecshape:
        flags.extend(["--vecshape-model", vecshape])
    flags.extend(["--seed", str(resolved["seed"]), "--device", settings.get("device", DEFAULT_DEVICE)])
    if resolved["steps"] is not None:
        flags.append("--steps")
        flags.extend(resolved["steps"])
    if resolved["cfg"] is not None:
        flags.append("--cfg")
        flags.extend(resolved["cfg"])
    if resolved["max_tokens"] is not None:
        flags.extend(["--max-tokens", str(resolved["max_tokens"])])
    if resolved["mc_threshold"] is not None:
        flags.extend(["--mc-threshold", format(resolved["mc_threshold"], ".12g")])
    return flags


def _marching_cubes_count(line: str) -> int | None:
    match = _MARCHING_CUBES.search(line)
    if match is None:
        return None
    return int(match.group(1))


# Runs inside the host Python, not this process. infer.py prints the face count
# only after export_mesh has simplified, so the child patches that function and
# prints the marching-cubes length first. When BLINDER_DIRECT3D_COARSE_SEED is
# set, VecShape uses that seed and infer.py --seed still drives Qwen and Direct3D.
# A clone without those modules still runs.
_INFER_LAUNCHER = r"""
import os
import runpy
import sys

infer = sys.argv[1]
sys.argv = [infer, *sys.argv[2:]]
try:
    import direct3d.pipeline as pipeline
except Exception:
    pipeline = None
if pipeline is not None and callable(getattr(pipeline, "export_mesh", None)):
    _original = pipeline.export_mesh

    def export_mesh(vertices, faces, target_faces, _original=_original):
        try:
            count = len(faces)
        except TypeError:
            count = None
        if type(count) is int and count >= 0:
            print(f"blinder_marching_cubes_triangles {count}", flush=True)
        return _original(vertices, faces, target_faces)

    pipeline.export_mesh = export_mesh
coarse_seed = os.environ.get("BLINDER_DIRECT3D_COARSE_SEED")
if coarse_seed:
    try:
        import direct3d.utils.inputs as inputs
    except Exception:
        inputs = None
    if inputs is not None and callable(getattr(inputs, "generate_coarse_mesh", None)):
        _coarse = inputs.generate_coarse_mesh
        _seed = int(coarse_seed)

        def generate_coarse_mesh(vecshape, image, seed, _coarse=_coarse, _seed=_seed):
            return _coarse(vecshape, image, _seed)

        inputs.generate_coarse_mesh = generate_coarse_mesh
strength_text = os.environ.get("BLINDER_DIRECT3D_ENHANCE_STRENGTH")
if strength_text:
    strength = float(strength_text)
    try:
        import diffusers
    except Exception:
        diffusers = None
    pipeline_cls = getattr(diffusers, "QwenImage21Pipeline", None) if diffusers is not None else None
    if pipeline_cls is None:
        print("blinder_enhance_strength unavailable", flush=True)
    else:
        _qwen_call = pipeline_cls.__call__

        def _mixed_image(enhanced, amount):
            # n = normalize(flat + strength * (qwen - flat)), flat = straight up.
            # Plain Python: the CI host that runs this launcher has no numpy.
            enhanced_rgb = enhanced.convert("RGB")
            raw = enhanced_rgb.tobytes()
            amount = float(amount)
            out = bytearray(len(raw))
            for index in range(0, len(raw), 3):
                qx = raw[index] / 255.0 * 2.0 - 1.0
                qy = raw[index + 1] / 255.0 * 2.0 - 1.0
                qz = raw[index + 2] / 255.0 * 2.0 - 1.0
                nx = amount * qx
                ny = amount * qy
                nz = 1.0 + amount * (qz - 1.0)
                length = (nx * nx + ny * ny + nz * nz) ** 0.5
                if length < 1e-8:
                    nx, ny, nz = 0.0, 0.0, 1.0
                else:
                    nx, ny, nz = nx / length, ny / length, nz / length
                for offset, component in enumerate((nx, ny, nz)):
                    value = int(round((component * 0.5 + 0.5) * 255.0))
                    if value < 0:
                        value = 0
                    elif value > 255:
                        value = 255
                    out[index + offset] = value
            mixed = bytes(out)
            if hasattr(enhanced, "from_rgb"):
                return enhanced.from_rgb(enhanced.size, mixed)
            from PIL import Image

            return Image.frombytes("RGB", enhanced.size, mixed)

        def __call__(self, *args, **kwargs):
            result = _qwen_call(self, *args, **kwargs)
            images = list(getattr(result, "images", []) or [])
            source = kwargs.get("image")
            if not images or source is None or not hasattr(source, "convert"):
                return result
            images[0] = _mixed_image(images[0], strength)
            try:
                result.images = images
            except Exception:
                class _Blended:
                    pass
                blended = _Blended()
                blended.images = images
                return blended
            return result

        pipeline_cls.__call__ = __call__
        print("blinder_enhance_strength ready", flush=True)
runpy.run_path(infer, run_name="__main__")
"""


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


class _RunStats:
    """Wall time per progress stage and the peak VRAM sample seen during the run."""

    def __init__(self, probe) -> None:
        self._probe = probe
        self._lock = threading.Lock()
        self._t0 = time.monotonic()
        self._stage = "starting"
        self._stage_t = self._t0
        self._stage_peak: int | None = None
        self._stages: list[dict] = []
        self._peak: int | None = None
        self._mc = 0
        self._mc_seen = False
        self._closed = False

    def sample(self) -> None:
        try:
            value = self._probe()
        except Exception:
            return
        if type(value) is not int or value < 0 or value > 1_000_000_000:
            return
        with self._lock:
            if self._closed:
                return
            self._peak = value if self._peak is None else max(self._peak, value)
            self._stage_peak = value if self._stage_peak is None else max(self._stage_peak, value)

    def advance(self, stage: str) -> None:
        now = time.monotonic()
        with self._lock:
            if self._closed or stage == self._stage:
                return
            self._close_locked(now)
            self._stage = stage
            self._stage_t = now
            self._stage_peak = None
        self.sample()

    def add_mc(self, count: int) -> None:
        with self._lock:
            self._mc += count
            self._mc_seen = True

    def _close_locked(self, now: float) -> None:
        row = {"stage": self._stage, "seconds": round(now - self._stage_t, 3)}
        if self._stage_peak is not None:
            row["peak_vram_mib"] = self._stage_peak
        self._stages.append(row)

    def finish(self) -> dict:
        now = time.monotonic()
        with self._lock:
            if not self._closed:
                self._close_locked(now)
                self._closed = True
            payload = {
                "timing": {
                    "total_seconds": round(now - self._t0, 3),
                    "stages": list(self._stages),
                }
            }
            if self._peak is not None:
                payload["peak_vram_mib"] = self._peak
            if self._mc_seen:
                payload["marching_cubes_triangles"] = self._mc
            return payload


def _poll_vram(stats: _RunStats, stop: threading.Event) -> None:
    while not stop.is_set():
        stats.sample()
        stop.wait(0.25)


def _run_infer(
    python: Path,
    infer: Path,
    flags: list[str],
    stages: tuple[int, ...],
    vram_mib=None,
    coarse_seed: int | None = None,
    enhance_strength: float | None = None,
) -> dict:
    _write_progress(0.02, "starting")
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    if coarse_seed is None:
        env.pop("BLINDER_DIRECT3D_COARSE_SEED", None)
    else:
        env["BLINDER_DIRECT3D_COARSE_SEED"] = str(coarse_seed)
    if enhance_strength is None:
        env.pop("BLINDER_DIRECT3D_ENHANCE_STRENGTH", None)
    else:
        env["BLINDER_DIRECT3D_ENHANCE_STRENGTH"] = str(enhance_strength)
    command = [str(python), "-c", _INFER_LAUNCHER, str(infer), *flags]
    seen = {"fraction": 0.02, "rounded": 0.02, "stage": "starting", "step": None}
    captured: list[str] = []
    enhance_ready = False
    stats = _RunStats(_nvidia_vram_mib if vram_mib is None else vram_mib)
    stop = threading.Event()
    poller = threading.Thread(target=_poll_vram, args=(stats, stop), daemon=True)
    poller.start()
    stats.sample()
    process = None
    try:
        process = subprocess.Popen(
            command,
            cwd=os.getcwd(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        assert process.stdout is not None
        for line in process.stdout:
            captured.append(line)
            if "blinder_enhance_strength ready" in line:
                enhance_ready = True
            if len(captured) > 80:
                del captured[:-80]
            count = _marching_cubes_count(line)
            if count is not None:
                stats.add_mc(count)
            event = _progress_event(line, stages)
            if event is not None:
                previous = seen["stage"]
                seen = _note_progress(seen, event)
                if seen["stage"] != previous:
                    stats.advance(seen["stage"])
        code = process.wait()
    except BaseException:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        raise
    finally:
        stop.set()
        poller.join(timeout=3)
    if code != 0:
        tail = " ".join("".join(captured).split())
        if len(tail) > 2000:
            tail = tail[-2000:]
        detail = f"infer.py exited with status {code}"
        if tail:
            detail = f"{detail}: {tail}"
        fail(detail)
    if enhance_strength is not None and not enhance_ready:
        fail(
            "enhance_strength could not wrap QwenImage21Pipeline. "
            "The enhance pass would otherwise stay at full strength."
        )
    stats.sample()
    return stats.finish()


def _prepare_batch(images: list[Path], meshes: list[Path], staging: Path) -> tuple[Path, Path | None]:
    stems = [path.stem for path in images]
    if len(stems) != len(set(stems)):
        fail("Batch image stems must be unique because infer.py writes {stem}.glb for each image.")
    image_dir = staging / "images"
    _stage_files(images, image_dir)
    coarse_dir = None
    if meshes:
        by_stem: dict[str, Path] = {}
        for mesh in meshes:
            if mesh.suffix.lower() != ".obj":
                fail(
                    "A batch coarse mesh must be an .obj whose stem matches the reference image. "
                    "infer.py looks up {stem}.obj in the --coarse-mesh directory."
                )
            if mesh.stem in by_stem:
                fail(f"Duplicate coarse mesh stem {mesh.stem!r}")
            by_stem[mesh.stem] = mesh
        missing = [stem for stem in stems if stem not in by_stem]
        extra = sorted(set(by_stem) - set(stems))
        if missing or extra:
            fail(
                "Batch coarse meshes must match image stems one to one "
                f"(missing {missing}, extra {extra})."
            )
        coarse_dir = staging / "coarse"
        _stage_files([by_stem[stem] for stem in stems], coarse_dir)
    return image_dir, coarse_dir


def _mesh_file_counts(path: Path) -> dict[str, int] | None:
    """Best-effort vertex and triangle counts for a generated mesh file.

    Import-time decimation and cleanup happen later inside Blender. This is
    the file infer.py wrote, which is already simplified when target_faces is
    set. Any parse failure returns None and the job still succeeds.
    """
    try:
        suffix = path.suffix.lower()
        if suffix == ".glb":
            return _glb_counts(path)
        if suffix == ".gltf":
            return _gltf_counts(path)
        if suffix == ".obj":
            return _obj_counts(path)
        if suffix == ".ply":
            return _ply_counts(path)
    except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError, struct.error):
        return None
    return None


def _glb_counts(path: Path) -> dict[str, int]:
    blob = path.read_bytes()
    if len(blob) < 20 or blob[:4] != b"glTF":
        raise ValueError("not a GLB")
    length = struct.unpack_from("<I", blob, 12)[0]
    if blob[16:20] != b"JSON" or 20 + length > len(blob):
        raise ValueError("GLB JSON chunk is missing")
    return _gltf_document_counts(json.loads(blob[20 : 20 + length]))


def _gltf_counts(path: Path) -> dict[str, int]:
    return _gltf_document_counts(json.loads(path.read_text(encoding="utf-8")))


def _gltf_document_counts(document: object) -> dict[str, int]:
    if not isinstance(document, dict):
        raise ValueError("glTF document is not an object")
    accessors = document.get("accessors")
    if not isinstance(accessors, list):
        accessors = []
    vertices = 0
    triangles = 0
    meshes = document.get("meshes")
    if not isinstance(meshes, list):
        raise ValueError("glTF has no meshes")
    for mesh in meshes:
        if not isinstance(mesh, dict):
            continue
        primitives = mesh.get("primitives")
        if not isinstance(primitives, list):
            continue
        for prim in primitives:
            if not isinstance(prim, dict):
                continue
            attributes = prim.get("attributes")
            pos_index = attributes.get("POSITION") if isinstance(attributes, dict) else None
            if isinstance(pos_index, int) and 0 <= pos_index < len(accessors):
                accessor = accessors[pos_index]
                if isinstance(accessor, dict):
                    vertices += int(accessor.get("count") or 0)
            mode = int(prim.get("mode", 4))
            index_id = prim.get("indices")
            if mode != 4:
                continue
            if isinstance(index_id, int) and 0 <= index_id < len(accessors):
                accessor = accessors[index_id]
                if isinstance(accessor, dict):
                    triangles += int(accessor.get("count") or 0) // 3
            elif isinstance(pos_index, int) and 0 <= pos_index < len(accessors):
                accessor = accessors[pos_index]
                if isinstance(accessor, dict):
                    triangles += int(accessor.get("count") or 0) // 3
    if vertices <= 0 or triangles <= 0:
        raise ValueError("glTF mesh has no triangles")
    return {"vertices": vertices, "triangles": triangles}


def _obj_counts(path: Path) -> dict[str, int]:
    vertices = 0
    triangles = 0
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("v "):
            vertices += 1
        elif line.startswith("f "):
            corners = [token for token in line.split()[1:] if token and not token.startswith("#")]
            if len(corners) >= 3:
                triangles += len(corners) - 2
    if vertices <= 0 or triangles <= 0:
        raise ValueError("OBJ has no faces")
    return {"vertices": vertices, "triangles": triangles}


def _ply_counts(path: Path) -> dict[str, int]:
    blob = path.read_bytes()
    header_at = blob.find(b"end_header")
    if header_at < 0:
        raise ValueError("PLY header is missing")
    header = blob[:header_at].decode("ascii", errors="replace")
    vertices = 0
    faces = 0
    current = ""
    for line in header.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "element":
            current = parts[1]
            count = int(parts[2])
            if current == "vertex":
                vertices = count
            elif current == "face":
                faces = count
    if vertices <= 0 or faces <= 0:
        raise ValueError("PLY has no faces")
    return {"vertices": vertices, "triangles": faces}


def _stage_metrics_for(artifacts: list[dict], work: Path) -> dict | None:
    rows = []
    for item in artifacts:
        rel = item.get("path")
        if not isinstance(rel, str) or not rel:
            continue
        counts = _mesh_file_counts(work / rel)
        if counts is None:
            continue
        rows.append({"path": rel, **counts})
    if not rows:
        return None
    if len(rows) == 1:
        simplified: dict = dict(rows[0])
    else:
        simplified = {
            "vertices": sum(row["vertices"] for row in rows),
            "triangles": sum(row["triangles"] for row in rows),
            "objects": rows,
        }
    return {"simplified": simplified}


def _publish_outputs(resolved: dict, artifacts: list[dict], work: Path) -> list[str]:
    """Copy finished meshes to output_path. The cache copy stays in the job directory."""
    destination = resolved.get("output_path")
    if destination is None:
        return []
    dest = Path(destination)
    try:
        dest.resolve().relative_to(work.resolve())
    except ValueError:
        outside = True
    else:
        outside = False
    if not outside:
        fail("output_path must be outside the provider job directory")
    written: list[str] = []
    if resolved["batch"]:
        if not dest.is_dir() or dest.is_symlink():
            fail("output_path must be an existing directory when batch is true")
        targets = []
        for item in artifacts:
            target = dest / Path(item["path"]).name
            if target.exists() or target.is_symlink():
                fail(f"output_path already has {target.name}")
            targets.append((work / item["path"], target))
        for source, target in targets:
            shutil.copy2(source, target)
            written.append(str(target.resolve()))
        return written
    if dest.exists() or dest.is_symlink():
        fail(f"output_path already exists: {dest}")
    suffix = f".{resolved['output_format']}"
    if dest.suffix.lower() != suffix:
        fail(f"output_path must end with {suffix}")
    if not dest.parent.is_dir():
        fail("output_path parent directory does not exist")
    shutil.copy2(work / artifacts[0]["path"], dest)
    return [str(dest.resolve())]


def _artifacts_for(resolved: dict, images: list[Path], work: Path) -> list[dict]:
    if resolved["batch"]:
        found = []
        for image in images:
            path = work / "meshes" / f"{image.stem}.glb"
            if not path.is_file():
                fail(f"infer.py did not write {path.name} for batch image {image.name}")
            found.append({"type": "mesh", "path": path.relative_to(work).as_posix()})
        return found
    path = work / f"output.{resolved['output_format']}"
    if not path.is_file():
        fail(f"infer.py did not write {path.name}")
    return [{"type": "mesh", "path": path.name}]


def run_job(settings: dict[str, str]) -> None:
    request = _read_request()
    resolved = _resolve_parameters(request["parameters"] or {})
    images, meshes = _classify_inputs(request.get("inputs") or [])
    if not images:
        fail("generate_mesh needs one reference image (.png, .jpg, .jpeg, or .webp).")
    if not resolved["batch"] and len(images) > 1:
        _reject_multi_image()
    if not resolved["batch"] and len(meshes) > 1:
        fail("Pass at most one coarse mesh (.obj, .glb, or .ply) with a single reference image.")
    work = Path.cwd()
    infer = Path(settings["direct3d_dir"]) / "infer.py"
    python = Path(settings["python"])
    with tempfile.TemporaryDirectory(prefix="blinder-direct3d-") as staging_name:
        staging = Path(staging_name)
        if resolved["batch"]:
            image_arg, coarse_arg = _prepare_batch(images, meshes, staging)
            output_arg = work / "meshes"
        else:
            image_arg = images[0]
            coarse_arg = meshes[0] if meshes else None
            output_arg = work / f"output.{resolved['output_format']}"
        flags = _build_flags(
            settings,
            resolved,
            image=image_arg,
            output=output_arg,
            coarse=coarse_arg,
        )
        measured = _run_infer(
            python,
            infer,
            flags,
            active_stages(resolved["resolution"]),
            coarse_seed=resolved["coarse_seed"],
            enhance_strength=(
                resolved["enhance_strength"]
                if resolved["enhance_strength"] is not None and 0.0 < resolved["enhance_strength"] < 1.0
                else None
            ),
        )
    artifacts = _artifacts_for(resolved, images, work)
    result = {
        "version": 1,
        "artifacts": artifacts,
        "metadata": {
            "resolution": resolved["resolution"],
            "target_faces": resolved["target_faces"],
            "no_enhance": resolved["no_enhance"],
            "enhance_strength": (
                0.0 if resolved["no_enhance"] else
                1.0 if resolved["enhance_strength"] is None else resolved["enhance_strength"]
            ),
            "batch": resolved["batch"],
            "seed": resolved["seed"],
            "coarse_seed": resolved["seed"] if resolved["coarse_seed"] is None else resolved["coarse_seed"],
            "import_mesh": resolved["import_mesh"],
            "command_flags": flags,
            "timing": measured["timing"],
        },
    }
    output_paths = _publish_outputs(resolved, artifacts, work)
    if output_paths:
        result["metadata"]["output_paths"] = output_paths
    if "peak_vram_mib" in measured:
        result["metadata"]["peak_vram_mib"] = measured["peak_vram_mib"]
    # Optional. The provider protocol allows extra metadata. Decimation and
    # cleanup counts are recorded later by Blender import. ``simplified`` is
    # the file infer.py wrote. ``marching_cubes_triangles`` is the face count
    # before export_mesh simplifies, when the child could read it.
    stage_metrics = _stage_metrics_for(artifacts, work) or {}
    if "marching_cubes_triangles" in measured:
        stage_metrics["marching_cubes_triangles"] = measured["marching_cubes_triangles"]
    if stage_metrics:
        result["metadata"]["stage_metrics"] = stage_metrics
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    configured = settings_from(config_path)
    problem = install_error(configured)
    if problem:
        fail(problem)
    run_job(configured)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GNM prediction provider. Blinder Provider Protocol v1.

The host runs this executable in a fresh working directory that already
contains request.json. Weights and the google-gnm package stay outside
Blinder. Paths come from ``--config`` or the environment, never from the
request. Stub mode writes a synthetic ``gnm_params.npz`` and does not import
google-gnm, JAX, or LiteRT. CI uses stub mode.

A real run needs the venv described in GNM_PREDICT.md. Missing setup writes
error.json and exits nonzero.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

TASKS = ("fit_image", "fit_images", "fit_video", "predict_landmarks")
OUTPUTS = ("gnm_params", "fit_summary")
LANDMARK_PRESETS = ("vit_large", "edge_xxs")
GMR_PRESETS = ("vit_large",)
DETECTORS = ("iterative", "sliding_window")
DEVICES = ("cuda", "cpu")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}
DEFAULT_CONFIG = Path("/etc/blinder/gnm_predict.json")
LANDMARK_COUNT = 729

# Stub archives match the synthetic head in the CI test: 1 identity, 1
# expression, 2 joints. A real fit writes the dimensions of the loaded model.
STUB_IDENTITY = 1
STUB_EXPRESSION = 1
STUB_JOINTS = 2

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "landmark_preset": {"type": "string", "enum": list(LANDMARK_PRESETS), "default": "vit_large"},
        "gmr_preset": {"type": "string", "enum": list(GMR_PRESETS), "default": "vit_large"},
        "detector": {"type": "string", "enum": list(DETECTORS), "default": "iterative"},
        "run_fitter": {"type": "boolean", "default": True},
        "map_openxr": {"type": "boolean", "default": True},
        "postprocess_video": {"type": "boolean", "default": True},
        "max_frames": {"type": "integer", "minimum": 1},
        "max_chunk_frames": {"type": "integer", "minimum": 1, "default": 150},
        "fps": {"type": "number", "exclusiveMinimum": 0},
        "device": {"type": "string", "enum": list(DEVICES)},
        "import_to_scene": {"type": "boolean", "default": True},
        "name": {"type": "string", "minLength": 1},
        "build_rig": {"type": "boolean", "default": True},
        "blendshapes": {"type": "string", "enum": ["auto", "all", "none"]},
        "materials": {"type": "boolean", "default": True},
        "create_cameras": {"type": "boolean", "default": True},
    },
}

_CONFIG_KEYS = {
    "python",
    "device",
    "stub",
    "tflite_accelerator",
    "cache_dir",
    "version",
    "variant",
}
_ENV_FROM_CONFIG = {
    "python": "BLINDER_GNM_PREDICT_PYTHON",
    "device": "BLINDER_GNM_PREDICT_DEVICE",
    "stub": "BLINDER_GNM_PREDICT_STUB",
    "tflite_accelerator": "BLINDER_GNM_PREDICT_TFLITE",
    "cache_dir": "BLINDER_GNM_PREDICT_CACHE",
    "version": "BLINDER_GNM_PREDICT_VERSION",
    "variant": "BLINDER_GNM_PREDICT_VARIANT",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split())
    Path("error.json").write_text(json.dumps({"error": text}), encoding="utf-8")
    print(text, file=sys.stderr, flush=True)
    raise SystemExit(2)


def progress(fraction: float, stage: str) -> None:
    Path("progress.json").write_text(
        json.dumps({"fraction": float(fraction), "stage": stage}),
        encoding="utf-8",
    )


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
            if index + 1 >= len(argv) or not argv[index + 1] or argv[index + 1].startswith("--"):
                fail("--config requires a JSON file path")
            config_path = Path(argv[index + 1])
            index += 2
            continue
        fail(f"Unknown argument {item!r}. Expected --config <path.json> or --print-registry.")
    return config_path, print_registry


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_config(path: Path | None) -> dict:
    chosen = path
    if chosen is None and DEFAULT_CONFIG.is_file():
        chosen = DEFAULT_CONFIG
    payload: dict = {}
    if chosen is not None:
        if not chosen.is_file():
            fail(f"Config file not found: {chosen}")
        try:
            loaded = json.loads(chosen.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            fail(f"Config file is not JSON: {chosen} ({exc})")
        if not isinstance(loaded, dict):
            fail("Config file must be a JSON object")
        unknown = sorted(set(loaded) - _CONFIG_KEYS)
        if unknown:
            fail("Unknown config keys " + ", ".join(unknown))
        payload = loaded
    settings = {
        "python": "",
        "device": "cuda",
        "stub": False,
        "tflite_accelerator": "cpu",
        "cache_dir": "",
        "version": "4.0",
        "variant": "head",
    }
    for key, env_name in _ENV_FROM_CONFIG.items():
        if key in payload and payload[key] is not None:
            settings[key] = payload[key]
        env = os.environ.get(env_name, "").strip()
        if env:
            settings[key] = env
    stub = settings["stub"]
    if isinstance(stub, str):
        settings["stub"] = _truthy(stub)
    elif not isinstance(stub, bool):
        fail("stub must be a boolean")
    if settings["device"] not in DEVICES:
        fail("device must be cuda or cpu")
    if settings["tflite_accelerator"] not in ("cpu", "gpu"):
        fail("tflite_accelerator must be cpu or gpu")
    if settings["variant"] not in ("head", "openxr_head"):
        fail("variant must be head or openxr_head")
    if str(settings["version"]) not in ("3.0", "4.0", "3", "4"):
        fail("version must be 3.0 or 4.0")
    settings["version"] = "3.0" if str(settings["version"]).startswith("3") else "4.0"
    return settings


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    stub = bool(load_config(config_path).get("stub"))
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "gnm_predict": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": False,
                "timeout_s": 3600,
                "hardware": "cpu" if stub else "cuda",
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("request.json is missing")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not JSON ({exc})")
    if not isinstance(request, dict) or request.get("version") != 1:
        fail("Expected provider request version 1")
    task = request.get("task")
    if task not in TASKS:
        fail(f"Unknown task {task!r}")
    parameters = request.get("parameters") or {}
    if not isinstance(parameters, dict):
        fail("parameters must be an object")
    unknown = sorted(set(parameters) - set(PARAMETER_SCHEMA["properties"]))
    if unknown:
        fail("Unknown parameters: " + ", ".join(unknown))
    inputs = request.get("inputs") or []
    if not isinstance(inputs, list) or not inputs:
        fail("At least one input file is required")
    paths = []
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("Each input needs a path")
        source = Path(item["path"])
        if not source.is_file():
            fail(f"Input is not a file: {source}")
        paths.append(source)
    return {"task": task, "parameters": parameters, "inputs": paths}


def resolved_parameters(parameters: dict, settings: dict) -> dict:
    device = parameters.get("device") or settings["device"]
    if device not in DEVICES:
        fail("device must be cuda or cpu")
    return {
        "landmark_preset": parameters.get("landmark_preset", "vit_large"),
        "gmr_preset": parameters.get("gmr_preset", "vit_large"),
        "detector": parameters.get("detector", "iterative"),
        "run_fitter": parameters.get("run_fitter", True),
        "map_openxr": parameters.get("map_openxr", True),
        "postprocess_video": parameters.get("postprocess_video", True),
        "max_frames": parameters.get("max_frames"),
        "max_chunk_frames": int(parameters.get("max_chunk_frames", 150)),
        "fps": parameters.get("fps"),
        "device": device,
        "import_to_scene": parameters.get("import_to_scene", True),
        "name": parameters.get("name", "GNMHead"),
        "build_rig": parameters.get("build_rig", True),
        "blendshapes": parameters.get("blendshapes", "auto"),
        "materials": parameters.get("materials", True),
        "create_cameras": parameters.get("create_cameras", True),
    }


def _pause() -> None:
    raw = os.environ.get("BLINDER_GNM_PREDICT_STUB_DELAY", "0.05").strip()
    try:
        delay = float(raw)
    except ValueError:
        delay = 0.05
    if delay > 0:
        time.sleep(min(delay, 2.0))


def _stub_frames(task: str, inputs: list[Path], params: dict) -> int:
    if task == "fit_video":
        count = 3
    elif task == "fit_images":
        count = max(1, len(inputs))
    else:
        count = 1
    limit = params.get("max_frames")
    if isinstance(limit, int) and limit > 0:
        count = min(count, limit)
    return count


def run_stub(request: dict, params: dict, settings: dict) -> None:
    import numpy as np

    progress(0.05, "init")
    _pause()
    frames = _stub_frames(request["task"], request["inputs"], params)
    progress(0.2, "detect")
    _pause()
    progress(0.4, "landmarks")
    _pause()
    identity = np.zeros((STUB_IDENTITY,), dtype=np.float64)
    identity[0] = 1.0
    expression = np.zeros((frames, STUB_EXPRESSION), dtype=np.float64)
    rotations = np.zeros((frames, STUB_JOINTS, 3), dtype=np.float64)
    translation = np.zeros((frames, 3), dtype=np.float64)
    for index in range(frames):
        expression[index, 0] = float(index)
        rotations[index, 1, 0] = 0.15 * float(index)
        translation[index, 1] = 0.01 * float(index)
    progress(0.55, "gmr")
    _pause()
    if params["run_fitter"]:
        progress(0.75, "fit")
        _pause()
    openxr = expression.copy()
    names = np.array(["smile"])
    if params["map_openxr"]:
        progress(0.88, "openxr")
        _pause()
    intrinsics = np.zeros((frames, 3, 3), dtype=np.float64)
    sizes = np.zeros((frames, 2), dtype=np.int32)
    landmarks = np.zeros((frames, LANDMARK_COUNT, 2), dtype=np.float64)
    sigmas = np.ones((frames, LANDMARK_COUNT, 1), dtype=np.float64)
    camera_rotation = np.zeros((frames, 3), dtype=np.float64)
    camera_position = np.zeros((frames, 3), dtype=np.float64)
    for index in range(frames):
        width, height = 64, 64
        sizes[index] = (width, height)
        intrinsics[index] = np.array(
            [[48.0, 0.0, 32.0], [0.0, 48.0, 32.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        # Camera sits on the GNM +Z side of the synthetic head and looks toward the origin.
        camera_position[index] = (0.0, 0.1, 0.6)
        landmarks[index, :, 0] = 32.0
        landmarks[index, :, 1] = 32.0
    progress(0.95, "write")
    np.savez(
        "gnm_params.npz",
        version=np.array(settings["version"]),
        variant=np.array(settings["variant"]),
        identity=identity,
        expression=expression,
        openxr_weights=openxr,
        openxr_names=names,
        rotations=rotations,
        translation=translation,
        camera_intrinsics=intrinsics,
        image_sizes=sizes,
        landmarks_2d=landmarks,
        landmarks_sigmas=sigmas,
        camera_rotation=camera_rotation,
        camera_position=camera_position,
        task=np.array(request["task"]),
        fps=np.array(float(params["fps"] or 24.0)),
    )
    summary = {
        "frames": frames,
        "fps": float(params["fps"] or 24.0),
        "mean_reprojection_px": 0.0,
        "p95_reprojection_px": 0.0,
        "stage_seconds": {"stub": 0.0},
        "peak_vram_mib": None,
        "checkpoints": [],
        "stub": True,
        "task": request["task"],
        "device": params["device"],
    }
    Path("fit_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    _write_result(summary)


def _write_result(summary: dict) -> None:
    result = {
        "version": 1,
        "artifacts": [
            {"type": "gnm_params", "path": "gnm_params.npz"},
            {"type": "fit_summary", "path": "fit_summary.json"},
        ],
        "metadata": summary,
    }
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")


def _maybe_reexec(settings: dict) -> None:
    python = str(settings.get("python") or "").strip()
    if not python:
        return
    target = Path(python)
    if not target.is_file():
        fail(
            f"GNM prediction Python is not a file: {python}. "
            "See scripts/blinder_agent_kit/providers/GNM_PREDICT.md."
        )
    current = Path(sys.executable).resolve()
    if current == target.resolve():
        return
    os.execv(str(target), [str(target), str(Path(__file__).resolve()), *sys.argv[1:]])


def _prepare_runtime(settings: dict, device: str) -> None:
    os.environ.setdefault("XLA_PYTHON_CLIENT_PREALLOCATE", "false")
    os.environ.setdefault("XLA_PYTHON_CLIENT_ALLOCATOR", "cuda_async")
    if device == "cpu":
        os.environ["JAX_PLATFORMS"] = "cpu"
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
    cache = str(settings.get("cache_dir") or "").strip()
    if cache:
        os.environ.setdefault("GNM_CACHE_DIR", cache)
        os.environ.setdefault("GNM_PREDICTION_CACHE_DIR", cache)


def _require_gnm() -> None:
    try:
        import gnm  # noqa: F401
    except ImportError:
        fail(
            "google-gnm is not installed in this Python. "
            "Create the venv in scripts/blinder_agent_kit/providers/GNM_PREDICT.md "
            "and point /etc/blinder/gnm_predict.json at it. "
            "Blinder does not download prediction weights."
        )


def _is_array(node) -> bool:
    return hasattr(node, "shape") and hasattr(node, "dtype")


def _unwrap(node):
    """Read Parameter.value and Landmarks.points without mutating frozen nodes."""
    seen = 0
    while node is not None and seen < 4 and not _is_array(node):
        seen += 1
        if hasattr(node, "points"):
            points = node.points
            if points is not node:
                node = points
                continue
        if hasattr(node, "value"):
            value = node.value
            if value is not node:
                node = value
                continue
        break
    return node


def _value(node):
    import numpy as np

    node = _unwrap(node)
    if node is None:
        return None
    return np.asarray(node)


def _camera_frames(array, frames: int, width: int):
    """Broadcast a shared camera vector onto every frame. Operates on NumPy only."""
    import numpy as np

    data = np.asarray(array, dtype=np.float64)
    if data.shape == (frames, width):
        return data
    shared = data.shape == (width,) or data.shape == (1, width) or (
        frames > 1 and data.size == width
    )
    if shared:
        return np.broadcast_to(data.reshape(width), (frames, width)).copy()
    return data.reshape(frames, width)


def _landmark_frames(array, frames: int):
    """Collapse Landmarks.points ``(P, F, U, L, 2)`` or a plain ``(F, L, 2)`` stack."""
    import numpy as np

    data = np.asarray(array, dtype=np.float64)
    if data.ndim == 5:
        data = data[0, :, 0]
    elif data.ndim == 4 and data.shape[-1] == 2:
        if data.shape[0] == frames:
            data = data[:, 0]
        elif data.shape[1] == frames:
            data = data[0]
    if data.ndim == 2 and data.shape[-1] == 2:
        data = data.reshape(1, data.shape[0], 2)
    return data.reshape(frames, -1, 2)


def _squeeze_frames(array, trailing: tuple[int, ...]):
    import numpy as np

    data = np.asarray(array, dtype=np.float64)
    while data.ndim > len(trailing) + 1 and data.shape[0] == 1:
        data = data[0]
    if data.ndim == len(trailing):
        data = data.reshape((1,) + trailing)
    if data.ndim != len(trailing) + 1 or tuple(data.shape[1:]) != trailing:
        # Accept a leading person axis that is already 1 and a singleton view axis.
        flat = data.reshape(-1, *trailing) if data.size else data.reshape((0,) + trailing)
        if flat.ndim == len(trailing) + 1:
            return flat
        raise ValueError(f"Unexpected parameter shape {tuple(np.asarray(array).shape)}")
    return data


def _intrinsics(focal, principal, count: int):
    import numpy as np

    focal = np.asarray(focal, dtype=np.float64).reshape(count, 2)
    principal = np.asarray(principal, dtype=np.float64).reshape(count, 2)
    matrices = np.zeros((count, 3, 3), dtype=np.float64)
    matrices[:, 0, 0] = focal[:, 0]
    matrices[:, 1, 1] = focal[:, 1]
    matrices[:, 0, 2] = principal[:, 0]
    matrices[:, 1, 2] = principal[:, 1]
    matrices[:, 2, 2] = 1.0
    return matrices


def _extract_fit(fitted, observations, frames_hint: int) -> dict:
    import numpy as np

    gnm = fitted.gnm
    identity = _value(gnm.identity).reshape(-1)
    expression = np.asarray(_value(gnm.expression), dtype=np.float64)
    expression = expression.reshape(-1, expression.shape[-1])
    rotations = np.asarray(_value(gnm.rotations), dtype=np.float64)
    rotations = rotations.reshape(-1, rotations.shape[-2], 3)
    translation = np.asarray(_value(gnm.translation), dtype=np.float64).reshape(-1, 3)
    frames = int(expression.shape[0])
    camera = fitted.camera
    rotation = _camera_frames(_value(camera.rotation), frames, 3)
    position = _camera_frames(_value(camera.position), frames, 3)
    focal = _camera_frames(_value(camera.focal_length), frames, 2)
    principal = _camera_frames(_value(camera.principal_point), frames, 2)
    sizes = _camera_frames(_value(camera.image_size), frames, 2)
    landmarks = np.zeros((frames, LANDMARK_COUNT, 2), dtype=np.float64)
    sigmas = np.ones((frames, LANDMARK_COUNT, 1), dtype=np.float64)
    raw_landmarks = getattr(observations, "landmarks", None)
    if raw_landmarks is not None:
        points = _landmark_frames(_value(raw_landmarks), frames)
        take = min(LANDMARK_COUNT, points.shape[1])
        landmarks[:, :take] = points[:, :take]
    raw_sigmas = getattr(observations, "landmark_sigmas", None)
    if raw_sigmas is None:
        raw_sigmas = getattr(raw_landmarks, "sigmas", None) if raw_landmarks is not None else None
    if raw_sigmas is not None:
        sigma_points = np.asarray(_value(raw_sigmas), dtype=np.float64)
        if sigma_points.ndim == 5:
            sigma_points = sigma_points[0, :, 0]
        flat = sigma_points.reshape(frames, -1)
        take = min(LANDMARK_COUNT, flat.shape[1])
        sigmas[:, :take, 0] = flat[:, :take]
    del frames_hint
    return {
        "identity": identity,
        "expression": expression,
        "rotations": rotations,
        "translation": translation,
        "camera_rotation": rotation,
        "camera_position": position,
        "camera_intrinsics": _intrinsics(focal, principal, frames),
        "image_sizes": sizes.astype(np.int32),
        "landmarks_2d": landmarks,
        "landmarks_sigmas": sigmas,
    }


def _load_models(settings: dict, params: dict):
    from gnm.prediction import gnm_loader
    from gnm.prediction.models import catalog
    from gnm.prediction.predictors import gmr, landmarks
    from gnm.shape import gnm_jax, gnm_numpy

    version = gnm_numpy.GNMMajorVersion.V3 if settings["version"] == "3.0" else gnm_numpy.GNMMajorVersion.V4
    variant = (
        gnm_numpy.GNMVariant.OPENXR_HEAD
        if settings["variant"] == "openxr_head"
        else gnm_numpy.GNMVariant.HEAD
    )
    landmark_model = landmarks.LandmarkModel.from_remote(
        version=version,
        variant=variant if settings["variant"] == "head" else gnm_numpy.GNMVariant.HEAD,
        preset=catalog.LandmarkModelPreset(params["landmark_preset"]),
    )
    gmr_model = gmr.GMRModel.from_remote(
        version=version,
        variant=gnm_numpy.GNMVariant.HEAD,
        preset=catalog.GMRModelPreset(params["gmr_preset"]),
        signature="inference_with_camera_to_image",
    )
    gnm_np = gnm_loader.load_gnm_from_remote(gnm_numpy.GNM, version=version, variant=gnm_numpy.GNMVariant.HEAD)
    gnm_jnp = gnm_jax.GNM.from_gnm(gnm_np)
    return landmark_model, gmr_model, gnm_np, gnm_jnp, version


def _detector(params: dict, landmark_model):
    if params["detector"] == "sliding_window":
        from gnm.prediction.predictors.detectors import sliding_window_detector

        return sliding_window_detector.SlidingWindowDetector(model=landmark_model)
    from gnm.prediction.predictors.detectors import iterative_detector

    return iterative_detector.IterativeDetector(model=landmark_model)


def _run_pipeline(sample, scenario_name: str, landmark_model, gmr_model, gnm_np, gnm_jnp, params: dict):
    from gnm.prediction.fitter import collection as collection_module
    from gnm.prediction.fitter import first_order_fitter
    from gnm.prediction.fitter import forward
    from gnm.prediction.fitter import parameters as parameters_module
    from gnm.prediction.fitter.losses import face_losses
    from gnm.prediction.fitter.processors import box as box_processor
    from gnm.prediction.fitter.processors import gmr as gmr_processor
    from gnm.prediction.fitter.processors import intrinsics
    from gnm.prediction.fitter.processors import landmark_weights
    from gnm.prediction.fitter.processors import landmarks as landmarks_processor
    from gnm.prediction.fitter.processors import pipeline as pipeline_module
    from gnm.prediction.fitter.processors import pnp_initializer
    from gnm.prediction.fitter.scenarios import collection_builder
    from gnm.prediction.fitter.scenarios import presets
    from gnm.prediction.fitter.scenarios import scenario

    chosen = scenario.Scenario(scenario_name)
    builder = collection_builder.CollectionBuilder.from_scenario(
        chosen,
        gnm_np=gnm_np,
        image_processor=sample.image_processor,
    )
    if chosen == scenario.Scenario.SINGLE_PERSON_VIDEO:
        landmark_tracker = _import_landmark_tracker()

        tracker = landmark_tracker.LandmarkTracker(
            model=landmark_model,
            detector=_detector(params, landmark_model),
            verbose=False,
        )
        box = box_processor.DetectorTrackerBoxProcessor(tracker=tracker)
        preset = presets.video_preset()
        refinement = 1
    elif chosen == scenario.Scenario.SINGLE_PERSON_IMAGES:
        box = box_processor.IndependentImageBoxProcessor(detector=_detector(params, landmark_model))
        preset = presets.same_person_preset()
        refinement = 0
    else:
        box = box_processor.IndependentImageBoxProcessor(detector=_detector(params, landmark_model))
        preset = presets.single_image_preset()
        refinement = 0
    processors = [
        builder.processors[0],
        box,
        landmarks_processor.DenseLandmarksProcessor(model=landmark_model, refinement_steps=refinement),
        *builder.processors[1:],
        landmark_weights.OutOfFrameWeightsProcessor(),
        intrinsics.IntrinsicsFromImageSizeProcessor(),
        gmr_processor.GMRProcessor(model=gmr_model, gnm_np=gnm_np),
        pnp_initializer.GNMPnPInitializer(gnm_np=gnm_np),
    ]
    if params["run_fitter"]:
        processors.append(
            first_order_fitter.FirstOrderFitter(
                stages=preset,
                forward_fn=lambda parameters, collection: forward.landmark_fitting_forward(
                    gnm_jnp=gnm_jnp,
                    parameters=parameters,
                    collection=collection,
                ),
                losses=face_losses.build_face_loss(gnm_np=gnm_np),
                verbose=False,
            )
        )
    pipeline = pipeline_module.ProcessorPipeline(processors=tuple(processors))
    return pipeline.process(collection_module.Collection(), parameters_module.FittingParameters())


def _map_openxr(expression, rotations, version_name: str):
    import numpy as np

    from gnm.shape.conversion.openxr.openxr_conversion import OpenXRConversion
    from gnm.shape import gnm_numpy

    version = gnm_numpy.GNMMajorVersion.V3 if version_name == "3.0" else gnm_numpy.GNMMajorVersion.V4
    converter = OpenXRConversion.from_remote(version=version)
    weights = []
    for index in range(expression.shape[0]):
        left = rotations[index, 2] if rotations.shape[1] > 2 else None
        right = rotations[index, 3] if rotations.shape[1] > 3 else None
        converted = converter.pca_to_openxr(
            expression[index],
            left_eye_rotation=left,
            right_eye_rotation=right,
        )
        weights.append(np.asarray(converted, dtype=np.float64).reshape(-1))
    names = converter.output_expression_names or tuple(f"openxr_{i}" for i in range(len(weights[0])))
    return np.stack(weights, axis=0), np.array(list(names))


def _import_landmark_tracker():
    """google-gnm 3.0 moved the tracker under ``predictors.trackers``."""
    try:
        from gnm.prediction.predictors.trackers import landmark_tracker
    except ImportError:
        from gnm.prediction.predictors import landmark_tracker
    return landmark_tracker


def _rgb_uint8(path: Path):
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def _landmark_output_arrays(output):
    import numpy as np

    coords = getattr(output, "image_coordinates", None)
    if coords is None:
        coords = getattr(output, "coordinates", None)
    if coords is None:
        coords = getattr(output, "landmarks", output)
    array = np.asarray(_unwrap(coords), dtype=np.float64)
    array = array.reshape(-1, array.shape[-1])
    raw_sigma = getattr(output, "image_sigmas", None)
    if raw_sigma is None:
        raw_sigma = getattr(output, "sigmas", None)
    return array, raw_sigma


def _predict_landmarks_only(inputs: list[Path], params: dict, settings: dict) -> dict:
    import numpy as np

    from gnm.prediction.models import catalog
    from gnm.prediction.predictors import landmarks
    from gnm.shape import gnm_numpy

    version = gnm_numpy.GNMMajorVersion.V3 if settings["version"] == "3.0" else gnm_numpy.GNMMajorVersion.V4
    model = landmarks.LandmarkModel.from_remote(
        version=version,
        variant=gnm_numpy.GNMVariant.HEAD,
        preset=catalog.LandmarkModelPreset(params["landmark_preset"]),
    )
    images = []
    for path in inputs:
        if path.suffix.lower() not in IMAGE_EXTS:
            fail(f"predict_landmarks needs an image, got {path.name}")
        images.append(path)
    predict_from_image = getattr(model, "predict_from_image", None)
    predict = getattr(model, "predict", None) or getattr(model, "__call__", None)
    if predict_from_image is None and predict is None:
        fail("LandmarkModel has no predict method")
    points = []
    sigmas = []
    for path in images:
        image = _rgb_uint8(path)
        if predict_from_image is not None:
            output = predict_from_image(image)
        else:
            output = predict(image)
        array, raw_sigma = _landmark_output_arrays(output)
        row = np.zeros((LANDMARK_COUNT, 2), dtype=np.float64)
        take = min(LANDMARK_COUNT, array.shape[0])
        row[:take] = array[:take, :2]
        points.append(row)
        sigma = np.ones((LANDMARK_COUNT, 1), dtype=np.float64)
        if raw_sigma is not None:
            flat = np.asarray(_unwrap(raw_sigma), dtype=np.float64).reshape(-1)
            sigma[: min(LANDMARK_COUNT, flat.shape[0]), 0] = flat[:LANDMARK_COUNT]
        sigmas.append(sigma)
    frames = len(points)
    return {
        "identity": np.zeros((0,), dtype=np.float64),
        "expression": np.zeros((frames, 0), dtype=np.float64),
        "rotations": np.zeros((frames, 0, 3), dtype=np.float64),
        "translation": np.zeros((frames, 3), dtype=np.float64),
        "camera_rotation": np.zeros((frames, 3), dtype=np.float64),
        "camera_position": np.zeros((frames, 3), dtype=np.float64),
        "camera_intrinsics": np.zeros((frames, 3, 3), dtype=np.float64),
        "image_sizes": np.zeros((frames, 2), dtype=np.int32),
        "landmarks_2d": np.stack(points, axis=0),
        "landmarks_sigmas": np.stack(sigmas, axis=0),
        "openxr_weights": np.zeros((frames, 0), dtype=np.float64),
        "openxr_names": np.array([], dtype=str),
    }


def _concat_chunks(parts: list[dict]) -> dict:
    import numpy as np

    identity = np.mean(np.stack([part["identity"] for part in parts], axis=0), axis=0)
    merged = {"identity": identity}
    for key in (
        "expression",
        "rotations",
        "translation",
        "camera_rotation",
        "camera_position",
        "camera_intrinsics",
        "image_sizes",
        "landmarks_2d",
        "landmarks_sigmas",
    ):
        merged[key] = np.concatenate([part[key] for part in parts], axis=0)
    return merged


def run_real(request: dict, params: dict, settings: dict) -> None:
    import numpy as np

    started = time.monotonic()
    progress(0.02, "init")
    _prepare_runtime(settings, params["device"])
    _require_gnm()
    task = request["task"]
    inputs = request["inputs"]
    if task == "predict_landmarks":
        progress(0.3, "landmarks")
        payload = _predict_landmarks_only(inputs, params, settings)
        payload["version"] = settings["version"]
        payload["variant"] = settings["variant"]
    else:
        from gnm.prediction.fitter import sample_data_loader

        progress(0.1, "detect")
        landmark_model, gmr_model, gnm_np, gnm_jnp, _version = _load_models(settings, params)
        progress(0.25, "landmarks")
        if task == "fit_image":
            if len(inputs) != 1 or inputs[0].suffix.lower() not in IMAGE_EXTS:
                fail("fit_image needs one image")
            sample = sample_data_loader.load_sample(str(inputs[0]))
            scenario_name = "single_person_image"
            progress(0.4, "gmr")
            observations, fitted = _run_pipeline(
                sample, scenario_name, landmark_model, gmr_model, gnm_np, gnm_jnp, params
            )
            progress(0.75, "fit")
            payload = _extract_fit(fitted, observations, 1)
        elif task == "fit_images":
            if len(inputs) < 1 or any(path.suffix.lower() not in IMAGE_EXTS for path in inputs):
                fail("fit_images needs one or more images")
            # Fit each photo, then share the mean identity. The same-person
            # loader expects one sample the installed package can open.
            parts = []
            for path in inputs:
                sample = sample_data_loader.load_sample(str(path))
                observations, fitted = _run_pipeline(
                    sample, "single_person_image", landmark_model, gmr_model, gnm_np, gnm_jnp, params
                )
                parts.append(_extract_fit(fitted, observations, 1))
            payload = _concat_chunks(parts)
            progress(0.75, "fit")
        else:
            if len(inputs) != 1 or inputs[0].suffix.lower() not in VIDEO_EXTS:
                fail("fit_video needs one video")
            max_frames = params["max_frames"]
            sample = sample_data_loader.load_sample(str(inputs[0]), max_frames=max_frames)
            images = np.asarray(sample.images)
            frame_count = int(images.shape[0]) if images.ndim == 4 else 1
            chunk = int(params["max_chunk_frames"])
            progress(0.4, "gmr")
            if frame_count <= chunk:
                observations, fitted = _run_pipeline(
                    sample, "single_person_video", landmark_model, gmr_model, gnm_np, gnm_jnp, params
                )
                payload = _extract_fit(fitted, observations, frame_count)
            else:
                # Long clips are fitted in windows so JAX does not hold every frame.
                parts = []
                for start in range(0, frame_count, chunk):
                    stop = min(frame_count, start + chunk)
                    window = sample_data_loader.load_sample(
                        str(inputs[0]), max_frames=stop
                    )
                    observations, fitted = _run_pipeline(
                        window, "single_person_video", landmark_model, gmr_model, gnm_np, gnm_jnp, params
                    )
                    part = _extract_fit(fitted, observations, stop)
                    for key, value in list(part.items()):
                        if key != "identity" and getattr(value, "shape", (0,))[0] >= stop:
                            part[key] = value[start:stop]
                    parts.append(part)
                payload = _concat_chunks(parts)
            progress(0.75, "fit")
        if params["map_openxr"] and payload["expression"].size:
            progress(0.88, "openxr")
            try:
                weights, names = _map_openxr(payload["expression"], payload["rotations"], settings["version"])
                payload["openxr_weights"] = weights
                payload["openxr_names"] = names
            except Exception as exc:
                payload["openxr_weights"] = np.zeros((payload["expression"].shape[0], 0), dtype=np.float64)
                payload["openxr_names"] = np.array([], dtype=str)
                payload["openxr_error"] = str(exc)
        else:
            payload["openxr_weights"] = np.zeros((payload["expression"].shape[0], 0), dtype=np.float64)
            payload["openxr_names"] = np.array([], dtype=str)
        # Drop the landmark and GMR interpreters before the arrays are written.
        del landmark_model, gmr_model, gnm_jnp
        payload["version"] = settings["version"]
        payload["variant"] = "head"
    progress(0.95, "write")
    np.savez(
        "gnm_params.npz",
        version=np.array(payload["version"]),
        variant=np.array(payload["variant"]),
        identity=np.asarray(payload["identity"]),
        expression=np.asarray(payload["expression"]),
        openxr_weights=np.asarray(payload["openxr_weights"]),
        openxr_names=np.asarray(payload["openxr_names"]),
        rotations=np.asarray(payload["rotations"]),
        translation=np.asarray(payload["translation"]),
        camera_intrinsics=np.asarray(payload["camera_intrinsics"]),
        image_sizes=np.asarray(payload["image_sizes"]),
        landmarks_2d=np.asarray(payload["landmarks_2d"]),
        landmarks_sigmas=np.asarray(payload["landmarks_sigmas"]),
        camera_rotation=np.asarray(payload["camera_rotation"]),
        camera_position=np.asarray(payload["camera_position"]),
        task=np.array(task),
        fps=np.array(float(params["fps"] or 0.0)),
    )
    summary = {
        "frames": int(np.asarray(payload["expression"]).shape[0]),
        "fps": params["fps"],
        "mean_reprojection_px": None,
        "p95_reprojection_px": None,
        "stage_seconds": {"total": time.monotonic() - started},
        "peak_vram_mib": _peak_vram_mib(),
        "checkpoints": [params["landmark_preset"], params["gmr_preset"]],
        "stub": False,
        "task": task,
        "device": params["device"],
    }
    if payload.get("openxr_error"):
        summary["openxr_error"] = payload["openxr_error"]
    Path("fit_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    _write_result(summary)


def _peak_vram_mib():
    import subprocess

    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    values = []
    for line in output.splitlines():
        line = line.strip()
        if line:
            values.append(float(line))
    return max(values) if values else None


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    settings = load_config(config_path)
    request = read_request()
    params = resolved_parameters(request["parameters"], settings)
    if settings["stub"]:
        run_stub(request, params, settings)
        return
    _maybe_reexec(settings)
    run_real(request, params, settings)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")

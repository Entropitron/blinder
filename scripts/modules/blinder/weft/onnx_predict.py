# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Weft v6.2 ONNX Runtime predictor (--no-dino path).

Matches release/datafiles/weft/MODEL_SPEC.json. Inference uses
onnxruntime CPUExecutionProvider and does not import PyTorch.
A per-call model path is verified against that spec before inference.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from .mesh_features import compute_triangle_features
from .paths import model_path, model_spec_path

_SESSIONS: dict[str, object] = {}

_ORT_DTYPE = {
    "float32": "tensor(float)",
    "float": "tensor(float)",
    "int64": "tensor(int64)",
    "int32": "tensor(int32)",
}


class ModelError(ValueError):
    """A weft_model path, hash, or MODEL_SPEC check failed."""

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


def _onnx_threads() -> int:
    import os

    raw = os.environ.get("BLINDER_WEFT_ONNX_THREADS", "1")
    try:
        value = int(str(raw).strip() or "1")
    except ValueError:
        value = 1
    return max(1, value)


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_model_spec() -> dict:
    path = model_spec_path()
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelError(f"Could not read Weft MODEL_SPEC.json at {path} ({exc}).", {"path": str(path)}) from exc
    if not isinstance(spec, dict) or not spec.get("inputs") or not spec.get("outputs"):
        raise ModelError(
            f"Weft MODEL_SPEC.json at {path} is missing inputs or outputs.",
            {"path": str(path)},
        )
    return spec


def _normalize_sha256(value: str) -> str:
    text = str(value).strip().lower()
    if text.startswith("sha256:"):
        text = text[7:]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ModelError(
            "weft_model.sha256 must be a 64-character hex SHA-256 digest.",
            {"sha256": value},
        )
    return text


def _session_io(session) -> tuple[list, list]:
    return list(session.get_inputs()), list(session.get_outputs())


def _check_io(kind: str, expected: list, actual: list) -> None:
    expected_names = [item["name"] for item in expected]
    actual_names = [item.name for item in actual]
    if actual_names != expected_names:
        raise ModelError(
            f"Weft model {kind} names {actual_names} do not match MODEL_SPEC.json {expected_names}.",
            {"kind": kind, "expected": expected_names, "actual": actual_names},
        )
    for spec_item, ort_item in zip(expected, actual):
        want = _ORT_DTYPE.get(str(spec_item.get("dtype", "")).lower())
        got = str(ort_item.type)
        if want and got != want:
            raise ModelError(
                f"Weft model {kind} {spec_item['name']!r} dtype {got} does not match MODEL_SPEC.json {spec_item.get('dtype')}.",
                {"kind": kind, "name": spec_item["name"], "expected": spec_item.get("dtype"), "actual": got},
            )
        spec_shape = spec_item.get("shape") or []
        ort_shape = list(ort_item.shape or [])
        if spec_shape and ort_shape and len(spec_shape) != len(ort_shape):
            raise ModelError(
                f"Weft model {kind} {spec_item['name']!r} rank {len(ort_shape)} does not match MODEL_SPEC.json rank {len(spec_shape)}.",
                {"kind": kind, "name": spec_item["name"], "expected": spec_shape, "actual": ort_shape},
            )
        for spec_dim, ort_dim in zip(spec_shape, ort_shape):
            if isinstance(spec_dim, int) and isinstance(ort_dim, int) and spec_dim != ort_dim:
                raise ModelError(
                    f"Weft model {kind} {spec_item['name']!r} shape {ort_shape} does not match MODEL_SPEC.json {spec_shape}.",
                    {"kind": kind, "name": spec_item["name"], "expected": spec_shape, "actual": ort_shape},
                )


def verify_model(path, sha256: str | None = None) -> Path:
    """Return a resolved ONNX path after hash and MODEL_SPEC I/O checks."""
    model = Path(path).expanduser()
    if not model.is_file():
        raise ModelError(f"Weft model {model} is missing or is not a file.", {"path": str(model)})
    digest = sha256_file(model)
    if sha256 is not None:
        expected = _normalize_sha256(sha256)
        if digest != expected:
            raise ModelError(
                f"Weft model {model} sha256 {digest} does not match the requested {expected}.",
                {"path": str(model), "sha256": digest, "expected": expected},
            )
    spec = load_model_spec()
    try:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = _onnx_threads()
        session = ort.InferenceSession(
            str(model),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(
            f"Weft model {model} is not a valid ONNX model ({exc}).",
            {"path": str(model)},
        ) from exc
    inputs, outputs = _session_io(session)
    _check_io("input", spec["inputs"], inputs)
    _check_io("output", spec["outputs"], outputs)
    _SESSIONS[str(model.resolve())] = session
    return model.resolve()


def _session(model_file=None):
    path = Path(model_file).resolve() if model_file else model_path().resolve()
    key = str(path)
    cached = _SESSIONS.get(key)
    if cached is not None:
        return cached
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = _onnx_threads()
    session = ort.InferenceSession(
        str(path),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    _SESSIONS[key] = session
    return session


def _as_f32(array) -> np.ndarray:
    return np.ascontiguousarray(array, dtype=np.float32)


def predict_features(feats: dict, *, sem_feats=None, has_sem=None, model_file=None) -> dict:
    """Run the ONNX model on mesh_features output.

    ``sem_feats`` and ``has_sem`` default to the --no-dino zeros.
    ``model_file`` selects a verified per-call ONNX model.
    """
    faces = int(feats["scalar_feats"].shape[0])
    if sem_feats is None:
        sem_feats = np.zeros((faces, 48), dtype=np.float32)
    if has_sem is None:
        has_sem = np.zeros((faces, 1), dtype=np.float32)
    feeds = {
        "scalar_feats": _as_f32(feats["scalar_feats"]),
        "rosy_feats": _as_f32(feats["rosy_feats"]),
        "edge_index": np.ascontiguousarray(feats["edge_index"], dtype=np.int64),
        "edge_transport": _as_f32(feats["edge_transport"]),
        "edge_scalar": _as_f32(feats["edge_scalar"]),
        "edge_dir_dst": _as_f32(feats["edge_dir_dst"]),
        "sem_feats": _as_f32(sem_feats),
        "has_sem": _as_f32(has_sem),
    }
    if feeds["sem_feats"].shape != (faces, 48):
        raise ValueError(f"sem_feats must have shape ({faces}, 48)")
    if feeds["has_sem"].shape != (faces, 1):
        raise ValueError(f"has_sem must have shape ({faces}, 1)")
    z_pred, confidence, log_size = _session(model_file).run(
        ["z_pred", "confidence", "log_size"],
        feeds,
    )
    z_pred = np.asarray(z_pred, dtype=np.float32)
    confidence = np.asarray(confidence, dtype=np.float32)
    log_size = np.asarray(log_size, dtype=np.float32)
    theta = np.arctan2(z_pred[:, 1], z_pred[:, 0]) / 4.0
    direction = (
        np.cos(theta)[:, None] * feats["e1"] + np.sin(theta)[:, None] * feats["e2"]
    )
    norms = np.linalg.norm(direction, axis=1, keepdims=True)
    direction = direction / np.maximum(norms, 1e-12)
    centered = (log_size - np.median(log_size)).astype(np.float32)
    density = np.clip(np.exp(centered), 0.4, 5.0).astype(np.float32)
    return {
        "z_pred": z_pred,
        "confidence": confidence,
        "log_size": log_size,
        "direction": direction.astype(np.float32),
        "density_scale": density,
    }


def predict_mesh(vertices, triangles, *, smooth_iters: int = 5, sem_feats=None, has_sem=None, model_file=None) -> dict:
    """Extract triangle features and run the ONNX predictor.

    Omitted semantic arrays are the --no-dino zeros. Callers that pass them
    have already decided the DINOv2 tier is on.
    """
    feats = compute_triangle_features(vertices, triangles, smooth_iters=smooth_iters)
    # Existing callers and test doubles still use the pre-model_file signature.
    if model_file is None:
        result = predict_features(feats, sem_feats=sem_feats, has_sem=has_sem)
    else:
        result = predict_features(feats, sem_feats=sem_feats, has_sem=has_sem, model_file=model_file)
    result["features"] = feats
    return result

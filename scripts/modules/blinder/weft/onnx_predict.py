# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Weft v6.2 ONNX Runtime predictor (--no-dino path).

Matches release/datafiles/weft/MODEL_SPEC.json. Inference uses
onnxruntime CPUExecutionProvider and does not import PyTorch.
"""

from __future__ import annotations

import numpy as np

from .mesh_features import compute_triangle_features
from .paths import model_path

_SESSION = None


def _onnx_threads() -> int:
    import os

    raw = os.environ.get("BLINDER_WEFT_ONNX_THREADS", "1")
    try:
        value = int(str(raw).strip() or "1")
    except ValueError:
        value = 1
    return max(1, value)


def _session():
    global _SESSION
    if _SESSION is None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = _onnx_threads()
        _SESSION = ort.InferenceSession(
            str(model_path()),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
    return _SESSION


def _as_f32(array) -> np.ndarray:
    return np.ascontiguousarray(array, dtype=np.float32)


def predict_features(feats: dict, *, sem_feats=None, has_sem=None) -> dict:
    """Run the bundled ONNX model on mesh_features output.

    ``sem_feats`` and ``has_sem`` default to the --no-dino zeros.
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
    z_pred, confidence, log_size = _session().run(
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


def predict_mesh(vertices, triangles, *, smooth_iters: int = 5, sem_feats=None, has_sem=None) -> dict:
    """Extract triangle features and run the ONNX predictor.

    Omitted semantic arrays are the --no-dino zeros. Callers that pass them
    have already decided the DINOv2 tier is on.
    """
    feats = compute_triangle_features(vertices, triangles, smooth_iters=smooth_iters)
    result = predict_features(feats, sem_feats=sem_feats, has_sem=has_sem)
    result["features"] = feats
    return result

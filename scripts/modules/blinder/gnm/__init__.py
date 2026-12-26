# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""In-process GNM head and body. Weights stay on disk and are never downloaded."""

from .arkit import apply_arkit_aliases, map_arkit
from .body_merge import attach_body
from .builder import create_head, update_head
from .deform_transfer import retarget
from .lipsync import lipsync

__all__ = [
    "apply_arkit_aliases",
    "attach_body",
    "create_head",
    "fit",
    "lipsync",
    "map_arkit",
    "retarget",
    "update_head",
]


def fit(worker, task, inputs, parameters=None):
    """Submit one gnm_predict job. The scene import happens on job status."""
    if task not in ("fit_image", "fit_images", "fit_video", "predict_landmarks"):
        raise ValueError("task must be fit_image, fit_images, fit_video, or predict_landmarks")
    if not isinstance(inputs, list) or not inputs or not all(isinstance(item, str) and item for item in inputs):
        raise ValueError("inputs must be a nonempty list of file paths")
    return worker.providers.submit("gnm_predict", task, parameters=parameters or {}, inputs=inputs)

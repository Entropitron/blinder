# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_ref_compare: render an object and compare it to a reference image.

This is an orchestrator. The silhouette IoU, the landmark fit and the overlay
images all come from ``reference_fit.compare_images``; the render comes from
``render.render_view``. Nothing here computes an overlap or draws a pixel.
"""

from __future__ import annotations

import os
import tempfile
import time
from typing import Any

DESCRIPTION = (
    "Compare a render of an object, or a candidate image, to a reference image. Reports the silhouette IoU "
    "and the landmark offset from blinder_compare_images, which this tool calls. align none measures as "
    "given (no new alignment). Different image sizes are placed with uniform scale, centered, onto the "
    "reference grid; same-size images stay on their own pixels. align landmarks fits scale and translation from reference.landmarks "
    "([{reference: [x, y], candidate: [x, y]}], top-left pixels) and reports the fitted offset as "
    "offset_px (fit.translation). overlay is a directory for the overlay images. "
    "align camera fits uniform scale and translation from silhouette bounding boxes, or from "
    "reference.landmarks when those are supplied. Proportions, per-region error and onion output are later. "
    "The mesh is not edited."
)

_LATER_ALIGN = ("fit", "manual")
_LATER_REFERENCE = ("mask", "crop", "flip_x", "name")


class _RefError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}


def _fail(exc: _RefError, request: str) -> dict:
    return {
        "ok": False,
        "request_id": request,
        "committed": False,
        "error": {"code": exc.code, "message": exc.message, "path": exc.path, "details": exc.details},
    }


def _parse_align(align: Any) -> str:
    if align is None:
        return "none"
    mode = align.get("mode") if isinstance(align, dict) else align
    if mode in ("none", "landmarks", "camera", "bbox"):
        return "camera" if mode == "bbox" else mode
    if mode in _LATER_ALIGN:
        raise _RefError(
            "INVALID_PARAM",
            f"align {mode!r} is later and is not part of blinder_ref_compare yet. Use none, landmarks, or camera.",
            "align",
            {"later": [mode]},
        )
    raise _RefError("INVALID_PARAM", "align must be 'none', 'landmarks', or 'camera'.", "align")


def _parse_reference(reference: Any) -> tuple[str, Any]:
    if not isinstance(reference, dict):
        raise _RefError("INVALID_PARAM", "reference must be {image, landmarks?}.", "reference")
    for key in _LATER_REFERENCE:
        if key in reference:
            raise _RefError(
                "INVALID_PARAM",
                f"reference.{key} is later and is not part of blinder_ref_compare yet.",
                f"reference.{key}",
                {"later": [key]},
            )
    unknown = sorted(set(reference) - {"image", "landmarks"})
    if unknown:
        raise _RefError("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", f"reference.{unknown[0]}")
    image = reference.get("image")
    if not isinstance(image, str) or not image:
        raise _RefError("INVALID_PARAM", "reference.image must be a path.", "reference.image")
    return image, reference.get("landmarks")


def _silhouette_bbox(path: str) -> tuple[float, float, float, float]:
    import numpy as np

    from . import reference_fit

    rgba = reference_fit._load_rgba(path)
    alpha = rgba[:, :, 3]
    if float(alpha.min()) < 0.99:
        mask = alpha >= 0.5
    else:
        border = np.concatenate(
            [rgba[0, :, :3], rgba[-1, :, :3], rgba[:, 0, :3], rgba[:, -1, :3]],
            axis=0,
        )
        color = np.median(border, axis=0)
        mask = np.linalg.norm(rgba[:, :, :3] - color, axis=-1) > 0.08
        if int(mask.sum()) < 4:
            luma = rgba[:, :, 0] * 0.2126 + rgba[:, :, 1] * 0.7152 + rgba[:, :, 2] * 0.0722
            mask = luma > 0.08
    ys, xs = np.nonzero(mask)
    if xs.size < 1:
        raise _RefError("INVALID_PARAM", f"No silhouette foreground in {path!r}.", "align")
    return float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())


def _bbox_landmarks(reference_path: str, candidate_path: str) -> list[dict[str, list[float]]]:
    rx0, ry0, rx1, ry1 = _silhouette_bbox(reference_path)
    cx0, cy0, cx1, cy1 = _silhouette_bbox(candidate_path)
    return [
        {"reference": [rx0, ry0], "candidate": [cx0, cy0]},
        {"reference": [rx1, ry0], "candidate": [cx1, cy0]},
        {"reference": [rx1, ry1], "candidate": [cx1, cy1]},
        {"reference": [rx0, ry1], "candidate": [cx0, cy1]},
    ]


def _render_object(name: str, out_dir: str) -> str:
    import blinder

    from . import render

    if blinder.data.objects.get(name) is None:
        raise _RefError(
            "OBJECT_NOT_FOUND",
            f"No object named {name!r}.",
            "object",
            {"object": name, "available": sorted(o.name for o in blinder.data.objects)},
        )
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "ref_compare_render.png")
    render.render_view(path, targets=[name], resolution=(64, 64), samples=1, transparent=True)
    return path


def run(
    object=None,
    reference=None,
    candidate=None,
    align=None,
    overlay=None,
    request_id=None,
):
    """Compare a render or candidate image to a reference. Returns the envelope or ``{ok: false, error}``."""
    request = request_id if isinstance(request_id, str) else ""
    started = time.perf_counter()
    try:
        if request_id is not None and not isinstance(request_id, str):
            raise _RefError("INVALID_PARAM", "request_id must be a string.", "request_id")
        mode = _parse_align(align)
        ref_path, landmarks = _parse_reference(reference)
        if object is not None and not isinstance(object, str):
            raise _RefError("INVALID_PARAM", "object must be a mesh object name.", "object")
        if candidate is not None and (not isinstance(candidate, str) or not candidate):
            raise _RefError("INVALID_PARAM", "candidate must be an image path.", "candidate")
        if overlay is not None and (not isinstance(overlay, str) or not overlay):
            raise _RefError("INVALID_PARAM", "overlay must be a directory path.", "overlay")
        if mode == "landmarks" and not landmarks:
            raise _RefError("INVALID_PARAM", "align landmarks needs reference.landmarks.", "reference.landmarks")
        if candidate is None and object is None:
            raise _RefError("INVALID_PARAM", "Give object to render, or candidate image.", "object")
        if not os.path.isfile(ref_path):
            raise _RefError("REFERENCE_NOT_FOUND", f"No reference image at {ref_path!r}.", "reference.image")
        if candidate is not None and not os.path.isfile(candidate):
            raise _RefError("REFERENCE_NOT_FOUND", f"No candidate image at {candidate!r}.", "candidate")

        rendered = candidate is None
        if rendered:
            out_dir = os.path.abspath(overlay) if overlay else tempfile.mkdtemp(prefix="blinder_ref_compare_")
            candidate = _render_object(object, out_dir)

        from . import reference_fit

        fit_enabled = mode in ("landmarks", "camera")
        fit_landmarks = landmarks
        if mode == "camera" and not fit_landmarks:
            fit_landmarks = _bbox_landmarks(ref_path, candidate)
        try:
            report = reference_fit.compare_images(
                ref_path,
                candidate,
                fit=fit_enabled,
                landmarks=fit_landmarks,
                overlay_dir=overlay,
            )
        except (ValueError, FileNotFoundError) as exc:
            raise _RefError("INVALID_PARAM", str(exc), "reference") from exc
    except _RefError as exc:
        return _fail(exc, request)
    return {
        "ok": True,
        "request_id": request,
        "committed": False,
        "object": object,
        "align": mode,
        "align_source": "landmarks" if mode == "landmarks" or (mode == "camera" and landmarks) else (
            "bbox" if mode == "camera" else "none"
        ),
        "rendered": rendered,
        "candidate_path": candidate,
        "silhouette_iou": report["metrics"]["silhouette_iou"],
        "offset_px": report["fit"]["translation"],
        "offset_source": "fit.translation",
        "fit": report["fit"],
        "metrics": report["metrics"],
        "overlays": report["overlays"],
        "elapsed_ms": float((time.perf_counter() - started) * 1000.0),
    }

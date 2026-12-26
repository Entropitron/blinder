# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene IR diff and visual QA tools."""

from __future__ import annotations

from .core import Operation, _STRING, _UNIT

_SCENE_IR_OBJECT = {
    "type": "object",
    "description": "Inline Scene IR document.",
}

_THRESHOLDS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "min_ssim": {**_UNIT, "description": "Minimum acceptable SSIM in [0, 1]."},
        "min_edge_alignment": {**_UNIT, "description": "Minimum acceptable edge alignment in [0, 1]."},
        "min_silhouette_iou": {**_UNIT, "description": "Minimum acceptable silhouette IoU in [0, 1]."},
        "max_color_distance": {**_UNIT, "description": "Maximum acceptable color distance in [0, 1]."},
    },
}


TOOLS = {
    "blinder_diff_scene": Operation(
        "scene_diff.diff_scene",
        "Compare two Scene IR sources and return structured deltas for objects, materials, "
        "cameras, lights, constraints, exports, solids, animation, rigs, booleans, node groups, "
        "runtime, lighting, lookdev, metadata, frame rate, simulation, motion blur, and assembly. "
        "Pass before_path and after_path "
        "for two .blinder.json files, before_path alone to compare a saved document against "
        "the live scene, or inline before and after dicts. The live scene is not modified.",
        {
            "before_path": {
                **_STRING,
                "description": "Path to the earlier .blinder.json Scene IR document.",
            },
            "after_path": {
                **_STRING,
                "description": "Path to the later .blinder.json Scene IR document. "
                "Omit to compare before_path against the live current scene.",
            },
            "before": {
                **_SCENE_IR_OBJECT,
                "description": "Inline Scene IR dict for the earlier scene.",
            },
            "after": {
                **_SCENE_IR_OBJECT,
                "description": "Inline Scene IR dict for the later scene.",
            },
        },
        (),
        read_only=True,
    ),
    "blinder_visual_qa": Operation(
        "visual_qa.visual_qa",
        "Score a render against a reference image with SSIM, edge alignment, silhouette IoU, "
        "color distance, PSNR, and MAE. The render is bilinear-resampled to the reference size "
        "when dimensions differ. Optional thresholds set passed and issues. Optional "
        "diff_output_path writes a per-pixel difference heatmap PNG.",
        {
            "reference_path": {
                **_STRING,
                "description": "PNG, JPG, or EXR concept or reference image.",
            },
            "render_path": {
                **_STRING,
                "description": "PNG, JPG, or EXR render to score against the reference.",
            },
            "thresholds": {
                **_THRESHOLDS,
                "description": "Optional pass gates: min_ssim, min_edge_alignment, "
                "min_silhouette_iou, max_color_distance.",
            },
            "diff_output_path": {
                **_STRING,
                "description": "Optional PNG path for a per-pixel difference heatmap.",
            },
        },
        ("reference_path", "render_path"),
        read_only=False,
    ),
}

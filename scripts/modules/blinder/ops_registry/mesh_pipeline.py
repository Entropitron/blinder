# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh stats, compare, contact sheet, and repair tools."""

from __future__ import annotations

from ..meshtools import DESCRIPTION as _MESH_STATS_DESCRIPTION
from ..meshtools.compare import DESCRIPTION as _MESH_COMPARE_DESCRIPTION
from ..meshtools.repair import DESCRIPTION as _MESH_REPAIR_DESCRIPTION

_CONTACT_SHEET_DESCRIPTION = (
    "Render N objects under one camera lens, light rig, material mode, resolution, and sample count, "
    "and compose one labeled grid PNG. Omitted views are front, three_quarter, and side, one row per item. "
    "A sheet with more than one view labels each cell with the view name, then the item. "
    "views may use preset front_side_back for front, side, and back. "
    "framing.projection orthographic uses a shared ortho_scale (computed from bounds and margin when omitted) "
    "and reports ortho true plus scale_m_per_px per view. "
    "Labels are drawn with an in-repo numpy bitmap font under each cell. "
    "annotate scale_bar draws a solid scale bar of a known world width (scale_bar_m) below the grid, outside the cells, "
    "and returns scale_m_per_px; bar length in px is round(scale_bar_m / scale_m_per_px). "
    "framing.scale common (default) gives every cell the largest camera distance any item needs, so size differences show; "
    "fit_each frames each item alone. Cells are rendered through blinder_render_view. "
    "The scene is not edited: committed is false, no undo step is pushed, no object moves. "
    "The only file written is output.path (paths.sheet). dry_run writes nothing and returns the layout and setup. "
    "Layout rectangles are [x, y, w, h] from the top left. Label strips are always reserved. "
    "turntable {frames, elevation_deg, start_azimuth_deg} or a view {turntable: ...} adds evenly spaced azimuth views around 360 degrees. "
    "heatmap {attribute, mode, min, max, palette} or shading {mode: heatmap} renders displacement, curvature, or a named attribute through the attribute pipeline. "
    "output.format other than png returns INVALID_PARAM."
)
from .core import (
    Operation,
    _STRING,
    _BOOL,
    _UNIT,
    _NUMBER,
    _MAP_OR_SCALAR,
    _INT,
    _NAMES,
    _CONTROL,
    _BAKE,
    _vector,
    _INDEX,
    _USD_SHAPE,
    _GLTF_SURFACE,
    _CORNERS,
    _ANCHOR,
    _ANCHORS,
    _SAMPLE_FRAME,
    _FRAMES,
    _OBSTRUCTION_VIEW,
    _RENDER_MODE,
    _ATTRIBUTE_PROPS,
    _SCAN_VIEW,
    _SPECULAR_VIEW,
    _VIEW,
    _INTRINSICS,
    _DISTORTION,
    _BOARD_VIEW,
    _BUDGETS,
    _BASIS_TARGET,
    _DELIVERY,
    _SCULPT_RENDERS,
)

_MESH_STATS_SCHEMA_DESCRIPTION = _MESH_STATS_DESCRIPTION.replace(
    "uv, attributes, renders, and write_fields are later. ",
    "",
)

TOOLS = {
    "blinder_mesh_stats": Operation(
        "meshtools.run",
        _MESH_STATS_SCHEMA_DESCRIPTION,
        {
            "object": {
                **_STRING,
                "description": "One mesh object name. Positions are read and not modified.",
            },
            "objects": {
                "type": "array",
                "items": _STRING,
                "minItems": 1,
                "description": "Mesh object names. One report per object. Do not pass object as well.",
            },
            "checks": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "string",
                    "enum": [
                        "geometry",
                        "topology",
                        "parts",
                        "holes",
                        "degenerate",
                        "normals",
                        "edge_quality",
                        "self_intersection",
                        "curvature",
                        "symmetry",
                        "bands",
                    ],
                },
                "description": (
                    "Default: geometry, topology, parts, holes, degenerate, normals, edge_quality. "
                    "self_intersection, curvature, symmetry, and bands are opt-in."
                ),
            },
            "thresholds": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "merge_dist": {"type": "number", "minimum": 0},
                    "degenerate_area_rel": {"type": "number", "minimum": 0},
                    "sliver_aspect": {"type": "number", "minimum": 0, "default": 20},
                    "floater": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "max_faces_frac": {"type": "number", "minimum": 0, "default": 0.002},
                            "max_volume_frac": {"type": "number", "minimum": 0, "default": 0.001},
                            "max_dist_rel": {"type": "number", "minimum": 0, "default": 0.02},
                        },
                    },
                    "hole": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "max_edges_tiny": {"type": "integer", "minimum": 0, "default": 8},
                        },
                    },
                },
            },
            "self_intersection": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "mode": {"type": "string", "enum": ["exact", "sampled"], "default": "exact"},
                    "scope": {"type": "string", "enum": ["all"], "default": "all"},
                    "max_pairs": {"type": "integer", "minimum": 1, "default": 10000},
                    "ignore_adjacent": {"type": "boolean", "default": True},
                },
                "description": (
                    "Opt-in. exact overlaps a BVHTree with itself. sampled draws a deterministic "
                    "triangle subset and reports exact false. ignore_adjacent drops pairs that share a vertex."
                ),
            },
            "curvature": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "scales": {"type": "array"},
                },
                "description": (
                    "Opt-in. One-ring cotangent mean curvature (about 2/radius on a sphere) and "
                    "angle-defect Gaussian curvature. scales is accepted; the report uses the one-ring operator."
                ),
            },
            "symmetry": {
                "description": "Opt-in. auto, x, y, or z, or {axis, tolerance}. Calls sculpt.measure.",
                "anyOf": [
                    {"type": "string", "enum": ["auto", "x", "y", "z"]},
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "axis": {"type": "string", "enum": ["auto", "x", "y", "z"]},
                            "tolerance": {"type": "number", "minimum": 0},
                        },
                    },
                ],
            },
            "bands": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "cutoffs_m": {
                        "type": "array",
                        "items": {"type": "number", "minimum": 0},
                        "minItems": 1,
                    },
                    "region": {"type": "object"},
                },
                "description": "Opt-in. Calls sculpt.measure band_energy. Default cutoffs are 0.04, 0.01, 0.004.",
            },
            "request_id": _STRING,
            "device": {
                "type": "string",
                "enum": ["auto", "cpu"],
                "default": "cpu",
                "description": "This unit always runs on cpu.",
            },
            "dry_run": {
                **_BOOL,
                "description": "Accepted. The tool never writes, so dry_run does not change the result.",
            },
        },
        (),
        read_only=True,
    ),
    "blinder_mesh_compare": Operation(
        "meshtools.compare",
        _MESH_COMPARE_DESCRIPTION,
        {
            "a": {
                "description": (
                    "Mesh object name, or {object, space}. space is local (default, object coordinates) or world "
                    "(vertices transformed by matrix_world, normals by the inverse-transpose of the linear part)."
                ),
                "anyOf": [
                    {**_STRING},
                    {"type": "object"},
                ],
            },
            "b": {
                "description": (
                    "Mesh object name, or {object, space}. space is local (default, object coordinates) or world "
                    "(vertices transformed by matrix_world, normals by the inverse-transpose of the linear part)."
                ),
                "anyOf": [
                    {**_STRING},
                    {"type": "object"},
                ],
            },
            "metrics": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string"},
                "description": (
                    "Default: distance, hausdorff, chamfer, volume. "
                    "Also per_vertex (correspondence index) and per_region."
                ),
            },
            "correspondence": {
                "type": "string",
                "enum": ["closest", "index"],
                "default": "closest",
                "description": (
                    "closest queries every vertex against the other mesh's triangles. "
                    "index requires equal vertex counts and delegates per_vertex to sculpt.measure."
                ),
            },
            "regions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "region"],
                    "properties": {
                        "name": _STRING,
                        "region": {
                            "type": "object",
                            "description": "Sculpt region evaluated on A. Weight > 0 selects vertices.",
                        },
                    },
                },
                "description": "Named regions. Distances are reported for A's vertices with weight > 0.",
            },
            "tolerance_m": {
                "type": "number",
                "minimum": 0,
                "description": "Metres. within_tol_pct uses this. Default is 0.001 times A's bounding-box diagonal.",
            },
            "request_id": _STRING,
            "seed": {
                "type": "integer",
                "default": 0,
                "description": "Echoed. Closest-point queries do not draw random numbers.",
            },
            "dry_run": {
                **_BOOL,
                "description": "Accepted. The tool never writes, so dry_run does not change the result.",
            },
            "align": {
                "description": (
                    "none (default), bbox, icp, a 4x4 matrix, or {mode, scale?, max_iterations?, tolerance?} "
                    "or {matrix}. bbox translates B so bounding-box centroids match; scale true or uniform "
                    "matches diagonals, per_axis matches each axis extent. icp is rigid iterative closest point "
                    "(cKDTree + Kabsch) with bounded iterations and tolerance. The report returns the applied "
                    "4x4 transform, and for icp the converged flag and residual."
                ),
                "anyOf": [
                    {"type": "string"},
                    {"type": "array"},
                    {"type": "object"},
                ],
            },
        },
        ("a", "b"),
        read_only=True,
    ),
    "blinder_contact_sheet": Operation(
        "render.contact_sheet",
        _CONTACT_SHEET_DESCRIPTION,
        {
            "items": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "anyOf": [
                        {**_STRING},
                        {
                            "type": "object",
                            "properties": {"object": _STRING, "label": _STRING},
                            "required": ["object"],
                        },
                    ],
                },
                "description": "Object names, or {object, label}. A name listed twice renders twice under the same setup.",
            },
            "views": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": "Default front, three_quarter, and side. {preset: front|side|back|three_quarter|front_side_back}, {azimuth_deg, elevation_deg}, or {turntable: {frames, elevation_deg, start_azimuth_deg}}.",
            },
            "layout": {
                "type": "object",
                "description": "{columns, cell_px: [w, h] (default [768, 768]), gap_px (8), margin_px (8), background: '#rrggbb' or [r, g, b]}.",
            },
            "framing": {
                "type": "object",
                "description": "{scale: common|fit_each, margin: 0.08, projection: perspective|orthographic, ortho_scale, ortho}. Default projection is perspective. Orthographic framing reports ortho true and scale_m_per_px per view.",
            },
            "shading": {
                "type": "object",
                "description": "{mode}: a render mode, default clay. mode heatmap renders a vertex heatmap. Optional attribute, min, max, and palette.",
            },
            "labels": {
                "type": "object",
                "description": "{show: true, font_px: 16}. The label strip under each cell is reserved either way.",
            },
            "annotate": {
                "type": "array",
                "items": {"type": "string"},
                "description": "scale_bar.",
            },
            "scale_bar_m": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "World width of the scale bar in metres. Default is a round value near a quarter of the sheet width.",
            },
            "samples": {"type": "integer", "minimum": 1, "description": "Cycles samples per cell. Default 16."},
            "engine": {"type": "string", "description": "default or cycles."},
            "turntable": {
                "type": "object",
                "description": "{frames, elevation_deg, start_azimuth_deg}. Evenly spaced azimuth views around 360 degrees. Default frames 8, elevation 15, start 0.",
            },
            "heatmap": {
                "type": "object",
                "description": "{attribute, mode, min, max, palette}. mode is displacement (default), curvature, or attribute. palette is gray, turbo, or diverging.",
            },
            "output": {
                "type": "object",
                "description": "{path}: where the sheet PNG goes. Default a temp file. Only png.",
            },
            "dry_run": {**_BOOL, "description": "Write no files and render nothing. Returns layout and setup."},
            "request_id": _STRING,
            "seed": {"type": "integer"},
        },
        ("items",),
        read_only=True,
    ),
    "blinder_mesh_repair": Operation(
        "meshtools.repair",
        _MESH_REPAIR_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name. Edited in object space."},
            "preset": {
                "type": "string",
                "description": "ai_generated, scan, minimal, auto, cad_import, game_ready, or print_ready.",
                "enum": [
                    "ai_generated",
                    "scan",
                    "minimal",
                    "auto",
                    "cad_import",
                    "game_ready",
                    "print_ready",
                ],
            },
            "pipeline": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Ordered steps, overrides preset. op is weld, remove_degenerate, remove_floaters, "
                    "fix_non_manifold, fill_holes, fix_normals, decimate, denoise, fix_self_intersections, "
                    "remove_internal, voxel_remesh, quad_remesh, close_shell, recenter, triangulate, or quadify."
                ),
            },
            "guards": {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "max_displacement_m: a harmonic fill vertex that moves farther than this from its flat seed keeps the seed. "
                    "max_hausdorff_m and max_hausdorff_rel bound decimate. "
                    "require_silhouette_iou is {min, cameras: canonical6}; decimate defaults min to 0.995. "
                    "max_volume_change_pct, when set, refuses a step whose volume change exceeds it. Lengths are metres."
                ),
                "properties": {
                    "max_displacement_m": {"type": "number", "exclusiveMinimum": 0},
                    "max_hausdorff_m": {"type": "number", "exclusiveMinimum": 0},
                    "max_hausdorff_rel": {"type": "number", "exclusiveMinimum": 0},
                    "max_volume_change_pct": {"type": "number", "exclusiveMinimum": 0},
                    "require_silhouette_iou": {"type": "object"},
                },
            },
            "dry_run": {**_BOOL, "default": False, "description": "Plan and run on a copy. Write nothing."},
            "checkpoint": {
                "description": "true (default when not a dry_run), false, or an undo name of at most 63 UTF-8 bytes.",
                "anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}],
            },
            "request_id": {**_STRING, "description": "Echoed. Used in the checkpoint name when checkpoint is not a string."},
            "seed": {"type": "integer", "default": 0, "description": "Echoed. These ops are deterministic."},
        },
        ("object",),
    ),
}

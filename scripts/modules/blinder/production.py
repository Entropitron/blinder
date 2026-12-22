# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared operation contracts for the MCP and JSON-RPC production tools."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
import json
import sys
from pathlib import Path
from typing import Any

from . import gltf_document, gltf_extensions, gltf_materials, gltf_optics, realtime, usd_author
from .scene_ir_schema import validate_instance
from .render_modes import RENDER_MODES, mode_catalog_sentence
from .meshtools import DESCRIPTION as _MESH_STATS_DESCRIPTION
from .meshtools.compare import DESCRIPTION as _MESH_COMPARE_DESCRIPTION
from .meshtools.repair import DESCRIPTION as _MESH_REPAIR_DESCRIPTION
from .meshtools.retopo import DESCRIPTION as _RETOPO_DESCRIPTION
from .meshtools.uvpipe import DESCRIPTION as _UV_PIPELINE_DESCRIPTION
from .meshtools.refmaps import DESCRIPTION as _REF_MAPS_DESCRIPTION
from .autorig import DESCRIPTION as _AUTORIG_DESCRIPTION
# Read the pose text from the submodule. Importing ``blinder.autorig.pose`` again
# would replace the ``pose`` callable on the package with the module object.
_POSE_DESCRIPTION = sys.modules["blinder.autorig.pose"].DESCRIPTION
from .sweep import DESCRIPTION as _SWEEP_DESCRIPTION
from .refcompare import DESCRIPTION as _REF_COMPARE_DESCRIPTION
from .sculpt.fields import DESCRIPTION as _SCULPT_MASK_DESCRIPTION
from .sculpt.layers import DESCRIPTION as _SCULPT_LAYERS_DESCRIPTION
from .sculpt.measure import DESCRIPTION as _SCULPT_MEASURE_DESCRIPTION
from .sculpt.brushes import DESCRIPTION as _SCULPT_BRUSH_DESCRIPTION
from .sculpt.jobs import DESCRIPTION as _SCULPT_JOB_DESCRIPTION
from .sculpt.recipes import DESCRIPTION as _SCULPT_RECIPE_DESCRIPTION
from .sculpt.run import DESCRIPTION as _SCULPT_RUN_DESCRIPTION
from .sculpt.topology import DESCRIPTION as _SCULPT_TOPOLOGY_DESCRIPTION
from .sculpt.transfer import DESCRIPTION as _SCULPT_TRANSFER_DESCRIPTION


_CONTACT_SHEET_DESCRIPTION = (
    "Render N objects under one camera lens, light rig, material mode, resolution, and sample count, "
    "and compose one labeled grid PNG. Omitted views are front, three_quarter, and side, one row per item. "
    "A sheet with more than one view labels each cell with the view name, then the item. "
    "Labels are drawn with an in-repo numpy bitmap font under each cell. "
    "annotate scale_bar draws a solid scale bar of a known world width (scale_bar_m) below the grid, outside the cells, "
    "and returns scale_m_per_px; bar length in px is round(scale_bar_m / scale_m_per_px). "
    "framing.scale common (default) gives every cell the largest camera distance any item needs, so size differences show; "
    "fit_each frames each item alone. Cells are rendered through blinder_render_view. "
    "The scene is not edited: committed is false, no undo step is pushed, no object moves. "
    "The only file written is output.path (paths.sheet). dry_run writes nothing and returns the layout and setup. "
    "Layout rectangles are [x, y, w, h] from the top left. Label strips are always reserved. "
    "Turntables, heatmap shading, gif and webm are later and return INVALID_PARAM."
)


@dataclass(frozen=True)
class Operation:
    method: str
    description: str
    properties: dict[str, Any]
    required: tuple[str, ...]
    read_only: bool = False

    def invoke(self, arguments, worker):
        validate_instance(arguments, {
            "type": "object",
            "properties": self.properties,
            "additionalProperties": False,
            "required": self.required,
        })
        module, function = self.method.split(".")
        if module == "providers":
            report = getattr(worker.providers, function)(**arguments)
            if function == "status":
                report = _import_direct3d_meshes(report)
                report = _import_gnm_predictions(report)
                report = _import_actionmesh_meshes(report)
            return report
        target = import_module("." + module, __package__)
        if (
            (module == "sculpt" and function in ("run", "job", "recipe"))
            or (module == "meshtools" and function in ("repair", "retopo"))
            or (module == "sweep" and function == "run")
            or (module == "gnm" and function == "fit")
        ):
            return getattr(target, function)(worker, **arguments)
        return getattr(target, function)(**arguments)


def _import_direct3d_meshes(report):
    """Import a finished Direct3D mesh once, when the request asked for it.

    The provider process only writes files. This runs on the status call, which
    is the same thread as the other scene tools. A second status call reads
    scene_import.json and does not import again.
    """
    if not isinstance(report, dict) or report.get("state") != "completed":
        return report
    directory = report.get("directory")
    if not isinstance(directory, str) or not directory:
        return report
    root = Path(directory)
    request_path = root / "request.json"
    if not request_path.is_file():
        return report
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return report
    if not isinstance(request, dict) or request.get("provider") != "direct3d_v3":
        return report
    parameters = request.get("parameters") if isinstance(request.get("parameters"), dict) else {}
    if parameters.get("import_mesh") is not True:
        return report
    marker = root / "scene_import.json"
    if marker.is_file():
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            saved = None
        if isinstance(saved, dict) and isinstance(saved.get("objects"), list):
            report["imported_objects"] = saved["objects"]
            return report
    result = report.get("result") if isinstance(report.get("result"), dict) else {}
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    paths = metadata.get("output_paths")
    if not isinstance(paths, list) or not paths:
        paths = []
        for item in result.get("artifacts") or []:
            if isinstance(item, dict) and isinstance(item.get("absolute_path"), str):
                paths.append(item["absolute_path"])
    if not paths or not all(isinstance(path, str) and path for path in paths):
        return report
    from .api import import_asset

    names = []
    for path in paths:
        for obj in import_asset(path, generator="direct3d"):
            names.append(obj.name)
    temporary = marker.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"objects": names}), encoding="utf-8")
    temporary.replace(marker)
    report["imported_objects"] = names
    return report


def _import_gnm_predictions(report):
    """Import a finished GNM fit once, when the request asked for a scene head.

    The provider writes gnm_params.npz. The first completed status builds the
    head on this thread. A later status reads scene_import.json and does not
    build again. Missing shape weights leave the marker unwritten so a later
    status can import after the archive is installed.
    """
    if not isinstance(report, dict) or report.get("state") != "completed":
        return report
    directory = report.get("directory")
    if not isinstance(directory, str) or not directory:
        return report
    root = Path(directory)
    request_path = root / "request.json"
    if not request_path.is_file():
        return report
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return report
    if not isinstance(request, dict) or request.get("provider") != "gnm_predict":
        return report
    parameters = request.get("parameters") if isinstance(request.get("parameters"), dict) else {}
    if parameters.get("import_to_scene", True) is not True:
        return report
    marker = root / "scene_import.json"
    if marker.is_file():
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            saved = None
        if isinstance(saved, dict) and isinstance(saved.get("objects"), list):
            report["imported_objects"] = saved["objects"]
            return report
    from .gnm.ingest import import_prediction
    from .gnm.registry import MissingWeights

    try:
        imported = import_prediction(root, parameters)
    except MissingWeights as exc:
        report["import_error"] = str(exc)
        return report
    temporary = marker.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(imported), encoding="utf-8")
    temporary.replace(marker)
    report["imported_objects"] = imported["objects"]
    report["imported_cameras"] = imported.get("cameras", [])
    return report


def _import_actionmesh_meshes(report):
    """Import a finished ActionMeshV2 mesh once, when the request asked for it.

    The provider writes mesh files and does not touch the scene. The first
    completed status imports GLB, USD, OBJ, or a frame sequence. A later
    status reads scene_import.json and does not import again.
    """
    if not isinstance(report, dict) or report.get("state") != "completed":
        return report
    directory = report.get("directory")
    if not isinstance(directory, str) or not directory:
        return report
    root = Path(directory)
    request_path = root / "request.json"
    if not request_path.is_file():
        return report
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return report
    if not isinstance(request, dict):
        return report
    result = report.get("result") if isinstance(report.get("result"), dict) else {}
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    if request.get("provider") != "actionmesh_v2" and metadata.get("adapter") != "actionmesh_v2":
        return report
    parameters = request.get("parameters") if isinstance(request.get("parameters"), dict) else {}
    if parameters.get("import_mesh", True) is not True:
        return report
    marker = root / "scene_import.json"
    if marker.is_file():
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            saved = None
        if isinstance(saved, dict) and isinstance(saved.get("objects"), list):
            report["imported_objects"] = saved["objects"]
            return report
    paths = []
    for item in result.get("artifacts") or []:
        if not isinstance(item, dict) or item.get("type") != "mesh":
            continue
        absolute = item.get("absolute_path")
        relative = item.get("path")
        if isinstance(absolute, str) and absolute:
            paths.append(absolute)
        elif isinstance(relative, str) and relative:
            paths.append(str(root / relative))
    if not paths:
        return report
    preferred = parameters.get("output_format", "glb")
    chosen = _actionmesh_import_paths(paths, preferred if isinstance(preferred, str) else "glb")
    from .api import import_asset

    names = []
    for path in chosen:
        for obj in import_asset(path):
            names.append(obj.name)
    temporary = marker.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"objects": names}), encoding="utf-8")
    temporary.replace(marker)
    report["imported_objects"] = names
    return report


def _actionmesh_import_paths(paths, preferred):
    """Prefer one animated asset. Fall back to a frame sequence."""
    named = []
    for path in paths:
        name = Path(path).name.lower()
        if name.startswith("animated.") and Path(path).suffix.lower() in {".glb", ".gltf", ".usd", ".usda", ".usdc", ".usdz", ".obj"}:
            named.append(path)
    if preferred == "usd":
        usd = [path for path in named if Path(path).suffix.lower() in {".usd", ".usda", ".usdc", ".usdz"}]
        if usd:
            return usd[:1]
    glb = [path for path in named if Path(path).suffix.lower() in {".glb", ".gltf"}]
    if glb:
        return glb[:1]
    if named:
        return named[:1]
    frames = [
        path for path in paths
        if Path(path).suffix.lower() in {".glb", ".gltf", ".usd", ".usda", ".usdc", ".usdz", ".obj"}
    ]
    return frames


_STRING = {"type": "string", "minLength": 1}
_BOOL = {"type": "boolean"}
_UNIT = {"type": "number", "minimum": 0, "maximum": 1}
_NUMBER = {"type": "number"}
_MAP_OR_SCALAR = {"anyOf": [_UNIT, _STRING]}
_INT = {"type": "integer"}
_NAMES = {"type": "array", "items": _STRING, "minItems": 1}
_CONTROL = {"target": _STRING, "bone": _STRING, "name": _STRING, "subtarget": _STRING, "influence": _UNIT}
_BAKE = {"frame_start": _INT, "frame_end": _INT, "step": {"type": "integer", "minimum": 1},
         "interpolation": _STRING}


def _vector(n):
    return {"type": "array", "items": {"type": "number"}, "minItems": n, "maxItems": n}


_INDEX = {**_INT, "minimum": 0}
_USD_SHAPE = {
    "type": "object", "required": ["name", "offsets"], "additionalProperties": False,
    "properties": {
        "name": _STRING,
        "offsets": {"type": "array", "items": _vector(3), "minItems": 1, "maxItems": 1000000},
        "point_indices": {"type": "array", "items": _INDEX, "minItems": 1, "maxItems": 1000000},
    },
}
_GLTF_SURFACE = {
    "type": "object", "additionalProperties": False, "required": ["filepath", "node"],
    "properties": {"filepath": _STRING, "node": _INDEX, "primitive": _INDEX, "animation": _INDEX, "instance": _INDEX},
}
_CORNERS = {**_vector(3), "items": _INDEX}
_ANCHOR = {
    "version": {**_INT, "const": 1}, "object": _STRING, "id": {"type": ["string", "null"]},
    "scope": _STRING, "topology": _STRING, "face": _INDEX, "triangle": _INDEX,
    "vertices": _CORNERS, "loops": _CORNERS, "barycentric": {**_vector(3), "items": _UNIT},
}
_ANCHORS = {
    "type": "array", "minItems": 1, "maxItems": 256, "description": "Copy each hit.anchor unchanged.",
    "items": {"type": "object", "additionalProperties": False, "properties": _ANCHOR, "required": list(_ANCHOR)},
}
_SAMPLE_FRAME = {**_NUMBER, "minimum": -1048574, "maximum": 1048574}
_FRAMES = {"type": "array", "minItems": 1, "maxItems": 512, "items": _SAMPLE_FRAME}


_OBSTRUCTION_VIEW = {
    "anyOf": [
        _STRING,
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "name": _STRING,
                "view": _STRING,
                "azimuth_deg": _NUMBER,
                "elevation_deg": _NUMBER,
                "distance": {"type": "number", "exclusiveMinimum": 0},
                "look_at": _vector(3),
                "location": _vector(3),
                "rotation_euler": _vector(3),
                "camera": _STRING,
                "lens": {"type": "number", "exclusiveMinimum": 0},
            },
        },
    ],
}
_RENDER_MODE = {
    "type": "string",
    "enum": list(RENDER_MODES),
    "description": mode_catalog_sentence(),
}
_ATTRIBUTE_PROPS = {
    "attribute": {
        "type": "string",
        "description": (
            "Mesh attribute name. Required when mode is 'attribute'. "
            "FLOAT_COLOR and BYTE_COLOR are shown as stored. "
            "FLOAT, INT, INT8, and BOOLEAN are mapped through attribute_range and attribute_palette. "
            "Point, corner, and face domains are read by the Attribute shader node."
        ),
    },
    "attribute_range": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2,
        "description": (
            "Scalar map range [min, max]. Default is the attribute's own min and max "
            "over the rendered meshes. Only valid when mode is 'attribute'."
        ),
    },
    "attribute_palette": {
        "type": "string",
        "enum": ["gray", "turbo", "diverging"],
        "description": (
            "Scalar palette: 'gray' (default, black to white), 'turbo' "
            "(fixed blue-cyan-green-yellow-red stops), or 'diverging' (blue-white-red). "
            "Only valid when mode is 'attribute'."
        ),
    },
}
_SCAN_VIEW = {
    "type": "object", "additionalProperties": False, "required": ["image", "direction"],
    "properties": {"image": _STRING, "direction": _vector(3),
                   "intensity": {"type": "number", "minimum": .01, "maximum": 100, "default": 1}},
}
_SPECULAR_VIEW = {**_SCAN_VIEW, "properties": {**_SCAN_VIEW["properties"], "diffuse_image": _STRING}}
_VIEW = {
    "type": "object", "required": ["mask", "projection"], "additionalProperties": False,
    "properties": {
        "mask": _STRING,
        "projection": {"type": "array", "items": _vector(4), "minItems": 3, "maxItems": 3},
    },
}
_INTRINSICS = {
    "type": "object", "required": ["fx", "fy", "cx", "cy"], "additionalProperties": False,
    "properties": {key: _NUMBER for key in ("fx", "fy", "cx", "cy", "skew")},
}
_DISTORTION = {
    "type": "object", "additionalProperties": False,
    "required": ["k1", "k2", "p1", "p2", "k3"],
    "description": "Brown-Conrady coefficients in normalized camera units. Not estimated.",
    "properties": {key: _NUMBER for key in ("k1", "k2", "p1", "p2", "k3")},
}
_BOARD_VIEW = {
    "type": "object", "additionalProperties": False, "required": ["name", "board_xy", "pixels"],
    "properties": {"name": _STRING, **{k: {"type": "array", "items": _vector(2),
                                           "minItems": 6, "maxItems": 512}
                                    for k in ("board_xy", "pixels")}},
}
_BUDGETS = {
    "type": "object", "additionalProperties": False,
    "description": "Inclusive glTF limits. Draws and texture residency are estimates, not device measurements.",
    "properties": {key: {"type": "integer", "minimum": 0} for key in (
        "max_triangles", "max_visible_triangles", "max_draws", "max_instances", "max_mesh_nodes",
        "max_joints", "max_joints_per_skin", "max_influences", "max_resident_bytes", "max_encoded_bytes",
        "max_textures", "max_file_bytes",
    )},
}
_BASIS_TARGET = {
    "type": "string", "enum": list(realtime.BASIS_TARGETS),
    "description": "Engine transcode format for estimating KHR_texture_basisu memory over stored mip levels. "
                   "Omit to leave Basis residency unknown. Does not change texture encoding.",
}
_DELIVERY = {
    "profile": {**_STRING, "description": "Profile returned by blinder_introspect kind=profiles."},
    "budgets": _BUDGETS,
    "basis_target": _BASIS_TARGET,
    "key_reduction": {
        "type": "object", "additionalProperties": False,
        "description": "gltf_game named clips only. Reduce LINEAR keys within local per-channel error limits "
                       "at original sample times (defaults zero). Translation uses Euclidean distance, scale and "
                       "morph weights use maximum absolute component error. Keep endpoints, STEP changes and "
                       "protected scene frames. Recheck contacts and deformation in your player.",
        "properties": {
            "translation_m": {"type": "number", "minimum": 0},
            "rotation_degrees": {"type": "number", "minimum": 0, "maximum": 180},
            "scale": {"type": "number", "minimum": 0}, "weights": {"type": "number", "minimum": 0},
            "protected_frames": {"type": "array", "items": _INT},
        },
    },
    "style_bakes": {
        "type": "object",
        "description": "gltf_game only: map opaque untextured material names to style documents and "
                       "mesh-local glTF Y-up directions toward the light. Freeze base-pose diffuse bands "
                       "in an unlit ramp. No dynamic relighting, rim, spark, outline or grain in the GLB.",
        "additionalProperties": {
            "type": "object", "additionalProperties": False, "required": ["style_path", "light_local"],
            "properties": {"style_path": _STRING, "light_local": _vector(3), "godot_material": {
                "type": "boolean", "description": "Also package the dynamic Godot 4 shader, ramp and material. "
                                                 "Bind the reported godot_path by material name in the engine.",
            }, "outline": {
                "type": "object", "additionalProperties": False, "required": ["width_px", "color"],
                "description": "Godot only. Extrude back faces in screen pixels. Use closed, smooth geometry. "
                               "One additional draw per styled surface, not included in GLB budgets.",
                "properties": {"width_px": {"type": "number", "minimum": .25, "maximum": 8},
                               "color": {**_vector(3), "items": _UNIT, "description": "sRGB outline color"}},
            }},
        },
    },
    "usd_checks": {
        "type": "object", "additionalProperties": False,
        "description": "USD only. Pass {} to require OpenUSD validation before publication. "
                       "strict blocks warnings too. List required registry names for reproducibility.",
        "properties": {"strict": _BOOL, "required_validators": _NAMES},
    },
    "transmission_fallback": {
        "type": "object", "additionalProperties": _UNIT,
        "description": "gltf_game: map selected thin glass material names to alpha opacity, e.g. "
                       "{\"Glass\":0.1}. For loaders ignoring KHR_materials_transmission. Loses refraction. "
                       "Only unmasked constant transmission without base color texture or volume. No rigid batching.",
    },
    "batch_rigid": {
        "type": "boolean",
        "description": "gltf_game: combine rigid parts sharing materials and vertex layout into a single skin. "
                       "Rigid nodes become joints; sacrifices per-part visibility and culling. Meshes with "
                       "morph targets or existing skins stay separate. No bone-parented parts, alpha-blended "
                       "rigid parts or mirrored bind poses.",
    },
    "clips": {
        "type": "array", "minItems": 1,
        "description": "gltf_game only: bake synchronized scene motion into named clips, inclusive scene frames. "
                       "Each take starts at zero seconds. Requires dense, uncompressed transform or morph samples.",
        "items": {"type": "object", "additionalProperties": False,
                  "required": ["name", "frame_start", "frame_end"],
                  "properties": {"name": _STRING, "frame_start": _INT, "frame_end": _INT}},
    },
    "targets": {"type": "array", "items": _STRING, "minItems": 1},
    "required": {
        "type": "array",
        "items": {"type": "string", "enum": ["animation", "cameras", "lights", "morphs"]},
        "description": "Feature presence checks, not a guarantee of identical appearance or playback.",
    },
    "options": {
        "type": "object",
        "properties": {k: _BOOL for k in (
            "export_cameras", "export_lights", "export_animation", "export_animations",
            "export_morph", "export_shapekeys", "export_anim_slide_to_zero", "export_armature_object_remove",
        )},
        "additionalProperties": False,
        "description": "Use export_animation for USD, export_animations for glTF.",
    },
}

_SCULPT_RENDERS = {
    "type": "array",
    "items": {"type": "object"},
    "description": (
        "Optional verification renders. Each item is {mode, path, w, h} "
        "and may set camera, attribute_palette (gray, turbo, or diverging; default gray), "
        "and attribute_range ([min, max]; metres for displacement, default [0, 1] for a mask). "
        "mode heatmap_disp renders displacement length in metres through render mode attribute. "
        "mode mask:<name> renders the float mask .sculpt_mask_<name> through render mode attribute. "
        "An unknown mode is INVALID_PARAM and lists heatmap_disp and mask:<name>. "
        "When renders is omitted, the result has no renders key."
    ),
}

TOOLS = {
    "blinder_derive_pose_lod": Operation(
        "pose_lod.derive",
        "Derive a new sibling .blinder.json from the exact loaded skinned mesh recipe. Supply 1–10 "
        "representative pose frames. Retain original skin rows, chart seams and material boundaries. "
        "Use protect_materials to lock contact geometry. No morphs or additional modifiers. Check "
        "target_met; the requested per-material triangle ratio is not guaranteed.",
        {"filepath": _STRING, "output": _STRING, "target": _STRING, "protect_materials": _NAMES,
         "frames": {"type": "array", "items": _INT, "minItems": 1, "maxItems": 10},
         "max_deviation": {"type": "number", "exclusiveMinimum": 0,
                           "description": "Optional local-unit distance at vertices and face centers, both "
                                          "directions, on the supplied frames. Retries with additional locks."},
         "ratio": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1, "default": .5},
         "error_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": .02}},
        ("filepath", "output", "target", "frames"),
    ),
    "blinder_derive_rigid_lod": Operation(
        "rigid_lod.derive",
        "Derive a new sibling .blinder.json from the exact loaded rigid assembly. Each part supplies its "
        "triangle ratio, attribute error limit and optional protected vertex indices. Materials under "
        "small_material_triangles stay locked. Morph deltas are remapped sparsely; object animation is "
        "copied unchanged. Face groups, sharp edges, authored UVs and used material slots are kept, or "
        "the write is refused. Skins are not rewritten. Check target_met per part; fewer triangles can "
        "still miss the requested ratio.",
        {"filepath": _STRING, "output": _STRING,
         "frames": {"type": "array", "items": _INT, "minItems": 1, "maxItems": 10},
         "parts": {"type": "array", "minItems": 1, "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "ratio", "error_limit"],
             "properties": {
                 "name": _STRING,
                 "ratio": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1},
                 "error_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                 "max_deviation": {"type": "number", "exclusiveMinimum": 0,
                                   "description": "Optional local-unit distance limit sampled at vertices and "
                                                  "triangle centers in both directions on the supplied frames."},
                 "protect": {"type": "array", "items": {"type": "integer", "minimum": 0},
                             "description": "Vertex indices that must survive."},
             },
         }},
         "small_material_triangles": {
             "type": "integer", "minimum": 0, "default": 24,
             "description": "Lock every vertex of a material with fewer triangles than this. Zero disables it.",
         }},
        ("filepath", "output", "frames", "parts"),
    ),
    "blinder_analyze_realtime": Operation(
        "realtime.analyze",
        "Inspect a written glTF or GLB for topology, instancing, skin, draw and texture costs. "
        "Report unknown metrics and budget violations. This does not measure actual frame time.",
        {"filepath": _STRING, "scene": _INT, "budgets": _BUDGETS, "generate_mips": _BOOL,
         "basis_target": _BASIS_TARGET},
        ("filepath",), read_only=True,
    ),
    "blinder_create_stage": Operation(
        "usd_author.create_stage",
        "Create a new native USDA or USDC file directly from ordered prims. No live scene changes. "
        "Reference and Payload compose a local asset_path (relative to output), optionally targeting "
        "target_prim and overriding matching custom attributes. Scale multiplies the destination/source "
        "time-code rate ratio; offset is added last. time_codes_per_second defaults to fps. "
        "On Mesh, Points and BasisCurves add ordered point_samples to default points for fixed-count "
        "deformation with sampled extents. For Cube, Sphere, Cone, Plane, Cylinder, Capsule, Cylinder_1 "
        "and Capsule_1, set positive dimensions in stage units. Optional dimension_samples supply time "
        "and all dimensions at each key. Axis is fixed. CylinderLight, DomeLight and DomeLight_1 extend "
        "UsdLux lighting; Class prims with inherits and specializes compose LIVRPS overrides. "
        "Omit explicit normals on a deforming mesh. "
        "Mesh face subsets use the materialBind family as partition or nonOverlapping and stay "
        "unbound until a finish targets those subset paths. "
        "Define parents before children. Use indexed mesh primvars for UVs, typed custom attributes "
        "for game data, and ordered xform_ops with samples in stage time codes. BasisCurves default to "
        "linear; cubic requires a basis (bezier, bspline or catmullRom). Set widths_interpolation for "
        "varying widths at segment boundaries. Use pinned wrap for bspline or catmullRom to reach both ends.",
        usd_author.PROPERTIES, usd_author.REQUIRED,
    ),
    "blinder_build_usd_clips": Operation(
        "usd_clips.build",
        "Split a self-contained animated USD layer with one default root prim into a new portable "
        "directory. Open stage.usda; keep its topology, manifest and USDC segments together. "
        "Each segment spans samples_per_clip distinct source time intervals, plus bracketing keys. "
        "Single keys and defaults stay in topology. No resampling, flattening or live scene changes.",
        {"filepath": _STRING, "output_dir": _STRING,
         "samples_per_clip": {"type": "integer", "minimum": 1, "default": 24}},
        ("filepath", "output_dir"),
    ),
    "blinder_bind_usd_skin": Operation(
        "usd_bind.bind_skin",
        "Add a Skeleton under an existing unrigged Xform, promoting that parent to SkelRoot in a new "
        "stronger layer. Supply parent-first joint paths, local rest TRS in stage units, and static mesh "
        "bindings beneath the root. Use one rigid_joint, weights in point order, or sparse weight_locks "
        "on every island for harmonic interpolation over edges (max_influences defaults to 4). "
        "Use 1-8 distinct influences per row summing to one. Optional blend_shapes use mesh-local offsets in point "
        "order or sparse increasing point_indices. Bind space is computed from mesh transforms. "
        "Use blinder_edit_usd_motion with new_takes to animate.",
        {"filepath": _STRING, "output_layer": _STRING, "skeleton_path": _STRING,
         "joints": {"type": "array", "minItems": 1, "maxItems": 4096, "items": {
             "type": "object", "additionalProperties": False, "required": ["joint", "translation"],
             "properties": {"joint": _STRING, "translation": _vector(3), "rotation_xyzw": _vector(4),
                            "scale": _vector(3)}}},
         "bindings": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
             "type": "object", "additionalProperties": False, "required": ["mesh_path"],
             "properties": {"mesh_path": _STRING, "rigid_joint": _STRING,
                            "max_influences": {**_INT, "minimum": 1, "maximum": 8},
                            "weight_locks": {"type": "array", "minItems": 1, "items": {
                                "type": "object", "additionalProperties": False, "required": ["vertices", "weights"],
                                "properties": {"vertices": {"type": "array", "items": _INDEX, "minItems": 1},
                                               "weights": {"type": "object", "additionalProperties": _UNIT}}}},
                            "blend_shapes": {"type": "array", "minItems": 1, "maxItems": 256, "items": _USD_SHAPE},
                            "weights": {"type": "array", "minItems": 1, "maxItems": 1000000, "items": {
                                "type": "array", "minItems": 1, "maxItems": 8, "items": {
                                    "type": "object", "additionalProperties": False,
                                    "required": ["joint", "weight"],
                                    "properties": {"joint": _STRING, "weight": _UNIT}}}}}}}},
        ("filepath", "output_layer", "skeleton_path", "joints", "bindings"),
    ),
    "blinder_sample_usd_motion": Operation(
        "usd_motion.sample_motion",
        "Read local joint translation (stage units), rotation_xyzw, scale and expression weight arrays "
        "in requested token order at stage time_codes. Omit both selectors for all animation channels. "
        "At most 16384 channel-time pairs. For posed world points use blinder_sample_usd_vertices.",
        {"filepath": _STRING, "animation_path": _STRING, "joints": _NAMES, "blend_shapes": _NAMES,
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "animation_path", "time_codes"), read_only=True,
    ),
    "blinder_edit_usd_motion": Operation(
        "usd_motion.edit_motion",
        "Patch named SkelAnimation keys into a new stronger USD layer. Supply an animation prim path, "
        "stage time code and either an exact joint token with local translation (stage units), unit "
        "rotation_xyzw or scale, or a blend_shape token and weight. Values replace, not offset. "
        "Rewrites the composed samples of touched array properties, including value clips, preserving "
        "other channels and original knots. Use new_takes to bind a new action directly below each selected "
        "skeleton, initialized from rest transforms and zero blend weights. Optional time_range changes "
        "the stage playback range for new takes. Optional bounds replaces each named SkelRoot extent "
        "with a local union of mesh poses at default, keys and substeps across the playback range. "
        "max_step is in time codes (default 0.5), padding in stage units. Not a continuous bound.",
        {"filepath": _STRING, "output_layer": _STRING, "time_range": _vector(2),
         "bounds": {"type": "object", "additionalProperties": False, "required": ["root_paths"],
                    "properties": {"root_paths": {"type": "array", "minItems": 1, "maxItems": 64,
                                                  "items": _STRING},
                                   "max_step": {**_NUMBER, "exclusiveMinimum": 0},
                                   "padding": {**_NUMBER, "minimum": 0}}},
         "new_takes": {"type": "array", "minItems": 1, "maxItems": 64, "items": {
             "type": "object", "additionalProperties": False, "required": ["animation_path", "skeleton_path"],
             "properties": {"animation_path": _STRING, "skeleton_path": _STRING}}},
         "edits": {"type": "array", "minItems": 1, "maxItems": 4096, "items": {
             "type": "object", "additionalProperties": False, "required": ["animation_path", "time"],
             "properties": {"animation_path": _STRING, "time": _NUMBER, "joint": _STRING,
                            "translation": _vector(3), "rotation_xyzw": _vector(4), "scale": _vector(3),
                            "blend_shape": _STRING, "weight": _NUMBER},
         }}},
        ("filepath", "output_layer", "edits"),
    ),
    "blinder_package_usdz": Operation(
        "usd_package.package_usdz",
        "Pack an existing local USD, USDA or USDC stage, its layers, value clips and textures into "
        "asset.usdz in a new output directory without flattening. Supply project_root if inputs "
        "extend beyond the root layer's directory. Use trusted files: OpenUSD resolves dependencies "
        "before the inclusion check. Runs the installed validators. Omit profile for a generic USDZ. "
        "Set profile to realitykit to also enforce Apple RealityKit, Quick Look, and visionOS checks.",
        {
            "filepath": _STRING, "output_dir": _STRING, "project_root": _STRING,
            "profile": {
                **_STRING,
                "description": "Optional USDZ delivery profile. realitykit, apple, quicklook, visionos, or usd_arkit "
                               "runs Apple RealityKit checks after packaging. Omit for the generic USDZ package.",
            },
            "limits": {
                "type": "object", "additionalProperties": False,
                "description": "Optional tighter RealityKit budgets. Requires profile.",
                "properties": {
                    "max_texture_resolution": {"type": "integer", "minimum": 0},
                    "max_textures": {"type": "integer", "minimum": 0},
                    "max_texture_memory_bytes": {"type": "integer", "minimum": 0},
                    "max_joints": {"type": "integer", "minimum": 0},
                    "max_influences": {"type": "integer", "minimum": 0},
                    "max_blendshapes": {"type": "integer", "minimum": 0},
                },
            },
            "strict": {
                "type": "boolean", "default": True,
                "description": "When a RealityKit profile is set, fail packaging if any profile check fails.",
            },
        },
        ("filepath", "output_dir"),
    ),
    "blinder_compile_usd_morph": Operation(
        "usd_morph.compile_morph",
        "Convert one smooth USD mesh point cache (including USDZ value clips) to a new self-contained "
        "animated GLB. Fixed triangles/quads, static transforms, optional st and six-map Preview Surface. "
        "Bound position and smooth normal errors at keys and interval midpoints in Y-up metres. "
        "Keep scalar game: attributes as node extras. No authored normals, skinning or material subsets. "
        "Omitting displacement requires approval. Set max_targets to the player's limit. "
        "Check max_active_targets and weight_range; playback may require negative weights or weights above one.",
        {"filepath": _STRING, "prim_path": _STRING, "output_path": _STRING,
         "max_targets": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
         "max_error_m": {"type": "number", "exclusiveMinimum": 0, "default": .0005},
         "max_normal_degrees": {"type": "number", "exclusiveMinimum": 0, "maximum": 180, "default": 3},
         "allow_displacement_loss": _BOOL, "budgets": _BUDGETS},
        ("filepath", "prim_path", "output_path"),
    ),
    "blinder_validate_stage": Operation(
        "stage_validation.validate_stage",
        "Run the installed OpenUSD validators on a USD/USDA/USDC/USDZ stage with payloads and current "
        "variants. Return issue IDs, paths, counts and the exact checks run. Unavailable or missing "
        "required validators fail the check. strict also fails warnings. Not a playback check.",
        {"filepath": _STRING, "required_validators": _NAMES, "strict": _BOOL,
         "max_issues": {"type": "integer", "minimum": 0, "maximum": 500}},
        ("filepath",), read_only=True,
    ),
    "blinder_bind_usd_finish": Operation(
        "usd_finish.bind",
        "Bind a new UsdPreviewSurface to mesh prims or materialBind face subsets in a new stronger "
        "layer, without flattening. Subset targets must already exist and pass family validation. "
        "Pass the pbr object from generate_surface. Texture paths become relative, not copied. "
        "Height is centered at 0.5. Convert pbr.height_scale from metres using metersPerUnit, or "
        "override with height_scale in stage units (including zero). Defaults to zero if neither "
        "is supplied. Use OpenGL normals.",
        {"filepath": _STRING, "output_layer": _STRING, "material_path": _STRING, "targets": _NAMES,
         "uv": _STRING, "height_scale": {"type": "number", "minimum": 0},
         "pbr": {"type": "object", "additionalProperties": False, "properties": {
             "base_color": {"type": "array", "items": _UNIT, "minItems": 4, "maxItems": 4},
             "metallic": _UNIT, "roughness": _UNIT, "clearcoat": _UNIT, "clearcoatRoughness": _UNIT,
             "ior": {"type": "number", "minimum": 1},
             "normal_convention": {"type": "string", "const": "OPENGL"},
             "height_scale": {"type": "number", "minimum": 0},
             **{k + "_image": _STRING for k in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
         }}},
        ("filepath", "output_layer", "targets", "material_path", "pbr"),
    ),
    "blinder_inspect_stage": Operation(
        "stage_edits.inspect_stage",
        "Inspect a composed USD layer stack, prims, variants, relationships, samples and transforms "
        "without converting or flattening it. Reference and payload arcs report authored layer_offset "
        "and composed time_to_stage (stage time = target time * scale + offset). "
        "Narrow by absolute prim_path and limit returned arrays.",
        {"filepath": _STRING, "prim_path": _STRING, "max_prims": _INT, "time_code": _NUMBER,
         "include_composition": _BOOL, "include_attributes": _BOOL, "include_relationships": _BOOL,
         "include_variants": _BOOL, "include_xform": _BOOL, "include_metadata": _BOOL,
         "max_samples": _INT, "max_array_items": _INT},
        ("filepath",), read_only=True,
    ),
    "blinder_sample_usd_attributes": Operation(
        "stage_edits.sample_attributes",
        "Seek specific USD attributes at stage time codes without enumerating the timeline. "
        "Pass absolute property paths, e.g. /Shot/Spray.points. Returns values, their resolution "
        "sources and newly used clip layers, which can include the declaration manifest. "
        "Limit paths × times to 2048 and paths × times × max_array_items to 32768. "
        "Use validate_stage separately to check all dependencies.",
        {"filepath": _STRING,
         "paths": {**_NAMES, "maxItems": 128},
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 128},
         "max_array_items": {"type": "integer", "minimum": 0, "maximum": 256, "default": 8}},
        ("filepath", "paths", "time_codes"), read_only=True,
    ),
    "blinder_sample_usd_curve": Operation(
        "usd_curve.sample",
        "Evaluate one strand of a composed BasisCurves prim in stage world coordinates. "
        "Use normalized parameters in [0,1] with equal intervals per segment, not arc length. "
        "Returns points, unit tangents (zero for stationary points) and optional local widths. "
        "Supports linear, cubic Bezier, B-spline and Catmull-Rom, periodic or nonperiodic, "
        "plus pinned B-spline and Catmull-Rom. "
        "Omit time_code for default values.",
        {"filepath": _STRING, "prim_path": _STRING,
         "curve_index": {"type": "integer", "minimum": 0, "default": 0}, "time_code": _NUMBER,
         "parameters": {"type": "array", "minItems": 1, "maxItems": 1024, "items": _UNIT}},
        ("filepath", "prim_path", "parameters"), read_only=True,
    ),
    "blinder_override_stage": Operation(
        "stage_edits.apply_sparse_overrides",
        "Author sparse overrides in a NEW USD layer that sublayers the source. A stronger attribute "
        "default masks weaker time samples. Set refresh_shape_extent on analytic shape edits to update "
        "local bounds at all composed dimension keys. Use existing prim paths. Edits never flatten the stage.",
        {"filepath": _STRING, "output_layer": _STRING, "relative_paths": _BOOL,
         "edits": {"type": "array", "minItems": 1, "items": {
             "type": "object", "required": ["prim_path"], "additionalProperties": False,
             "properties": {
                 "prim_path": _STRING, "metadata": {"type": "object"}, "xform": {"type": "object"},
                 "refresh_shape_extent": _BOOL,
                 "variant_selections": {"type": "object", "additionalProperties": _STRING},
                 "attributes": {"type": "array", "items": {
                     "type": "object", "required": ["name"],
                     "properties": {"name": _STRING, "type": _STRING, "value": {}, "custom": _BOOL,
                                    "variability": _STRING, "time_samples": {"type": "array"}},
                 }},
                 "relationships": {"type": "array", "items": {
                     "type": "object", "required": ["name", "targets"],
                     "properties": {"name": _STRING, "targets": {"type": "array", "items": _STRING},
                                    "mode": {"type": "string", "enum": ["prepend", "append", "set", "remove"]}},
                 }},
                 "domain": {"type": "object"},
             },
         }}}, ("filepath", "output_layer", "edits"),
    ),
    "blinder_generate_style": Operation(
        "stylize.generate_style",
        "Create a reusable Godot 4 shader, material and cel ramp plus an unlit glTF swatch. Choose a "
        "palette (anime, gouache, oil, watercolor, ink_wash, fresco, moss, sunset) or 2–8 shadow-to-light "
        "sRGB triples in [0,1]. Use the style document in blinder_derive_gltf for a flat-color fallback.",
        {"output_dir": _STRING, "profile": {"type": "string", "enum": ["cel", "toon", "painterly", "ink"]},
         "name": _STRING, "palette": {"anyOf": [_STRING, {"type": "array", "items": _vector(3),
                                                          "minItems": 2, "maxItems": 8}]},
         "bands": _INT, "rim": _UNIT, "rim_power": _NUMBER, "highlight": _UNIT, "highlight_size": _UNIT,
         "wrap": _UNIT, "painterly": _UNIT, "roughness": _UNIT, "seed": _INT, "size": _INT,
         "albedo": _vector(3), "rim_color": _vector(3), "highlight_color": _vector(3)}, ("output_dir",),
    ),
    "blinder_project_silhouette": Operation(
        "reconstruct.project_silhouette",
        "Rasterize live targets, gltf_path (TRIANGLES; include gltf_animation index and gltf_seconds "
        "for animated transforms, morphs and skinning), or usd_path (visible default/render polygon "
        "meshes, optional usd_time_code, otherwise USD default values) to a new silhouette PNG at [width,height]. "
        "File geometry is converted to Z-up metres without import, up to 4M triangles including instances. "
        "USD supports point animation, UsdSkel and PointInstancer copies with local prototypes. "
        "Tessellate subdivisions first. "
        "Use the same 3x4 projection "
        "convention as visual_hull. Optional reference_path scores an unseen view without aligning it. "
        "All vertices must be in front of the camera. Ignores material transparency.",
        {"targets": _NAMES, "gltf_path": _STRING, "usd_path": _STRING, "usd_time_code": {"type": "number"},
         "gltf_animation": {"type": "integer", "minimum": 0}, "gltf_seconds": {"type": "number"},
         "projection": _VIEW["properties"]["projection"], "output": _STRING,
         "resolution": {"type": "array", "items": _INT, "minItems": 2, "maxItems": 2},
         "reference_path": _STRING}, ("projection", "resolution", "output"),
    ),
    "blinder_fit_cameras": Operation(
        "reference_fit.fit_calibrated_cameras",
        "Fit poses for known camera intrinsics (shared or per view) and at least six noncoplanar points. "
        "Returns OpenCV extrinsics and projection matrices ready for blinder_visual_hull.",
        {"intrinsics": _INTRINSICS, "views": {"type": "array", "minItems": 1, "items": {
            "type": "object", "required": ["points_2d", "points_3d"], "additionalProperties": False,
            "properties": {"name": _STRING, "intrinsics": _INTRINSICS,
                           "points_2d": {"type": "array", "items": _vector(2), "minItems": 6},
                           "points_3d": {"type": "array", "items": _vector(3), "minItems": 6}},
        }}}, ("views",), read_only=True,
    ),
    "blinder_compare_images": Operation(
        "reference_fit.compare_images",
        "Measure silhouette IoU, contour distances, landmark and regional errors. Coordinates are top-left "
        "pixels. By default fits uniform scale and translation; use fit=false for held-out measurements.",
        {"reference_path": _STRING, "candidate_path": _STRING, "mask": _STRING, "reference_mask": _STRING,
         "candidate_mask": _STRING, "fit": _BOOL, "overlay_dir": _STRING,
         "reference_envelope": {
             "type": "object", "required": ["inner", "outer"], "additionalProperties": False,
             "properties": {"inner": _STRING, "outer": _STRING},
             "description": "With fit=false, bound IoU for any foreground between inner and outer mask "
                            "PNGs, including the nominal reference. Conditional bounds, not confidence intervals."},
         "landmarks": {"type": "array", "items": {
             "type": "object", "required": ["reference", "candidate"],
             "properties": {"reference": _vector(2), "candidate": _vector(2)},
         }},
         "regions": {"type": "array", "items": {
             "type": "object", "required": ["name", "bbox"],
             "properties": {"name": _STRING, "bbox": _vector(4)},
         }}}, ("reference_path", "candidate_path"),
    ),
    "blinder_inspect_motion": Operation(
        "motion_qa.inspect_motion",
        "Check skinning, bind pose, deformation and world-space joint/socket targets. Supply frames as "
        "sample name to frame number; samples named bind or rest must match the bind pose.",
        {"armature": _STRING, "meshes": _NAMES, "frames": {"type": "object", "additionalProperties": _INT},
         "max_influences": _INT, "weight_epsilon": _NUMBER, "weight_sum_tolerance": _NUMBER,
         "discontinuity": _NUMBER, "max_vertex_step": _NUMBER, "max_dimension": _NUMBER,
         "bounds_min": _vector(3), "bounds_max": _vector(3), "bind_tolerance": _NUMBER,
         "rest_tolerance": _NUMBER, "target_tolerance": _NUMBER, "fail_on_warnings": _BOOL,
         "targets": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "frame", "position"],
             "properties": {"name": _STRING, "frame": {"type": ["string", "integer"]},
                            "kind": {"type": "string", "enum": ["joint", "joint_tail", "socket"]},
                            "position": _vector(3), "tolerance": _NUMBER},
         }}},
        ("armature", "frames"), read_only=True,
    ),
    "blinder_anim_synth": Operation(
        "anim_synth.synthesize",
        "Bake a procedural clip onto a biped, quadruped, or bird autorig. "
        "clip is idle, walk, run, trot, gallop, jump, sit, wave, turn_left, or turn_right. "
        "Cyclic clips repeat the first pose on the last frame.",
        {
            "armature": {**_STRING, "description": "Autorig armature name."},
            "clip": {
                "type": "string",
                "enum": ["idle", "walk", "run", "trot", "gallop", "jump", "sit", "wave", "turn_left", "turn_right"],
            },
            "speed": {"type": "number", "exclusiveMinimum": 0},
            "stride": {"type": "number", "exclusiveMinimum": 0},
            "weight": {"type": "number", "exclusiveMinimum": 0},
            "bounce": {"type": "number", "exclusiveMinimum": 0},
            "style": {"anyOf": [{"type": "string", "enum": ["subtle", "neutral", "broad"]}, {"type": "number", "exclusiveMinimum": 0}]},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "cycles": {"type": "integer", "minimum": 1},
            "in_place": _BOOL,
        },
        ("armature",),
    ),
    "blinder_spring_bones": Operation(
        "spring_bones.solve",
        "Bake damped spring motion onto tail, ear, cape, collar, or hair chains. "
        "stiffness, damping, gravity, drag, and inertia shape the swing. "
        "ground and capsules keep tips clear. loop runs a pre-roll so a cyclic clip meets itself.",
        {
            "armature": {**_STRING, "description": "Armature that owns the secondary chains."},
            "chains": {
                "type": "array",
                "items": {"type": "array", "items": _STRING, "minItems": 1},
                "minItems": 1,
                "description": "Ordered bone chains. Omitted chains are detected from bone names.",
            },
            "stiffness": {"type": "number", "exclusiveMinimum": 0},
            "damping": {"type": "number", "minimum": 0, "maximum": 1},
            "gravity": {"type": "number", "minimum": 0},
            "drag": {"type": "number", "minimum": 0},
            "inertia": {"type": "number", "exclusiveMinimum": 0},
            "loop": _BOOL,
            "ground": _NUMBER,
            "capsules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["start", "end", "radius"],
                    "properties": {
                        "start": _vector(3),
                        "end": _vector(3),
                        "radius": {"type": "number", "exclusiveMinimum": 0},
                    },
                },
            },
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "required": ["start", "end"],
                "properties": {"start": _INT, "end": _INT},
            },
            "radius": {"type": "number", "exclusiveMinimum": 0},
            "warmup_cycles": {"type": "integer", "minimum": 1},
        },
        ("armature",),
    ),
    "blinder_skin_polish": Operation(
        "skin_polish.polish",
        "Stress-test joint bends on a skinned mesh, smooth noisy weights near pinched joints, "
        "and bake volume-preserving corrective shapes keyed to the bend.",
        {
            "mesh": {**_STRING, "description": "Skinned mesh name."},
            "armature": {**_STRING, "description": "Armature the mesh is skinned to."},
            "joints": {"type": "array", "items": _STRING, "minItems": 1},
            "bend_deg": {"type": "number", "exclusiveMinimum": 0, "maximum": 150},
            "smooth_iterations": {"type": "integer", "minimum": 0},
            "smooth_factor": {"type": "number", "minimum": 0, "maximum": 1},
        },
        ("mesh", "armature"),
    ),
    "blinder_clip_pack": Operation(
        "clip_pack.build",
        "Stitch animation clips with quaternion cross-fades, optional root motion, "
        "foot-contact events, curve compression, and GLB plus USDZ export.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clips."},
            "output_dir": {**_STRING, "description": "Directory for the pack files."},
            "clips": {"type": "array", "items": _STRING, "minItems": 1},
            "root_motion": _BOOL,
            "blend_frames": {"type": "integer", "minimum": 1},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("armature", "output_dir"),
    ),
    "blinder_motion_generate": Operation(
        "motion_gen.generate",
        "Generate a text-to-motion clip, retarget it onto an autorig with foot locking, "
        "and score the result. provider mock is the offline fallback. "
        "http, hy-motion, momask, mdm, and motiongpt post to endpoint.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "prompt": {**_STRING, "description": "Motion description."},
            "provider": {**_STRING, "description": "mock, http, hy-motion, momask, mdm, or motiongpt."},
            "frames": {"type": "integer", "minimum": 2},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer"},
            "endpoint": _STRING,
            "foot_lock": _BOOL,
        },
        ("target", "prompt"),
    ),
    "blinder_video_motion": Operation(
        "video_motion.ingest",
        "Load a JSON or NPZ pose track, denoise it, align the feet to the ground, "
        "and retarget it onto a Blinder rig with foot locking.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "filepath": {**_STRING, "description": "JSON or NPZ pose track."},
            "backend": {"type": "string", "enum": ["json", "npz", "wham", "gvhmr", "vitpose", "mediapipe"]},
            "denoise": {"type": "string", "enum": ["none", "one_euro", "savgol", "both"]},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "foot_lock": _BOOL,
        },
        ("target", "filepath"),
    ),
    "blinder_choreograph": Operation(
        "choreography.choreograph",
        "Compile action beats into full-body motion on a Blinder rig. "
        "Beats are approach, anticipate, leap, land, turn, reach, look_at, idle_hold, and recoil. "
        "spring adds secondary follow-through when the rig has those chains.",
        {
            "armature": {**_STRING, "description": "Armature to animate."},
            "beats": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "anyOf": [
                        {
                            "type": "string",
                            "enum": [
                                "approach", "anticipate", "leap", "land", "turn",
                                "reach", "look_at", "idle_hold", "recoil",
                            ],
                        },
                        {
                            "type": "object",
                            "additionalProperties": True,
                            "required": ["action"],
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "enum": [
                                        "approach", "anticipate", "leap", "land", "turn",
                                        "reach", "look_at", "idle_hold", "recoil",
                                    ],
                                },
                                "target": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                                "duration": {"type": "number", "exclusiveMinimum": 0},
                                "height": {"type": "number", "minimum": 0},
                                "yaw": {"type": "number"},
                                "amount": {"type": "number"},
                                "hand": {"type": "string"},
                            },
                        },
                    ]
                },
            },
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "spring": _BOOL,
            "ground": _NUMBER,
        },
        ("armature", "beats"),
    ),
    "blinder_motion_path": Operation(
        "motion_path.follow",
        "Warp a locomotion clip onto a 3D path. The root follows the spline, "
        "yaw tracks the tangent, bank follows curvature, and pitch follows slope. "
        "A world directory can supply the path through world_route.",
        {
            "armature": {**_STRING, "description": "Armature to animate."},
            "path": {
                "type": "array",
                "minItems": 2,
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            },
            "clip": {"type": "string", "enum": ["walk", "run", "trot", "gallop"]},
            "speed": {"type": "number", "exclusiveMinimum": 0},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "stride": {"type": "number", "exclusiveMinimum": 0},
            "bank": {"type": "number", "minimum": 0},
            "terrain": _STRING,
            "world_dir": _STRING,
            "start": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "goal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "size": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "bounds": {"type": "array"},
            "spacing": {"type": "number", "exclusiveMinimum": 0},
            "load_aabbs": {"type": "array"},
        },
        ("armature",),
    ),
    "blinder_motion_style": Operation(
        "motion_style.restyle",
        "Restyle a clip as sneaky, heavy, exhausted, heroic, or playful. "
        "Adjusts spine posture, stride cadence, center-of-gravity drop, head bob, and limb swing.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clip."},
            "style": {"type": "string", "enum": ["sneaky", "heavy", "exhausted", "heroic", "playful"]},
            "clip": {"type": "string"},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("armature",),
    ),
    "blinder_motion_ground": Operation(
        "motion_ground.polish",
        "Repair quaternion flips, clamp velocity spikes, enforce joint limits, "
        "and snap feet or paws onto a floor, terrain mesh, or stairs. "
        "Returns a motion_qa report with actionable metrics.",
        {
            "armature": {**_STRING, "description": "Armature that owns the clip."},
            "terrain": _STRING,
            "ground": _NUMBER,
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "max_speed": {"type": "number", "exclusiveMinimum": 0},
            "max_accel": {"type": "number", "exclusiveMinimum": 0},
            "joint_limit": {"type": "number", "exclusiveMinimum": 0},
            "frames": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
            },
        },
        ("armature",),
    ),
    "blinder_fx_destruction": Operation(
        "fx_destruction.destroy",
        "Fracture a mesh, blast the shards with a radial or directional impulse, "
        "spin, gravity, and floor bounce, then write shard animation and a VAT pack.",
        {
            "name": {**_STRING, "description": "Source mesh name."},
            "output_dir": {**_STRING, "description": "Directory for the VAT pack."},
            "count": {"type": "integer", "minimum": 2, "maximum": 64},
            "seed": {"type": "integer", "minimum": 0},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "mode": {"type": "string", "enum": ["radial", "directional"]},
            "origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "strength": {"type": "number", "exclusiveMinimum": 0},
            "spin": {"type": "number", "minimum": 0},
            "gravity": {"type": "number", "minimum": 0},
            "floor": _NUMBER,
            "bounce": {"type": "number", "minimum": 0, "maximum": 1},
        },
        ("name", "output_dir"),
    ),
    "blinder_fx_flipbook": Operation(
        "fx_flipbook.generate",
        "Generate a 4x4 or 8x8 VFX flipbook for fire, smoke, explosion, sparks, "
        "shockwave, magic_burst, or splash, plus optional normal, flowmap, and billboard export.",
        {
            "output_dir": {**_STRING, "description": "Directory for the sheet and maps."},
            "preset": {
                "type": "string",
                "enum": ["fire", "smoke", "explosion", "sparks", "shockwave", "magic_burst", "splash"],
            },
            "grid": {"type": "integer", "enum": [4, 8]},
            "size": {"type": "integer", "minimum": 8, "maximum": 256},
            "loop": _BOOL,
            "seed": {"type": "integer", "minimum": 0},
            "normals": _BOOL,
            "flowmap": _BOOL,
            "billboard": _BOOL,
        },
        ("output_dir",),
    ),
    "blinder_fx_particles": Operation(
        "fx_particles.bake",
        "Simulate sparks, embers, dust, rain, snow, magic swirl, slash ribbons, or lightning "
        "with curl turbulence, gravity, drag, and floor or mesh bounce, then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the baked particle or ribbon files."},
            "preset": {
                "type": "string",
                "enum": ["sparks", "embers", "dust", "rain", "snow", "magic_swirl", "slash_ribbon", "lightning_arc"],
            },
            "count": {"type": "integer", "minimum": 1, "maximum": 256},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "origin": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "gravity": _NUMBER,
            "drag": {"type": "number", "minimum": 0},
            "turbulence": {"type": "number", "minimum": 0},
            "floor": _NUMBER,
            "bounce": {"type": "number", "minimum": 0, "maximum": 1},
            "collider": _STRING,
            "ribbon_width": {"type": "number", "exclusiveMinimum": 0},
            "samples": {"type": "integer", "minimum": 3, "maximum": 64},
        },
        ("output_dir",),
    ),
    "blinder_fx_water": Operation(
        "fx_water.generate",
        "Generate a looping ocean, pond, impact-ripple, or waterfall mesh with shape keys, "
        "a position VAT, and seamless normal and foam maps, then export glTF and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for the water mesh, maps, and exports."},
            "mode": {"type": "string", "enum": ["ocean", "pond", "ripple", "waterfall"]},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "size": {"type": "number", "exclusiveMinimum": 0},
            "resolution": {"type": "integer", "minimum": 4, "maximum": 64},
            "amplitude": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "impacts": {"type": "integer", "minimum": 1, "maximum": 16},
        },
        ("output_dir",),
    ),
    "blinder_fx_atmosphere": Operation(
        "fx_atmosphere.create",
        "Build god rays, ground fog, Fresnel shields, holograms, or weather presets "
        "for rain, snow, sandstorm, and neon haze, then export glTF and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for the atmosphere export."},
            "preset": {
                "type": "string",
                "enum": ["god_rays", "fog", "shield", "hologram", "rain", "snow", "sandstorm", "neon_haze"],
            },
            "preview": _BOOL,
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_smart_material": Operation(
        "smart_material.apply",
        "Compute curvature, cavity, thickness, up-normal, and height masks, then bake "
        "triplanar weathering for edge wear, chipped paint, cavity grime, rust streaks, or moss and snow.",
        {
            "name": {**_STRING, "description": "Mesh object to weather."},
            "output_dir": {**_STRING, "description": "Directory for baked PBR maps and exports."},
            "layer": {
                "type": "string",
                "enum": ["edge_wear", "chipped_paint", "cavity_grime", "rust_streaks", "moss_snow"],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "scale": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "wear": {"type": "number", "minimum": 0, "maximum": 1},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
        },
        ("name", "output_dir"),
    ),
    "blinder_bio_material": Operation(
        "bio_material.create",
        "Generate skin, eye, feather, iridescent carapace, or metallic-flake materials "
        "with albedo, roughness, and normal maps, then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": ["skin", "eyes", "feathers", "carapace", "metallic_flake"],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_groom_to_cards": Operation(
        "groom_cards.to_cards",
        "Convert a curve groom into hair-card ribbons and write albedo, alpha, normal, "
        "depth, root-to-tip, and flow atlas PNGs, then export glTF and USDZ.",
        {
            "name": {**_STRING, "description": "Hair curves object to convert."},
            "output_dir": {**_STRING, "description": "Directory for card atlases and exports."},
            "width": {"type": "number", "exclusiveMinimum": 0},
            "lod_levels": {"type": "integer", "minimum": 0, "maximum": 4},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_fur_shells": Operation(
        "groom_cards.fur_shells",
        "Build concentric fur-shell layers and write strand-dot, alpha, height, and density "
        "maps, then export glTF and USDZ. The existing blinder_fur_shells tool is unchanged.",
        {
            "name": {**_STRING, "description": "Groom or surface mesh to grow shells on."},
            "output_dir": {**_STRING, "description": "Directory for shell maps and exports."},
            "layers": {"type": "integer", "minimum": 2, "maximum": 8},
            "thickness": {"type": "number", "exclusiveMinimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_coat": Operation(
        "groom_coat.apply",
        "Groom a surface with anatomic fur flow, zone length and density masks, "
        "curl, braid, or clump styling, and a coat pattern on skin and strands.",
        {
            "name": {**_STRING, "description": "Surface mesh to groom."},
            "output_dir": {**_STRING, "description": "Directory for the coat texture and exports."},
            "pattern": {
                "type": "string",
                "enum": ["stripes", "spots", "piebald", "tuxedo", "badger", "gradient"],
            },
            "style": {"type": "string", "enum": ["curl", "braid", "clump"]},
            "count": {"type": "integer", "minimum": 4, "maximum": 128},
            "seed": {"type": "integer", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_groom_sim": Operation(
        "groom_sim.bake",
        "Simulate groom guides with wind, gravity, inertia, stiffness, damping, and capsule "
        "collision, then bake animated hair-card morphs to glTF and USD.",
        {
            "name": {**_STRING, "description": "Hair curves object to simulate."},
            "output_dir": {**_STRING, "description": "Directory for the animated export."},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "wind": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "wind_strength": {"type": "number", "minimum": 0},
            "gravity": {"type": "number", "minimum": 0},
            "stiffness": {"type": "number", "exclusiveMinimum": 0},
            "damping": {"type": "number", "minimum": 0},
            "inertia": {"type": "number", "minimum": 0},
            "motion": {"type": "number", "minimum": 0},
            "capsule_radius": {"type": "number", "exclusiveMinimum": 0},
            "capsule_center": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "capsule_height": {"type": "number", "exclusiveMinimum": 0},
        },
        ("name", "output_dir"),
    ),
    "blinder_hair_shader": Operation(
        "hair_shader.apply",
        "Apply a melanin hair or fur preset to guide curves and bake a card material with "
        "anisotropy, sheen, and specular for glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "jet_black",
                    "chestnut",
                    "auburn",
                    "blonde",
                    "platinum",
                    "silver_gray",
                    "dyed_ombre",
                    "double_coat_animal",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional hair curves object to shade."},
        },
        ("output_dir",),
    ),
    "blinder_hair_variation": Operation(
        "hair_variation.apply",
        "Bake per-strand melanin jitter, root-to-tip bleach, salt-and-pepper gray, root AO, "
        "and wetness onto groom attributes and card textures.",
        {
            "name": {**_STRING, "description": "Hair curves object to vary."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "melanin": {"type": "number", "minimum": 0, "maximum": 1},
            "redness": {"type": "number", "minimum": 0, "maximum": 1},
            "jitter": {"type": "number", "minimum": 0, "maximum": 1},
            "bleach": {"type": "number", "minimum": 0, "maximum": 1},
            "gray": {"type": "number", "minimum": 0, "maximum": 1},
            "wetness": {"type": "number", "minimum": 0, "maximum": 1},
            "seed": {"type": "integer", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
        },
        ("name", "output_dir"),
    ),
    "blinder_hair_card_maps": Operation(
        "hair_card_maps.bake",
        "Bake hair-card flow, specular shift, self-shadow AO, and dithered alpha maps, "
        "then export the card to glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
            "strands": {"type": "integer", "minimum": 2, "maximum": 32},
            "name": {**_STRING, "description": "Optional hair-card mesh to shade."},
        },
        ("output_dir",),
    ),
    "blinder_groom_undercoat": Operation(
        "groom_undercoat.bake",
        "Project groom root density and coat color onto the skin albedo and roughness "
        "so parted or thin fur does not leave bare skin.",
        {
            "skin": {**_STRING, "description": "Skin mesh that receives the bleed."},
            "groom": {**_STRING, "description": "Hair curves whose roots tint the skin."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "coat": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "skin_color": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "radius": {"type": "number", "exclusiveMinimum": 0},
            "part": {"type": "number", "minimum": 0},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("skin", "groom", "output_dir"),
    ),
    "blinder_material_library": Operation(
        "material_library.create",
        "Generate a parameterized metal, architectural, or natural PBR preset and export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "anodized_aluminum",
                    "carbon_fiber",
                    "tarnished_brass",
                    "hammered_copper",
                    "damascus_steel",
                    "galvanized_steel",
                    "brushed_nickel",
                    "rusted_iron",
                    "gold_leaf",
                    "pewter",
                    "poured_concrete",
                    "veined_marble",
                    "terrazzo",
                    "travertine",
                    "glazed_tile",
                    "stucco",
                    "asphalt",
                    "weathered_brick",
                    "plaster",
                    "sandstone",
                    "ceramic",
                    "oak_parquet",
                    "granite",
                    "slate",
                    "bark",
                    "leaf_translucency",
                    "sand_ripples",
                    "wet_mud",
                    "mossy_stone",
                    "limestone",
                    "packed_dirt",
                    "river_rock",
                ],
            },
            "seed": {"type": "integer", "minimum": 0},
            "scale": {"type": "number", "exclusiveMinimum": 0},
            "wear": {"type": "number", "minimum": 0, "maximum": 1},
            "color": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "name": {**_STRING, "description": "Optional mesh to shade."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_optical_material": Operation(
        "optical_material.create",
        "Create a glass, subsurface, gem, or thin-film material and export glTF extensions plus USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "clear_glass",
                    "frosted_glass",
                    "stained_glass",
                    "ice",
                    "jade",
                    "wax",
                    "marble_sss",
                    "diamond",
                    "gem_ruby",
                    "oil_slick",
                    "soap_film",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to shade."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
        },
        ("output_dir",),
    ),
    "blinder_fabric_material": Operation(
        "fabric_material.create",
        "Generate a micro-weave cloth material with grazing sheen and optional lace cutout, "
        "then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "denim_twill",
                    "velvet",
                    "suede",
                    "herringbone_wool",
                    "silk_satin",
                    "knit_sweater",
                    "ripstop_nylon",
                    "canvas",
                    "lace_cutout",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to shade."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_volume_material": Operation(
        "volume_material.create",
        "Create a standalone Cycles volume material for cloud, smoke, fog, mist, "
        "fire, plasma, or nebula. The mesh is the volume domain: Surface stays "
        "unconnected and Principled Volume receives Object-space density.",
        {
            "output_dir": {**_STRING, "description": "Directory for exports."},
            "preset": {
                "type": "string",
                "enum": ["cloud", "smoke", "fog", "mist", "fire", "plasma", "nebula"],
            },
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a volume cube when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "density": {"type": "number", "minimum": 0, "description": "Volume density multiplier. Defaults to the preset."},
            "scale": {"type": "number", "exclusiveMinimum": 0, "description": "Object-space noise scale. Defaults to the preset."},
            "anisotropy": {"type": "number", "minimum": -1, "maximum": 1, "description": "Scattering anisotropy. Defaults to the preset."},
            "color": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "temperature": {"type": "number", "minimum": 0, "description": "Blackbody emission temperature in Kelvin. 0 disables emission temperature."},
        },
        ("output_dir",),
    ),
    "blinder_stylized_material": Operation(
        "stylized_material.create",
        "Create an analytic Cycles NPR material and export glTF and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "toon_ramp",
                    "gouache",
                    "halftone",
                    "ink_outline",
                    "dither",
                    "ligne_claire",
                    "ben_day_comic",
                    "ukiyo_e",
                    "impasto_oil",
                    "noir_chiaroscuro",
                    "cel_anime",
                    "copperplate_crosshatch",
                    "sumi_e",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "color": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
            "name": {**_STRING, "description": "Optional mesh to shade."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
        },
        ("output_dir",),
    ),
    "blinder_ceramic_material": Operation(
        "ceramic_material.create",
        "Generate cracked porcelain, celadon craquelure, kintsugi, terracotta, stoneware, "
        "raku, or chipped enamelware maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "cracked_porcelain",
                    "celadon_craquelure",
                    "kintsugi",
                    "terracotta",
                    "stoneware",
                    "raku",
                    "enamelware",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_thermal_material": Operation(
        "thermal_material.create",
        "Generate lava, cooling hot metal, charred wood, bioluminescent veins, "
        "or LED/LCD/CRT pixel-grid maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "lava",
                    "hot_metal",
                    "charred_wood",
                    "biolume",
                    "led_screen",
                    "lcd_screen",
                    "crt_screen",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_creature_material": Operation(
        "creature_material.create",
        "Generate reptile, dragon, and fish scales, feathers, beetle chitin, nacre, "
        "bone, ivory, horn, antler, amphibian skin, or exotic leather maps and export "
        "glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "reptile_scales",
                    "dragon_scales",
                    "fish_scales",
                    "feathers",
                    "beetle_chitin",
                    "nacre",
                    "bone",
                    "ivory",
                    "horn",
                    "antler",
                    "amphibian_skin",
                    "exotic_leather",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_finish_material": Operation(
        "finish_material.create",
        "Generate oiled, lacquered, or stained wood, chrome, titanium, verdigris, "
        "gunmetal, heat-tinted exhaust, knurled, diamond-plate, or perforated metal, "
        "weld seams, metallic-flake, or pearlescent car paint and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "oiled_wood",
                    "lacquered_wood",
                    "stained_wood",
                    "chrome",
                    "titanium",
                    "verdigris",
                    "gunmetal",
                    "heat_tinted",
                    "knurled",
                    "diamond_plate",
                    "perforated",
                    "weld_seams",
                    "metallic_flake",
                    "pearlescent",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_liquid_material": Operation(
        "liquid_material.create",
        "Generate oil, honey, amber, syrup, milk, wine, coffee, blood, rain-streaked glass, "
        "condensation, glacier ice, hoarfrost, or wet-puddle maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "oil",
                    "honey",
                    "amber",
                    "syrup",
                    "milk",
                    "wine",
                    "coffee",
                    "blood",
                    "rain_glass",
                    "condensation",
                    "glacier_ice",
                    "hoarfrost",
                    "wet_puddle",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
        },
        ("output_dir",),
    ),
    "blinder_tech_material": Operation(
        "tech_material.create",
        "Generate fluted, reeded, shattered, wire-mesh, or smudged glass, PCB, forged carbon, "
        "Kevlar, tire rubber, silicone, acoustic foam, holographic foil, or retroreflective "
        "maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "fluted_glass",
                    "reeded_glass",
                    "shattered_glass",
                    "wire_glass",
                    "smudged_glass",
                    "pcb",
                    "forged_carbon",
                    "kevlar",
                    "tire_rubber",
                    "silicone",
                    "acoustic_foam",
                    "holographic_foil",
                    "retroreflective",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_organic_props_material": Operation(
        "organic_props_material.create",
        "Generate citrus and fruit peel, flower petals, mushroom gills, lichen, coral, sponge, "
        "baked crust, chocolate, caramel, marbled raw, or seared maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "citrus_peel",
                    "fruit_peel",
                    "flower_petal",
                    "mushroom_gills",
                    "lichen",
                    "coral",
                    "sponge",
                    "baked_crust",
                    "chocolate",
                    "caramel",
                    "marbled_raw",
                    "seared",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_material_ball": Operation(
        "material_ball.create",
        "Render a procedural material on a shader ball with chrome and matte references "
        "under studio and outdoor lighting, then export PNGs, glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps, stills, and exports."},
            "material": {**_STRING, "description": "Optional existing material name."},
            "module": {
                "type": "string",
                "enum": [
                    "ceramic_material",
                    "thermal_material",
                    "creature_material",
                    "finish_material",
                    "liquid_material",
                    "tech_material",
                    "organic_props_material",
                    "material_mix",
                    "material_from_image",
                    "machined_material",
                    "mineral_material",
                    "paper_material",
                    "pattern_material",
                    "env_aging_material",
                    "scifi_retro_material",
                    "optical_material",
                    "fabric_material",
                    "bio_material",
                    "stylized_material",
                    "material_library",
                    "volume_material",
                ],
            },
            "preset": {**_STRING, "description": "Preset passed to the material module."},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "samples": {"type": "integer", "minimum": 1, "maximum": 256},
            "size": {"type": "integer", "minimum": 32, "maximum": 2048},
            "seed": {"type": "integer", "minimum": 0},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "device": {"type": "string", "enum": ["AUTO", "CPU", "GPU"], "description": "Cycles device. AUTO uses a GPU when one is available."},
            "denoise": {**_BOOL, "description": "Enable Cycles denoising. Default true."},
            "mesh": {**_STRING, "description": "Lookdev mesh: shader_ball, teapot, or an existing object name."},
            "use_adaptive_subdivision": {**_BOOL, "description": "Enable Cycles adaptive subdivision for displaced silhouettes. Default false."},
            "dicing_rate": {"type": "number", "exclusiveMinimum": 0, "description": "Cycles dicing rate for adaptive subdivision. Default 1."},
            "volume_bounces": {"type": "integer", "minimum": 0, "description": "Cycles volume bounce count. Default 2."},
            "volume_step_rate": {"type": "number", "exclusiveMinimum": 0, "description": "Cycles volume step rate. Default 1."},
            "volume_max_steps": {"type": "integer", "minimum": 0, "description": "Cycles volume max steps. Default 1024."},
        },
        ("output_dir",),
    ),
    "blinder_scifi_retro_material": Operation(
        "scifi_retro_material.create",
        "Generate Kapton foil, frosted control panels, yellowed ABS, Bakelite, vinyl grooves, "
        "anodized faceplates, fiber-optic weave, or metamaterial maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "kapton",
                    "frosted_panel",
                    "abs_yellowed",
                    "bakelite",
                    "vinyl_groove",
                    "anodized_faceplate",
                    "fiber_optic",
                    "metamaterial",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_env_aging_material": Operation(
        "env_aging_material.create",
        "Generate tide marks, limescale, peeling plaster or wallpaper, sun-chalked paint, "
        "soot, rain streaks, frost, lichen, barnacle, or mold maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "tide_marks",
                    "limescale",
                    "peeling_plaster",
                    "peeling_wallpaper",
                    "sun_chalk",
                    "soot_scorch",
                    "rain_streaks",
                    "frost",
                    "lichen",
                    "barnacle",
                    "mold",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_pattern_material": Operation(
        "pattern_material.create",
        "Generate herringbone, chevron, hex, zellige, cobblestone, ashlar, or game trim-sheet "
        "maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "herringbone",
                    "chevron",
                    "hex",
                    "zellige",
                    "cobblestone",
                    "ashlar",
                    "trim_panels",
                    "trim_rivets",
                    "trim_vents",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_paper_material": Operation(
        "paper_material.create",
        "Generate corrugated cardboard, cotton or watercolor paper, parchment, bookcloth, "
        "foil stamp, spot-UV, matte laminate, or newsprint maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "corrugated",
                    "cotton_paper",
                    "watercolor",
                    "parchment",
                    "bookcloth",
                    "foil_stamp",
                    "spot_uv",
                    "matte_laminate",
                    "newsprint",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_mineral_material": Operation(
        "mineral_material.create",
        "Generate agate, malachite, lapis, quartz, amethyst, bismuth, pumice, obsidian, "
        "shale, or ore-vein maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "agate",
                    "malachite",
                    "lapis",
                    "quartz",
                    "amethyst",
                    "bismuth",
                    "pumice",
                    "obsidian",
                    "shale",
                    "ore_vein",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_machined_material": Operation(
        "machined_material.create",
        "Generate fly-cut, lathe-turned, guilloche, cast, EDM, molded, laser-etched, "
        "micro-scratch, or fingerprint maps and export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "fly_cut",
                    "lathe_turned",
                    "guilloche",
                    "die_cast",
                    "sand_cast",
                    "edm_vdi",
                    "injection_molded",
                    "laser_etched",
                    "micro_scratch",
                    "fingerprint",
                ],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_material_from_image": Operation(
        "material_from_image.create",
        "Extract a seamless tileable PBR material from a reference photo or swatch, "
        "then export maps, MaterialX, glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "image": {**_STRING, "description": "Optional reference photo or swatch path."},
            "preset": {
                "type": "string",
                "enum": ["swatch", "brick", "fabric", "metal", "wood"],
            },
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "seamless": {"type": "boolean"},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_material_mix": Operation(
        "material_mix.create",
        "Height-blend two or three procedural base materials with a mask and finish, "
        "then export glTF, USD, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "preset": {
                "type": "string",
                "enum": [
                    "rust_over_paint",
                    "dirt_in_cavities",
                    "moss_on_stone",
                    "worn_edges",
                    "layered_three",
                    "wet_rubber",
                ],
            },
            "layers": {
                "type": "array",
                "minItems": 2,
                "maxItems": 3,
                "items": {
                    "type": "string",
                    "enum": ["stone", "metal", "paint", "rust", "dirt", "moss", "wood", "rubber"],
                },
            },
            "mask": {"type": "string", "enum": ["height", "noise", "edges", "cavities"]},
            "finish": {"type": "string", "enum": ["natural", "matte", "gloss", "wet", "dusty"]},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 4096},
            "seed": {"type": "integer", "minimum": 0},
            "name": {**_STRING, "description": "Optional mesh to receive the material."},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
            "bake": {**_BOOL, "description": "Write raster maps for glTF/USDZ. Default false; export implies bake."},
            "displacement_scale": {"type": "number", "minimum": 0, "description": "Cycles geometric displacement scale. Default is the material calibrated scale; 0 disables displacement."},
        },
        ("output_dir",),
    ),
    "blinder_material_pack": Operation(
        "material_pack.pack",
        "Bake a material to ORM-packed maps with mip bleed, then write MaterialX, glTF, and USDZ.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "material": {**_STRING, "description": "Material to bake."},
            "name": {**_STRING, "description": "Mesh whose UV islands are rasterized."},
            "resolution": {"type": "integer", "minimum": 512, "maximum": 4096},
            "padding": {"type": "integer", "minimum": 0, "maximum": 64},
            "export": {**_BOOL, "description": "Write glTF and USD for the assigned object. Default false."},
            "create_object": {**_BOOL, "description": "Create a swatch mesh when name is omitted. Default false."},
            "overwrite": {**_BOOL, "description": "Replace an existing USDZ directory. Default true."},
        },
        ("output_dir", "material", "name"),
    ),
    "blinder_softbody_rig": Operation(
        "softbody_rig.setup",
        "Detect soft-body zones on a rigged character, lock hinge joints, and write jiggle bones or a vertex goal group.",
        {
            "output_dir": {**_STRING, "description": "Directory for softbody_rig.json and the rigged GLB."},
            "mesh": {**_STRING, "description": "Skinned character mesh."},
            "armature": {**_STRING, "description": "Optional autorig armature. The mesh armature modifier is used when omitted."},
            "preset": {
                "type": "string",
                "enum": ["muscle_firm", "fat_soft", "cartoon_squash", "ears_tail", "plush_toy", "water_balloon"],
            },
            "mode": {"type": "string", "enum": ["jiggle_bones", "vertex_goal"]},
            "zones": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "bone": _STRING,
                        "center": _vector(3),
                        "radius": {"type": "number", "exclusiveMinimum": 0},
                        "goal": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                },
            },
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
        },
        ("output_dir", "mesh"),
    ),
    "blinder_softbody_bake": Operation(
        "softbody_bake.bake",
        "Bake a soft-body character to jiggle-bone keys, a runtime spring rig, or a vertex animation texture.",
        {
            "output_dir": {**_STRING, "description": "Directory for the baked GLB, USDZ, and optional VAT."},
            "mesh": {**_STRING, "description": "Skinned character mesh."},
            "armature": {**_STRING, "description": "Optional autorig armature. The mesh armature modifier is used when omitted."},
            "mode": {"type": "string", "enum": ["baked_bones", "runtime_rig", "vat", "point_cache"]},
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
            "preroll": {"type": "integer", "minimum": 0, "maximum": 48},
            "loop": {"type": "boolean"},
        },
        ("output_dir", "mesh"),
    ),
    "blinder_softbody_prop": Operation(
        "softbody_prop.simulate",
        "Drop a squishy prop onto a collider and export a VAT, GLB, USDZ, and preview.",
        {
            "output_dir": {**_STRING, "description": "Directory for the prop bake, preview, and exports."},
            "preset": {"type": "string", "enum": ["stuffed_animal", "water_balloon", "cushion", "jelly"]},
            "mesh": {**_STRING, "description": "Optional existing prop mesh. A preset mesh is created when omitted."},
            "frames": {"type": "integer", "minimum": 4, "maximum": 48},
            "drop_height": {"type": "number", "exclusiveMinimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_cloth_sim": Operation(
        "cloth_sim.simulate",
        "Simulate XPBD cloth with pins, wind, and capsule collision, then export a USD point cache, glTF morphs, and a VAT.",
        {
            "output_dir": {**_STRING, "description": "Directory for the cache, morphs, and VAT."},
            "preset": {"type": "string", "enum": ["flag", "cape", "curtain", "tablecloth", "skirt"]},
            "frames": {"type": "integer", "minimum": 2, "maximum": 48},
            "columns": {"type": "integer", "minimum": 4, "maximum": 24},
            "rows": {"type": "integer", "minimum": 4, "maximum": 24},
        },
        ("output_dir",),
    ),
    "blinder_garment_sew": Operation(
        "garment_sew.sew",
        "Sew a sized shirt, hoodie, pants, skirt, jacket, dress, or cloak onto a body and export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the pattern and exports."},
            "garment": {"type": "string", "enum": ["shirt", "hoodie", "pants", "skirt", "jacket", "dress", "cloak"]},
            "body": {**_STRING, "description": "Optional body mesh used for sizing."},
            "armature": {**_STRING, "description": "Optional autorig armature used for sizing."},
            "resolution": {"type": "integer", "minimum": 4, "maximum": 16},
        },
        ("output_dir",),
    ),
    "blinder_garment_detail": Operation(
        "garment_detail.detail",
        "Add garment trims and bake fold and tension wrinkles to normal and displacement maps.",
        {
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "garment": {**_STRING, "description": "Optional garment mesh to trim."},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 256},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_garment_rig": Operation(
        "garment_rig.fit",
        "Transfer body weights onto a garment, push out poke-through, mark a simulated hem, and export GLB and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for the hybrid rig exports."},
            "garment": {**_STRING, "description": "Garment mesh to fit."},
            "body": {**_STRING, "description": "Weighted body mesh."},
            "armature": {**_STRING, "description": "Autorig armature."},
            "simulated": {"type": "string", "enum": ["hem", "skirt", "cape"]},
            "margin": {"type": "number", "minimum": 0, "maximum": 0.1},
        },
        ("output_dir", "garment", "body", "armature"),
    ),
    "blinder_cloth_fx": Operation(
        "cloth_fx.apply",
        "Rip, scorch, wet-cling, or loop a wind bake on cloth, then export glTF and USD.",
        {
            "output_dir": {**_STRING, "description": "Directory for masks and exports."},
            "effect": {"type": "string", "enum": ["rip", "scorch", "wet", "wind", "all"]},
            "frames": {"type": "integer", "minimum": 4, "maximum": 24},
            "resolution": {"type": "integer", "minimum": 16, "maximum": 128},
            "seed": {"type": "integer", "minimum": 0},
        },
        ("output_dir",),
    ),
    "blinder_retarget_motion": Operation(
        "retarget.retarget",
        "Retarget a BVH, glTF, or Mixamo clip onto a Blinder autorig skeleton. "
        "Bone names match through Mixamo, BVH, and Rigify aliases, plus optional overrides. "
        "Rotations use a rest-pose delta, root travel is scaled by hip height, "
        "and planted feet are locked with two-bone IK.",
        {
            "target": {**_STRING, "description": "Target autorig armature name."},
            "source": {**_STRING, "description": "Source armature already in the scene."},
            "filepath": {**_STRING, "description": "BVH, glTF, or GLB clip path."},
            "mapping": {
                "type": "object",
                "additionalProperties": _STRING,
                "description": "Optional target-bone to source-bone overrides.",
            },
            "foot_lock": {**_BOOL, "description": "Lock planted feet. Default true."},
            "root_scale": {"type": "number", "exclusiveMinimum": 0, "description": "Root travel scale. Default is the hip-height ratio."},
            "fps": {"type": "number", "exclusiveMinimum": 0},
        },
        ("target",),
    ),
    "blinder_retarget_gait": Operation(
        "gait.retarget",
        "Transfer in-place glTF/GLB clips to an unanimated articulated .blinder.json in meters. "
        "Use aligned local axes and standing hip-knee-ankle-contact chains below the root. Names refer "
        "to target objects; source_names maps differing target names to source names. Foot plants are "
        "full-sole, on Z=0. Supply donor stride in glTF meters and stance phases keyed by side. "
        "Resample at 24 Hz and write a new sibling recipe; the live scene does not change.",
        {"source": _STRING, "filepath": _STRING, "output": _STRING, "root": _STRING,
         "source_names": {"type": "object", "additionalProperties": _STRING},
         "stride_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1},
         "legs": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["side", "hip", "knee", "ankle", "contact"],
             "properties": {"side": _STRING, "hip": _STRING, "knee": _STRING, "ankle": _STRING,
                            "contact": _STRING, "pole": _vector(3)},
         }},
         "clips": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "animation"],
             "properties": {"name": _STRING, "animation": {**_INT, "minimum": 0}, "translation_m_yup": _vector(3),
                            "loop": {**_BOOL, "description": "Require matching end poses and weld numerical noise."},
                            "stance_phase": {"type": "object", "additionalProperties": {**_vector(2), "items": _UNIT}}},
         }}}, ("source", "filepath", "output", "root", "legs", "clips"),
    ),
    "blinder_list_controls": Operation(
        "rig_controls.list_controls", "List constraints on an object and its pose bones, or one named bone.",
        {"owner": _STRING, "bone": _STRING}, ("owner",), read_only=True,
    ),
    "blinder_add_ik": Operation(
        "rig_controls.add_ik",
        "Solve an IK chain from a named tip bone toward a target object or bone. Use a pole target to "
        "control bend. chain_count=0 uses all parents. Bake the result before exporting.",
        {**_CONTROL, "armature": _STRING, "chain_count": _INT, "pole_target": _STRING,
         "pole_angle": _NUMBER, "pole_angle_degrees": _NUMBER, "pole_subtarget": _STRING,
         "use_tail": _BOOL, "use_stretch": _BOOL, "use_location": _BOOL,
         "use_rotation": _BOOL, "iterations": _INT},
        ("armature", "bone", "target"),
    ),
    "blinder_add_aim": Operation(
        "rig_controls.add_aim",
        "Aim an object or bone at a target. Use TRACK_Y for a bone or TRACK_NEGATIVE_Z for a camera.",
        {**_CONTROL, "owner": _STRING, "kind": {"type": "string", "enum": ["damped_track", "track_to", "locked_track"]},
         "track_axis": _STRING, "up_axis": _STRING, "lock_axis": _STRING, "head_tail": _UNIT, "use_target_z": _BOOL},
        ("owner", "target"),
    ),
    "blinder_add_copy": Operation(
        "rig_controls.add_copy",
        "Drive an object or pose bone from another transform. Set owner_space and target_space to LOCAL "
        "to transfer local motion between aligned rest axes.",
        {**_CONTROL, "owner": _STRING, "kind": {"type": "string", "enum": ["location", "rotation", "scale", "transforms"]},
         "axes": _NAMES, "invert": _NAMES, "use_offset": _BOOL, "mix_mode": _STRING,
         "owner_space": _STRING, "target_space": _STRING, "head_tail": _UNIT, "remove_target_shear": _BOOL},
        ("owner", "target"),
    ),
    "blinder_bake_pose": Operation(
        "rig_controls.bake_pose",
        "Sample solved pose bones and key the current action, including the end frame. By default removes "
        "ALL constraints on sampled bones; checkpoint before baking. Live constraints are not a recipe.",
        {**_BAKE, "armature": _STRING, "bones": _NAMES, "clear_constraints": _BOOL, "channels": _NAMES},
        ("armature", "frame_start", "frame_end"),
    ),
    "blinder_downsample_surface": Operation(
        "surfaces.downsample_surface",
        "Reduce an existing six-map finish by an integer factor. Pass files from generate_surface or "
        "compose_surface. Area filter in linear space; normalize OpenGL normals and approximate unresolved "
        "normal variance with roughness. Pass the source pbr.height_scale in metres when present; "
        "files alone carry no physical units. Set tileable for matching borders. Use a new directory.",
        {"output_dir": _STRING, "tileable": _BOOL,
         "height_scale": {"type": "number", "minimum": 0},
         "files": {"type": "object", "additionalProperties": False,
                   "properties": {role: _STRING for role in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
                   "required": ["base_color", "metallic", "roughness", "normal", "height", "ao"]},
         "factor": {"type": "integer", "enum": [2, 4, 8], "default": 2},
         "depth": {"type": "integer", "enum": [8, 16]}, "pack": {"type": "string", "enum": ["orm", "mrao"]}},
        ("output_dir", "files"),
    ),
    "blinder_scan_surface": Operation(
        "surface_scan.scan_surface",
        "Recover diffuse albedo, OpenGL normals and relative relief from 4–16 registered opaque square "
        "sRGB PNGs (16–2048). Fixed orthographic camera, one calibrated distant light per image, "
        "no ambient. Unit direction toward light: +X right, +Y image up, +Z toward camera. Intensity "
        "is linear response of unit white at normal incidence. span_m is full crop width (pitch span_m/N). "
        "Optional specular_views: 4–16 registered highlights at varied elevations to fit dielectric GGX "
        "roughness (0.12–1, F0=0.04). Supply isolated reflections or a combined image with a matched "
        "diffuse_image for linear subtraction. roughness supplies the fallback. "
        "Inspect roughness_coverage and roughness_observed. specular_holdout scores an unseen light. "
        "Metallic zero, AO approximate. Inspect coverage and observed mask before "
        "using the returned pbr; unsupported texels have black color and flat normals. Supply a holdout "
        "under a different light to score relighting without using it in the fit. Use a new directory.",
        {"output_dir": _STRING, "roughness": _UNIT,
         "span_m": {"type": "number", "minimum": 1e-9, "maximum": 100},
         "depth": {"type": "integer", "enum": [8, 16], "default": 16},
         "pack": {"type": "string", "enum": ["orm", "mrao"]},
         "views": {"type": "array", "minItems": 4, "maxItems": 16, "items": _SCAN_VIEW},
         "holdout": _SCAN_VIEW,
         "specular_views": {"type": "array", "minItems": 4, "maxItems": 16, "items": _SPECULAR_VIEW},
         "specular_holdout": _SPECULAR_VIEW}, ("output_dir", "views", "span_m", "roughness"),
    ),
    "blinder_compose_surface": Operation(
        "surfaces.compose_surface",
        "Build a six-map PBR set from bottom-to-top layers of constants or equal-sized PNGs. "
        "First layer requires base_color and no mask. Colors are linear triples or sRGB PNGs. "
        "Data and masks use linear constants or the PNG red channel. Alpha is ignored. "
        "Only supplied channels are replaced. Derive normals and AO from combined height. For physical "
        "normals pass height_scale (metres per height unit) and span_m (tile width in metres) instead of "
        "normal_strength. Set a base layer height, with 0.5 neutral. "
        "Tileable inputs must repeat opposite edges. For non-tileable UV atlases, optional gutter copies "
        "all six maps from the nearest mapped texel within radius_px (Euclidean, ties top then left). "
        "Use the full UV footprint PNG (red >= 0.5), not the observed subset. Use a new output directory.",
        {"output_dir": _STRING, "tileable": _BOOL,
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 512},
         "depth": {"type": "integer", "enum": [8, 16]}, "pack": {"type": "string", "enum": ["orm", "mrao"]},
         "normal_strength": {"type": "number", "minimum": 0},
         "height_scale": {"type": "number", "minimum": 0}, "span_m": {"type": "number", "exclusiveMinimum": 0},
         "gutter": {"type": "object", "required": ["mask", "radius_px"], "additionalProperties": False,
                    "properties": {"mask": _STRING, "radius_px": {"type": "integer", "minimum": 1, "maximum": 32}}},
         "layers": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False,
             "properties": {
                 "base_color": {"anyOf": [_STRING, {**_vector(3), "items": _UNIT}]},
                 **{key: _MAP_OR_SCALAR for key in ("metallic", "roughness", "height", "mask")},
             },
         }}}, ("output_dir", "layers"),
    ),
    "blinder_generate_surface": Operation(
        "surfaces.generate_surface",
        "Write tileable PNGs for sRGB albedo, metallic, roughness, OpenGL normals, height and local "
        "height-based occlusion. Returns a Scene IR pbr definition. Use linear RGB color and metal. "
        "Enamel: chip, metal. Brushed metal: direction. Wood: rings. Stone: grains. "
        "Woven: color dyes warp; use weft_color, weave and either threads or scale. "
        "Pebbled leather: span_mm is the tile width; pebble_mm and pore_mm are millimetres at scale 1; "
        "grain is the crease direction (u or v). scale multiplies pebble and crease density on that span. "
        "Each pebble has one follicle pore. Creases and burnish are taken from the same height. "
        "Reptile scales: directional imbricated scales sized in millimetres (span_mm, scale_mm, aspect, "
        "overlap, direction, osteoderms, crevice_color, relief_mm). Sets pbr.height_scale = relief_mm / 1000.",
        {"output_dir": _STRING,
         "preset": {"type": "string", "enum": ["chipped_enamel", "brushed_metal", "wood", "stone", "woven", "pebbled_leather", "reptile_scales"]},
         "weft_color": _vector(3), "weave": {"type": "string", "enum": ["plain", "twill", "satin"]},
         "threads": {"type": "integer", "minimum": 2,
                     "description": "Per tile edge. Multiples of 2 (plain), 4 (twill), 5 (satin). At least 3 px per yarn."},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 512},
         "seed": {"type": "integer", "minimum": 0}, "depth": {"type": "integer", "enum": [8, 16]},
         "pack": {"type": "string", "enum": ["orm", "mrao"]}, "wear": _UNIT, "chip": _UNIT,
         "normal_strength": {"type": "number", "minimum": 0}, "color": _vector(3), "metal": _vector(3),
         "scale": {"type": "number", "exclusiveMinimum": 0, "maximum": 8},
         "direction": {"type": "string", "enum": ["u", "v"]},
         "rings": {"type": "integer", "minimum": 1, "maximum": 256},
         "grains": {"type": "integer", "minimum": 1, "maximum": 256},
         "span_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 500,
                     "description": "Physical tile width in millimetres (pebbled_leather default 40, reptile_scales default 80)."},
         "pebble_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 250,
                       "description": "Pebble spacing in millimetres at scale 1. Default 5."},
         "pore_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 40,
                     "description": "Follicle dimple radius in millimetres, one per pebble. Default 0.9."},
         "grain": {"type": "string", "enum": ["u", "v"],
                   "description": "Flex-crease direction. u runs along X, v along Y."},
         "scale_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 500,
                      "description": "Primary reptile scale width in millimetres at scale 1. Default 6."},
         "aspect": {"type": "number", "minimum": 0.5, "maximum": 3.0,
                    "description": "Reptile scale elongation along flow axis. Default 1.35."},
         "overlap": {**_UNIT, "description": "Directional imbrication/shingling along flow axis. Default 0.45."},
         "osteoderms": {**_UNIT, "description": "Density/prominence of raised dermal scutes. Default 0.15."},
         "crevice_color": {**_vector(3), "description": "Linear RGB tint for interstitial reptile skin crevices."},
         "relief_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 10,
                       "description": "Full 0..1 height displacement span in millimetres for reptile_scales. Default 1.5."}},
        ("output_dir", "preset"),
    ),
    "blinder_project_surface": Operation(
        "surfaces.project_surface_to_atlas",
        "Project a tileable six-map PBR surface (from surface_dir or files) onto a mesh UV atlas without "
        "UV seam discontinuities. Triplanar mode blends world XY/XZ/YZ planes scaled by 1/world_scale_m "
        "and writes OpenGL tangent-space normals with island gutter padding. Returns files, pbr, packed, "
        "stats, and gutter ready for create_pbr_material or blinder_revise_materials.",
        {"target": _STRING, "output_dir": _STRING, "surface_dir": _STRING,
         "files": {"type": "object", "additionalProperties": False,
                   "properties": {role: _STRING for role in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
                   "required": ["base_color", "metallic", "roughness", "height"]},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 1024},
         "uv_layer": _STRING,
         "projection": {"type": "string", "enum": ["triplanar", "uv"], "default": "triplanar"},
         "world_scale_m": {"type": "number", "exclusiveMinimum": 0, "default": 0.25},
         "material_slot": {"anyOf": [{"type": "integer", "minimum": 0}, _STRING]},
         "gutter_px": {"type": "integer", "minimum": 0, "maximum": 64, "default": 8},
         "normal_strength": {"type": "number", "minimum": 0},
         "height_scale": {"type": "number", "minimum": 0},
         "depth": {"type": "integer", "enum": [8, 16]},
         "pack": {"type": "string", "enum": ["orm", "mrao"]}},
        ("target", "output_dir"),
    ),
    "blinder_verify_runtime": Operation(
        "runtime_metadata.verify",
        "Verify an exported asset's SHA-256, stable IDs and embedded components against its .runtime.json sidecar.",
        {"filepath": _STRING, "sidecar_path": _STRING}, ("filepath",), read_only=True,
    ),
    "blinder_compile_actors": Operation(
        "actors.compile_actors",
        "Plan or publish an always-resident crowd or traffic layer alongside streamed cells. Each self-contained "
        "GLB needs a named in-place loop and game:locomotion[clip].translation_m_yup on the runtime scene. "
        "Use Y-up metres, local XYZ full box size about a bottom-centre origin, yaw_degrees about +Y, "
        "phase in [0,1) cycles and speed as a positive playback multiplier. Sweep moving boxes continuously "
        "for horizon_s against one another and optionally world_dir static proxies. No floor or mesh checks. "
        "Omit output_dir for preview. Conflicts or exceeded budgets block publication; inspect ok and first_hit.",
        {"output_dir": _STRING, "world_dir": _STRING, "horizon_s": {"type": "number", "exclusiveMinimum": 0},
         "basis_target": _BASIS_TARGET,
         "prototypes": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
             "type": "object", "additionalProperties": False, "required": ["id", "glb", "clip", "size"],
             "properties": {"id": _STRING, "glb": _STRING, "clip": _STRING, "size": _vector(3),
                            "expected_sha256": _STRING}}},
         "instances": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
             "type": "object", "additionalProperties": False, "required": ["id", "prototype", "position"],
             "properties": {"id": _STRING, "prototype": _STRING, "position": _vector(3), "yaw_degrees": _NUMBER,
                            "phase": {"type": "number", "minimum": 0, "exclusiveMaximum": 1},
                            "speed": {"type": "number", "exclusiveMinimum": 0}, "components": {"type": "object"}}}},
         "budgets": {"type": "object", "additionalProperties": False, "properties": {
             key: {"type": "integer", "minimum": 0} for key in (
                 "max_draws", "max_triangles", "max_resident_bytes", "max_glb_bytes")}}},
        ("prototypes", "instances", "horizon_s"),
    ),
    "blinder_compile_world": Operation(
        "world.compile_world",
        "Build a USD master with streamable payloads and matching runtime cell JSON from paired, "
        "self-contained Y-up metre GLB/USDZ assets. Cells use X/Z origin; yaw is about +Y. "
        "point_instancing=true packs bounded static cells without collision boxes into USD PointInstancers. "
        "Optional prototype collision_boxes are fixed local Y-up metre boxes (full size) attached to each "
        "placement as invisible USD Physics colliders and included in the runtime JSON and streaming bounds. "
        "Pass a trusted previous_dir to reuse verified, unchanged cell layers.",
        {"output_dir": _STRING, "previous_dir": _STRING, "cell_size": {"type": "number", "default": 32},
         "point_instancing": _BOOL,
         "prototypes": {"type": "object", "additionalProperties": {
             "type": "object", "properties": {"glb": _STRING, "usdz": _STRING,
                 "collision_boxes": {"type": "array", "minItems": 1, "items": {
                     "type": "object", "additionalProperties": False, "required": ["id", "center", "size"],
                     "properties": {"id": _STRING, "center": _vector(3), "size": _vector(3)},
                 }}},
             "additionalProperties": False, "required": ["glb", "usdz"],
         }},
         "instances": {"type": "array", "minItems": 1, "items": {
             "type": "object", "required": ["id", "prototype", "position"], "additionalProperties": False,
             "properties": {"id": _STRING, "prototype": _STRING, "position": _vector(3),
                            "scale": {"type": "number"}, "yaw_degrees": {"type": "number"},
                            "components": {"type": "object"}},
         }}},
        ("output_dir", "prototypes", "instances"),
    ),
    "blinder_query_payloads": Operation(
        "world.query_payloads",
        "Plan cell residency for a Y-up world-space box [min_xyz, max_xyz] in metres. Pass the last "
        "overlap list as prior_ids to get load/unload deltas. Unbounded cells stay resident. "
        "Stale cells are never culled; rebuild them before loading. No stage or scene changes.",
        {"world_dir": _STRING, "load_aabb": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2},
         "prior_ids": {"type": "array", "items": _STRING}},
        ("world_dir", "load_aabb"), read_only=True,
    ),
    "blinder_check_world_clearance": Operation(
        "world_clearance.check",
        "Sweep a world-axis-aligned actor box (full XYZ size) between bottom-center feet positions in Y-up "
        "metres. Report the first intersected static collision box per zero-based segment and fractional "
        "entry/exit times. Face contact within 1 nm is allowed. Checks authored proxies only, not floors "
        "for support, rendered geometry, moving objects or engine physics margins.",
        {"world_dir": _STRING, "size": _vector(3),
         "feet": {"type": "array", "minItems": 2, "maxItems": 256, "items": _vector(3)}},
        ("world_dir", "feet", "size"), read_only=True,
    ),
    "blinder_plan_world_route": Operation(
        "world_route.plan",
        "Find a level route for an axis-aligned box in a published Y-up world. Supply full XYZ size, "
        "bottom-center start and goal at equal height, XZ bounds [[minX,minZ],[maxX,maxZ]] for the feet "
        "and grid spacing in metres. Each leg is swept continuously against authored static proxies. "
        "Check found and instances_without_boxes; no floor, moving obstacle or render mesh tests. "
        "Failure to find a route at this spacing does not prove the world impassable.",
        {"world_dir": _STRING, "size": _vector(3), "start": _vector(3), "goal": _vector(3),
         "bounds": {"type": "array", "minItems": 2, "maxItems": 2, "items": _vector(2)},
         "spacing": {"type": "number", "minimum": 1e-6}},
        ("world_dir", "size", "start", "goal", "bounds", "spacing"), read_only=True,
    ),
    "blinder_analyze_world_path": Operation(
        "world_path.analyze",
        "Estimate GLB streaming costs over up to 256 ordered Y-up load boxes in metres. Report peak and "
        "per-step placements, collisions, triangles, draws, mipmapped texture bytes and new GLB + cell bytes. "
        "staging_bytes includes textures of outgoing cells during each load. "
        "cache_scope=world shares identical GLBs while resident, cell models independent cell imports. "
        "batch_points assumes compatible opaque point cells only. Stale cells or reached GLBs block analysis. "
        "Optional lod models apply_delta then update_lod: one viewer xyz per box, 0 <= near_m < far_m, "
        "tiers keyed by cell content key with each bake's directory and returned manifest_sha256. "
        "Optional actors pins a separately loaded moving layer. Count its files once on step zero and its "
        "instances, draws, triangles and texture residency on every step; no actor physics bodies. "
        "Not a device measurement or frustum test.",
        {"world_dir": _STRING, "load_aabbs": {"type": "array", "minItems": 1, "maxItems": 256,
             "items": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2}},
         "batch_points": _BOOL, "cache_scope": {"type": "string", "enum": ["world", "cell"]},
         "basis_target": _BASIS_TARGET,
         "actors": {"type": "object", "additionalProperties": False, "required": ["directory", "manifest_sha256"],
                    "properties": {"directory": _STRING, "manifest_sha256": _STRING}},
         "lod": {"type": "object", "additionalProperties": False,
                 "required": ["viewers", "near_m", "far_m", "tiers"], "properties": {
                     "viewers": {"type": "array", "items": _vector(3), "minItems": 1, "maxItems": 256},
                     "near_m": {"type": "number", "minimum": 0}, "far_m": {"type": "number", "minimum": 0},
                     "tiers": {"type": "object", "additionalProperties": {
                         "type": "object", "additionalProperties": False,
                         "required": ["directory", "manifest_sha256"],
                         "properties": {"directory": _STRING, "manifest_sha256": _STRING},
                     }},
                 }},
         "budgets": {"type": "object", "additionalProperties": False, "properties": {
             key: {"type": "integer", "minimum": 0} for key in (
                 "max_cells", "max_instances", "max_collision_boxes", "max_draws", "max_triangles",
                 "max_resident_bytes", "max_staging_bytes", "max_load_bytes")}}},
        ("world_dir", "load_aabbs"), read_only=True,
    ),
    "blinder_build_cell_hlod": Operation(
        "world_hlod.build",
        "Bake one trusted, bounded, static point cell into a world-space GLB and hlod.json. "
        "Opaque untextured flat PBR triangles keep node and placement scale and yaw. Shared factors "
        "become one draw, with base color in COLOR_0 when it differs. Normals use the inverse transpose "
        "and a negative determinant flips winding. Rejects stale, unbounded, textured, or non-point cells. "
        "Writes the new output directory atomically. Keep the returned manifest_sha256 separately to "
        "pin hlod.json for runtime tier switching. No scene import or triangle simplification.",
        {"world_dir": _STRING, "key": _STRING, "output_dir": _STRING},
        ("world_dir", "key", "output_dir"),
    ),
    "blinder_bake_impostor": Operation(
        "impostor.bake_impostor",
        "Bake a prelit orthographic impostor atlas of one static mesh and its static mesh children. "
        "Cameras orbit +Z at elevation 0, azimuth 0 from -Y, on a transparent background. "
        "A fixed world sun shades every tile. The atlas is not relightable: display the selected "
        "tile unlit as a far stand-in, such as a Lumen Lane tree. Not for close-ups, wind, skinning, "
        "or a moving sun. output_dir must not already exist. The package is written "
        "in a unique directory beside it and renamed into place in one step, with "
        "no overwrite. A failure removes that directory and restores the scene. "
        "manifest_digest is the SHA-256 of the exact impostor.json bytes, including "
        "the trailing newline. receipt remains the manifest hash with that field removed. "
        "Rejects animated, modified, hidden, linked, or empty targets and leaves the scene unchanged.",
        {"output_dir": _STRING, "target": _STRING,
         "views": {"type": "integer", "minimum": 4, "maximum": 16},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 128},
         "padding": {"type": "integer", "minimum": 1, "maximum": 8},
         "samples": {"type": "integer", "minimum": 1, "maximum": 4},
         "holdout_azimuths": {"type": "array", "maxItems": 2, "items": {"type": "number"}}},
        ("output_dir", "target"),
    ),
    "blinder_repack_impostor": Operation(
        "impostor.repack_impostor",
        "Replace a blinder_bake_impostor package's lighting with target-renderer captures in a new "
        "output_dir. Keep the original manifest_digest. Render one transparent orthographic 8-bit "
        "straight RGBA sRGB PNG per manifest azimuth_deg, matching its frame, axes and tile size. "
        "Include each file's SHA-256. Reject missing views and silhouettes below min_iou (default 0.8). "
        "The new atlas is prelit and must be drawn unlit. No live scene required.",
        {"source_dir": _STRING, "manifest_digest": _STRING, "output_dir": _STRING, "min_iou": _UNIT,
         "captures": {"type": "array", "minItems": 4, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["azimuth_deg", "filepath", "sha256"],
             "properties": {"azimuth_deg": _NUMBER, "filepath": _STRING, "sha256": _STRING},
         }}},
        ("source_dir", "manifest_digest", "output_dir", "captures"),
    ),
    "blinder_inspect_gltf": Operation(
        "gltf_document.inspect",
        "Inventory a glTF 2.0 or GLB document, including required extensions, variants, material indices, "
        "clips and revision hash. extension_report lists known Khronos, archived, and vendor extension "
        "objects by location (root, asset, scene, node, mesh, primitive, material, texture, image, buffer, "
        "bufferView, accessor, animation) with their key fields. extensionsUsed-only flags such as "
        "GODOT_single_root are included. Page a section named in counts (e.g. meshes for accessor indices). "
        "lights pages the KHR_lights_punctual array. Data URIs are elided. resources=true hashes local "
        "buffer and image files. audit=true attaches gltf_audit, a binary check of normals, tangents, "
        "triangle winding, and texture-coordinate bindings. No scene import.",
        {"filepath": _STRING, "section": _STRING, "start": _INT, "limit": _INT, "resources": _BOOL,
         "audit": _BOOL,
         "max_normal_tangent_dot": {**_NUMBER, "exclusiveMinimum": 0}},
        ("filepath",), read_only=True,
    ),
    "blinder_audit_gltf": Operation(
        "gltf_audit.audit_gltf",
        "Read a .glb or .gltf file and audit active-scene mesh primitives without importing a scene. "
        "Checks normal and tangent finiteness, unit length, tangent handedness, |N·T| orthogonality, "
        "triangle winding against vertex normals, closed-shell signed volume, and material texCoord "
        "bindings including KHR_texture_transform. Draco and meshopt primitives are decoded. An "
        "undecodable primitive is reported as skipped and does not abort the rest of the file.",
        {"filepath": _STRING,
         "max_normal_tangent_dot": {**_NUMBER, "exclusiveMinimum": 0},
         "max_unit_error": {**_NUMBER, "exclusiveMinimum": 0},
         "require_tangents_for_normal_map": _BOOL,
         "max_offenders": {**_INT, "minimum": 1, "maximum": 256},
         "scene": _INT},
        ("filepath",), read_only=True,
    ),
    "blinder_read_gltf_accessor": Operation(
        "gltf_data.read_accessor",
        "Read up to 1024 elements (default 64) by accessor index, one array per element. Matrices are "
        "column-major. raw=true disables normalization. Local resources only. Native meshopt and Draco "
        "triangle streams share a 256 MiB data budget per request. Draco decodes the mesh before paging. "
        "Supply mesh and primitive indices to disambiguate shared Draco accessors.",
        {"filepath": _STRING, "index": _INT, "start": _INT, "limit": _INT, "raw": _BOOL,
         "mesh": _INDEX, "primitive": _INDEX},
        ("filepath", "index"), read_only=True,
    ),
    "blinder_sample_gltf": Operation(
        "gltf_animation.sample",
        "Sample native glTF local animation channels at seconds, clamped to each track. Optional paths "
        "select JSON pointers, e.g. /nodes/0/rotation or /cameras/0/perspective/yfov. "
        "Returns XYZW for rotations. Use blinder_sample_gltf_vertices for evaluated skinning.",
        {"filepath": _STRING, "animation": _INT, "paths": _NAMES,
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "animation", "seconds"), read_only=True,
    ),
    "blinder_sample_gltf_vertices": Operation(
        "gltf_vertices.sample",
        "Probe selected glTF POSITION accessor rows in world metres (Y up) without importing a scene. "
        "Returns positions[time][vertex][xyz] in request order after morphs, skinning and parent motion. "
        "Use node and primitive indices, not triangle offsets. Omit animation for static defaults. "
        "Supply instance for EXT_mesh_gpu_instancing. Supports Draco TRIANGLES. At most 16384 vertex-time pairs.",
        {"filepath": _STRING, "node": _INDEX, "primitive": _INDEX, "animation": _INDEX, "instance": _INDEX,
         "vertices": {"type": "array", "items": _INDEX, "minItems": 1, "maxItems": 1024},
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "node", "vertices", "seconds"), read_only=True,
    ),
    "blinder_sample_usd_vertices": Operation(
        "usd_projection.sample",
        "Probe USD mesh point indices at stage time_codes (not seconds). Returns positions[time][vertex][xyz] "
        "in request order in glTF world metres (Y up) for comparison with blinder_sample_gltf_vertices. "
        "Includes point animation, UsdSkel blends, joints and ancestors, not subdivision or displacement. "
        "Use an absolute mesh prim_path. Up to 16384 returned pairs and 4M evaluated point-poses.",
        {"filepath": _STRING, "prim_path": _STRING,
         "vertices": {"type": "array", "items": _INDEX, "minItems": 1, "maxItems": 1024},
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "prim_path", "vertices", "time_codes"), read_only=True,
    ),
    "blinder_compare_gltf_lod": Operation(
        "gltf_lod.compare",
        "Check two delivered glTF TRIANGLES primitives against max_distance in world metres (Y up). "
        "Select node and optional primitive (default 0), animation index (omit for default pose) and GPU "
        "instance per file. At each time in seconds, probe vertices, edge midpoints and face centers "
        "against the other surface in both directions, without alignment. Reports worst pose and location. "
        "Sampled geometry only, not a continuous bound. Up to 1M vertex-poses and 500k triangle-poses per side.",
        {"reference": _GLTF_SURFACE, "candidate": _GLTF_SURFACE,
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256},
         "max_distance": {**_NUMBER, "minimum": 0}},
        ("reference", "candidate", "seconds", "max_distance"), read_only=True,
    ),
    "blinder_derive_gltf": Operation(
        "gltf_document.derive",
        "Edit static node TRS (rotation XYZW), optional KHR_node_visibility, KHR_node_selectability and "
        "KHR_node_hoverability flags, PBR factors, KHR_texture_transform on existing core "
        "PBR texture slots, existing camera or KHR_lights_punctual parameters, "
        "set a KHR_materials_variants default, append variants for existing primitives, append a "
        "KHR_xmp_json_ld packet, or derive a flat unlit "
        "fallback from style_path on untextured "
        "materials. Material extensions also merge KHR_materials_retroreflection "
        "(retroreflectionFactor, retroreflectionRoughnessFactor, retroreflectionTexture) and archived "
        "KHR_materials_pbrSpecularGlossiness factors and texture infos. extension_edits merges vendor "
        "payloads at a documented attachment point and can mark one extension required. splats writes "
        "KHR_gaussian_splatting on a POINTS primitive, including official and underscore splat attributes. "
        "interactivity appends or edits KHR_interactivity graphs, declarations, nodes, variables, events, "
        "types, and the selected graph index. migrate_xmp copies legacy KHR_xmp packets into "
        "KHR_xmp_json_ld and retargets packet indices. Known extensions stay in place during strict edits, "
        "including extensionsUsed, extensionsRequired, extra accessors, and bufferViews. "
        "Node flags and XMP packets are optional extensions: they are added to extensionsUsed "
        "and left out of extensionsRequired. Cameras are merged by index and must match perspective or orthographic. Punctual lights "
        "are merged by index: point, directional and spot color, intensity, range and cone angles. "
        "Write a sibling in the original format. Keeps binary payloads and indices without scene conversion. "
        "dense_sparse appends dense copies of sparse accessors (32 MiB maximum) for loaders with "
        "sparse/interleaved issues. strict rejects opaque extensions and needs expected_resources from "
        "inspection's resource_sha256 for external buffers/images.",
        {"filepath": _STRING, "output": _STRING, "expected_sha256": _STRING, "variant": _STRING,
         "variants": {
             "type": "array", "minItems": 1,
             "description": "Append KHR_materials_variants names and primitive mappings. Does not change "
                            "the active material; pass variant to select one. Not together with variant.",
             "items": {
                 "type": "object", "additionalProperties": False, "required": ["name", "bindings"],
                 "properties": {
                     "name": _STRING,
                     "bindings": {"type": "array", "minItems": 1, "items": {
                         "type": "object", "additionalProperties": False,
                         "required": ["mesh", "primitive", "material"],
                         "properties": {"mesh": _INT, "primitive": _INT, "material": _INT},
                     }},
                 },
             },
         },
         "dense_sparse": _BOOL, "strict": _BOOL, "expected_resources": {"type": "object", "additionalProperties": _STRING},
         "add_animation": {
             "type": "object", "additionalProperties": False, "required": ["name", "channels"],
             "description": "Append a named native clip. Times in seconds. Path: /nodes/i/translation, "
                            "rotation (XYZW), scale or weights. KHR_animation_pointer also supports existing "
                            "emissive or metallic-roughness factors under /materials/i, /cameras/i/perspective/yfov "
                            "(radians), and /extensions/KHR_lights_punctual/lights/i/color or intensity. "
                            "One vector per key, including [scalar]. CUBICSPLINE takes in tangent, value, "
                            "out tangent per key. Pointer ranges include interior spline extrema.",
             "properties": {"name": _STRING, "channels": {"type": "array", "minItems": 1, "items": {
                 "type": "object", "additionalProperties": False, "required": ["path", "times", "values"],
                 "properties": {
                     "path": _STRING, "times": {"type": "array", "items": _NUMBER, "minItems": 1},
                     "values": {"type": "array", "items": {"type": "array", "items": _NUMBER}},
                     "interpolation": {"type": "string", "enum": ["STEP", "LINEAR", "CUBICSPLINE"]},
                 },
             }}},
         },
         "nodes": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["index"],
             "properties": {
                 "index": _INT, "translation": _vector(3), "rotation": _vector(4), "scale": _vector(3),
                 "extensions": gltf_document.NODE_EXTENSIONS,
                 "instances": {
                     "type": "array", "minItems": 1,
                     "description": "Replace this node's single draw with EXT_mesh_gpu_instancing copies, "
                                    "relative to its transform. ID order is in extras.blinder_instances.ids.",
                     "items": {"type": "object", "required": ["id", "translation"], "additionalProperties": False,
                               "properties": {"id": _STRING, "translation": _vector(3),
                                              "rotation": _vector(4), "scale": _vector(3)}},
                 },
             },
         }},
         "materials": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["index"],
             "properties": {
                 "index": {"type": "integer"}, "baseColorFactor": _vector(4),
                 "metallicFactor": {"type": "number"}, "roughnessFactor": {"type": "number"},
                 "emissiveFactor": _vector(3), "doubleSided": _BOOL,
                 "extensions": gltf_materials.SCHEMA,
                 "texture_transforms": gltf_materials.TEXTURES,
                 "style_path": _STRING,
             },
         }},
         "cameras": {"type": "array", "items": gltf_optics.CAMERA},
         "lights": {"type": "array", "items": gltf_optics.LIGHT},
         "xmp": gltf_document.XMP,
         "extension_edits": {"type": "array", "minItems": 1, "items": gltf_extensions.EDIT},
         "splats": gltf_extensions.SPLATS,
         "interactivity": gltf_extensions.INTERACTIVITY_EDIT,
         "migrate_xmp": _BOOL,
        },
        ("filepath", "output", "expected_sha256"),
    ),
    "blinder_project_reference": Operation(
        "reference_project.project",
        "Fuse calibrated images into color.png (sRGB) and mapped/observed/unseen masks on one active UV tile. "
        "Use positive-depth perspective projections with top-left pixels; optional masks are white or alpha "
        "cutouts. Supply a registered white diffuse pass for every image to divide out diffuse lighting. "
        "Other renderable meshes occlude. Writes a new directory; does not reassign materials.",
        {"target": _STRING, "output_dir": _STRING,
         "resolution": {"type": "integer", "minimum": 16, "maximum": 2048, "default": 512},
         "candidates": {"type": "array", "maxItems": 16,
                        "description": "Rank possible next views by visible missing texels weighted by "
                                       "cosine squared. Each resolution is [width,height] in pixels.",
                        "items": {"type": "object", "additionalProperties": False,
                                  "required": ["name", "projection", "resolution"],
                                  "properties": {"name": _STRING, "projection": _VIEW["properties"]["projection"],
                                                 "resolution": {"type": "array", "items": {**_INT, "minimum": 1},
                                                                "minItems": 2, "maxItems": 2}}}},
         "views": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["image", "projection"],
             "properties": {**_VIEW["properties"], "image": _STRING, "white_reference": _STRING},
         }}}, ("target", "views", "output_dir"),
    ),
    "blinder_project_gnm_skin": Operation(
        "reference_project.project_gnm_skin",
        "Project one portrait onto the skin faces of a GNM head, UDIM tile 1001. "
        "The camera is the fitted GNM camera stored on the scene camera, or the named camera. "
        "Writes the same color and mask maps as blinder_project_reference. Does not reassign materials.",
        {
            "target": _STRING,
            "image": _STRING,
            "output_dir": _STRING,
            "camera": _STRING,
            "resolution": {"type": "integer", "minimum": 16, "maximum": 2048, "default": 512},
        },
        ("target", "image", "output_dir"),
    ),
    "blinder_probe_pixels": Operation(
        "pixel_probe.probe",
        "Trace top-left image coordinates (pixel centers at half-integers) to the nearest evaluated "
        "triangle, UV, material, runtime ID, recipe pointers and surface anchor. Null for misses. Ignores opacity "
        "and instances. For orthographic cameras supply the world-space direction into the image.",
        {"projection": _VIEW["properties"]["projection"], "direction": _vector(3), "targets": _NAMES,
         "pixels": {"type": "array", "minItems": 1, "maxItems": 256, "items": _vector(2)}},
        ("projection", "pixels"), read_only=True,
    ),
    "blinder_track_anchors": Operation(
        "surface_anchor.track",
        "Follow probe anchors at fractional scene frames (default current; max 4096 anchor/frame pairs). "
        "Returns world position, geometric normal, active UV and material, or lost/ambiguous per point. "
        "Recipe scene and node IDs survive renames; anchors without both are session-local. Supply a fixed "
        "projection for top-left pixels and geometric visibility against all meshes, ignoring opacity and "
        "instances. Orthographic cameras need direction. Restores the current frame.",
        {"anchors": _ANCHORS, "frames": _FRAMES, "projection": _VIEW["properties"]["projection"],
         "direction": _vector(3)}, ("anchors",), read_only=True,
    ),
    "blinder_transfer_anchors": Operation(
        "surface_anchor.transfer",
        "Bind probe anchors to the nearest compatible surface of another live mesh (target name) at "
        "bind_frame (default current). Verify the same corner weights across optional fractional frames. "
        "Distances are in world units. Reports lost or ambiguous instead of returning a failed attachment. "
        "Both meshes must be present and aligned. Restores the current frame.",
        {"anchors": _ANCHORS, "target": _STRING, "bind_frame": _SAMPLE_FRAME, "frames": _FRAMES,
         "max_distance": {**_NUMBER, "exclusiveMinimum": 0},
         "max_normal_degrees": {**_NUMBER, "minimum": 0, "maximum": 180, "default": 30},
         "ambiguity_distance": {**_NUMBER, "minimum": 0, "default": 1e-6,
                                "description": "Extra distance from the closest match to look for ties."}},
        ("anchors", "target", "max_distance"), read_only=True,
    ),
    "blinder_calibrate_camera": Operation(
        "reconstruct.calibrate",
        "Fit a pinhole world-to-pixel projection from at least six matching non-coplanar XYZ and "
        "top-left-origin pixel landmarks. Returns reprojection errors; use undistorted input.",
        {"world": {"type": "array", "items": _vector(3), "minItems": 6},
         "pixels": {"type": "array", "items": _vector(2), "minItems": 6}},
        ("world", "pixels"), read_only=True,
    ),
    "blinder_undistort_reference": Operation(
        "lens.undistort_reference",
        "Remove supplied Brown-Conrady distortion (k1, k2, p1, p2, k3) from one reference image. "
        "Intrinsics fx, fy, cx, cy use top-left pixel units with centers at half-integers, matching "
        "calibrated camera fits. Coefficients are not estimated. Writes a same-size image and a "
        "conservative validity mask, and returns the ideal pinhole and coverage for board fit, "
        "profile fit and projection. Color is premultiplied in linear light and written as "
        "straight-alpha 8-bit sRGB. Categorical masks use nearest samples. HDR float input is rejected.",
        {"image": _STRING, "output_dir": _STRING, "intrinsics": _INTRINSICS,
         "distortion": _DISTORTION,
         "categorical": {
             **_BOOL,
             "description": "Nearest-neighbor for label or silhouette masks. Color images stay premultiplied bilinear.",
         }},
        ("image", "output_dir", "intrinsics", "distortion"),
    ),
    "blinder_detect_board": Operation(
        "board_detect.detect_board",
        "Measure a checkerboard in an image from four rough INNER corner hints. Supply [columns,rows] "
        "of intersections and the side length of one square. Order the hints by board coordinates "
        "(0,0), (last,0), (last,last), (0,last) consistently across views, not by image orientation. "
        "Use top-left pixel coordinates with centers at half-integers. Pass the returned view directly "
        "to blinder_fit_board. Occluded or ambiguous marks are omitted, not interpolated.",
        {"image": _STRING, "name": _STRING,
         "grid": {"type": "array", "items": {"type": "integer", "minimum": 3},
                  "minItems": 2, "maxItems": 2},
         "square_size": {"type": "number", "exclusiveMinimum": 0},
         "corners": {"type": "array", "items": _vector(2), "minItems": 4, "maxItems": 4}},
        ("image", "name", "grid", "square_size", "corners"), read_only=True,
    ),
    "blinder_pose_board": Operation(
        "board_fit.pose_board",
        "Locate one new view of a flat XY board using a fixed lens. Supply a view from blinder_detect_board "
        "or 6+ board marks and top-left pixel pairs. Use known intrinsics, or reuse intrinsics and distortion "
        "from blinder_fit_board. Omit distortion for corrected images. Returns an ideal projection, camera "
        "pose, rejected indices and errors in the original input pixels. Check warnings for weak orientation "
        "or radial residuals. If alternate_pose is present, compare both at an off-plane point. "
        "sigma_px sets the assumed measurement noise, not the inlier cutoff.",
        {"view": _BOARD_VIEW, "intrinsics": _INTRINSICS, "distortion": _DISTORTION,
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": .5},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 2}},
        ("view", "intrinsics"), read_only=True,
    ),
    "blinder_fit_board": Operation(
        "board_fit.fit_board",
        "Recover camera poses and one shared unknown focal length from a measured flat XY board. "
        "Provide 6+ matching marks per view, spread across the board; include oblique views. "
        "By default the marks are undistorted, the lens is centered, and pixels are square. "
        "Set estimate_distortion to fit one shared Brown-Conrady k1, plus k2 when the radial "
        "sample is well conditioned. Intrinsics and distortion are then ready for "
        "blinder_undistort_reference. Tangential terms and k3 stay zero. Returns projections in "
        "board units, uncertainty and rejected observations. Use with triangulate_landmarks or "
        "project_silhouette.",
        {"resolution": {"type": "array", "items": {"type": "integer", "minimum": 1},
                        "minItems": 2, "maxItems": 2},
         "views": {"type": "array", "minItems": 2, "maxItems": 16, "items": _BOARD_VIEW},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 2},
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": .5},
         "estimate_principal_point": {
             **_BOOL, "default": False,
             "description": "With estimate_distortion, solve for the optical center rather than fixing it at "
                            "the image center. Use three or more varied oblique views of the same lens.",
         },
         "estimate_distortion": {
             **_BOOL,
             "description": "Opt in to a shared k1 fit, and k2 when that coefficient is identifiable. "
                            "Default keeps the pinhole model.",
         }},
        ("views", "resolution"), read_only=True,
    ),
    "blinder_triangulate_landmarks": Operation(
        "landmarks.triangulate",
        "Recover named 3D points from matching top-left [x,y] pixel observations. Each calibrated 3x4 "
        "camera maps XYZ to homogeneous pixels with positive depth. Omit hidden points. Returns inliers, "
        "reprojection errors, unresolved IDs and uncertainty assuming fixed cameras. Supply a known "
        "distance between two IDs to estimate meters per scene unit. No scene changes.",
        {"views": {"type": "array", "minItems": 2, "maxItems": 16, "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "projection", "pixels"],
            "properties": {"name": _STRING, "projection": _VIEW["properties"]["projection"],
                           "pixels": {"type": "object", "additionalProperties": _vector(2)}},
        }},
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": 1},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 3},
         "measurement": {"type": "object", "additionalProperties": False, "required": ["between", "meters"],
                         "properties": {"between": {**_NAMES, "minItems": 2, "maxItems": 2},
                                        "meters": {"type": "number", "exclusiveMinimum": 0},
                                        "sigma_meters": {"type": "number", "minimum": 0}}}},
        ("views",), read_only=True,
    ),
    "blinder_fit_profile": Operation(
        "profile_fit.fit_profile",
        "Measure an upright cylinder or truncated cone from 2+ calibrated full-part masks. Use white on "
        "black or alpha cutouts. Returns editable Scene IR parameters, placement and per-view contour "
        "errors. Z axis parallel to part, positive camera depth. No scene changes.",
        {"views": {"type": "array", "minItems": 2, "maxItems": 16, "items": _VIEW},
         "kind": {"type": "string", "enum": ["cylinder", "cone"], "default": "cone"},
         "max_error_px": {"type": "number", "exclusiveMinimum": 0, "default": 2}},
        ("views",), read_only=True,
    ),
    "blinder_extract_mask": Operation(
        "photo_mask.extract_mask",
        "Threshold a studio photo against a plain backdrop. Select encoded RGB luma, max RGB or alpha. "
        "Pixels >= threshold are foreground before optional inversion. Dilate then erode with square "
        "neighborhoods clipped at image edges. Write a new grayscale PNG and report edge contacts.",
        {"image": _STRING, "output": _STRING, "threshold": {**_UNIT, "default": .19},
         "channel": {"type": "string", "enum": ["luma", "max", "alpha"], "default": "luma"},
         "invert": {**_BOOL, "default": False},
         **{key: {**_INT, "minimum": 0, "maximum": 32, "default": 0} for key in ("dilate_px", "erode_px")}},
        ("image", "output"),
    ),
    "blinder_extract_ortho_profiles": Operation(
        "organic.extract_ortho_profiles",
        "Extract longitudinal anatomical cross-section stations from 1-3 uncalibrated orthographic reference "
        "images (side/left/right, optional top, optional front/back). Handles RGBA transparent cutouts, plain "
        "light/dark backdrops (auto-detected when threshold is omitted), and binary masks. Returns world-scaled "
        "stations directly consumable by blinder_loft_organic.",
        {
            "views": {
                "anyOf": [
                    {
                        "type": "object",
                        "additionalProperties": {
                            "anyOf": [
                                _STRING,
                                {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["image"],
                                    "properties": {"image": _STRING},
                                },
                            ]
                        },
                    },
                    {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 6,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["view", "image"],
                            "properties": {
                                "view": {"type": "string", "enum": ["side", "left", "right", "front", "back", "top"]},
                                "image": _STRING,
                            },
                        },
                    },
                ],
            },
            "target_length_m": {"type": "number", "exclusiveMinimum": 0},
            "target_height_m": {"type": "number", "exclusiveMinimum": 0},
            "num_stations": {**_INT, "minimum": 3, "maximum": 512, "default": 24},
            "primary_axis": {"type": "string", "enum": ["X", "Y"], "default": "Y"},
            "threshold": _UNIT,
            "invert": {**_BOOL, "default": False},
            "min_aspect_ratio": {"type": "number", "exclusiveMinimum": 0, "maximum": 10, "default": 0.35},
        },
        ("views",),
        read_only=True,
    ),
    "blinder_loft_organic": Operation(
        "organic.create_profile_loft",
        "Create a closed, manifold, quad-dominant organic mesh object from cross-section stations "
        "(from blinder_extract_ortho_profiles or hand-authored spine/limb/tail/snout stations). "
        "Uses twist-free parallel-transport frames, optional superellipse/dorsal crest/ventral flatten, "
        "end caps, subdivision, X-mirror, and cylindrical UVs.",
        {
            "name": _STRING,
            "stations": {
                "type": "array",
                "minItems": 2,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["center", "rx"],
                    "properties": {
                        "t": _NUMBER,
                        "center": _vector(3),
                        "rx": {"type": "number", "exclusiveMinimum": 0},
                        "rz": {"type": "number", "exclusiveMinimum": 0},
                        "dorsal_z": _NUMBER,
                        "ventral_z": _NUMBER,
                        "superellipse": {"type": "number", "exclusiveMinimum": 0, "default": 2.0},
                        "dorsal_crest": {**_UNIT, "default": 0.0},
                        "ventral_flatten": {**_UNIT, "default": 0.0},
                        "twist_deg": {**_NUMBER, "default": 0.0},
                        "tangent": _vector(3),
                    },
                },
            },
            "ring_segments": {**_INT, "minimum": 4, "maximum": 256, "default": 20},
            "cap_ends": {"type": "string", "enum": ["rounded", "flat", "open"], "default": "rounded"},
            "smooth_shade": {**_BOOL, "default": True},
            "subdiv_levels": {**_INT, "minimum": 0, "maximum": 4, "default": 0},
            "mirror_x": {**_BOOL, "default": False},
            "auto_uv": {**_BOOL, "default": True},
            "location": {**_vector(3), "default": [0.0, 0.0, 0.0]},
            "material": _STRING,
        },
        ("name", "stations"),
    ),
    "blinder_merge_anatomical": Operation(
        "organic.merge_anatomical_parts",
        "Merge multiple intersecting/adjacent organic mesh parts into one seamless, watertight, manifold "
        "mesh via Voxel Remesh, anatomical seam smoothing, optional QuadriFlow retopology, and nearest-surface "
        "material preservation.",
        {
            "parts": _NAMES,
            "name": _STRING,
            "voxel_size": {"type": "number", "exclusiveMinimum": 0},
            "target_resolution": {**_INT, "minimum": 8, "maximum": 512, "default": 96},
            "adaptivity": {**_UNIT, "default": 0.0},
            "smooth_iterations": {**_INT, "minimum": 0, "maximum": 100, "default": 4},
            "smooth_factor": {**_UNIT, "default": 0.5},
            "quadriflow_faces": {**_INT, "minimum": 4},
            "preserve_materials": {**_BOOL, "default": True},
            "keep_originals": {**_BOOL, "default": False},
            "auto_uv": {**_BOOL, "default": False},
        },
        ("parts", "name"),
    ),
    "blinder_visual_hull": Operation(
        "reconstruct.visual_hull",
        "Create a mesh blockout by intersecting calibrated silhouettes. Each mask is white on black or "
        "alpha cut out. Supply 3x4 projection matrices mapping world XYZ to homogeneous top-left pixels "
        "with positive depth. Bounds are [min_xyz, max_xyz]. By default crops truncate geometry. "
        "For partial or noisy masks set consensus to count support separately from background and "
        "unseen voxels. Absolute scale is supplied. Surface nets round voxel edges.",
        {"name": _STRING, "views": {"type": "array", "minItems": 2, "items": _VIEW},
         "bounds": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2},
         "resolution": {"type": "integer", "minimum": 8, "maximum": 640, "default": 64,
                        "description": "Above 160 requires strict upright orthographic blocks; maximum 128M voxels."},
         "surface": {"type": "string", "enum": ["blocks", "nets"], "default": "blocks"},
         "consensus": {"type": "object", "additionalProperties": False, "required": ["min_support"],
                       "description": "2–128 views. Keep centers with at least min_support foreground votes "
                                      "and at most max_background in-frame contradictions. Cropped views abstain.",
                       "properties": {"min_support": {**_INT, "minimum": 2, "maximum": 128},
                                      "max_background": {**_INT, "minimum": 0, "maximum": 126, "default": 0}}}},
        ("name", "views", "bounds"),
    ),
    "blinder_revise_motion": Operation(
        "scene_ir.revise_motion",
        "Replace complete existing object transform tracks by name, and/or runtime component maps by "
        "stable ID. Preserve the channel set and scene range. Preview first, then pass before as "
        "expected_revision. Reports moving descendants; does not rebuild geometry or materials. Repeat "
        "surface_lock on preview and apply to reject motion that moves protected points beyond tolerance.",
        {"tracks": {"type": "object", "additionalProperties": {
            "type": "object", "additionalProperties": False, "required": ["keyframes"],
            "properties": {
                "interpolation": _STRING,
                "keyframes": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["frame"],
                    "properties": {"frame": _INT, "location": _vector(3), "scale": _vector(3),
                                   "rotation": _vector(3), "rotation_degrees": _vector(3)},
                }},
            },
        }},
         "components": {"type": "object", "additionalProperties": {"type": "object"}},
         "surface_lock": {
             "type": "object", "additionalProperties": False,
             "description": "Compare probe anchor positions (world units) and geometric normals before and "
                            "after this edit at the supplied frames only. Preview returns surface_lock.ok.",
             "required": ["anchors", "frames", "max_distance", "max_normal_degrees"],
             "properties": {"anchors": _ANCHORS, "frames": _FRAMES,
                            "max_distance": {**_NUMBER, "minimum": 0},
                            "max_normal_degrees": {**_NUMBER, "minimum": 0, "maximum": 180}},
         },
         "expected_revision": _STRING, "preview": _BOOL},
        (),
    ),
    "blinder_revise_materials": Operation(
        "scene_ir.revise_materials",
        "Replace authored PBR definitions by name without recompiling the model. Use preview=true to get "
        "affected objects and pass the returned before hash as expected_revision to apply. Use absolute "
        "texture paths. The hash tracks the authored recipe, not arbitrary Python edits or file contents.",
        {"materials": {"type": "object", "additionalProperties": {"type": "object"}},
         "expected_revision": _STRING, "preview": _BOOL},
        ("materials",),
    ),
    "blinder_bundle_recipe": Operation(
        "recipe_bundle.bundle",
        "Snapshot a .blinder.json recipe and its external inputs into a new directory: scene.blinder.json, "
        "resources.json, and content-addressed files under resources/. Preserves runtime IDs, geometry, motion, "
        "and PBR roles. Relative and absolute images, UDIM tile groups, and an HDRI path are copied and rewritten "
        "relative to the bundle. Identical bytes are stored once. Imports must be self-contained GLB files. "
        "Scheduled exports are omitted and reported as a loss. Shader-graph images and other unsupported file "
        "slots are refused. expected_sha256 is the SHA-256 of the source file bytes. The manifest has no "
        "machine-local paths. The live scene is unchanged.",
        {"filepath": _STRING, "output_dir": _STRING, "expected_sha256": _STRING},
        ("filepath", "output_dir"),
    ),
    "blinder_generate_image": Operation(
        "image_gen.generate",
        "Generate a reference image, concept sheet, or tileable texture with a host-configured "
        "HTTP endpoint or local CLI. Unconfigured, timed-out, and backend failures return "
        "ok false with a code and error. Pass load_image, material, or object to attach the "
        "written PNG or JPEG to the current scene.",
        {
            "prompt": {**_STRING, "description": "Image or texture prompt."},
            "negative_prompt": {**_STRING, "description": "Optional negative prompt forwarded to the backend."},
            "width": {"type": "integer", "minimum": 16, "maximum": 4096, "description": "Pixel width. Default 1024."},
            "height": {"type": "integer", "minimum": 16, "maximum": 4096, "description": "Pixel height. Default 1024."},
            "seed": {"type": "integer", "description": "Optional generation seed."},
            "tileable": {**_BOOL, "description": "Ask the backend for a tileable texture. Default false."},
            "reference_image": {**_STRING, "description": "Optional reference image path sent to the backend."},
            "output_path": {**_STRING, "description": "Optional PNG or JPEG path. A temporary file is used when omitted."},
            "url": {**_STRING, "description": "HTTP endpoint. Overrides BLINDER_IMAGE_GEN_URL. OpenAI-compatible /v1/images/generations or a local JSON endpoint."},
            "command": {**_STRING, "description": "Local CLI command. Overrides BLINDER_IMAGE_GEN_CMD."},
            "generator_timeout_s": {"type": "number", "exclusiveMinimum": 0, "description": "Seconds to wait for the generator. Overrides BLINDER_IMAGE_GEN_TIMEOUT. Default 120."},
            "load_image": {**_BOOL, "description": "Load the written image as a Blinder image datablock. Default false."},
            "image_name": {**_STRING, "description": "Optional image datablock name. Implies load_image."},
            "material": {**_STRING, "description": "Material to create or replace with the image as base color."},
            "object": {**_STRING, "description": "Mesh object that receives the material."},
        },
        ("prompt",),
    ),
    "blinder_providers": Operation(
        "providers.catalog", "List host-configured generators, supported tasks, output types and parameter schemas.",
        {}, (), read_only=True,
    ),
    "blinder_submit_job": Operation(
        "providers.submit", "Run an installed provider independently of the current scene. "
        "Returns a job ID for status and cancellation. Input files may be sent to an external model.",
        {"provider": _STRING, "task": _STRING, "parameters": {"type": "object"},
         "inputs": {"type": "array", "items": _STRING}},
        ("provider", "task"),
    ),
    "blinder_job_status": Operation(
        "providers.status",
        "Read a provider job's state and completed artifact paths relative to directory. "
        "Every status includes queued_ms, the milliseconds spent waiting before the provider started, "
        "and lease, which is \"gpu\" while that job holds the single GPU lease and null otherwise. "
        "Each completed artifact also includes absolute_path. "
        "A running job includes fraction from 0 to 1 when the provider writes progress. "
        "Direct3D-V3 also reports stage (starting, vecshape, enhance, sampling-512, "
        "sampling-1024, sampling-1536, or export) and, during sampling, step and steps. "
        "When that job's parameters set import_mesh, the first completed status imports "
        "the mesh into the current scene and returns imported_objects. "
        "A gnm_predict job imports the fitted head on the first completed status unless "
        "import_to_scene is false, and a later status returns the same imported_objects. "
        "An actionmesh_v2 job imports the animated mesh on the first completed status unless "
        "import_mesh is false, and a later status returns the same imported_objects.",
        {"job_id": _STRING}, ("job_id",), read_only=True,
    ),
    "blinder_cancel_job": Operation(
        "providers.cancel", "Request cancellation of a queued or running job. Poll status until terminal.",
        {"job_id": _STRING}, ("job_id",),
    ),
    "blinder_plan_delivery": Operation(
        "delivery.plan",
        "Preflight a package without writing files. Lists animated objects, cameras, lights, morphs, "
        "disabled features and blocking requirements.",
        _DELIVERY, ("profile",), read_only=True,
    ),
    "blinder_publish_asset": Operation(
        "delivery.publish",
        "Export locally to a NEW directory, with strict QA, required feature checks on the written file "
        "and a SHA-256 manifest. Provide UVs before publishing. No network access.",
        {**_DELIVERY, "output_dir": _STRING, "qa_preset": _STRING},
        ("output_dir", "profile"),
    ),
    "blinder_bake_cage": Operation(
        "bake.cage",
        "Generate a topology-matched Cycles bake cage with automatic per-material extrusion and "
        "self-intersection clamping (action='generate'), or analyze world-space BVH ray coverage "
        "from a cage/extruded target onto high-poly sources (action='analyze_coverage').",
        {
            "action": {
                "type": "string",
                "enum": ["generate", "analyze_coverage"],
                "default": "generate",
                "description": "'generate' creates a bake cage mesh; 'analyze_coverage' checks ray hit rates and miss diagnostics.",
            },
            "target": _STRING,
            "extrusion": {**_NUMBER, "minimum": 0},
            "material_slots": {"type": "array", "items": {"type": ["string", "integer"]}, "minItems": 1},
            "per_material_extrusion": {"type": "object", "additionalProperties": {**_NUMBER, "minimum": 0}},
            "smooth_normals": {**_BOOL, "default": True},
            "clamp_self_intersections": {**_BOOL, "default": True},
            "auto_scale_factor": {**_NUMBER, "exclusiveMinimum": 0, "default": 0.015},
            "name": _STRING,
            "source_objects": _NAMES,
            "cage_object": _STRING,
            "cage_extrusion": {**_NUMBER, "minimum": 0, "default": 0.05},
            "max_ray_distance": {**_NUMBER, "minimum": 0, "default": 0.0},
            "source_map": {"type": "object", "additionalProperties": _NAMES},
            "samples_per_face": {**_INT, "minimum": 1},
        },
        ("target",),
    ),
    "blinder_verify_delivery": Operation(
        "delivery_verify.blinder_verify_delivery",
        "Re-open a published directory after it has been moved. Check the delivery.json SHA-256, "
        "listed files including external glTF resources, feature counts, named clips, the profile "
        "filename, and the runtime sidecar scene id and bindings when one was published. Pass budgets "
        "to recheck equal or stricter glTF limits with the recorded Basis target. Pass profile "
        "realitykit to also check Apple USDZ shader, texture, skinning, blendshape, and archive rules. "
        "A package_usdz directory without delivery.json can be checked when that profile is set. "
        "Read-only. Does not sign the package. Use trusted inputs; USD resolution is not isolated.",
        {
            "output_dir": _STRING,
            "expected_manifest_sha256": {
                "type": "string", "minLength": 64,
                "description": "64 lowercase hex SHA-256 of the raw delivery.json bytes. "
                               "Same digest publish returns as manifest_sha256. Not stored in the file.",
            },
            "budgets": _BUDGETS,
            "profile": {
                **_STRING,
                "description": "Optional RealityKit check: realitykit, apple, quicklook, visionos, or usd_arkit. "
                               "Omit to keep the existing manifest verification only.",
            },
            "limits": {
                "type": "object", "additionalProperties": False,
                "description": "Optional tighter RealityKit budgets. Requires profile.",
                "properties": {
                    "max_texture_resolution": {"type": "integer", "minimum": 0},
                    "max_textures": {"type": "integer", "minimum": 0},
                    "max_texture_memory_bytes": {"type": "integer", "minimum": 0},
                    "max_joints": {"type": "integer", "minimum": 0},
                    "max_influences": {"type": "integer", "minimum": 0},
                    "max_blendshapes": {"type": "integer", "minimum": 0},
                },
            },
        },
        ("output_dir",),
        read_only=True,
    ),
    "blinder_check_frame_obstruction": Operation(
        "render.check_frame_obstruction",
        "Geometric pre-delivery check. Cast a grid of rays from each camera through the target's "
        "projected bounds and test the target's 8 world AABB corners against the frustum. Reports "
        "obstructed_fraction, blocking_objects, clipped_corners, and out_of_frame_corners per view. "
        "ok is true when the fraction is within max_obstructed_fraction (default 0.05) and every corner "
        "is inside the frustum. Defaults to front, side, and three-quarter. No Cycles render.",
        {
            "targets": _NAMES,
            "views": {"type": "array", "items": _OBSTRUCTION_VIEW, "minItems": 1},
            "camera": _STRING,
            "look_at": _vector(3),
            "distance": {"type": "number", "exclusiveMinimum": 0},
            "grid": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
            "max_obstructed_fraction": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.05},
            "resolution": {"type": "array", "items": {"type": "integer", "minimum": 4, "maximum": 4096},
                           "minItems": 2, "maxItems": 2},
            "lens": {"type": "number", "exclusiveMinimum": 0, "default": 50},
            "margin": {"type": "number", "exclusiveMinimum": 0, "default": 1.18},
            "evaluated": {"type": "boolean", "default": True},
        },
        (),
        read_only=True,
    ),
    "blinder_render_preview_arc": Operation(
        "render.render_preview_arc",
        "Orbit a temporary camera through an azimuth arc and write PNG frames plus an optional contact sheet. "
        "Does not move scene objects or keyframes. isolate=true hides renderable non-targets for the arc "
        "and restores every hide_render value afterward, including when a frame fails. "
        "start_deg and end_deg are inclusive. steps is the frame count. "
        + mode_catalog_sentence(),
        {
            "output_dir": _STRING,
            "targets": _NAMES,
            "start_deg": {"type": "number", "default": 0},
            "end_deg": {"type": "number", "default": 90},
            "steps": {"type": "integer", "minimum": 1, "maximum": 256, "default": 8},
            "elevation_deg": {"type": "number", "default": 15},
            "distance": {"type": "number", "exclusiveMinimum": 0},
            "look_at": _vector(3),
            "resolution": {"type": "array", "items": {"type": "integer", "minimum": 4, "maximum": 4096},
                           "minItems": 2, "maxItems": 2},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 4},
            "lens": {"type": "number", "exclusiveMinimum": 0, "default": 50},
            "margin": {"type": "number", "exclusiveMinimum": 0, "default": 1.1},
            "isolate": {"type": "boolean", "default": False},
            "contact_sheet": {"type": "boolean", "default": True},
            "prefix": _STRING,
            "mode": _RENDER_MODE,
            "transparent": _BOOL,
            "auto_light": {"type": "boolean", "default": True},
            "device": _STRING,
            "use_denoising": _BOOL,
            **_ATTRIBUTE_PROPS,
        },
        ("output_dir",),
    ),
    "blinder_sculpt_measure": Operation(
        "sculpt.measure",
        _SCULPT_MEASURE_DESCRIPTION,
        {
            "object": {
                **_STRING,
                "description": "Mesh object name. Positions are read in object space and are not modified.",
            },
            "region_stats": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "One stats entry per region. Region keys: all, volume (sphere, ellipsoid, capsule, box, "
                    "half_space), vertex_group, part, anchor plus radius, not, and, or, sub, grow, shrink, blur, "
                    "field, geodesic, curvature, cavity, height, normal_dir. "
                    "Optional falloff curve smooth, linear, or constant, hardness 0..1, "
                    "on volume, anchor, grow, shrink, geodesic."
                ),
            },
            "measure": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Each item has exactly one key: distance, volume, area, width, height, or depth. "
                    "distance is two points, each [x,y,z] or {vertex: index}. "
                    "volume, area, width, height, and depth take an optional region. "
                    "width, height, and depth are object-axis bounding-box extents in metres. "
                    "silhouette_iou takes {views: [{mask, projection}]} and is the mean IoU from project_silhouette."
                ),
            },
            "band_energy": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Items are {region, cutoff_m, bands_m}. bands_m is a list of [low_m, high_m]. "
                    "Umbrella iterations n = min(64, round((cutoff_m / mean_edge_m)^2))."
                ),
            },
            "symmetry": {
                "description": "x, y, or z, or {plane: {point, normal} or x|y|z, tolerance_m}. Default tolerance is 0.001 m.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "compare": {
                "type": "object",
                "description": "{with: mesh name}. Same vertex count and order, compared in object space.",
            },
            "list_fields": {
                **_BOOL,
                "description": "When true, list vertex group names and .sculpt_ or sculpt. attribute names.",
            },
        },
        ("object",),
        read_only=True,
    ),
    "blinder_sculpt": Operation(
        "sculpt.run",
        _SCULPT_RUN_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name. Positions are edited in object space."},
            "ops": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Ordered ops. Each object has op smooth, detail_smooth, inflate, symmetrize, "
                    "fit_silhouette, match_measurements, match_volume, fit_mesh, clay, crease, pinch, stroke, "
                    "draw, offset, grab, scale_region, rotate, twist, bend, flatten, fill, scrape, relax, blob, "
                    "noise_displace, scatter_stamp, wear, or pattern. "
                    "symmetrize takes plane (x, y, z, auto_x, auto_y, auto_z, or {point, normal}) and "
                    "direction (copy_left_to_right, copy_right_to_left, or both). "
                    "mirror_copy and break_symmetry are later. "
                    "fit_silhouette takes views (1 to 8 of {mask, projection}), "
                    "iterations (1 to 30, default 30), and allow_worse (boolean, default false). "
                    "match_measurements takes measurements of {girth: {target_m, axis}}. "
                    "match_volume takes volume_m3. fit_mesh takes target, another mesh object name. "
                    "A worse goal step is refused with GOAL_WORSE unless allow_worse is true. "
                    "clay takes amount_m (metres). crease takes depth_m. pinch takes pinch. "
                    "stroke takes brush, directory, and path. Lengths are metres. "
                    "An unknown brush name is INVALID_PARAM and lists the names in the directory."
                ),
            },
            "guards": {
                "type": "object",
                "description": "keep_out is a region held at the start positions. max_displacement_m caps distance from the start.",
            },
            "dry_run": {**_BOOL, "default": False, "description": "Compute stats and write nothing."},
            "checkpoint": {
                "description": "true (default when not a dry_run), false, or an undo name of at most 63 UTF-8 bytes.",
                "anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}],
            },
            "request_id": {**_STRING, "description": "Echoed. Used in the checkpoint name when checkpoint is not a string."},
            "on_error": {
                "type": "string",
                "enum": ["abort", "skip_op"],
                "default": "abort",
                "description": "abort leaves the mesh unchanged. skip_op skips an empty region and continues.",
            },
            "seed": {
                "type": "integer",
                "default": 0,
                "description": "Echoed. These ops do not draw random numbers.",
            },
            "symmetry": {
                "description": (
                    "none, x, y, z, auto_x, auto_y, or auto_z, "
                    "or {mirror: {plane: {point, normal} or x|y|z, tolerance_m, mode}}. "
                    "mode is both (default), copy_left_to_right, or copy_right_to_left. "
                    "Mirrors the region field before each op. "
                    "radial, tiled, and combo are later."
                ),
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "layer": {
                "description": (
                    "Optional layer name. The call's net displacement is stored as the float vector "
                    "attribute .sculpt_layer_<name> and the mesh is left at the evaluated stack. "
                    "Omit to write positions and create no layer attribute. "
                    "dry_run does not create or change a layer."
                ),
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "device": {
                "type": "string",
                "description": (
                    "auto (default), cpu, cuda, or mps. "
                    "cpu is the numpy path and does not start a provider. "
                    "cuda and mps run smooth, detail_smooth, inflate, fit_silhouette, clay, crease, pinch, "
                    "offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill, scrape, relax, blob, "
                    "noise_displace, scatter_stamp, wear, pattern, fit_mesh, and stroke "
                    "in the external helper "
                    "configured by /etc/blinder/sculpt_accel.json. "
                    "fit_silhouette on cuda or mps is a differentiable soft-silhouette step, re-scored on cpu before commit. "
                    "cpu, and auto with no helper, keep the distance-field fit_silhouette. "
                    "auto uses the helper when sculpt_accel is configured and otherwise falls back to cpu "
                    "with a warning. symmetrize, match_measurements, and match_volume stay on cpu. "
                    "fit_mesh on cuda or mps runs the closest-point search and the chamfer goal loop in the helper. "
                    "cpu, and auto with no helper, keep the numpy fit_mesh. "
                    "stroke on cuda or mps loads the brush on the host and runs the dabs in the helper. "
                    "An unknown value is INVALID_PARAM and lists auto, cpu, cuda, and mps."
                ),
            },
            "async": {
                **_BOOL,
                "description": (
                    "When true, a helper run returns job_id and does not write the mesh. "
                    "Follow it with blinder_sculpt_job. "
                    "cpu, and auto with no accelerator, stay synchronous and do not return a job_id. "
                    "Default false waits and commits in this call. "
                    "A synchronous base mismatch is BASE_CHANGED. The job result mismatch is EPOCH_MISMATCH."
                ),
            },
            "renders": _SCULPT_RENDERS,
        },
        ("object", "ops"),
    ),
    "blinder_sculpt_job": Operation(
        "sculpt.job",
        _SCULPT_JOB_DESCRIPTION,
        {
            "job_id": {
                **_STRING,
                "description": "job_id returned by blinder_sculpt with async true on a helper run.",
            },
            "action": {
                "type": "string",
                "description": (
                    "status, cancel, or result. "
                    "status reports progress and does not write the mesh. "
                    "cancel leaves positions bit-equal to the start. "
                    "result commits on the scene thread when the base hash still matches. "
                    "A changed base is EPOCH_MISMATCH and names that hash. "
                    "A second result returns the same report and does not apply the displacement again. "
                    "An unknown action is INVALID_PARAM and lists status, cancel, and result."
                ),
            },
        },
        ("job_id", "action"),
    ),
    "blinder_sculpt_brush": Operation(
        "sculpt.brush",
        _SCULPT_BRUSH_DESCRIPTION,
        {
            "action": {
                "type": "string",
                "description": (
                    "define, list, or preview. "
                    "define writes <directory>/<name>.json. "
                    "list returns the brush names in directory. "
                    "preview writes one stamp PNG at filepath. "
                    "An unknown action is INVALID_PARAM and lists define, list, and preview."
                ),
            },
            "directory": {
                **_STRING,
                "description": (
                    "Directory of brush JSON files. The caller chooses it. "
                    "It is not a path inside the package. define creates it if needed."
                ),
            },
            "name": {
                **_STRING,
                "description": (
                    "Brush name for define and preview. "
                    "The file is <directory>/<name>.json. "
                    "Letters, digits, underscore, and hyphen, at most 64 characters."
                ),
            },
            "brush": {
                "type": "object",
                "description": (
                    "Brush object for define. Required fields: base, falloff, alpha, mapping, noise. "
                    "base.op is clay, crease, or pinch. "
                    "falloff.curve is smooth, linear, or constant. radius_m is metres. "
                    "alpha.image is an optional PNG path. "
                    "mapping.mode is stamp or tube. "
                    "noise.kind is none or value. amplitude_m and scale_m are metres."
                ),
            },
            "filepath": {
                **_STRING,
                "description": "Preview PNG path. The file is 8-bit gray, 128 by 128.",
            },
        },
        ("action", "directory"),
    ),
    "blinder_sculpt_recipe": Operation(
        "sculpt.recipe",
        _SCULPT_RECIPE_DESCRIPTION,
        {
            "action": {
                "type": "string",
                "description": (
                    "save, list, or run. "
                    "save writes <directory>/<name>.json, a list of sculpt ops. "
                    "A value may be {\"$param\": \"<name>\"} instead of a literal. "
                    "list returns recipe names. It includes directory when one is given, "
                    "and always includes the built-in names. "
                    "run substitutes params and applies the expanded op list through blinder_sculpt. "
                    "The result includes determinism.result_hash. "
                    "An unknown action is INVALID_PARAM and lists save, list, and run."
                ),
            },
            "directory": {
                **_STRING,
                "description": (
                    "Directory of recipe JSON files. The caller chooses it. "
                    "It is not a path inside the package. "
                    "save creates it if needed. "
                    "list and run include it when it is given. "
                    "Built-in recipes are available with no directory."
                ),
            },
            "name": {
                **_STRING,
                "description": (
                    "Recipe name for save and run. The file is <directory>/<name>.json. "
                    "Letters, digits, underscore, and hyphen, at most 64 characters. "
                    "Built-ins: ai_mesh_cleanup, bulk_up, symmetrize_and_clean."
                ),
            },
            "ops": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Op list for save. Each object is one blinder_sculpt op. "
                    "A value may be {\"$param\": \"<name>\"} instead of a literal. "
                    "Lengths are metres."
                ),
            },
            "params": {
                "type": "object",
                "description": (
                    "Values substituted for {\"$param\": \"<name>\"} on run. "
                    "A missing required param is INVALID_PARAM and lists the required param names. "
                    "The mesh is not written."
                ),
            },
            "object": {
                **_STRING,
                "description": "Mesh object name for run. Positions are edited in object space.",
            },
            "guards": {
                "type": "object",
                "description": "Passed to blinder_sculpt. keep_out holds a region. max_displacement_m caps distance from the start.",
            },
            "dry_run": {
                **_BOOL,
                "description": "Passed to blinder_sculpt. Compute stats and write nothing.",
            },
            "checkpoint": {
                "description": "Passed to blinder_sculpt. true, false, or an undo name of at most 63 UTF-8 bytes.",
                "anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}],
            },
            "request_id": {
                **_STRING,
                "description": "Passed to blinder_sculpt. Echoed, and used in the checkpoint name when checkpoint is not a string.",
            },
            "on_error": {
                "type": "string",
                "description": "Passed to blinder_sculpt. abort (default) or skip_op.",
            },
            "seed": {
                "type": "integer",
                "description": "Passed to blinder_sculpt. Echoed. These ops do not draw random numbers.",
            },
            "symmetry": {
                "description": "Passed to blinder_sculpt. none, x, y, z, auto_x, auto_y, auto_z, or a mirror object.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "layer": {
                "description": "Passed to blinder_sculpt. Optional layer name for the call's net displacement.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "device": {
                "type": "string",
                "description": "Passed to blinder_sculpt. auto (default), cpu, cuda, or mps.",
            },
            "async": {
                **_BOOL,
                "description": (
                    "Passed to blinder_sculpt. "
                    "When true, a helper run returns job_id and does not write the mesh."
                ),
            },
        },
        ("action",),
    ),
    "blinder_sculpt_layers": Operation(
        "sculpt.layers",
        _SCULPT_LAYERS_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name."},
            "action": {
                "type": "string",
                "description": (
                    "list, set, reorder, rename, delete, merge, bake, to_shape_key, or from_shape_key. "
                    "to_shape_key copies one layer into a relative shape key and leaves live coordinates unchanged. "
                    "from_shape_key stores one Basis-relative shape key as a layer and evaluates the stack."
                ),
            },
            "layer": {
                "type": "string",
                "description": (
                    "Layer name for set, rename, delete, or to_shape_key. "
                    "from_shape_key reads the shape key of this name. "
                    "The attribute is .sculpt_layer_<name>."
                ),
            },
            "name": {
                "type": "string",
                "description": "New name for rename, or the combined layer name for merge.",
            },
            "strength": {
                **_NUMBER,
                "description": "Finite number from 0 to 1. 0.5 is the midpoint of the base and the full layer.",
            },
            "enabled": {**_BOOL, "description": "When false, the layer does not move vertices."},
            "order": {
                "type": "array",
                "items": _STRING,
                "description": "Full ordered list of layer names for reorder.",
            },
            "layers": {
                "type": "array",
                "items": _STRING,
                "description": "Layer names for delete, merge, or bake. Bake defaults to every layer.",
            },
        },
        ("object", "action"),
    ),
    "blinder_sculpt_mask": Operation(
        "sculpt.mask",
        _SCULPT_MASK_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name."},
            "action": {
                "type": "string",
                "description": "create, combine, edit, inspect, list, delete, face_sets, or export. list returns the mask names and does not take a name.",
            },
            "name": {
                "type": "string",
                "description": "Mask name. The stored attribute is .sculpt_mask_<name>. The opt-in export attribute is _sculpt_mask_<name>.",
            },
            "region": {
                "type": "object",
                "description": (
                    "Region stored by create, or by edit when op is replace. "
                    "Includes field, geodesic, curvature, cavity, height, and normal_dir."
                ),
            },
            "op": {
                "type": "string",
                "description": "combine: min, max, sub, or add. edit: invert, clear, or replace.",
            },
            "masks": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Mask names for combine, or the masks to export. Export defaults to every mask.",
            },
            "filepath": {
                "type": "string",
                "description": "Export path. The mask attribute is written only for this action, as _sculpt_mask_<name>.",
            },
            "renders": _SCULPT_RENDERS,
        },
        ("object", "action"),
    ),
    "blinder_sculpt_topology": Operation(
        "sculpt.topology",
        _SCULPT_TOPOLOGY_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name. Lengths are metres in object space."},
            "action": {
                "type": "string",
                "description": "voxel, quad, decimate, or fix. voxel wraps optimize.remesh_voxel. quad wraps QuadriFlow. decimate wraps optimize.decimate_mesh. fix runs blinder_mesh_repair.",
            },
            "feature_m": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Requested feature size in metres. Below min_feature (2.5 * local mean edge length) returns RESOLUTION_INSUFFICIENT and does not remesh.",
            },
            "voxel_size": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Voxel size in metres for action voxel. Default 0.05.",
            },
            "adaptivity": {"type": "number", "minimum": 0, "maximum": 1, "description": "Voxel adaptivity from 0 to 1. Default 0."},
            "smooth_normals": {**_BOOL, "description": "Shade smooth after a voxel remesh. Default true."},
            "target_faces": {"type": "integer", "minimum": 1, "description": "QuadriFlow target face count. Default 400."},
            "preserve_sharp": {**_BOOL, "description": "Keep sharp edges in QuadriFlow. Default false."},
            "seed": {"type": "integer", "minimum": 0, "description": "QuadriFlow seed. Default 0."},
            "target_triangles": {"type": "integer", "minimum": 1, "description": "Decimate triangle budget. Pass this or ratio, not both."},
            "ratio": {
                "type": "number",
                "exclusiveMinimum": 0,
                "maximum": 1,
                "description": "Decimate ratio in (0, 1]. Pass this or target_triangles, not both.",
            },
            "mode": {"type": "string", "description": "Decimate mode COLLAPSE, UNSUBDIVIDE, or DISSOLVE. Default COLLAPSE."},
            "triangulate": {**_BOOL, "description": "Triangulate during a collapse decimate. Default false."},
            "preset": {"type": "string", "description": "Repair preset for action fix: ai_generated, scan, or minimal. Default minimal when pipeline is omitted."},
            "pipeline": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Repair steps for action fix. Same ops as blinder_mesh_repair. Overrides preset.",
            },
            "request_id": {**_STRING, "description": "Echoed on the result."},
        },
        ("object", "action"),
    ),
    "blinder_sculpt_transfer": Operation(
        "sculpt.transfer",
        _SCULPT_TRANSFER_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Low-poly mesh object name. The mesh that receives the bake, the detail, or the displacement. Lengths are metres."},
            "action": {
                "type": "string",
                "description": "bake, project_detail, or apply_displacement.",
            },
            "source": {
                **_STRING,
                "description": "High mesh, the evaluated sculpt. Required for bake and project_detail.",
            },
            "maps": {
                "type": "array",
                "items": {"type": "string"},
                "description": "bake maps: normal, displacement, ao (ambient occlusion), curvature. Default is all four.",
            },
            "output_dir": {**_STRING, "description": "Directory for baked maps. Required for bake."},
            "width": {"type": "integer", "minimum": 4, "description": "Bake width in pixels. Default 128."},
            "height": {"type": "integer", "minimum": 4, "description": "Bake height in pixels. Default 128."},
            "samples": {"type": "integer", "minimum": 1, "description": "Cycles samples for normal and ambient occlusion. Default 16."},
            "margin": {"type": "integer", "minimum": 0, "description": "Bake margin in pixels. Default 8."},
            "cage_extrusion": {
                "type": "number",
                "minimum": 0,
                "description": "Cage extrusion in metres. Omit to let generate_bake_cage choose from the mesh size.",
            },
            "max_ray_distance": {
                "type": "number",
                "minimum": 0,
                "description": "Bake ray distance in metres. 0 means no limit. Default 0.",
            },
            "uv_layer": {**_STRING, "description": "UV map name. Default is the active UV map."},
            "normal_convention": {
                "type": "string",
                "description": "OPENGL or DIRECTX for the normal map. Default OPENGL.",
            },
            "cutoff_m": {
                "type": "number",
                "minimum": 0,
                "description": "Detail cutoff in metres for project_detail. Wavelengths shorter than this move. Form does not.",
            },
            "filepath": {**_STRING, "description": "Displacement image for apply_displacement. Read as Non-Color. The red channel is the sample."},
            "scale_m": {
                "type": "number",
                "description": "Metres per sample unit. Default 1, so a sample of 1 is 1 metre. Height is (sample - midlevel) * scale_m.",
            },
            "midlevel": {
                "type": "number",
                "description": "Sample value that means zero displacement. Default 0.",
            },
            "request_id": {**_STRING, "description": "Echoed on the result."},
        },
        ("object", "action"),
    ),
    "blinder_mesh_stats": Operation(
        "meshtools.run",
        _MESH_STATS_DESCRIPTION,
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
                        "uv",
                        "attributes",
                    ],
                },
                "description": (
                    "Default: geometry, topology, parts, holes, degenerate, normals, edge_quality. "
                    "self_intersection, curvature, symmetry, and bands are opt-in. "
                    "uv and attributes are later and return INVALID_PARAM."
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
                    "angle-defect Gaussian curvature. scales is accepted and reported as later."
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
                "description": "This unit always runs on cpu. cuda and mps are later.",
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
                    "Mesh object name, read in object space. "
                    "{file} and world space are later and return INVALID_PARAM."
                ),
                "anyOf": [
                    {**_STRING},
                    {"type": "object"},
                ],
            },
            "b": {
                "description": (
                    "Mesh object name, read in object space. "
                    "{file} and world space are later and return INVALID_PARAM."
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
                    "Also per_vertex (correspondence index) and per_region. "
                    "normals, voxel_iou, silhouette_iou, curvature, and bands are later."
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
                "description": "ICP, bbox, and matrix alignment are later.",
            },
            "voxel": {
                "description": "voxel_iou is later.",
            },
            "views": {
                "description": "silhouette_iou is later.",
            },
            "renders": {
                "description": "Compare renders are later.",
            },
            "write_fields": {
                "description": "Per-vertex distance attributes are later.",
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
                "description": "Default front, three_quarter, and side. {preset: front|side|three_quarter} or {azimuth_deg, elevation_deg}. {turntable} is later.",
            },
            "layout": {
                "type": "object",
                "description": "{columns, cell_px: [w, h] (default [768, 768]), gap_px (8), margin_px (8), background: '#rrggbb' or [r, g, b]}.",
            },
            "framing": {
                "type": "object",
                "description": "{scale: common|fit_each, margin: 0.08}.",
            },
            "shading": {
                "type": "object",
                "description": "{mode}: a render mode, default clay. heatmap is later.",
            },
            "labels": {
                "type": "object",
                "description": "{show: true, font_px: 16}. The label strip under each cell is reserved either way.",
            },
            "annotate": {
                "type": "array",
                "items": {"type": "string"},
                "description": "scale_bar. Other annotations are later.",
            },
            "scale_bar_m": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "World width of the scale bar in metres. Default is a round value near a quarter of the sheet width.",
            },
            "samples": {"type": "integer", "minimum": 1, "description": "Cycles samples per cell. Default 16."},
            "engine": {"type": "string", "description": "default or cycles. Others are later."},
            "turntable": {"type": "object", "description": "Later. Returns INVALID_PARAM."},
            "heatmap": {"type": "object", "description": "Later. Returns INVALID_PARAM."},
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
                "description": "ai_generated, scan, or minimal. auto, cad_import, game_ready and print_ready are later.",
            },
            "pipeline": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Ordered steps, overrides preset. op is weld, remove_degenerate, remove_floaters, "
                    "fix_non_manifold, fill_holes, fix_normals, decimate, denoise, or fix_self_intersections. "
                    "remove_internal, voxel_remesh, quad_remesh, close_shell, recenter, triangulate, and quadify are later."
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
    "blinder_retopo": Operation(
        "meshtools.retopo",
        _RETOPO_DESCRIPTION,
        {
            "source": {**_STRING, "description": "Mesh object to retopologize. It is not modified."},
            "preset": {
                "type": "string",
                "enum": ["generic_quad", "groom_base", "deformation", "game_lod", "hard_surface", "sculpt_base"],
                "description": "Geometry preset. game_lod is rejected in this unit (LODs are later). Default generic_quad.",
            },
            "method": {
                "type": "string",
                "enum": ["quadriflow", "voxel_quad", "decimate_tri", "learned"],
                "description": (
                    "Optional. Omitted uses backend weft (Weft v6.2 ONNX, --no-dino). "
                    "quadriflow selects the QuadriFlow fallback. learned returns DEPENDENCY_MISSING. "
                    "voxel_quad and decimate_tri are not this unit."
                ),
            },
            "backend": {
                "type": "string",
                "enum": ["weft", "quadriflow"],
                "description": (
                    "weft (default) is Weft v6.2 ONNX with dino_tier off (--no-dino, no PyTorch). "
                    "quadriflow is the explicit QuadriFlow fallback. "
                    "An omitted backend falls back to QuadriFlow when Weft's model or native drivers are missing "
                    "and QuadriFlow is in the build. If neither is available the error is DEPENDENCY_MISSING."
                ),
            },
            "sharp_edges": {
                "description": (
                    "Weft sharp-edge lock. false disables automatic crease locking. "
                    "true or omitted keeps sharp_angle detection. "
                    "A list of [i, j] pairs marks edges of the prepared mesh (0-based) and still uses sharp_angle."
                ),
                "anyOf": [
                    {"type": "boolean"},
                    {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 2,
                            "items": {"type": "integer", "minimum": 0},
                        },
                    },
                ],
            },
            "sharp_angle": {
                "type": "number",
                "minimum": 0,
                "maximum": 180,
                "default": 90,
                "description": "Weft automatic crease angle in degrees, passed to ring_parameterizer. Default 90. 0 or 180 disables detection.",
            },
            "min_crease": {
                "type": "number",
                "minimum": 0,
                "default": 2,
                "description": "Weft minimum crease length in quad edges. Shorter chains are not locked. Default 2.",
            },
            "symmetry": {
                "type": "string",
                "enum": ["off", "auto", "force", "exact"],
                "default": "auto",
                "description": (
                    "Weft symmetry. off solves the full mesh with no partial-symmetry coupling. "
                    "auto (default) uses an X=0 half mesh when the source is already symmetric, otherwise the full mesh. "
                    "exact requires that X=0 symmetry or returns INVALID_PARAM. "
                    "force rotates the detected plane onto X=0, solves the half, mirrors, and restores the pose."
                ),
            },
            "quad_cleanup": {
                **_BOOL,
                "default": True,
                "description": "Weft quad cleanup. Default true. Keeps vertex valence at most 6.",
            },
            "planar_simplify": {
                "type": "string",
                "enum": ["off", "quads", "ngons"],
                "default": "off",
                "description": "Weft planar simplify. off (default), quads, or ngons.",
            },
            "planar_angle_deg": {
                "type": "number",
                "minimum": 0,
                "default": 1.5,
                "description": "Weft planar angle in degrees. Default 1.5.",
            },
            "planar_min_quads": {
                "type": "integer",
                "minimum": 1,
                "default": 25,
                "description": "Weft minimum quads in a planar patch. Default 25.",
            },
            "dino_tier": {
                "type": "string",
                "enum": ["off", "dinov2-small", "dinov2-base", "dinov2-large", "dinov2-giant"],
                "default": "off",
                "description": (
                    "Weft semantic tier. off (default) is ONNX --no-dino and does not import PyTorch. "
                    "dinov2-small, dinov2-base, dinov2-large, and dinov2-giant compute DINOv2 sem_feats "
                    "when an optional PyTorch environment, cached weights, and a Weft checkpoint are present. "
                    "A missing tier returns DEPENDENCY_MISSING with install steps and does not fall back to --no-dino or QuadriFlow."
                ),
            },
            "weft_checkpoint": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Optional path to v6_2_best_model.pt. Used only when dino_tier is not off. "
                    "Overrides BLINDER_WEFT_CHECKPOINT. The checkpoint holds sem_pca_mean, sem_pca_components, "
                    "or tier_adapters. It is not in the base bundle."
                ),
            },
            "dino_cache_dir": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Optional Hugging Face or torch.hub cache that holds the requested DINOv2 weights. "
                    "Overrides BLINDER_WEFT_DINO_CACHE. PyTorch itself comes from BLINDER_WEFT_TORCH_ENV "
                    "or an already-installed torch, never from the base Blinder prefix."
                ),
            },
            "target": {
                "type": "object",
                "description": "Exactly one of faces, edge_length, ratio, tris. faces is the QuadriFlow face count. tris is a triangle budget (face target is tris/2).",
            },
            "density": {
                "type": "object",
                "description": (
                    "adaptive is 0..1 curvature adaptivity. It is unsupported when use_mesh_curvature is compiled out. "
                    "regions is [{region, scale}] with scale > 1 meaning smaller quads. "
                    "min_edge and max_edge are ignored in this unit."
                ),
            },
            "flow": {
                "type": "object",
                "description": (
                    "align_to other than none returns UNSUPPORTED_IN_V1 and does not remesh. "
                    "preserve can include boundary and sharp. symmetry true sets use_mesh_symmetry. "
                    "guides and pole_policy are not this unit."
                ),
            },
            "prep": {
                "type": "object",
                "description": (
                    "repair defaults to true (weld, degenerate edges under 0.0001 m, floaters, non-manifold, holes, normals) on a copy. "
                    "presmooth is {iterations}. presimplify_tris decimates the copy when it is denser than that."
                ),
            },
            "output": {
                "type": "object",
                "description": "name for the new object, collection, and hide_source (default false).",
            },
            "focus": {
                "type": "object",
                "description": (
                    "Local quad refinement after the snap. masks are vertex group or sculpt mask names on the source. "
                    "levels is 1 or 2. Masked faces are subdivided and the ring around them becomes a 2:1 quad step-down when it pairs, otherwise a 3:1 step. A second level refines the interior of that patch. "
                    "New vertices are shrinkwrapped onto the source and smoothed lightly. "
                    "With no masks, the worst-error patch is refined. "
                    "Omitted focus refines that patch only when Hausdorff misses the 0.005 gate. "
                    "The result is kept when it is closer or it clears a missed gate, and the mesh stays quads and manifold."
                ),
            },
            "transfer_normals": {
                **_BOOL,
                "description": (
                    "Copy the source mesh's custom split normals onto the result loops. "
                    "A source without that layer contributes its vertex normals. Positions do not move. "
                    "A baked normal_tangent map is linked into the result material, which QA beauty renders use. "
                    "Clay renders sample that same map."
                ),
            },
            "uv": {
                "description": (
                    "false or omitted: do not unwrap. A source UV layer then adds a UV_LOST warning. "
                    "An object is blinder_uv_pipeline params (preset, seams, unwrap, scale, pack, layer, verify) "
                    "run on the new object after QuadriFlow. There is no second unwrap."
                ),
                "anyOf": [
                    {"const": False},
                    {
                        "type": "object",
                        "properties": {
                            "preset": {"type": "string"},
                            "seams": {"type": "object"},
                            "unwrap": {"type": "object"},
                            "scale": {"type": "object"},
                            "pack": {"type": "object"},
                            "layer": {"type": "string"},
                            "verify": {"type": "object"},
                        },
                    },
                ],
            },
            "bake": {
                "description": (
                    "false or omitted: do not bake. Otherwise, after UVs exist, call blinder_sculpt_transfer bake "
                    "(bake_transfer_maps) from the untouched source onto the new object. "
                    "maps: normal_tangent, displacement, ao, curvature. "
                    "resolution is a number or [width, height]. "
                    "cage is {extrusion, max_ray_distance} in metres. "
                    "Omitted cage uses extrusion 1% of the new object's world bounding-box diagonal and max_ray_distance 2%. "
                    "format png. normal_green +y is OpenGL and -y is DirectX. "
                    "The result lists each map's name, path, width, and height. A failed bake is an error on this result. "
                    "normal_tangent is also stored on the result and linked into its material for QA beauty and clay renders."
                ),
                "anyOf": [
                    {"const": False},
                    {
                        "type": "object",
                        "properties": {
                            "maps": {
                                "type": "array",
                                "minItems": 1,
                                "items": {
                                    "type": "string",
                                    "enum": ["normal_tangent", "displacement", "ao", "curvature"],
                                },
                            },
                            "resolution": {
                                "anyOf": [
                                    {"type": "integer", "minimum": 4},
                                    {
                                        "type": "array",
                                        "minItems": 2,
                                        "maxItems": 2,
                                        "items": {"type": "integer", "minimum": 4},
                                    },
                                ],
                            },
                            "cage": {"type": "object"},
                            "samples": {"type": "integer", "minimum": 1},
                            "margin_px": {"type": "integer", "minimum": 0},
                            "output_dir": {"type": "string", "minLength": 1},
                            "format": {"type": "string", "enum": ["png"]},
                            "normal_green": {"type": "string", "enum": ["+y", "-y"]},
                        },
                    },
                ],
            },
            "lods": {
                "type": "object",
                "description": "Not this unit. Returns INVALID_PARAM.",
            },
            "project": {
                "description": "Not this unit. Returns INVALID_PARAM.",
            },
            "transfer": {
                "description": "Not this unit. Returns INVALID_PARAM.",
            },
            "verify": {
                "description": "Not this unit. The quad-ratio and Hausdorff gate always runs.",
            },
            "dry_run": {
                **_BOOL,
                "description": "Validate and return the plan. Creates no object. The target/4 quality probe is not run in this unit.",
            },
            "seed": {"type": "integer", "default": 0, "description": "QuadriFlow seed."},
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("source",),
    ),
    "blinder_hero_transfer": Operation(
        "meshtools.hero_transfer",
        "Finish a quad cage against a high-res source. "
        "Outward normals are repaired without changing faces. "
        "The cage is shrinkwrapped onto the source and surface distance is reported. "
        "Missing UVs are packed, then normal, displacement, AO, and curvature maps are baked onto a Principled material. "
        "glTF and USDZ are written, and a 4-view contact sheet is optional.",
        {
            "cage": {**_STRING, "description": "Quad cage mesh object name."},
            "source": {**_STRING, "description": "High-res source mesh object name."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "maps": {
                "type": "array",
                "items": {"type": "string", "enum": ["normal", "displacement", "ao", "curvature"]},
                "description": "Maps to bake. Default is all four.",
            },
            "width": {"type": "integer", "minimum": 4, "description": "Bake width. Default 64."},
            "height": {"type": "integer", "minimum": 4, "description": "Bake height. Default 64."},
            "samples": {"type": "integer", "minimum": 1, "description": "Bake samples. Default 4."},
            "contact_sheet": {**_BOOL, "description": "Render a 4-view QA sheet. Default false."},
            "export": {**_BOOL, "description": "Write GLB and USDZ. Default true."},
        },
        ("cage", "source", "output_dir"),
    ),
    "blinder_uv_pipeline": Operation(
        "meshtools.uv_pipeline",
        _UV_PIPELINE_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object. Edited in place. dry_run restores UV layers, coordinates, and seams."},
            "preset": {
                "type": "string",
                "enum": ["box", "angle", "cylinder", "sphere", "unwrap"],
                "description": (
                    "Chooses existing blinder_uv actions. box is cube_project. "
                    "angle is smart_project at 66 degrees. cylinder and sphere are those projections. "
                    "unwrap is uv_unwrap. An explicit seams object overrides the preset."
                ),
            },
            "seams": {
                "type": "object",
                "description": (
                    "strategy auto or angle calls uv_smart_project. "
                    "projection kind box, cylinder, or sphere calls that project action. planar returns INVALID_PARAM. "
                    "from_edges marks edges, from_parts marks region boundaries, then uv_unwrap. "
                    "curvature uses smart_project and is reported in limits. "
                    "angle_deg defaults to 66. seam_hidden_bias is reported and not applied."
                ),
            },
            "unwrap": {
                "type": "object",
                "description": (
                    "method angle_based, conformal, or minimum_stretch is passed to uv_unwrap. "
                    "iterations calls uv_minimize_stretch after minimum_stretch. "
                    "fill_holes is not an argument of uv_unwrap and is reported in limits."
                ),
            },
            "scale": {
                "type": "object",
                "description": (
                    "mode uniform calls uv_average_islands_scale. "
                    "texel_density and relative call uv_set_texel_density. "
                    "texel_per_m defaults to 512 at resolution 1024 when mode is texel_density. "
                    "resolution is a number or [width, height]; a pair uses the shorter side. "
                    "weights is [{region, factor}] on faces whose every corner weight is >= 0.5. "
                    "A region that covers no complete face is reported in limits. "
                    "match_to copies another object's median texel density. Do not pass it with texel_per_m."
                ),
            },
            "pack": {
                "type": "object",
                "description": (
                    "uv_pack_islands. margin_px defaults to 4 and, with padding_px, is divided by the texture resolution. "
                    "rotate defaults to false. 90 enables rotation and is not locked to 90 degree steps. "
                    "to_bounds defaults to true. method is reported and not applied. "
                    "tiles and mirror_overlap true return INVALID_PARAM."
                ),
            },
            "layer": {
                **_STRING,
                "description": (
                    "UV map to edit. Omitted keeps the active map and does not rename it. "
                    "A mesh with no UV map gets UVMap. Naming a layer selects or creates it and leaves existing names unchanged."
                ),
            },
            "verify": {
                "type": "object",
                "description": (
                    "max_stretch, min_coverage, and max_density_variation are checked against uv_quality numbers. "
                    "A miss is a VERIFY_MISSED warning and still returns the numbers. renders is not this unit."
                ),
            },
            "dry_run": {
                **_BOOL,
                "default": False,
                "description": "Run the pipeline and restore the mesh. committed is false.",
            },
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("object",),
    ),
    "blinder_ref_maps": Operation(
        "meshtools.ref_maps",
        _REF_MAPS_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "description": (
                    "Exactly one of sample, inspect, edit, export, to_groom. "
                    "sample writes visible mesh attributes (default prefix ref_): "
                    "ref_color, ref_density, ref_length, ref_direction, ref_confidence, ref_length_source. "
                    "They are not exported. Color is sampled from reference images through the camera projection. "
                    "Direction is a structure tensor at scale_px, lifted to the tangent plane, and averaged with "
                    "doubled-angle tensors. The sign comes from priors.direction_root. "
                    "textures and export need a UV map and return NO_UV when the mesh has none. "
                    "to_groom is route (a): it builds guide curves from direction, length, and density and describes "
                    "a blinder_groom_guides call. dry_run returns guide_count and that call and creates no curves."
                ),
                "properties": {
                    "sample": {
                        "type": "object",
                        "description": (
                            "object, references[{image, camera, mask, weight, name, white_balance, exposure, role}], "
                            "kind, maps, region, regions, priors, blend, fill, color, direction, density, length, "
                            "attributes, textures, verify, write, dry_run, request_id."
                        ),
                    },
                    "inspect": {
                        "type": "object",
                        "description": "object and optional maps. Stats of attributes already on the mesh. Warns MAPS_STALE when the surface revision changed.",
                    },
                    "edit": {
                        "type": "object",
                        "description": "object, map, region, op set|scale|blend|smooth|clamp|symmetrize, value, amount.",
                    },
                    "export": {
                        "type": "object",
                        "description": "object, maps, resolution, uv, dir, format png|exr, margin_px. Returns NO_UV without a UV map.",
                    },
                    "to_groom": {
                        "type": "object",
                        "description": (
                            "object, optional groom, optional mapping, dry_run. "
                            "dry_run reports guide_count and the blinder_groom_guides call and does not create curves or touch groom state."
                        ),
                    },
                },
            },
        },
        ("action",),
    ),
    "blinder_ref_compare": Operation(
        "refcompare.run",
        _REF_COMPARE_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name to render at 64 px. Not needed when candidate is given."},
            "reference": {
                "type": "object",
                "additionalProperties": False,
                "required": ["image"],
                "properties": {
                    "image": {**_STRING, "description": "Reference image path."},
                    "landmarks": {"type": "array", "items": {"type": "object"}, "description": "[{reference: [x, y], candidate: [x, y]}], top-left pixels."},
                },
            },
            "candidate": {**_STRING, "description": "Candidate image path. When omitted the object is rendered once."},
            "align": {
                "description": "none (no new alignment) or landmarks. camera, fit and manual are later.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "overlay": {**_STRING, "description": "Directory for the overlay images from blinder_compare_images."},
            "request_id": _STRING,
        },
        ("reference",),
        read_only=True,
    ),
    "blinder_sweep": Operation(
        "sweep.run",
        _SWEEP_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "description": (
                    "Exactly one key: plan, start, status, resume, or rank. "
                    "plan and start carry the sweep spec. status, resume, and rank carry {sweep: directory}. "
                    "start accepts resume_from, the sweep directory of a previous start. "
                    "Unknown keys are INVALID_PARAM and list the valid keys."
                ),
            },
            "dry_run": {
                **_BOOL,
                "description": "When true, start validates and expands the grid and creates nothing.",
            },
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("action",),
    ),
    "blinder_autorig": Operation(
        "autorig.autorig",
        _AUTORIG_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Exactly one of templates, create, adjust, weights, edit_weights, check, template_save, remove. "
                    "templates lists built-in biped, quadruped, bird, custom and saved templates. "
                    "create places joints from the mesh and binds with blinder_rig bind_skinned. "
                    "template is biped, quadruped, bird, custom, or a saved name. "
                    "weights.method is geodesic_voxel (default), bone_heat, proximity, from_regions, or blender_auto. "
                    "max_influences defaults to 4. check returns weight sum error and influence counts."
                ),
                "properties": {
                    "templates": {"type": "object"},
                    "create": {"type": "object"},
                    "adjust": {"type": "object"},
                    "weights": {"type": "object"},
                    "edit_weights": {"type": "object"},
                    "check": {"type": "object"},
                    "template_save": {"type": "object"},
                    "remove": {"type": "object"},
                },
            },
            "dry_run": {**_BOOL, "default": False},
            "verify": {"description": "Accepted and not applied."},
            "checkpoint": {"anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}]},
            "device": {"description": "Ignored. Weights run on CPU.", "anyOf": [{"type": "string"}, {"type": "object"}]},
            "threads": {"type": "integer", "minimum": 1},
            "seed": {"type": "integer", "default": 0},
            "request_id": {**_STRING},
        },
        ("action",),
    ),
    "blinder_pose": Operation(
        "autorig.pose",
        _POSE_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Exactly one of set, ik, library, from_image, evaluate, to_rest, reset. "
                    "set is FK pose-bone rotation. pose names a library entry. "
                    "ik calls blinder_add_ik. library ops are save, list, load, apply, mirror, delete. "
                    "from_image takes keypoints. An estimator returns ESTIMATOR_MISSING. "
                    "evaluate reports volume loss and edge stretch. "
                    "to_rest inverts linear blend skinning for a FLOAT_VECTOR edit and refuses a singular matrix."
                ),
                "properties": {
                    "set": {"type": "object"},
                    "ik": {"type": "object"},
                    "library": {"type": "object"},
                    "from_image": {"type": "object"},
                    "evaluate": {"type": "object"},
                    "to_rest": {"type": "object"},
                    "reset": {"type": "object"},
                },
            },
            "dry_run": {**_BOOL, "default": False},
            "verify": {"description": "Accepted and not applied."},
            "checkpoint": {"anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}]},
            "device": {"description": "Ignored. Posing runs on CPU.", "anyOf": [{"type": "string"}, {"type": "object"}]},
            "threads": {"type": "integer", "minimum": 1},
            "seed": {"type": "integer", "default": 0},
            "request_id": {**_STRING},
        },
        ("action",),
    ),
    "blinder_gnm_head": Operation(
        "gnm.create_head",
        "Create a GNM head or body from a local .npz archive. "
        "Missing weights return DEPENDENCY_MISSING. Blinder does not download them. "
        "Identity is coefficients, or gender plus ethnicity drawn from the local decoder. "
        "A body can instead sample correlated skeletal proportions and edit per-bone skel_* lengths. "
        "Expression is coefficients or expression_name. "
        "Rotations are axis-angle vectors in joint order, in the archive rotation frame. "
        "The mesh is authored in Z-up metres with UDIM tiles 1001-1007 and an armature. "
        "A body armature has 64 control bones and 24 swing-twist helpers. "
        "Relative shape keys are authored when the expression basis is small.",
        {
            "name": {**_STRING, "description": "Object name. Default GNMHead, or GNMBody when variant is body."},
            "model": {"type": "string", "description": "Path to a .npz archive or a directory that contains one."},
            "version": {"type": "string", "description": "Optional GNM version. Must match the archive when both are set."},
            "variant": {
                "type": "string",
                "enum": ["head", "openxr_head", "body"],
                "description": "Shape variant. Default openxr_head when model is a directory or a search root.",
            },
            "identity": {"type": "array", "items": {"type": "number"}},
            "gender": {"type": "string", "enum": ["female", "male"]},
            "ethnicity": {
                "type": "string",
                "enum": ["middle_eastern", "asian", "white", "black"],
                "description": "Identity-decoder category stored in the published model.",
            },
            "seed": {"type": "integer"},
            "expression": {"type": "array", "items": {"type": "number"}},
            "expression_name": {"type": "string"},
            "rotations": {
                "type": "array",
                "items": {"type": "number"},
                "description": "Joint axis-angle values, three numbers per joint.",
            },
            "translation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "blendshapes": {"type": "string", "enum": ["auto", "all", "none"]},
            "build_rig": _BOOL,
            "materials": _BOOL,
            "skeletal_sample": {
                **_BOOL,
                "description": "Sample correlated body proportions and independent surface residuals.",
            },
            "bone_edits": {
                "type": "object",
                "additionalProperties": {"type": "number"},
                "description": "Per-bone axial edits keyed by joint or skel_<joint>.",
            },
            "bone_units": {
                "type": "string",
                "enum": ["sigma", "delta"],
                "description": "sigma multiplies the marginal 1-sigma scale. delta writes the raw length delta.",
            },
        },
        (),
    ),
    "blinder_gnm_update": Operation(
        "gnm.update_head",
        "Change identity, expression, or pose on a GNM head or body. "
        "The mesh object and anything parented to it stay. "
        "Omitted fields keep the values stored on the object. "
        "A body accepts skeletal_sample and per-bone bone_edits. "
        "On a retargeted face, expression may be an OpenXR weight object; "
        "that updates the shape keys and the jaw bone together.",
        {
            "name": _STRING,
            "identity": {"type": "array", "items": {"type": "number"}},
            "gender": {"type": "string", "enum": ["female", "male"]},
            "ethnicity": {"type": "string", "enum": ["middle_eastern", "asian", "white", "black"]},
            "seed": {"type": "integer"},
            "expression": {
                "anyOf": [
                    {"type": "array", "items": {"type": "number"}},
                    {"type": "object"},
                ]
            },
            "expression_name": {"type": "string"},
            "rotations": {"type": "array", "items": {"type": "number"}},
            "translation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "skeletal_sample": _BOOL,
            "bone_edits": {"type": "object", "additionalProperties": {"type": "number"}},
            "bone_units": {"type": "string", "enum": ["sigma", "delta"]},
        },
        ("name",),
    ),
    "blinder_gnm_retarget": Operation(
        "gnm.retarget",
        "Retarget GNM or source-mesh blendshapes onto a target face with deformation transfer. "
        "Landmarks are {name: [x, y, z] or vertex index}. "
        "Seam masks keep the upper and lower lip, and the eyelids, from matching across an opening. "
        "Missing GNM weights return DEPENDENCY_MISSING. "
        "jaw_bone adds a jaw bone and leaves only the fleshy residual in jaw_drop. "
        "landmarks may be \"auto\" to detect features and mouth seams. "
        "creature_bones adds eye, ear, and tongue bones.",
        {
            "target_object": _STRING,
            "landmarks": {"anyOf": [{"type": "object"}, {"type": "string", "enum": ["auto"]}]},
            "source_object": _STRING,
            "source_landmarks": {"anyOf": [{"type": "object"}, {"type": "string", "enum": ["auto"]}]},
            "model": {"type": "string", "description": "Path to a .npz archive or a directory that contains one."},
            "variant": {"type": "string", "enum": ["head", "openxr_head"]},
            "shapes": {"type": "array", "items": _STRING},
            "seam_masks": {"type": "object"},
            "jaw_bone": _BOOL,
            "jaw_max_angle_deg": {"type": "number", "exclusiveMinimum": 0},
            "creature_bones": _BOOL,
        },
        ("target_object", "landmarks"),
    ),
    "blinder_gnm_attach_body": Operation(
        "gnm.attach_body",
        "Stitch a GNM head or a retargeted creature face onto a body armature. "
        "The face keeps its shape keys and facial bones. "
        "The face armature is parented to the body head bone so posing and gait clips carry it. "
        "Grooms on the face surface stay attached.",
        {
            "face": {**_STRING, "description": "Face mesh object name."},
            "body_rig": {**_STRING, "description": "Body armature object name."},
            "body_mesh": {**_STRING, "description": "Optional body mesh, recorded on the face."},
            "head_bone": {**_STRING, "description": "Body bone that carries the face. Default head."},
            "align": {**_BOOL, "description": "Move the face onto the head bone before parenting. Default true."},
            "groom": {**_STRING, "description": "Optional groom to keep on the face surface."},
        },
        ("face", "body_rig"),
    ),
    "blinder_gnm_lipsync": Operation(
        "gnm.lipsync",
        "Bake OpenXR lip-sync onto a GNM head, a GNM body, or a retargeted face. "
        "Pass a PCM WAV path, a video or non-WAV audio file when FFmpeg is available, "
        "or a phoneme, viseme, or text transcript. "
        "Blinks, eye saccades, and small head nods are added by default. "
        "Shape keys and the hybrid jaw bone are keyframed when they exist.",
        {
            "name": _STRING,
            "audio": _STRING,
            "transcript": {"anyOf": [{"type": "string"}, {"type": "array"}]},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "blink": _BOOL,
            "saccades": _BOOL,
            "nods": _BOOL,
            "start_frame": {"type": "integer", "minimum": 0},
        },
        ("name",),
    ),
    "blinder_solid_create": Operation(
        "solid.create",
        "Create a named B-Rep solid in millimeters: box, cylinder, cone, sphere, torus, "
        "or a regular prism. Optional origin_mm and rotation_deg place the solid. "
        "material tags every face. tessellate true also writes a Scene IR mesh in meters.",
        {
            "name": _STRING,
            "kind": {"type": "string", "enum": ["box", "cylinder", "cone", "sphere", "torus", "prism"]},
            "size_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "radius2_mm": {"type": "number", "minimum": 0},
            "height_mm": {"type": "number", "exclusiveMinimum": 0},
            "major_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "minor_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "sides": {"type": "integer", "minimum": 3},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "material": _STRING,
            "tessellate": _BOOL,
        },
        ("name", "kind"),
    ),
    "blinder_solid_tessellate": Operation(
        "solid.tessellate",
        "Tessellate a named B-Rep solid into a Blinder mesh. Coordinates convert from "
        "millimeters to meters. linear_deflection_mm and angular_deflection_deg control "
        "the mesh. Per-face material tags become material slots, and edges sharper than "
        "crease_angle_deg stay sharp. Returns vertex and triangle counts, face groups, "
        "the meter bounding box, and a watertight check.",
        {
            "name": _STRING,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
            "mesh_name": _STRING,
            "crease_angle_deg": {"type": "number", "minimum": 0, "maximum": 180},
        },
        ("name",),
    ),
    "blinder_solid_inspect": Operation(
        "solid.inspect",
        "Inspect one named solid, or list every solid in the session store. Reports "
        "validity, volume in mm^3, area in mm^2, bounding box in mm, topology counts, "
        "an edge summary, and per-face and per-edge descriptors including type, size, "
        "centroid, normal or axis, dihedral angle, adjacent faces, and material tag.",
        {"name": _STRING},
        (),
        read_only=True,
    ),
    "blinder_solid_sketch": Operation(
        "solid.sketch",
        "Create, offset, import, inspect, or delete a named planar sketch in millimeters. "
        "action create builds a closed profile or a segment chain, with optional hole "
        "profiles, on XY, XZ, YZ, or a custom origin, normal, and x_dir. action offset "
        "moves the outline by distance_mm, positive outward, with arc or intersection joins. "
        "action from_svg reads an SVG file or SVG document through the existing SVG parser "
        "and keeps outer contours and holes. action inspect lists sketches or reports plane, "
        "wire count, hole count, area in mm^2, perimeter in mm, bounding box in mm, and validity. "
        "action delete removes one sketch.",
        {
            "action": {"type": "string", "enum": ["create", "offset", "from_svg", "inspect", "delete"]},
            "name": _STRING,
            "plane": {"anyOf": [{"type": "string", "enum": ["XY", "XZ", "YZ", "custom"]}, {"type": "object"}]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "x_dir": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "profile": {"type": "object"},
            "segments": {"type": "array", "items": {"type": "object"}},
            "holes": {"type": "array", "items": {"type": "object"}},
            "distance_mm": {"type": "number"},
            "join": {"type": "string", "enum": ["arc", "intersection"]},
            "result_name": _STRING,
            "filepath": _STRING,
            "svg": _STRING,
            "scale": {"type": "number"},
            "fit_width_mm": {"type": "number", "exclusiveMinimum": 0},
        },
        ("action",),
    ),
    "blinder_solid_feature": Operation(
        "solid.feature",
        "Build a named B-Rep solid in millimeters from sketches and solids. "
        "operation extrude pads a sketch along its plane normal or direction by distance_mm, "
        "with optional symmetric and draft_angle_deg. operation pocket cuts a sketch into target "
        "by depth_mm or through_all. operation revolve turns a sketch around axis_origin and "
        "axis_direction by angle_deg. operation loft skins sketches into a solid, with an optional "
        "ruled surface. operation sweep moves a profile along a spline, helix, or Archimedean spiral; "
        "mode is frenet, corrected_frenet, or fixed_binormal. operation shell hollows target by "
        "thickness_mm, negative inward, and can open top, bottom, or face indices. "
        "auto_tessellate also writes a Scene IR mesh in meters.",
        {
            "operation": {
                "type": "string",
                "enum": ["extrude", "pocket", "revolve", "loft", "sweep", "shell"],
            },
            "name": _STRING,
            "sketch": _STRING,
            "sketches": {"type": "array", "items": _STRING, "minItems": 2},
            "target": _STRING,
            "distance_mm": {"type": "number", "exclusiveMinimum": 0},
            "depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "through_all": _BOOL,
            "symmetric": _BOOL,
            "draft_angle_deg": {"type": "number"},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "angle_deg": {"type": "number"},
            "ruled": _BOOL,
            "solid": _BOOL,
            "spine": {"type": "string", "enum": ["spline", "helix", "spiral"]},
            "points": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "minItems": 2,
            },
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "pitch_mm": {"type": "number"},
            "turns": {"type": "number", "exclusiveMinimum": 0},
            "taper_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "inner_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "plane": {"type": "string", "enum": ["XY", "XZ", "YZ"]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "thickness_mm": {"type": "number"},
            "remove_faces": {
                "anyOf": [
                    {"type": "string", "enum": ["top", "bottom"]},
                    {
                        "type": "array",
                        "items": {
                            "anyOf": [
                                {"type": "integer", "minimum": 0},
                                {"type": "string", "enum": ["top", "bottom"]},
                            ]
                        },
                    },
                ]
            },
            "mode": {"type": "string", "enum": ["frenet", "corrected_frenet", "fixed_binormal"]},
            "binormal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("operation",),
    ),
    "blinder_solid_boolean": Operation(
        "solid.boolean",
        "Combine named B-Rep solids in millimeters. operation union fuses, cut subtracts, "
        "and intersect keeps the overlap. tool names one solid, or tools names several for "
        "a multi-union, multi-cut, or multi-intersect. fuzzy_mm defaults to 0 for an exact "
        "boolean. simplify merges coplanar faces. The result is stored under output_name, "
        "or replaces name. keep_tools false removes the tool solids. auto_tessellate also "
        "writes a Scene IR mesh in meters.",
        {
            "operation": {"type": "string", "enum": ["union", "cut", "intersect"]},
            "name": _STRING,
            "tool": _STRING,
            "tools": {"type": "array", "items": _STRING, "minItems": 1},
            "output_name": _STRING,
            "fuzzy_mm": {"type": "number", "minimum": 0},
            "simplify": _BOOL,
            "keep_tools": _BOOL,
            "auto_tessellate": _BOOL,
        },
        ("operation", "name"),
    ),
    "blinder_solid_finish": Operation(
        "solid.finish",
        "Fillet or chamfer selected edges of a named solid in millimeters. operation fillet "
        "uses radius_mm. operation chamfer uses a symmetric distance_mm, asymmetric "
        "distance1_mm and distance2_mm, or distance_mm plus angle_deg for an anglage bevel. "
        "selector is all, top, bottom, vertical, horizontal, outer, inner, concave, convex, "
        "or indices. axis aims vertical and horizontal. face chooses the plane for outer and "
        "inner. min_length_mm, max_length_mm, and z_range_mm filter any selector. "
        "tolerance_mm defaults to 0.01. The result reports matched edge count, volume, face "
        "count, and validity. auto_tessellate also writes a Scene IR mesh in meters.",
        {
            "operation": {"type": "string", "enum": ["fillet", "chamfer"]},
            "name": _STRING,
            "output_name": _STRING,
            "selector": {
                "type": "string",
                "enum": [
                    "all",
                    "top",
                    "bottom",
                    "vertical",
                    "horizontal",
                    "outer",
                    "inner",
                    "concave",
                    "convex",
                    "indices",
                ],
            },
            "indices": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 1},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance1_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance2_mm": {"type": "number", "exclusiveMinimum": 0},
            "angle_deg": {"type": "number"},
            "axis": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "face": {"anyOf": [{"type": "string", "enum": ["top", "bottom"]}, {"type": "integer", "minimum": 0}]},
            "min_length_mm": {"type": "number", "minimum": 0},
            "max_length_mm": {"type": "number", "exclusiveMinimum": 0},
            "z_range_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            "tolerance_mm": {"type": "number", "exclusiveMinimum": 0},
            "auto_tessellate": _BOOL,
        },
        ("operation", "name"),
    ),
    "blinder_solid_gear": Operation(
        "solid.gear",
        "Generate a named mechanical or watch gear in millimeters. kind involute builds a "
        "spur gear or pinion from teeth, module_mm, and thickness_mm. kind cycloidal builds "
        "a watch wheel with an epicycloidal addendum. kind escape_wheel builds a Swiss lever "
        "escape wheel. kind pallet_fork builds the matching pallet fork. Optional spokes cut "
        "a watch wheel. The result reports pitch, outer, and root radii, and for an involute "
        "gear the base radius, meshing center distance, and phase offset. auto_tessellate "
        "also writes a Scene IR mesh in meters.",
        {
            "kind": {"type": "string", "enum": ["involute", "cycloidal", "escape_wheel", "pallet_fork"]},
            "name": _STRING,
            "teeth": {"type": "integer", "minimum": 6},
            "module_mm": {"type": "number", "exclusiveMinimum": 0},
            "thickness_mm": {"type": "number", "exclusiveMinimum": 0},
            "pressure_angle_deg": {"type": "number"},
            "bore_radius_mm": {"type": "number", "minimum": 0},
            "spokes": {"type": "integer", "minimum": 2},
            "rim_width_mm": {"type": "number", "exclusiveMinimum": 0},
            "hub_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "backlash_mm": {"type": "number", "minimum": 0},
            "mate_teeth": {"type": "integer", "minimum": 6},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "center_to_escape_mm": {"type": "number", "exclusiveMinimum": 0},
            "length_mm": {"type": "number", "exclusiveMinimum": 0},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name", "thickness_mm"),
    ),
    "blinder_solid_fastener": Operation(
        "solid.fastener",
        "Generate a named watch fastener or jewel in millimeters. kind slotted_screw builds "
        "a slotted screw with a flat or domed head. kind jewel_bearing builds a ruby jewel "
        "with a bore and oil sink. kind chaton builds a flanged setting ring. "
        "auto_tessellate also writes a Scene IR mesh in meters.",
        {
            "kind": {"type": "string", "enum": ["slotted_screw", "jewel_bearing", "chaton"]},
            "name": _STRING,
            "head_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "head_height_mm": {"type": "number", "exclusiveMinimum": 0},
            "shank_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "shank_length_mm": {"type": "number", "exclusiveMinimum": 0},
            "slot_width_mm": {"type": "number", "exclusiveMinimum": 0},
            "slot_depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "head_chamfer_mm": {"type": "number", "minimum": 0},
            "head_style": {"type": "string", "enum": ["flat", "domed"]},
            "tip_chamfer_mm": {"type": "number", "minimum": 0},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "bore_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "inner_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "height_mm": {"type": "number", "exclusiveMinimum": 0},
            "oil_sink_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "oil_sink_depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "flange_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "flange_height_mm": {"type": "number", "exclusiveMinimum": 0},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name"),
    ),
    "blinder_solid_pattern": Operation(
        "solid.pattern",
        "Replicate a named solid in millimeters. kind polar copies it around axis_origin and "
        "axis_direction by count over total_angle_deg. kind linear copies it along direction "
        "by spacing_mm, with an optional second grid direction. fuse true unions the copies "
        "into one solid. fuse false stores a compound and numbered solids. auto_tessellate "
        "also writes a Scene IR mesh in meters.",
        {
            "kind": {"type": "string", "enum": ["polar", "linear"]},
            "name": _STRING,
            "source": _STRING,
            "count": {"type": "integer", "minimum": 1},
            "axis_origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "total_angle_deg": {"type": "number"},
            "include_end": _BOOL,
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "spacing_mm": {"type": "number", "exclusiveMinimum": 0},
            "direction2": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "spacing2_mm": {"type": "number", "exclusiveMinimum": 0},
            "count2": {"type": "integer", "minimum": 1},
            "fuse": _BOOL,
            "auto_tessellate": _BOOL,
        },
        ("kind", "name", "source", "count"),
    ),
    "blinder_solid_mate": Operation(
        "solid.mate",
        "Define a named datum on a solid, or mate one solid to another in millimeters. "
        "kind define stores an axis, plane, or shoulder. kind coaxial aligns a moving axis "
        "or shoulder to a target axis, with optional flip, axial_offset_mm, and spin_deg. "
        "kind flush seats a moving plane or shoulder on a target plane, anti-parallel by "
        "default, with optional flip and offset_mm. kind pitch_tangent places a gear so its "
        "pitch circle is tangent to a target gear at angle_deg, using pitch radii plus "
        "radial_clearance_mm and a tooth phase that meshes without penetration. The stored "
        "B-Rep and any tessellated mesh are updated, and the mate is recorded for assembly checks.",
        {
            "kind": {"type": "string", "enum": ["define", "coaxial", "flush", "pitch_tangent"]},
            "name": _STRING,
            "datum": _STRING,
            "datum_kind": {"type": "string", "enum": ["axis", "plane", "shoulder"]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "target": _STRING,
            "moving_datum": _STRING,
            "target_datum": _STRING,
            "flip": _BOOL,
            "axial_offset_mm": {"type": "number"},
            "spin_deg": {"type": "number"},
            "offset_mm": {"type": "number"},
            "angle_deg": {"type": "number"},
            "radial_clearance_mm": {"type": "number"},
            "phase_offset_deg": {"type": "number"},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name"),
    ),
    "blinder_assembly_check": Operation(
        "solid.assembly_check",
        "Check named solids, or every solid in the store, for B-Rep penetration and optional "
        "minimum clearance. Each pair reports minimum distance and overlap volume. Declared "
        "mates are checked against the current datums. ignore_pairs skips listed solid pairs.",
        {
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "ignore_pairs": {
                "type": "array",
                "items": {"type": "array", "items": _STRING, "minItems": 2, "maxItems": 2},
            },
            "contact_tolerance_mm": {"type": "number", "minimum": 0},
            "min_clearance_mm": {"type": "number", "minimum": 0},
        },
        (),
        read_only=True,
    ),
    "blinder_solid_export_step": Operation(
        "solid.export_step",
        "Export one named solid, a list of solids, or every stored solid to a STEP file in "
        "millimeters. schema defaults to AP214 and also accepts AP203 and AP242. Part names "
        "are written when the STEP writer can keep them. The result reports the path, exported "
        "names, solid count, and file size.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "schema": {"type": "string", "enum": ["AP203", "AP214", "AP242"]},
        },
        ("filepath",),
    ),
    "blinder_solid_import_step": Operation(
        "solid.import_step",
        "Import a STEP file and store its solids in millimeters. Length units in the file are "
        "converted to millimeters. split_solids true, the default, registers each solid under "
        "its STEP part name or name_1, name_2. split_solids false stores the imported compound "
        "under name. auto_tessellate true, the default, also writes meter-scale meshes. The "
        "result reports imported names, solid count, total volume, bounding box, detected units, "
        "and validity warnings.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "split_solids": _BOOL,
            "auto_tessellate": _BOOL,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
        },
        ("filepath",),
    ),
    "blinder_edit_video": Operation(
        "movie.edit",
        "Stitch an ordered list of video or still clips with the linked FFmpeg libraries. "
        "Each clip may set trim_start, trim_end or duration, transition (cut, crossfade, "
        "fade_black), mute_audio, and audio_volume. Still images need a duration. "
        "Optional width, height, fps, format, crf, and a master audio track list are mixed "
        "to 48 kHz stereo. Returns output path, duration, frames, size, clip count, and audio probe fields.",
        {
            "clips": {"type": "array", "minItems": 1},
            "output_path": _STRING,
            "width": {"type": "integer", "minimum": 2},
            "height": {"type": "integer", "minimum": 2},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "format": {"type": "string", "enum": ["mp4", "mov", "webm"]},
            "crf": {"type": "number", "minimum": 0},
            "quality": {"type": "number", "minimum": 0},
            "audio": {},
        },
        ("clips", "output_path"),
    ),
    "blinder_mux_audio": Operation(
        "movie.mux_audio",
        "Stream-copy the video track of an mp4 or mov and mux mixed AAC audio. "
        "audio is a path, a track dict, or a list of tracks. keep_existing_audio mixes "
        "the movie's current audio under the new tracks. Returns probe and the track summary.",
        {
            "video_path": _STRING,
            "output_path": _STRING,
            "audio": {},
            "keep_existing_audio": _BOOL,
        },
        ("video_path", "output_path", "audio"),
    ),
    "blinder_gnm_fit": Operation(
        "gnm.fit",
        "Submit a GNM prediction job for a portrait, several photos, a video, or landmarks. "
        "The provider runs outside Blinder. Poll blinder_job_status. "
        "When import_to_scene is true, the first completed status builds the head.",
        {
            "task": {
                "type": "string",
                "enum": ["fit_image", "fit_images", "fit_video", "predict_landmarks"],
            },
            "inputs": {"type": "array", "items": _STRING, "minItems": 1},
            "parameters": {"type": "object"},
        },
        ("task", "inputs"),
    ),
}

# Importing the pose submodule binds ``autorig.pose`` to the module. The tool
# method is the callable of the same name, so put that back.
_autorig_pose = sys.modules.get("blinder.autorig.pose")
if _autorig_pose is not None:
    sys.modules["blinder.autorig"].pose = _autorig_pose.pose

METHODS = {operation.method: operation for operation in TOOLS.values()}

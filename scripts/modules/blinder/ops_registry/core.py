# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared production registry helpers, schemas, dispatch, and error envelopes."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
import json
from pathlib import Path
from typing import Any

from .. import realtime
from ..render_modes import RENDER_MODES, mode_catalog_sentence
from ..scene_ir_schema import validate_instance

_BLINDER_PACKAGE = "blinder"
_RETRYABLE_CODES = frozenset({
    "TIMEOUT",
    "BUSY",
    "PROVIDER_BUSY",
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "UNAVAILABLE",
    "RATE_LIMITED",
    "JOB_BUSY",
    "TEMPORARY",
    "RETRY",
})



@dataclass(frozen=True)
class Operation:
    method: str
    description: str
    properties: dict[str, Any]
    required: tuple[str, ...]
    read_only: bool = False

    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "additionalProperties": False,
            "required": self.required,
        }

    def invoke(self, arguments, worker):
        validate_instance(arguments, self.schema())
        module, function = self.method.split(".")
        if module == "providers":
            report = getattr(worker.providers, function)(**arguments)
            if function == "status":
                report = _import_direct3d_meshes(report)
                report = _import_gnm_predictions(report)
                report = _import_actionmesh_meshes(report)
            return report
        target = import_module("." + module, _BLINDER_PACKAGE)
        if (
            (module == "sculpt" and function in ("run", "job", "recipe"))
            or (module == "meshtools" and function in ("repair", "retopo"))
            or (module == "sweep" and function == "run")
            or (module == "gnm" and function == "fit")
        ):
            return getattr(target, function)(worker, **arguments)
        return getattr(target, function)(**arguments)


def validate_arguments(operation: Operation, arguments: Any) -> None:
    """Validate tool arguments against the operation JSON schema."""
    validate_instance(arguments, operation.schema())


def _error(
    code: str,
    message: str,
    details: Any = None,
    *,
    hint: str | None = None,
    retryable: bool | None = None,
) -> dict[str, Any]:
    """Return the structured production error envelope.

    The historical shape ``{"ok": False, "error": {"code", "message", "details"}}``
    is preserved. Optional ``hint`` and ``retryable`` fields are added only when
    they apply, so existing assertions on code, message, and details stay valid.
    """
    error: dict[str, Any] = {
        "code": code,
        "message": message,
        "details": details,
    }
    if hint is not None:
        error["hint"] = hint
    if retryable is None and isinstance(code, str) and code.upper() in _RETRYABLE_CODES:
        retryable = True
    if retryable is not None:
        error["retryable"] = retryable
    return {"ok": False, "error": error}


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
    from ..api import import_asset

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
    from ..gnm.ingest import import_prediction
    from ..gnm.registry import MissingWeights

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
    from ..api import import_asset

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

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Declarative, git-diffable Scene IR (`.blinder.json`) for Blinder.

Replaces opaque binary `.blend` files at the AI-agent boundary with a readable,
deterministic JSON scene description that compiles into Blinder's ephemeral
in-memory kernel and exports clean OpenUSD (`.usda`/`.usdc`/`.usdz`) and glTF 2.0.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import struct
import tempfile
import uuid
from array import array
from typing import Any

import blinder

from . import api, boolean, export, inspect as inspect_mod, lighting, nodes, rigging, shape_keys, spatial
from .scene_ir_schema import SceneIRSchemaError, validate_instance

SCENE_IR_VERSION = "1.0"
SCENE_IR_VERSIONS = ("1.0", "1.1")
_SCENE_IR_PROP = "blinder_scene_ir"
_METADATA_PROP = "blinder_scene_metadata"
_SIMULATION_PROP = "blinder_scene_simulation"
_INTERNAL_SCENE_PROPS = frozenset({
    _SCENE_IR_PROP,
    _METADATA_PROP,
    _SIMULATION_PROP,
    "blinder_solid_assembly",
    "blinder_runtime_id",
})
_DEFAULT_LOOKDEV = {
    "view_transform": "AgX",
    "look": "None",
    "exposure": 0.0,
    "gamma": 1.0,
    "display_device": "sRGB",
}
_DEFAULT_CAMERA_OPTICS = {
    "sensor_width": 36.0,
    "clip_start": 0.1,
    "clip_end": 1000.0,
    "use_dof": False,
    "focus_distance": 10.0,
    "aperture_fstop": 2.8,
}
_DEFAULT_MOTION_BLUR = {"use_motion_blur": False, "shutter": 0.5}
_SOLID_PRIMITIVE_KINDS = frozenset({"box", "cylinder", "cone", "sphere", "torus", "prism", "primitive"})
_SOLID_GEAR_KINDS = frozenset({"involute", "cycloidal", "escape_wheel", "pallet_fork", "gear"})
_SOLID_FASTENER_KINDS = frozenset({
    "slotted_screw", "jewel_bearing", "chaton", "hex_bolt", "hex_nut", "washer", "fastener",
})
_SOLID_FEATURE_KINDS = frozenset({"extrude", "revolve", "pocket", "loft", "sweep", "shell", "sketch"})
_SOLID_BOOLEAN_KINDS = frozenset({"union", "cut", "intersect", "boolean"})
_SOLID_FINISH_KINDS = frozenset({"fillet", "chamfer", "finish"})
_MATE_KWARGS = (
    "name",
    "datum",
    "datum_kind",
    "origin_mm",
    "direction",
    "normal",
    "radius_mm",
    "target",
    "moving_datum",
    "target_datum",
    "flip",
    "axial_offset_mm",
    "spin_deg",
    "offset_mm",
    "angle_deg",
    "radial_clearance_mm",
    "phase_offset_deg",
)
_RUNTIME_ID = "blinder_runtime_id"
_DEFAULT_RATE = {"fps": 24, "fps_base": 1.0}
# Face boolean attributes. USD export writes face-domain attributes as uniform
# primvars and skips names that start with '.' (usd_writer_mesh.cc). glTF only
# exports a custom attribute when export_attributes is on and the name starts
# with '_', which the stock glTF profiles leave off.
_GROUP_ATTR_PREFIX = "blinder_group_"
_SHARP_ANGLE_PROP = "blinder_sharp_angle_deg"
_ATTR_NAME_MAX = 63
_MESH_SURFACE_FIELDS = (
    "material_slots",
    "face_materials",
    "groups",
    "sharp_angle_deg",
    "sharp_edges",
    "sculpt_layers",
)

_PRIMITIVE_BUILDERS = {
    "cube": api.create_cube,
    "uv_sphere": api.create_uv_sphere,
    "icosphere": api.create_icosphere,
    "cylinder": api.create_cylinder,
    "cone": api.create_cone,
    "plane": api.create_plane,
    "grid": api.create_grid,
    "empty": api.create_empty,
    "camera": api.create_camera,
    "light": api.create_light,
}

_VALID_OBJECT_KINDS = frozenset(
    set(_PRIMITIVE_BUILDERS.keys()) | {"mesh", "import", "generator", "geometry_nodes", "groom", "metaball"}
)

# Keys accepted by the primitive builders. `location`, `rotation`, `scale`, and
# `collection` are object fields, not `params`.
_PRIMITIVE_PARAMS: dict[str, dict[str, Any]] = {
    "cube": {"size": "number", "calc_uvs": "boolean"},
    "uv_sphere": {"radius": "number", "segments": "integer", "rings": "integer", "calc_uvs": "boolean"},
    "icosphere": {"radius": "number", "subdivisions": "integer", "calc_uvs": "boolean"},
    "cylinder": {
        "radius": "number",
        "depth": "number",
        "segments": "integer",
        "cap_ends": "boolean",
        "cap_tris": "boolean",
        "calc_uvs": "boolean",
    },
    "cone": {
        "radius1": "number",
        "radius2": "number",
        "depth": "number",
        "segments": "integer",
        "cap_ends": "boolean",
        "cap_tris": "boolean",
        "calc_uvs": "boolean",
    },
    "plane": {"size": "number", "calc_uvs": "boolean"},
    "grid": {"x_segments": "integer", "y_segments": "integer", "size": "number", "calc_uvs": "boolean"},
    "empty": {
        "display_type": ("PLAIN_AXES", "ARROWS", "SINGLE_ARROW", "CIRCLE", "CUBE", "SPHERE", "CONE", "IMAGE"),
        "display_size": "number",
    },
    "camera": {
        "lens": "number",
        "clip_start": "number",
        "clip_end": "number",
        "sensor_width": "number",
        "look_at_point": "array",
        "set_active": "boolean",
        "use_dof": "boolean",
        "focus_distance": "number",
        "aperture_fstop": "number",
        "focus_object": "string",
    },
    "light": {
        "light_type": ("POINT", "SUN", "SPOT", "AREA"),
        "energy": "number",
        "color": "array",
        "look_at_point": "array",
        "size": "number",
    },
}
_VALID_CONSTRAINT_TYPES = frozenset({"snap_to_ground", "place_on_top", "align", "scatter_on_surface"})
_VALID_ANIMATION_TYPES = frozenset({"keyframes", "turntable"})
_VALID_INTERPOLATIONS = frozenset(
    {
        "CONSTANT",
        "LINEAR",
        "BEZIER",
        "SINE",
        "QUAD",
        "CUBIC",
        "QUART",
        "QUINT",
        "EXPO",
        "CIRC",
        "BACK",
        "BOUNCE",
        "ELASTIC",
    }
)
_DEFAULT_TURNTABLE_RIG = "BlinderTurntableRig"
_MESHLIKE_KINDS = frozenset(_VALID_OBJECT_KINDS - {"empty", "camera", "light"})


def _vec3(val: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if val is None:
        return default
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        raise ValueError(f"Expected 3-element vector, got {val!r}")
    return (float(val[0]), float(val[1]), float(val[2]))


def _round_vec(vec: Any, ndigits: int = 6) -> list[float]:
    return [round(float(v), ndigits) for v in vec]


def _vec3_list(val: Any, label: str) -> list[float]:
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        raise ValueError(f"{label} must be a 3-vector, got {val!r}")
    out = [float(val[0]), float(val[1]), float(val[2])]
    if not all(math.isfinite(v) for v in out):
        raise ValueError(f"{label} must be a finite 3-vector, got {val!r}")
    return out


def _as_frame_number(val: Any, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise TypeError(f"{label} must be an integer frame, got {val!r}")
    frame = int(val)
    if abs(float(val) - frame) > 1e-6:
        raise ValueError(f"{label} must be an integer frame, got {val!r}")
    return frame


def _validate_animation(animation: Any) -> list[dict[str, Any]]:
    if animation is None:
        return []
    if not isinstance(animation, list):
        raise TypeError("'animation' must be a list")
    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(animation):
        if not isinstance(entry, dict):
            raise TypeError(f"animation[{idx}] must be a dict")
        kind = entry.get("type")
        if kind not in _VALID_ANIMATION_TYPES:
            raise ValueError(
                f"animation[{idx}] has unknown type {kind!r}. Valid: {sorted(_VALID_ANIMATION_TYPES)}"
            )
        if kind == "keyframes":
            target = entry.get("target")
            if not isinstance(target, str) or not target.strip():
                raise ValueError(f"animation[{idx}] keyframes requires a non-empty 'target'")
            keys = entry.get("keyframes")
            if not isinstance(keys, list) or not keys:
                raise ValueError(f"animation[{idx}] keyframes requires a non-empty 'keyframes' list")
            keyframes_out: list[dict[str, Any]] = []
            for key_index, key in enumerate(keys):
                if not isinstance(key, dict) or "frame" not in key:
                    raise ValueError(f"animation[{idx}].keyframes[{key_index}] must be a dict with 'frame'")
                if "rotation" in key and "rotation_degrees" in key:
                    raise ValueError(
                        f"animation[{idx}].keyframes[{key_index}] must not set both 'rotation' and 'rotation_degrees'"
                    )
                channels = [name for name in ("location", "rotation", "rotation_degrees", "scale") if name in key]
                if not channels:
                    raise ValueError(
                        f"animation[{idx}].keyframes[{key_index}] needs location, rotation, rotation_degrees, or scale"
                    )
                key_out: dict[str, Any] = {"frame": _as_frame_number(key["frame"], f"animation[{idx}].keyframes[{key_index}].frame")}
                for name in channels:
                    key_out[name] = _vec3_list(key[name], f"animation[{idx}].keyframes[{key_index}].{name}")
                keyframes_out.append(key_out)
            interpolation = str(entry.get("interpolation", "LINEAR")).upper()
            if interpolation not in _VALID_INTERPOLATIONS:
                raise ValueError(
                    f"animation[{idx}] interpolation {interpolation!r} is unsupported. "
                    f"Valid: {sorted(_VALID_INTERPOLATIONS)}"
                )
            item: dict[str, Any] = {
                "type": "keyframes",
                "target": target,
                "interpolation": interpolation,
                "keyframes": keyframes_out,
            }
            if entry.get("frame_start") is not None:
                item["frame_start"] = _as_frame_number(entry["frame_start"], f"animation[{idx}].frame_start")
            if entry.get("frame_end") is not None:
                item["frame_end"] = _as_frame_number(entry["frame_end"], f"animation[{idx}].frame_end")
            if "frame_start" in item and "frame_end" in item and item["frame_end"] < item["frame_start"]:
                raise ValueError(
                    f"animation[{idx}] frame_end ({item['frame_end']}) must be >= frame_start ({item['frame_start']})"
                )
            normalized.append(item)
            continue
        mode = str(entry.get("mode", "object")).lower()
        if mode not in ("object", "camera"):
            raise ValueError(f"animation[{idx}] turntable mode must be 'object' or 'camera', got {mode!r}")
        axis = str(entry.get("axis", "Z")).upper()
        if axis not in ("X", "Y", "Z"):
            raise ValueError(f"animation[{idx}] turntable axis must be 'X', 'Y', or 'Z', got {axis!r}")
        frames = _as_frame_number(entry.get("frames", 36), f"animation[{idx}].frames")
        if frames < 1:
            raise ValueError(f"animation[{idx}] turntable frames must be >= 1")
        revolutions = float(entry.get("revolutions", 1.0))
        if not math.isfinite(revolutions):
            raise ValueError(f"animation[{idx}] turntable revolutions must be finite")
        rig_name = str(entry.get("rig_name", _DEFAULT_TURNTABLE_RIG))
        if not rig_name.strip():
            raise ValueError(f"animation[{idx}] turntable rig_name must be a non-empty string")
        item = {
            "type": "turntable",
            "frames": frames,
            "start_frame": _as_frame_number(entry.get("start_frame", 1), f"animation[{idx}].start_frame"),
            "axis": axis,
            "revolutions": revolutions,
            "mode": mode,
            "rig_name": rig_name,
        }
        if entry.get("targets") is not None:
            targets = entry["targets"]
            if isinstance(targets, str):
                targets = [targets]
            if (
                not isinstance(targets, list)
                or not targets
                or not all(isinstance(name, str) and name.strip() for name in targets)
            ):
                raise ValueError(f"animation[{idx}] turntable 'targets' must be a non-empty list of object names")
            item["targets"] = list(targets)
        normalized.append(item)
    return normalized


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _geometry_group_ref(node: dict[str, Any]) -> str | None:
    if node.get("type") != "GeometryNodeGroup":
        return None
    ref = node.get("node_group", node.get("node_tree"))
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"GeometryNodeGroup node {node.get('id')!r} must reference a node group by name")
    return ref


def _validate_geometry_node_group_refs(owner: str, spec: dict[str, Any], group_names: set[str]) -> None:
    for node in spec.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        ref = _geometry_group_ref(node)
        if ref is not None and ref not in group_names:
            raise ValueError(
                f"{owner!r} GeometryNodeGroup references unknown node group {ref!r}. "
                "Define it in the top-level 'node_groups' section."
            )


def _ordered_node_groups(groups: dict[str, dict[str, Any]]) -> list[str]:
    """Compile shared groups before the groups that reference them."""
    deps: dict[str, set[str]] = {}
    for name, spec in groups.items():
        needed: set[str] = set()
        for node in spec.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            ref = _geometry_group_ref(node)
            if ref is None or ref not in groups:
                continue
            if ref == name:
                raise ValueError(f"Node group {name!r} references itself")
            needed.add(ref)
        deps[name] = needed
    ordered: list[str] = []
    pending = set(groups)
    while pending:
        ready = sorted(name for name in pending if deps[name].isdisjoint(pending))
        if not ready:
            raise ValueError(f"Node groups have a cycle: {sorted(pending)}")
        ordered.extend(ready)
        pending.difference_update(ready)
    return ordered


def _canonical_enum(value: Any, choices: tuple[str, ...]) -> Any:
    if not isinstance(value, str):
        return value
    for choice in choices:
        if value.casefold() == choice.casefold():
            return choice
    return value


def _normalize_primitive_params(name: str, kind: str, params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise TypeError(f"Object {name!r} kind {kind!r} params must be an object, got {type(params).__name__}")
    catalog = _PRIMITIVE_PARAMS.get(kind)
    if catalog is None:
        return dict(params)
    unknown = sorted(set(params) - set(catalog))
    if unknown:
        hint = ""
        if kind in ("cylinder", "cone", "uv_sphere") and "vertices" in unknown:
            hint = " The segment count key is 'segments'."
        raise ValueError(
            f"Object {name!r} kind {kind!r} has unknown params {unknown}. "
            f"Valid params: {sorted(catalog)}.{hint}"
        )
    normalized: dict[str, Any] = {}
    for key, raw in params.items():
        spec = catalog[key]
        if isinstance(spec, tuple):
            value = _canonical_enum(raw, spec)
            if value not in spec:
                raise ValueError(f"Object {name!r} params.{key} must be one of {list(spec)}, got {raw!r}")
            normalized[key] = value
            continue
        if spec == "boolean":
            if not isinstance(raw, bool):
                raise TypeError(f"Object {name!r} params.{key} must be a boolean, got {raw!r}")
        elif spec == "integer":
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise TypeError(f"Object {name!r} params.{key} must be an integer, got {raw!r}")
        elif spec == "number":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise TypeError(f"Object {name!r} params.{key} must be a number, got {raw!r}")
        elif spec == "array" and raw is not None and not isinstance(raw, (list, tuple)):
            raise TypeError(f"Object {name!r} params.{key} must be an array, got {raw!r}")
        elif spec == "string" and raw is not None and not isinstance(raw, str):
            raise TypeError(f"Object {name!r} params.{key} must be a string, got {raw!r}")
        normalized[key] = raw
    return normalized


def _normalize_shade(name: str, shade: Any) -> Any:
    if shade is None:
        return None
    if isinstance(shade, str):
        mode = shade.casefold()
        if mode not in ("smooth", "flat"):
            raise ValueError(f"Object {name!r} shade must be 'smooth' or 'flat', got {shade!r}")
        return mode
    if not isinstance(shade, dict):
        raise TypeError(f"Object {name!r} shade must be 'smooth', 'flat', or an object")
    mode = str(shade.get("mode", "smooth")).casefold()
    if mode not in ("smooth", "flat"):
        raise ValueError(f"Object {name!r} shade.mode must be 'smooth' or 'flat', got {shade.get('mode')!r}")
    angle = shade.get("auto_smooth", shade.get("angle"))
    if angle is not None and (isinstance(angle, bool) or not isinstance(angle, (int, float))):
        raise TypeError(f"Object {name!r} shade.auto_smooth must be a degree angle")
    if angle is not None and not 0.0 <= float(angle) <= 180.0:
        raise ValueError(f"Object {name!r} shade.auto_smooth must be between 0 and 180, got {angle!r}")
    out: dict[str, Any] = {"mode": mode}
    if angle is not None:
        out["auto_smooth"] = float(angle)
    return out


def validate_scene_ir(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a Scene IR dict without mutating the scene."""
    if not isinstance(spec, dict):
        raise TypeError("Scene IR spec must be a dict")
    # Patch clears a list with null. The schema stores those fields as arrays.
    for key in ("objects", "constraints", "animation", "rigs", "booleans", "exports"):
        if key in spec and spec[key] is None:
            spec[key] = []
    if spec.get("node_groups") is None and "node_groups" in spec:
        spec["node_groups"] = {}
    if spec.get("materials") is None and "materials" in spec:
        spec["materials"] = {}
    try:
        validate_instance(spec)
    except SceneIRSchemaError as exc:
        raise ValueError(f"Scene IR does not match the published schema: {exc}") from exc

    ver = str(spec.get("schema_version", SCENE_IR_VERSION))
    if ver not in SCENE_IR_VERSIONS:
        raise ValueError(f"Unsupported schema_version {ver!r} (expected one of {list(SCENE_IR_VERSIONS)})")

    materials = spec.get("materials", {})
    if not isinstance(materials, dict):
        raise TypeError("'materials' must be a dict mapping material names to definitions")
    for mat_name, mat_def in materials.items():
        if not isinstance(mat_name, str) or not mat_name.strip():
            raise ValueError(f"Invalid material name: {mat_name!r}")
        if not isinstance(mat_def, dict):
            raise TypeError(f"Material {mat_name!r} definition must be a dict")
        modes = [k for k in ("preset", "pbr", "graph") if k in mat_def]
        if len(modes) != 1:
            raise ValueError(
                f"Material {mat_name!r} must specify exactly one of 'preset', 'pbr', or 'graph' (got {modes})"
            )
        if "pbr" in mat_def:
            _validate_pbr_material(mat_name, mat_def["pbr"])

    node_groups = spec.get("node_groups", {})
    if node_groups is None:
        node_groups = {}
    if not isinstance(node_groups, dict):
        raise TypeError("'node_groups' must be a dict mapping group names to geometry-node specs")
    for group_name, group_spec in node_groups.items():
        if not isinstance(group_name, str) or not group_name.strip():
            raise ValueError(f"Invalid node group name: {group_name!r}")
        if not isinstance(group_spec, dict) or not isinstance(group_spec.get("nodes"), list):
            raise ValueError(f"Node group {group_name!r} must be a dict with a 'nodes' list")
        _validate_geometry_node_group_refs(group_name, group_spec, set(node_groups))

    objects = spec.get("objects", [])
    if not isinstance(objects, list):
        raise TypeError("'objects' must be a list of object definitions")
    seen_names: set[str] = set()
    for idx, obj_def in enumerate(objects):
        if not isinstance(obj_def, dict):
            raise TypeError(f"objects[{idx}] must be a dict")
        name = obj_def.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"objects[{idx}] must have a non-empty 'name'")
        if name in seen_names:
            raise ValueError(f"Duplicate object name {name!r} in Scene IR")
        seen_names.add(name)
        if "parent_inverse" in obj_def:
            if not obj_def.get("parent") or obj_def["parent_inverse"][3] != [0, 0, 0, 1]:
                raise ValueError(f"{name}: parent_inverse requires a parent and an affine matrix")
        kind = obj_def.get("kind")
        if isinstance(kind, str):
            match = next((valid for valid in _VALID_OBJECT_KINDS if kind.casefold() == valid.casefold()), None)
            if match is not None:
                obj_def["kind"] = match
                kind = match
        if kind not in _VALID_OBJECT_KINDS:
            raise ValueError(
                f"Object {name!r} has unknown kind {kind!r}. Valid kinds: {sorted(_VALID_OBJECT_KINDS)}"
            )
        if "uv_layers" in obj_def and kind != "mesh":
            raise ValueError(f"Object {name!r}: named UV layers require kind 'mesh'")
        if kind == "mesh":
            if not isinstance(obj_def.get("verts"), list) or not isinstance(obj_def.get("faces"), list):
                raise ValueError(f"Mesh object {name!r} requires 'verts' and 'faces' lists")
            _validate_uv_layers(name, obj_def)
            _validate_mesh_surface(name, obj_def, set(materials))
            shape_keys.validate_targets(obj_def)
        elif kind == "geometry_nodes":
            gn_specs = obj_def.get("geometry_nodes")
            if not isinstance(gn_specs, list) or not gn_specs:
                raise ValueError(f"Object {name!r} kind 'geometry_nodes' requires a non-empty 'geometry_nodes' list")
            for gn_def in gn_specs:
                if isinstance(gn_def, dict) and isinstance(gn_def.get("spec"), dict):
                    _validate_geometry_node_group_refs(name, gn_def["spec"], set(node_groups))
        elif kind == "groom":
            surface_name = obj_def.get("surface")
            if not isinstance(surface_name, str) or not surface_name.strip():
                raise ValueError(f"Object {name!r} kind 'groom' requires a surface mesh name")
            if not isinstance(obj_def.get("groom"), dict):
                raise ValueError(f"Object {name!r} kind 'groom' requires a 'groom' parameter object")
        elif kind == "metaball":
            from .metaball import normalize_params

            if obj_def.get("params") is not None and not isinstance(obj_def.get("params"), dict):
                raise TypeError(f"Object {name!r} metaball 'params' must be a dict")
            obj_def["params"] = normalize_params(obj_def.get("params"))
        else:
            present = [key for key in _MESH_SURFACE_FIELDS if obj_def.get(key) is not None]
            if present:
                raise ValueError(
                    f"Object {name!r} kind {kind!r} cannot set {present}; those fields belong on kind 'mesh'"
                )
        if kind == "import":
            fp = obj_def.get("filepath")
            if not isinstance(fp, str) or not fp.strip():
                raise ValueError(f"Import object {name!r} requires a non-empty 'filepath'")
        elif kind == "generator":
            from . import generators as generators_mod

            generator_kind = obj_def.get("generator")
            if not isinstance(generator_kind, str) or generator_kind not in generators_mod.GENERATOR_CATALOG:
                raise ValueError(
                    f"Object {name!r} generator must be one of {sorted(generators_mod.GENERATOR_CATALOG)}, "
                    f"got {generator_kind!r}"
                )
            if "params" in obj_def and obj_def["params"] is not None and not isinstance(obj_def["params"], dict):
                raise TypeError(f"Object {name!r} generator 'params' must be a dict")
            if "materials" in obj_def and obj_def["materials"] is not None and not isinstance(obj_def["materials"], dict):
                raise TypeError(f"Object {name!r} generator 'materials' must be a dict")
        mat_ref = obj_def.get("material")
        if mat_ref is not None and not isinstance(mat_ref, str):
            raise TypeError(f"Object {name!r} 'material' must be a string or null")
        for mod_idx, mod_def in enumerate(obj_def.get("modifiers") or []):
            if isinstance(mod_def, dict) and "after_geometry_nodes" in mod_def and not isinstance(
                mod_def.get("after_geometry_nodes"), bool
            ):
                raise TypeError(
                    f"Object {name!r} modifiers[{mod_idx}].after_geometry_nodes must be a boolean"
                )
        if kind in _PRIMITIVE_PARAMS and obj_def.get("params") is not None:
            obj_def["params"] = _normalize_primitive_params(name, kind, obj_def.get("params"))
        if obj_def.get("shade") is not None:
            obj_def["shade"] = _normalize_shade(name, obj_def.get("shade"))
        if "auto_uv" in obj_def and not isinstance(obj_def.get("auto_uv"), bool):
            raise TypeError(f"Object {name!r} auto_uv must be a boolean")
        if "optimize" in obj_def and obj_def["optimize"] is not None:
            if kind in ("camera", "light", "empty", "groom"):
                raise ValueError(f"Object {name!r} kind {kind!r} cannot carry an optimize block")
            from . import optimize as optimize_mod

            optimize_mod.validate_optimize_spec(obj_def["optimize"], object_name=name)
        if "remesh" in obj_def and obj_def["remesh"] is not None:
            if kind in ("camera", "light", "empty", "groom"):
                raise ValueError(f"Object {name!r} kind {kind!r} cannot carry a remesh block")
            from .remesh import validate_remesh_spec

            validate_remesh_spec(obj_def["remesh"], object_name=name)
        if "collision" in obj_def and obj_def["collision"] is not None:
            if kind in ("camera", "light", "empty", "groom"):
                raise ValueError(f"Object {name!r} kind {kind!r} cannot carry a collision block")
            from .collision import validate_collision_spec

            validate_collision_spec(obj_def["collision"], object_name=name)

    constraints = spec.get("constraints", [])
    if not isinstance(constraints, list):
        raise TypeError("'constraints' must be a list")
    for idx, c in enumerate(constraints):
        if not isinstance(c, dict):
            raise TypeError(f"constraints[{idx}] must be a dict")
        ctype = c.get("type")
        if ctype not in _VALID_CONSTRAINT_TYPES:
            raise ValueError(
                f"constraints[{idx}] has unknown type {ctype!r}. Valid: {sorted(_VALID_CONSTRAINT_TYPES)}"
            )
        if ctype == "snap_to_ground" and not (c.get("target") or c.get("targets")):
            raise ValueError(f"constraints[{idx}] snap_to_ground requires 'target' or 'targets'")
        if ctype == "place_on_top" and (not c.get("target") or not c.get("support")):
            raise ValueError(f"constraints[{idx}] place_on_top requires 'target' and 'support'")
        if ctype == "align" and not c.get("targets"):
            raise ValueError(f"constraints[{idx}] align requires 'targets'")
        if ctype == "scatter_on_surface":
            if not isinstance(c.get("surface"), str) or not c.get("surface").strip():
                raise ValueError(f"constraints[{idx}] scatter_on_surface requires a non-empty 'surface'")
            protos = c.get("prototypes")
            if isinstance(protos, str):
                protos = [protos]
            if (
                not isinstance(protos, list)
                or not protos
                or not all(isinstance(item, str) and item.strip() for item in protos)
            ):
                raise ValueError(f"constraints[{idx}] scatter_on_surface requires non-empty 'prototypes'")

    exports = spec.get("exports", [])
    if not isinstance(exports, list):
        raise TypeError("'exports' must be a list")
    for idx, ex in enumerate(exports):
        if not isinstance(ex, dict) or not ex.get("filepath"):
            raise ValueError(f"exports[{idx}] must be a dict with 'filepath'")

    animation = _validate_animation(spec.get("animation", []))
    animated_names: set[str] = set()
    for entry in animation:
        if entry.get("type") == "keyframes" and isinstance(entry.get("target"), str):
            animated_names.add(entry["target"])
        if entry.get("type") == "turntable" and isinstance(entry.get("targets"), list):
            animated_names.update(name for name in entry["targets"] if isinstance(name, str))
    raw_booleans = spec.get("booleans", [])
    if not isinstance(raw_booleans, list):
        raise TypeError("'booleans' must be a list")
    booleans: list[dict[str, Any]] = []
    morph_objects = {obj["name"] for obj in objects if obj.get("morph_targets")}
    for idx, raw_op in enumerate(raw_booleans):
        op = boolean.normalize_boolean_op(raw_op, index=idx)
        if op["target"] in morph_objects:
            raise ValueError(f"booleans[{idx}] would change morph target topology")
        if op["target"] not in seen_names:
            raise ValueError(
                f"booleans[{idx}] target {op['target']!r} is not an object in this Scene IR"
            )
        for cutter_name in op["cutters"]:
            if cutter_name not in seen_names:
                raise ValueError(
                    f"booleans[{idx}] cutter {cutter_name!r} is not an object in this Scene IR"
                )
            if op["delete_cutters"] and cutter_name in animated_names:
                raise ValueError(
                    f"booleans[{idx}] deletes cutter {cutter_name!r}, which is also an animation target"
                )
        booleans.append(op)
    if "lighting" in spec:
        lighting_spec = lighting.normalize_lighting_spec(spec.get("lighting"))
    else:
        lighting_spec = None
    lightmap_spec = _normalize_lightmap(spec.get("lightmap"), seen_names)
    texture_presets = _normalize_texture_presets(spec.get("texture_presets"))
    rigs = rigging.normalize_rigs(spec.get("rigs", []))
    for rig in rigs:
        if rig["name"] in seen_names:
            raise ValueError(f"Rig name {rig['name']!r} collides with an object name")

    lookdev_spec = _normalize_lookdev(spec.get("lookdev")) if "lookdev" in spec else None
    cameras_spec = _normalize_cameras(spec.get("cameras")) if "cameras" in spec else None
    solids_spec = _normalize_solids(spec.get("solids")) if "solids" in spec else None
    metadata_spec = _normalize_scene_metadata(spec.get("metadata"), "metadata") if "metadata" in spec else None
    simulation_spec = _normalize_scene_metadata(spec.get("simulation"), "simulation") if "simulation" in spec else None
    motion_blur_spec = _normalize_motion_blur(spec.get("motion_blur")) if "motion_blur" in spec else None
    if lookdev_spec is not None and motion_blur_spec is None and isinstance(lookdev_spec.get("motion_blur"), dict):
        motion_blur_spec = lookdev_spec.get("motion_blur")

    normalized = {
        "schema_version": ver,
        "name": str(spec.get("name", "blinder_scene")),
        "units": str(spec.get("units", "meters")),
        "qa_preset": str(spec.get("qa_preset", "web_gltf")),
        "auto_uv": bool(spec.get("auto_uv", True)),
        "materials": copy.deepcopy(materials),
        "node_groups": copy.deepcopy(node_groups),
        "objects": copy.deepcopy(objects),
        "constraints": copy.deepcopy(constraints),
        "animation": animation,
        "rigs": rigs,
        "lighting": lighting_spec,
        "booleans": booleans,
        "exports": copy.deepcopy(exports),
    }
    if "frame_rate" in spec:
        normalized["frame_rate"] = {"fps_base": 1.0, **spec["frame_rate"]}
    if lightmap_spec is not None:
        normalized["lightmap"] = lightmap_spec
    if "runtime" in spec:
        from . import runtime_metadata

        runtime = runtime_metadata._normalize_metadata(spec["runtime"])
        deleted = {name for op in booleans if op["delete_cutters"] for name in op["cutters"]}
        unresolved = {n["name"] for n in runtime["nodes"]} - (seen_names - deleted)
        if unresolved:
            raise ValueError(f"Runtime nodes must name retained objects: {sorted(unresolved)}")
        normalized["runtime"] = runtime
    if texture_presets:
        normalized["texture_presets"] = texture_presets
    if isinstance(spec.get("assembly"), dict):
        normalized["assembly"] = copy.deepcopy(spec["assembly"])
    if lookdev_spec is not None:
        normalized["lookdev"] = lookdev_spec
    if cameras_spec is not None:
        normalized["cameras"] = cameras_spec
    if solids_spec is not None:
        normalized["solids"] = solids_spec
    if metadata_spec is not None:
        normalized["metadata"] = metadata_spec
    if simulation_spec is not None:
        normalized["simulation"] = simulation_spec
    if motion_blur_spec is not None:
        normalized["motion_blur"] = motion_blur_spec
    for constraint in normalized["constraints"]:
        if constraint.get("type") == "scatter_on_surface" and isinstance(constraint.get("prototypes"), str):
            constraint["prototypes"] = [constraint["prototypes"]]
    return normalized


def _normalize_lightmap(spec: Any, names: set[str]) -> dict[str, Any] | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError("lightmap must be an object")
    unknown = set(spec.keys()) - {"names", "layer", "margin", "density", "texture_size"}
    if unknown:
        raise ValueError(f"lightmap has unknown keys {sorted(unknown)}")
    mesh_names = spec.get("names")
    if not isinstance(mesh_names, list) or not mesh_names or not all(isinstance(item, str) and item.strip() for item in mesh_names):
        raise ValueError("lightmap.names must be a non-empty list of object names")
    missing = [item for item in mesh_names if item not in names]
    if missing:
        raise ValueError(f"lightmap.names are not objects in this Scene IR: {missing}")
    layer = spec.get("layer", "Lightmap")
    if not api._valid_uv_name(layer) or layer == "UVMap":
        raise ValueError("lightmap.layer must be a UV name other than 'UVMap'")
    margin = spec.get("margin", 0.02)
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0.0 <= float(margin) <= 1.0:
        raise ValueError(f"lightmap.margin must be in [0, 1], got {margin!r}")
    density = spec.get("density")
    if density is not None and (isinstance(density, bool) or not isinstance(density, (int, float)) or float(density) <= 0.0):
        raise ValueError(f"lightmap.density must be > 0, got {density!r}")
    texture_size = spec.get("texture_size", 1024)
    if isinstance(texture_size, bool) or not isinstance(texture_size, (int, float)) or float(texture_size) <= 0.0:
        raise ValueError(f"lightmap.texture_size must be > 0, got {texture_size!r}")
    return {
        "names": list(mesh_names),
        "layer": layer,
        "margin": float(margin),
        "density": None if density is None else float(density),
        "texture_size": float(texture_size),
    }


def _normalize_texture_presets(spec: Any) -> list[dict[str, Any]]:
    if spec is None:
        return []
    if not isinstance(spec, list):
        raise TypeError("texture_presets must be a list")
    presets: list[dict[str, Any]] = []
    for idx, item in enumerate(spec):
        if not isinstance(item, dict):
            raise TypeError(f"texture_presets[{idx}] must be an object")
        kind = item.get("kind")
        if kind not in ("tiles", "weave"):
            raise ValueError(f"texture_presets[{idx}].kind must be 'tiles' or 'weave', got {kind!r}")
        seed = item.get("seed", 0)
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError(f"texture_presets[{idx}].seed must be an integer >= 0, got {seed!r}")
        presets.append({"kind": kind, "seed": seed})
    return presets


def _resolve_rel_path(filepath: str, base_dir: str | None) -> str:
    if os.path.isabs(filepath) or not base_dir:
        return os.path.abspath(filepath)
    return os.path.abspath(os.path.join(base_dir, filepath))


def _resolve_graph_images(graph: Any, base_dir: str | None) -> None:
    """Resolve shader/geometry-node image paths against the recipe directory."""
    if not isinstance(graph, dict):
        return
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        image = node.get("image")
        if not isinstance(image, str) or not image.strip():
            continue
        resolved = _resolve_rel_path(image, base_dir)
        if os.path.isfile(resolved):
            node["image"] = resolved


_PBR_IMAGE_KEYS = (
    "base_color_image",
    "metallic_image",
    "roughness_image",
    "normal_image",
    "opacity_image",
    "ao_image",
    "emission_image",
    "clearcoat_image",
    "sheen_image",
    "transmission_image",
    "specular_image",
    "height_image",
)


def _validate_pbr_material(mat_name: str, pbr: Any) -> None:
    if not isinstance(pbr, dict):
        raise TypeError(f"Material {mat_name!r} 'pbr' must be a dict")
    api._validate_uv_bindings(pbr.get("uv_bindings"), pbr)
    shared = None
    if "udim" in pbr and pbr["udim"] is not None:
        shared = api._udim_numbers(pbr["udim"], label=f"Material {mat_name!r} pbr.udim")
    for key in _PBR_IMAGE_KEYS:
        if key not in pbr or pbr[key] is None:
            continue
        api._coerce_pbr_image(pbr[key], shared, label=f"Material {mat_name!r} pbr.{key}")
    if "alpha_mode" in pbr and pbr["alpha_mode"] is not None:
        mode = pbr["alpha_mode"]
        if not isinstance(mode, str) or mode.upper() not in ("OPAQUE", "MASK", "BLEND"):
            raise ValueError(f"Material {mat_name!r} pbr.alpha_mode must be OPAQUE, MASK, or BLEND")
    if "normal_convention" in pbr and pbr["normal_convention"] is not None:
        convention = pbr["normal_convention"]
        if not isinstance(convention, str) or convention.upper() not in ("OPENGL", "DIRECTX"):
            raise ValueError(f"Material {mat_name!r} pbr.normal_convention must be OPENGL or DIRECTX")
    if "double_sided" in pbr and pbr["double_sided"] is not None and not isinstance(pbr["double_sided"], bool):
        raise TypeError(f"Material {mat_name!r} pbr.double_sided must be a boolean")
    if "uv_transform" in pbr and pbr["uv_transform"] is not None and not isinstance(pbr["uv_transform"], dict):
        raise TypeError(f"Material {mat_name!r} pbr.uv_transform must be an object")
    api._validate_uv_transforms(pbr.get("uv_transforms"), pbr.get("uv_bindings"), pbr, pbr.get("uv_transform"))
    if "height_scale" in pbr and pbr["height_scale"] is not None:
        scale = api._finite_metres(f"Material {mat_name!r} pbr.height_scale", pbr["height_scale"])
        if scale and not pbr.get("height_image"):
            raise ValueError(f"Material {mat_name!r} pbr.height_scale requires a height map")


def _build_material(
    mat_name: str,
    mat_def: dict[str, Any],
    *,
    base_dir: str | None = None,
) -> blinder.types.Material:
    if "preset" in mat_def:
        params = mat_def.get("params") if "params" in mat_def else mat_def.get("overrides")
        preset_key = str(mat_def["preset"])
        if preset_key in nodes.MATERIAL_PRESETS:
            res = nodes.create_material_preset(preset_key, name=mat_name, params=params, replace=True)
            return blinder.data.materials[res["material"]]
        from blinder import material_search
        return material_search.resolve_preset(preset_key, name=mat_name, params=params, replace=True)
    if "pbr" in mat_def:
        pbr = dict(mat_def["pbr"])
        if "base_color" in pbr and isinstance(pbr["base_color"], list):
            pbr["base_color"] = tuple(float(c) for c in pbr["base_color"])
        if "emission_color" in pbr and isinstance(pbr["emission_color"], list):
            pbr["emission_color"] = tuple(float(c) for c in pbr["emission_color"])
        for key in _PBR_IMAGE_KEYS:
            slot = pbr.get(key)
            if isinstance(slot, str):
                pbr[key] = _resolve_rel_path(slot, base_dir)
            elif isinstance(slot, dict) and isinstance(slot.get("path"), str):
                resolved = dict(slot)
                resolved["path"] = _resolve_rel_path(slot["path"], base_dir)
                pbr[key] = resolved
        return api.create_pbr_material(mat_name, **pbr)
    if "graph" in mat_def:
        graph = copy.deepcopy(mat_def["graph"])
        _resolve_graph_images(graph, base_dir)
        res = nodes.build_shader_graph(mat_name, graph, replace=True)
        return blinder.data.materials[res["material"]]
    raise ValueError(f"Unsupported material definition for {mat_name!r}")


def _require_index(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer, got {value!r}")
    return value


def _group_attr_name(group_name: str) -> str:
    return f"{_GROUP_ATTR_PREFIX}{group_name}"


def _valid_group_name(name: str) -> bool:
    if not name or not (name[0].isascii() and (name[0].isalpha() or name[0] == "_")):
        return False
    if not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in name):
        return False
    return len(_group_attr_name(name)) <= _ATTR_NAME_MAX


def _validate_mesh_surface(name: str, obj_def: dict[str, Any], material_names: set[str]) -> None:
    faces = obj_def["faces"]
    verts = obj_def["verts"]
    nfaces = len(faces)
    nverts = len(verts)
    slots = obj_def.get("material_slots")
    face_mats = obj_def.get("face_materials")
    groups = obj_def.get("groups")
    has_angle = obj_def.get("sharp_angle_deg") is not None
    has_edges = obj_def.get("sharp_edges") is not None

    if slots is not None:
        if not isinstance(slots, list) or not all(isinstance(item, str) and item.strip() for item in slots):
            raise TypeError(f"Mesh {name!r} material_slots must be a list of material names")
        unknown = [item for item in slots if item not in material_names]
        if unknown:
            raise ValueError(f"Mesh {name!r} material_slots reference unknown materials: {unknown}")
        mat_ref = obj_def.get("material")
        if isinstance(mat_ref, str):
            if not slots:
                raise ValueError(f"Mesh {name!r} sets material {mat_ref!r} but material_slots is empty")
            if mat_ref != slots[0]:
                raise ValueError(
                    f"Mesh {name!r} material {mat_ref!r} does not match material_slots[0] {slots[0]!r}"
                )
    elif face_mats is not None:
        raise ValueError(f"Mesh {name!r} face_materials requires material_slots")

    if face_mats is not None:
        if not isinstance(face_mats, list):
            raise TypeError(f"Mesh {name!r} face_materials must be a list")
        if len(face_mats) != nfaces:
            raise ValueError(
                f"Mesh {name!r} face_materials length {len(face_mats)} != face count {nfaces}"
            )
        nslots = len(slots or [])
        for index, slot_index in enumerate(face_mats):
            slot_index = _require_index(slot_index, f"Mesh {name!r} face_materials[{index}]")
            if slot_index < 0 or slot_index >= nslots:
                raise ValueError(
                    f"Mesh {name!r} face_materials[{index}]={slot_index} is outside material_slots (0..{nslots - 1})"
                )
    elif isinstance(slots, list) and len(slots) > 1 and nfaces:
        raise ValueError(
            f"Mesh {name!r} has {len(slots)} material_slots and needs face_materials, one index per face"
        )

    if groups is not None:
        if not isinstance(groups, dict):
            raise TypeError(f"Mesh {name!r} groups must be a dict of name -> face indices")
        for gname, indices in groups.items():
            if not isinstance(gname, str) or not _valid_group_name(gname):
                raise ValueError(
                    f"Mesh {name!r} group name {gname!r} must be an ASCII identifier that fits a face attribute"
                )
            if not isinstance(indices, list):
                raise TypeError(f"Mesh {name!r} group {gname!r} must be a list of face indices")
            for index, face_index in enumerate(indices):
                face_index = _require_index(face_index, f"Mesh {name!r} group {gname!r}[{index}]")
                if face_index < 0 or face_index >= nfaces:
                    raise ValueError(
                        f"Mesh {name!r} group {gname!r} face index {face_index} is outside 0..{nfaces - 1}"
                    )

    if has_angle:
        angle = obj_def["sharp_angle_deg"]
        if isinstance(angle, bool) or not isinstance(angle, (int, float)):
            raise TypeError(f"Mesh {name!r} sharp_angle_deg must be a number of degrees")
        if float(angle) < 0.0 or float(angle) > 180.0:
            raise ValueError(f"Mesh {name!r} sharp_angle_deg must be between 0 and 180, got {angle!r}")
    if has_edges:
        sharp_edges = obj_def["sharp_edges"]
        if not isinstance(sharp_edges, list):
            raise TypeError(f"Mesh {name!r} sharp_edges must be a list of [v0, v1] pairs")
        for index, pair in enumerate(sharp_edges):
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise TypeError(f"Mesh {name!r} sharp_edges[{index}] must be a [v0, v1] pair")
            a = _require_index(pair[0], f"Mesh {name!r} sharp_edges[{index}][0]")
            b = _require_index(pair[1], f"Mesh {name!r} sharp_edges[{index}][1]")
            if a < 0 or b < 0 or a >= nverts or b >= nverts or a == b:
                raise ValueError(
                    f"Mesh {name!r} sharp_edges[{index}]={list(pair)!r} is not a pair of distinct vertex indices"
                )
    if has_angle and has_edges:
        raise ValueError(f"Mesh {name!r} sets both sharp_angle_deg and sharp_edges")
    if obj_def.get("shade_smooth") is False and (has_angle or has_edges):
        raise ValueError(
            f"Mesh {name!r} sets shade_smooth false together with sharp edges; "
            "sharp_angle_deg shades the mesh smooth, then marks edges with Mesh.set_sharp_from_angle"
        )
    if obj_def.get("sculpt_layers") is not None:
        from .sculpt.layers import validate_document

        validate_document(name, obj_def["sculpt_layers"], nverts)


def _write_face_groups(mesh: blinder.types.Mesh, groups: dict[str, Any]) -> None:
    stale = [attr.name for attr in mesh.attributes if attr.name.startswith(_GROUP_ATTR_PREFIX)]
    for attr_name in stale:
        mesh.attributes.remove(mesh.attributes[attr_name])
    nfaces = len(mesh.polygons)
    for gname, indices in groups.items():
        attr = mesh.attributes.new(name=_group_attr_name(str(gname)), type="BOOLEAN", domain="FACE")
        selected = {int(index) for index in indices}
        for face_index in range(nfaces):
            attr.data[face_index].value = face_index in selected


def _apply_mesh_surface(
    obj: blinder.types.Object,
    obj_def: dict[str, Any],
    materials_map: dict[str, blinder.types.Material],
) -> None:
    """Assign slots, face groups, and sharp edges on a kind 'mesh' object."""
    mesh = obj.data
    name = obj_def["name"]
    if obj_def.get("sharp_angle_deg") is not None:
        degrees = float(obj_def["sharp_angle_deg"])
        # set_sharp_from_angle fills sharp_edge from the angle between neighboring
        # faces. Shade smooth first so faces are not flagged sharp_face, which
        # would flatten every corner regardless of the angle.
        api.shade_smooth(obj, smooth=True)
        mesh.set_sharp_from_angle(angle=math.radians(degrees))
        mesh[_SHARP_ANGLE_PROP] = degrees
    elif obj_def.get("sharp_edges"):
        api.shade_smooth(obj, smooth=True)
        wanted = {tuple(sorted((int(pair[0]), int(pair[1])))) for pair in obj_def["sharp_edges"]}
        for edge in mesh.edges:
            key = tuple(sorted((int(edge.vertices[0]), int(edge.vertices[1]))))
            edge.use_edge_sharp = key in wanted
        if _SHARP_ANGLE_PROP in mesh.keys():
            del mesh[_SHARP_ANGLE_PROP]

    slots = obj_def.get("material_slots")
    if isinstance(slots, list):
        mesh.materials.clear()
        for slot_name in slots:
            mat = materials_map.get(slot_name) or blinder.data.materials.get(slot_name)
            if mat is None:
                raise KeyError(f"Object {name!r} references unknown material {slot_name!r}")
            mesh.materials.append(mat)
        nfaces = len(mesh.polygons)
        face_mats = obj_def.get("face_materials")
        if face_mats is None:
            if len(slots) > 1 and nfaces:
                raise ValueError(
                    f"Mesh {name!r} has {len(slots)} material_slots and needs face_materials, one index per face"
                )
            face_mats = [0] * nfaces
        if len(face_mats) != nfaces:
            raise ValueError(
                f"Mesh {name!r} face_materials length {len(face_mats)} does not match built face count {nfaces}"
            )
        for poly, slot_index in zip(mesh.polygons, face_mats):
            poly.material_index = int(slot_index)

    if isinstance(obj_def.get("groups"), dict):
        _write_face_groups(mesh, obj_def["groups"])


def _json_number(value: Any) -> int | float:
    number = round(float(value), 6)
    if number == int(number):
        return int(number)
    return number


def _extract_mesh_surface(mesh: blinder.types.Mesh) -> dict[str, Any]:
    out: dict[str, Any] = {}
    slots: list[str] = []
    hole = False
    for slot in mesh.materials:
        if slot is None:
            hole = True
            break
        slots.append(slot.name)
    face_mats = [int(poly.material_index) for poly in mesh.polygons]
    if slots and not hole and (len(slots) != 1 or any(index != 0 for index in face_mats)):
        out["material_slots"] = slots
        out["face_materials"] = face_mats
    if slots and not hole:
        out["material"] = slots[0]
    elif len(mesh.materials) and mesh.materials[0] is not None:
        out["material"] = mesh.materials[0].name

    groups: dict[str, list[int]] = {}
    for attr in mesh.attributes:
        if attr.name.startswith(_GROUP_ATTR_PREFIX) and attr.domain == "FACE" and attr.data_type == "BOOLEAN":
            gname = attr.name[len(_GROUP_ATTR_PREFIX) :]
            groups[gname] = [index for index in range(len(mesh.polygons)) if bool(attr.data[index].value)]
    if groups:
        out["groups"] = {key: groups[key] for key in sorted(groups)}

    if _SHARP_ANGLE_PROP in mesh.keys():
        out["sharp_angle_deg"] = _json_number(mesh[_SHARP_ANGLE_PROP])
    elif mesh.polygons and all(bool(poly.use_smooth) for poly in mesh.polygons):
        sharp_edges: list[list[int]] = []
        for edge in mesh.edges:
            if edge.use_edge_sharp:
                a, b = int(edge.vertices[0]), int(edge.vertices[1])
                sharp_edges.append([a, b] if a < b else [b, a])
        if sharp_edges:
            sharp_edges.sort()
            out["sharp_edges"] = sharp_edges
    return out


def _apply_modifier_specs(obj: blinder.types.Object, name: str, modifiers: list[Any]) -> None:
    for mod_def in modifiers:
        if not isinstance(mod_def, dict) or not mod_def.get("type"):
            raise ValueError(f"Invalid modifier spec on {name!r}: {mod_def!r}")
        mod_params = dict(mod_def.get("params") or {})
        mod = api.add_modifier(obj, mod_def["type"], name=mod_def.get("name"), **mod_params)
        if mod_def.get("apply"):
            api.apply_modifier(obj, mod.name)


def _apply_shade(obj: blinder.types.Object, obj_def: dict[str, Any]) -> None:
    shade = obj_def.get("shade")
    if shade is None or obj.type != "MESH":
        return
    if isinstance(shade, str):
        mode, angle = shade, None
    else:
        mode = str(shade.get("mode", "smooth"))
        angle = shade.get("auto_smooth", shade.get("angle"))
    if angle is not None and mode == "smooth":
        api.set_normals(obj, mode="angle", angle_deg=float(angle))
    elif mode == "flat":
        api.set_normals(obj, mode="flat")
    else:
        api.set_normals(obj, mode="smooth")


def _validate_uv_layers(name, spec):
    layers = spec.get("uv_layers")
    if layers is None:
        if "uvs" not in spec:
            return
        layers = [{"name": "UVMap", "uvs": spec["uvs"]}]
    elif "uvs" in spec or "uv_project" in spec:
        raise ValueError(f"Mesh {name!r}: use uv_layers instead of uvs or uv_project")
    corners = sum(map(len, spec["faces"]))
    names = set()
    for layer in layers:
        key = layer["name"]
        if not api._valid_uv_name(key) or key in names:
            raise ValueError(f"Mesh {name!r}: invalid or duplicate UV layer name {key!r}")
        names.add(key)
        if len(layer["uvs"]) != corners:
            raise ValueError(f"Mesh {name!r}: UV layer {key!r} needs {corners} face corners")
        if any(abs(value) > 3.4028234663852886e38 for pair in layer["uvs"] for value in pair):
            raise ValueError(f"Mesh {name!r}: UV layer {key!r} exceeds float32 range")
    for flag in ("active", "active_render"):
        if sum(layer.get(flag, False) for layer in layers) > 1:
            raise ValueError(f"Mesh {name!r}: multiple UV layers marked {flag}")


def _write_uv_layers(mesh, spec):
    layers = spec.get("uv_layers")
    if layers is None:
        if "uvs" not in spec:
            return
        layers = [{"name": "UVMap", "uvs": spec["uvs"]}]
    for item in layers:
        if len(item["uvs"]) != len(mesh.loops):
            raise ValueError(f"Mesh {mesh.name!r}: UV count does not match the built topology")
        layer = mesh.uv_layers.active if "uvs" in spec else None
        if layer is None:
            layer = mesh.uv_layers.new(name=item["name"], do_init=False)
            if layer is None or layer.name != item["name"]:
                raise ValueError(f"Mesh {mesh.name!r}: cannot create UV layer {item['name']!r}")
        if mesh.loops:
            layer.data.foreach_set("uv", array("f", (c for pair in item["uvs"] for c in pair)))
    if "uv_layers" in spec:
        mesh.uv_layers.active_index = next((i for i, layer in enumerate(layers) if layer.get("active")), 0)
        render = next((i for i, layer in enumerate(layers) if layer.get("active_render")), 0)
        mesh.uv_layers[render].active_render = True


def _snapshot_uv_layers(mesh, entry):
    """Record loop order and float32 values without rounding across texel boundaries."""
    if not mesh.uv_layers:
        return
    entry.pop("uv_project", None)
    layers = []
    for layer in mesh.uv_layers:
        coords = array("f", [0]) * (len(mesh.loops) * 2)
        if coords:
            layer.data.foreach_get("uv", coords)
        pairs = [[u, v] for u, v in zip(coords[::2], coords[1::2])]
        layers.append({"name": layer.name, "uvs": pairs, "active": layer.active, "active_render": layer.active_render})
    if len(layers) == 1 and layers[0]["name"] == "UVMap":
        entry["uvs"] = layers[0]["uvs"]
    else:
        entry["uv_layers"] = layers


def _apply_auto_uv(obj: blinder.types.Object, obj_def: dict[str, Any], *, scene_auto_uv: bool) -> None:
    """Smart-project when the mesh has faces and no UV map.

    Explicit `uvs` or `uv_project` already wrote a map. Live Geometry Nodes
    replace the base mesh, so that case uses the UV Project modifier from `blinder_uv`.
    """
    if obj.type != "MESH":
        return
    enabled = obj_def["auto_uv"] if "auto_uv" in obj_def else scene_auto_uv
    if not enabled or obj_def.get("uvs") or obj_def.get("uv_layers") or obj_def.get("uv_project"):
        return
    if api.has_live_geometry_nodes(obj):
        counts = api.evaluated_mesh_counts(obj)
        if counts["polygons"] > 0 and counts["uv_layers"] == 0:
            api.project_uvs_after_geometry_nodes(obj)
        return
    if len(obj.data.polygons) > 0 and len(obj.data.uv_layers) == 0:
        api.uv_smart_project(obj)


def _build_object(
    obj_def: dict[str, Any],
    *,
    base_dir: str | None,
    materials_map: dict[str, blinder.types.Material],
    scene_auto_uv: bool = True,
) -> blinder.types.Object:
    name = obj_def["name"]
    kind = obj_def["kind"]
    params = dict(obj_def.get("params") or {})
    location = _vec3(obj_def.get("location"), (0.0, 0.0, 0.0))
    rotation = _vec3(obj_def.get("rotation"), (0.0, 0.0, 0.0))
    scale = _vec3(obj_def.get("scale"), (1.0, 1.0, 1.0))
    collection = obj_def.get("collection")

    if kind in _PRIMITIVE_BUILDERS:
        builder = _PRIMITIVE_BUILDERS[kind]
        call_kwargs = dict(params)
        if kind == "camera":
            for extra in ("sensor_width", "use_dof", "focus_distance", "aperture_fstop", "focus_object", "dof"):
                call_kwargs.pop(extra, None)
        call_kwargs["location"] = location
        if kind in ("camera", "light"):
            if obj_def.get("rotation") is not None:
                call_kwargs["rotation"] = rotation
            if "look_at_point" in call_kwargs and isinstance(call_kwargs["look_at_point"], list):
                call_kwargs["look_at_point"] = tuple(float(v) for v in call_kwargs["look_at_point"])
            if "color" in call_kwargs and isinstance(call_kwargs["color"], list):
                call_kwargs["color"] = tuple(float(v) for v in call_kwargs["color"])
        else:
            call_kwargs["rotation"] = rotation
            call_kwargs["scale"] = scale
        if collection is not None:
            call_kwargs["collection"] = collection
        try:
            obj = builder(name, **call_kwargs)
        except TypeError as exc:
            valid = sorted(_PRIMITIVE_PARAMS.get(kind, {}))
            raise ValueError(
                f"Object {name!r} kind {kind!r} params were rejected ({exc}). Valid params: {valid}."
            ) from exc
    elif kind == "mesh":
        verts = [tuple(float(c) for c in v) for v in obj_def["verts"]]
        faces = [tuple(int(i) for i in f) for f in obj_def["faces"]]
        edges = [tuple(int(i) for i in e) for e in (obj_def.get("edges") or ())]
        obj = api.create_mesh(
            name,
            verts,
            faces,
            edges=edges,
            location=location,
            rotation=rotation,
            scale=scale,
            collection=collection,
        )
    elif kind == "generator":
        from . import generators as generators_mod

        generator_kind = obj_def.get("generator")
        if not isinstance(generator_kind, str) or not generator_kind.strip():
            raise ValueError(f"Object {name!r} is missing generator kind")
        gen_params = dict(params)
        for reserved in ("name", "location", "collection", "materials"):
            gen_params.pop(reserved, None)
        gen_params["location"] = location
        if obj_def.get("materials") is not None:
            gen_params["materials"] = obj_def["materials"]
        if collection is not None:
            gen_params["collection"] = collection
        generated = generators_mod.generate_asset(generator_kind, name=name, **gen_params)
        obj = generated["root"]
        if any(abs(component) > 1e-8 for component in rotation):
            obj.rotation_euler = rotation
    elif kind == "geometry_nodes":
        obj = api.create_mesh(
            name,
            [],
            [],
            location=location,
            rotation=rotation,
            scale=scale,
            collection=collection,
        )
    elif kind == "groom":
        from .groom import groom_on_surface

        groom_params = dict(obj_def.get("groom") or {})
        surface_name = obj_def.get("surface")
        if not isinstance(surface_name, str) or not surface_name.strip():
            raise ValueError(f"Object {name!r} kind 'groom' requires a surface mesh name")
        if not isinstance(groom_params, dict):
            raise TypeError(f"Object {name!r} 'groom' must be an object")
        # Guides are attached after every object exists.
        groom_params.pop("guides", None)
        material_name = obj_def.get("material")
        if isinstance(material_name, str):
            groom_params["material"] = material_name
        created = groom_on_surface(surface_name, groom_name=name, **groom_params)
        obj = blinder.data.objects[created["groom"]]
    elif kind == "metaball":
        from .metaball import create as create_metaball

        cooked = dict(params)
        obj = create_metaball(
            name,
            elements=cooked.get("elements"),
            threshold=float(cooked.get("threshold", 0.6)),
            resolution=float(cooked.get("resolution", 0.4)),
            render_resolution=float(cooked.get("render_resolution", 0.2)),
            kernel=str(cooked.get("kernel", "DEFAULT")),
            location=location,
            rotation=rotation,
            scale=scale,
            collection=collection,
        )
    elif kind == "import":
        abs_fp = _resolve_rel_path(obj_def["filepath"], base_dir)
        imported_objs = api.import_asset(abs_fp, collection=collection)
        if not imported_objs:
            raise RuntimeError(f"Importing {abs_fp!r} for object {name!r} produced no objects")
        if len(imported_objs) == 1:
            obj = imported_objs[0]
            obj.name = name
        else:
            obj = api.create_empty(name, collection=collection)
            for child in imported_objs:
                if child.parent is None:
                    api.set_parent(child, obj, keep_transform=True)
        api.set_transform(obj, location=location, rotation=rotation, scale=scale)
    else:
        raise ValueError(f"Unsupported object kind: {kind!r}")

    if obj.type == "MESH":
        if obj_def.get("apply_scale"):
            api.apply_transform([obj], scale=True)
        if obj_def.get("shade_smooth") is not None:
            api.shade_smooth(obj, smooth=bool(obj_def["shade_smooth"]))
        _write_uv_layers(obj.data, obj_def)

    modifier_defs = list(obj_def.get("modifiers") or [])
    before_nodes = [mod for mod in modifier_defs if not (isinstance(mod, dict) and mod.get("after_geometry_nodes"))]
    after_nodes = [mod for mod in modifier_defs if isinstance(mod, dict) and mod.get("after_geometry_nodes")]
    _apply_modifier_specs(obj, name, before_nodes)

    for gn_def in obj_def.get("geometry_nodes") or []:
        if not isinstance(gn_def, dict) or not isinstance(gn_def.get("spec"), dict):
            raise ValueError(f"Invalid geometry_nodes spec on {name!r}: {gn_def!r}")
        gn_name = str(gn_def.get("name") or f"{name}_GN")
        group_name = str(gn_def.get("group_name") or gn_name)
        gn_inputs = gn_def.get("inputs") if "inputs" in gn_def else gn_def.get("modifier_inputs")
        gn_spec = copy.deepcopy(gn_def["spec"])
        _resolve_graph_images(gn_spec, base_dir)
        nodes.build_geometry_nodes(
            group_name,
            gn_spec,
            target=obj,
            modifier_name=gn_name,
            modifier_inputs=gn_inputs if isinstance(gn_inputs, dict) else None,
            apply_modifier=bool(gn_def.get("apply_modifier", False)),
            replace=True,
        )

    _apply_modifier_specs(obj, name, after_nodes)

    if obj.type == "MESH":
        uv_mode = obj_def.get("uv_project")
        if uv_mode in ("smart", "unwrap") and api.has_live_geometry_nodes(obj):
            # Operators unwrap the base mesh. Append a projector so the
            # evaluated Geometry Nodes result is what QA measures.
            api.project_uvs_after_geometry_nodes(obj)
        elif uv_mode == "smart":
            api.uv_smart_project(obj)
        elif uv_mode == "unwrap":
            api.uv_unwrap(obj)
        if obj_def.get("optimize"):
            from . import optimize as optimize_mod

            optimize_mod.apply_object_optimize(obj, obj_def["optimize"])
        if obj_def.get("remesh"):
            from .remesh import remesh_quadriflow

            remesh_quadriflow(obj, **obj_def["remesh"])
        if obj_def.get("collision"):
            from .collision import make_collision_proxies, validate_collision_spec

            collision = validate_collision_spec(obj_def["collision"], object_name=obj.name)
            make_collision_proxies(
                obj.name,
                ["coacd"],
                max_hulls=collision["hulls"],
                threshold=collision.get("threshold", 0.05),
                seed=collision.get("seed", 1),
            )

    if obj.type == "MESH" and kind == "mesh":
        _apply_mesh_surface(obj, obj_def, materials_map)

    if obj.type == "MESH":
        _apply_shade(obj, obj_def)
        _apply_auto_uv(obj, obj_def, scene_auto_uv=scene_auto_uv)
        if obj_def.get("morph_targets"):
            shape_keys.apply_targets(obj, obj_def["morph_targets"])
        if kind == "mesh" and obj_def.get("sculpt_layers") is not None:
            from .sculpt.layers import apply_document

            apply_document(obj, obj_def["sculpt_layers"])

    mat_ref = obj_def.get("material")
    if mat_ref is not None and not (kind == "mesh" and obj_def.get("material_slots") is not None):
        mat = materials_map.get(mat_ref) or blinder.data.materials.get(mat_ref)
        if mat is None:
            raise KeyError(f"Object {name!r} references unknown material {mat_ref!r}")
        if obj.type in {"MESH", "CURVES", "META"}:
            api.assign_material(obj, mat)

    return obj


def _apply_animation(entry: dict[str, Any]) -> dict[str, Any]:
    from . import animation

    if entry["type"] == "keyframes":
        kwargs: dict[str, Any] = {"interpolation": entry.get("interpolation", "LINEAR")}
        if "frame_start" in entry:
            kwargs["frame_start"] = entry["frame_start"]
        if "frame_end" in entry:
            kwargs["frame_end"] = entry["frame_end"]
        return animation.set_keyframes(entry["target"], entry["keyframes"], **kwargs)
    if entry["type"] == "turntable":
        return animation.create_turntable(
            entry.get("targets"),
            frames=int(entry.get("frames", 36)),
            start_frame=int(entry.get("start_frame", 1)),
            axis=str(entry.get("axis", "Z")),
            revolutions=float(entry.get("revolutions", 1.0)),
            mode=str(entry.get("mode", "object")),
            rig_name=str(entry.get("rig_name", _DEFAULT_TURNTABLE_RIG)),
        )
    raise ValueError(f"Unknown animation type: {entry.get('type')!r}")


def _apply_constraint(c: dict[str, Any]) -> dict[str, Any]:
    ctype = c["type"]
    if ctype == "snap_to_ground":
        targets = c.get("targets") if c.get("targets") is not None else [c["target"]]
        res = spatial.snap_to_ground(
            targets,
            ground_z=float(c.get("ground_z", 0.0)),
        )
        return {"type": ctype, "result": res}
    if ctype == "place_on_top":
        res = spatial.place_on_top(
            c["target"],
            c["support"],
            offset=float(c.get("offset", c.get("clearance", 0.0))),
            align_xy=c.get("align_xy"),
        )
        return {"type": ctype, "result": res}
    if ctype == "align":
        res = spatial.align_objects(
            c["targets"],
            axis=str(c.get("axis", "X")),
            mode=str(c.get("mode", "CENTER")),
            reference=c.get("reference"),
        )
        return {"type": ctype, "result": res}
    if ctype == "scatter_on_surface":
        from . import generators as generators_mod

        prototypes = c.get("prototypes")
        if isinstance(prototypes, str):
            prototypes = [prototypes]
        kwargs: dict[str, Any] = {
            "count": int(c.get("count", 12)),
            "seed": int(c.get("seed", 42)),
            "min_spacing": float(c.get("min_spacing", 0.15)),
            "margin": float(c.get("margin", 0.05)),
            "align_to_normal": bool(c.get("align_to_normal", True)),
            "random_yaw": bool(c.get("random_yaw", True)),
            "prefix": str(c.get("prefix", "Scatter")),
        }
        if c.get("scale_range") is not None:
            kwargs["scale_range"] = tuple(c["scale_range"])
        if c.get("max_attempts") is not None:
            kwargs["max_attempts"] = int(c["max_attempts"])
        if c.get("collection") is not None:
            kwargs["collection"] = c["collection"]
        res = generators_mod.scatter_on_surface(c["surface"], prototypes, **kwargs)
        return {
            "type": ctype,
            "result": {
                "surface": res["surface"],
                "requested": res["requested"],
                "placed_count": res["placed_count"],
                "objects": [obj.name for obj in res["objects"]],
                "seed": res["seed"],
            },
        }
    raise ValueError(f"Unknown constraint type: {ctype!r}")


def compile_scene_ir(
    spec: dict[str, Any],
    *,
    clear: bool = True,
    base_dir: str | None = None,
    run_exports: bool = False,
) -> dict[str, Any]:
    """Compile a declarative Scene IR dict into the live Blinder scene."""
    import blinder
    normalized = validate_scene_ir(spec)

    # Pre-validate material references before mutating the scene so bad specs fail cleanly.
    defined_mats = set(normalized["materials"].keys())
    existing_mats = set(blinder.data.materials.keys()) if not clear else set()
    for obj_def in normalized["objects"]:
        mat_ref = obj_def.get("material")
        if mat_ref is not None and mat_ref not in defined_mats and mat_ref not in existing_mats:
            raise KeyError(f"Object {obj_def['name']!r} references unknown material {mat_ref!r}")

    prior_ir: dict[str, Any] | None = None
    if clear and api.list_objects():
        try:
            prior_ir = extract_scene_ir()
        except Exception:
            prior_ir = None

    created_objs: list[blinder.types.Object] = []
    created_mats: list[blinder.types.Material] = []

    render = blinder.context.scene.render
    prior_rate = render.fps, render.fps_base
    rate = normalized.get("frame_rate", _DEFAULT_RATE)
    if not clear and "frame_rate" in normalized and api.list_objects():
        if not math.isclose(rate["fps"] / rate["fps_base"], render.fps / render.fps_base, rel_tol=1e-7):
            raise ValueError("Cannot retime existing objects on append; omit frame_rate to inherit the scene rate")
    if clear:
        api.clear_scene()
        _reset_lookdev_defaults()

    warnings: list[dict[str, Any]] = []
    try:
        if clear or "frame_rate" in normalized:
            render.fps, render.fps_base = rate["fps"], rate["fps_base"]
        materials_map: dict[str, blinder.types.Material] = {}
        for mat_name, mat_def in normalized["materials"].items():
            mat = _build_material(mat_name, mat_def, base_dir=base_dir)
            materials_map[mat_name] = mat
            created_mats.append(mat)

        for group_name in _ordered_node_groups(normalized.get("node_groups") or {}):
            group_spec = copy.deepcopy(normalized["node_groups"][group_name])
            _resolve_graph_images(group_spec, base_dir)
            nodes.build_geometry_nodes(
                group_name,
                group_spec,
                replace=True,
            )

        objects_map: dict[str, blinder.types.Object] = {}
        ordered_objects = [obj for obj in normalized["objects"] if obj.get("kind") != "groom"]
        ordered_objects.extend(obj for obj in normalized["objects"] if obj.get("kind") == "groom")
        with api.batch():
            for obj_def in ordered_objects:
                before_names = set(blinder.data.objects.keys())
                try:
                    obj = _build_object(
                        obj_def,
                        base_dir=base_dir,
                        materials_map=materials_map,
                        scene_auto_uv=bool(normalized.get("auto_uv", True)),
                    )
                    objects_map[obj_def["name"]] = obj
                finally:
                    for new_name in blinder.data.objects.keys():
                        if new_name not in before_names:
                            created = blinder.data.objects.get(new_name)
                            if created is not None and created not in created_objs:
                                created_objs.append(created)

            for node in normalized.get("runtime", {}).get("nodes", []):
                objects_map[node["name"]][_RUNTIME_ID] = node["id"]

            from .groom import groom_guides, restore_guide_curves

            for obj_def in ordered_objects:
                if obj_def.get("kind") != "groom":
                    continue
                restore_guide_curves(obj_def.get("guide_curves") or [])
                guide_names = obj_def.get("guides")
                if guide_names:
                    groom_obj = objects_map[obj_def["name"]]
                    groom_guides(groom_obj.name, guide_names)

            # Resolve parent links once all objects exist.
            for obj_def in normalized["objects"]:
                parent_name = obj_def.get("parent")
                if parent_name:
                    child = objects_map[obj_def["name"]]
                    parent = objects_map.get(parent_name) or api.get_object(parent_name)
                    # A saved scene may be in the middle of a take. Its parent
                    # pose at save time is not necessarily the original bind.
                    if "parent_inverse" in obj_def:
                        from mathutils import Matrix
                        api.set_parent(child, parent, keep_transform=False)
                        child.matrix_parent_inverse = Matrix(obj_def["parent_inverse"])
                    else:
                        api.set_parent(child, parent, keep_transform=True)

        api.sync()

        if normalized.get("lightmap"):
            api.uv_lightmap(
                normalized["lightmap"]["names"],
                layer=normalized["lightmap"]["layer"],
                margin=normalized["lightmap"]["margin"],
                density=normalized["lightmap"]["density"],
                texture_size=normalized["lightmap"]["texture_size"],
            )

        # Check actual assignments after atlas generation. Missing UV Map inputs
        # can otherwise silently fall back to another coordinate set on export.
        bindings = {materials_map[name]: mat["pbr"]["uv_bindings"]
                    for name, mat in normalized["materials"].items()
                    if mat.get("pbr", {}).get("uv_bindings")}
        if bindings:
            for obj in created_objs:
                if obj.type != "MESH":
                    continue
                for slot in obj.material_slots:
                    for field, layer in bindings.get(slot.material, {}).items():
                        if layer not in obj.data.uv_layers:
                            raise ValueError(f"{obj.name}: {slot.name}.{field} needs UV layer {layer!r}")

        constraints_applied: list[dict[str, Any]] = []
        for c in normalized["constraints"]:
            constraints_applied.append(_apply_constraint(c))

        # Booleans run after placement constraints so cutters sit where the
        # spec put them, and before animation so deleted cutters are not keyed.
        booleans_applied: list[dict[str, Any]] = []
        for op in normalized["booleans"]:
            booleans_applied.append(
                boolean.mesh_boolean(
                    op["target"],
                    op["cutters"],
                    op["operation"],
                    solver=op["solver"],
                    delete_cutters=op["delete_cutters"],
                    hide_cutters=op["hide_cutters"],
                    hole_tolerant=op["hole_tolerant"],
                    use_self=op["use_self"],
                )
            )

        animation_applied: list[dict[str, Any]] = []
        for anim_entry in normalized["animation"]:
            animation_applied.append(_apply_animation(anim_entry))

        rigs_applied: list[dict[str, Any]] = []
        for rig_spec in normalized["rigs"]:
            rigs_applied.append(rigging.apply_rig_spec(rig_spec))

        lighting_result: dict[str, Any] | None = None
        if normalized.get("lighting"):
            light_spec = dict(normalized["lighting"])
            preset_name = str(light_spec.pop("preset"))
            light_targets = light_spec.pop("targets", None)
            if light_spec.get("hdri_path"):
                light_spec["hdri_path"] = _resolve_rel_path(str(light_spec["hdri_path"]), base_dir)
            lighting_result = lighting.setup_lighting(preset_name, targets=light_targets, **light_spec)

        if normalized.get("lookdev"):
            _apply_lookdev(normalized["lookdev"], base_dir=base_dir)
        _apply_camera_optics(normalized, objects_map)
        if normalized.get("motion_blur"):
            _apply_motion_blur(normalized["motion_blur"])
        if "solids" in normalized:
            warnings.extend(_compile_solids(normalized.get("solids") or {}, clear_existing=clear, base_dir=base_dir))
        elif clear:
            try:
                from .solid import clear as clear_solids

                clear_solids()
            except ImportError:
                pass
        if "assembly" in normalized or clear:
            _apply_assembly(normalized.get("assembly") if "assembly" in normalized else None, clear=clear)
        if "metadata" in normalized or "simulation" in normalized:
            _apply_scene_metadata(normalized.get("metadata"), normalized.get("simulation"))

        api.sync()

        if blinder.context.scene is not None:
            blinder.context.scene[_SCENE_IR_PROP] = json.dumps(normalized)

        export_results: list[dict[str, Any]] = []
        if run_exports:
            for ex in normalized["exports"]:
                ex_path = _resolve_rel_path(ex["filepath"], base_dir)
                export_results.append(
                    export.export_asset(
                        ex_path,
                        profile=ex.get("profile"),
                        targets=ex.get("targets"),
                        qa_enabled=bool(ex.get("qa_enabled", True)),
                        qa_preset=ex.get("qa_preset", normalized["qa_preset"]),
                        qa_strict=bool(ex.get("qa_strict", True)),
                        options=ex.get("options"),
                    )
                )

        scene_info = inspect_mod.inspect_scene()
        return {
            "schema_version": normalized["schema_version"],
            "name": normalized["name"],
            "materials_created": list(materials_map.keys()),
            "objects_created": list(objects_map.keys()),
            "constraints_applied": constraints_applied,
            "booleans_applied": booleans_applied,
            "animation_applied": animation_applied,
            "rigs": rigs_applied,
            "lighting": lighting_result,
            "scene_bounds": scene_info.get("bounds"),
            "object_count": scene_info.get("object_count", len(objects_map)),
            "exports": export_results,
            "warnings": warnings,
        }
    except Exception:
        render.fps, render.fps_base = prior_rate
        if clear:
            api.clear_scene()
            if prior_ir is not None:
                try:
                    compile_scene_ir(prior_ir, clear=True, base_dir=base_dir, run_exports=False)
                except Exception:
                    pass
        else:
            for obj in reversed(created_objs):
                try:
                    api.delete(obj)
                except Exception:
                    pass
            for mat in reversed(created_mats):
                try:
                    if mat.users == 0:
                        blinder.data.materials.remove(mat)
                except Exception:
                    pass
        raise


def _snapshot_mesh_object(obj: blinder.types.Object) -> dict[str, Any]:
    """Mesh operand recorded before a boolean bakes it away."""
    mesh = obj.data
    entry: dict[str, Any] = {
        "name": obj.name,
        "kind": "mesh",
        "verts": [_round_vec(v.co) for v in mesh.vertices],
        "faces": [list(p.vertices) for p in mesh.polygons],
        "location": _round_vec(obj.location),
        "rotation": _round_vec(obj.rotation_euler),
        "scale": _round_vec(obj.scale),
    }
    _snapshot_uv_layers(mesh, entry)
    if mesh.materials and mesh.materials[0] is not None:
        entry["material"] = mesh.materials[0].name
    return entry


def remember_boolean_operands(
    target_obj: blinder.types.Object,
    cutter_objs: list[blinder.types.Object],
    op: dict[str, Any],
) -> None:
    """Store pre-cut operands and the operation so a later save can rebuild the cut."""
    stored = _stored_scene_ir()
    if stored is None:
        stored = {
            "schema_version": SCENE_IR_VERSION,
            "name": blinder.context.scene.name if blinder.context.scene else "blinder_scene",
            "units": "meters",
            "qa_preset": "web_gltf",
            "auto_uv": True,
            "materials": {},
            "objects": [],
            "constraints": [],
            "animation": [],
            "booleans": [],
            "exports": [],
        }
    objects = [item for item in (stored.get("objects") or []) if isinstance(item, dict)]
    by_name = {item.get("name"): item for item in objects if isinstance(item.get("name"), str)}
    for obj in (target_obj, *cutter_objs):
        if obj.name not in by_name:
            snap = _snapshot_mesh_object(obj)
            objects.append(snap)
            by_name[obj.name] = snap
    booleans = [item for item in (stored.get("booleans") or []) if isinstance(item, dict)]
    booleans.append(dict(op))
    stored["objects"] = objects
    stored["booleans"] = booleans
    if blinder.context.scene is not None:
        blinder.context.scene[_SCENE_IR_PROP] = json.dumps(stored)


def _stored_scene_ir() -> dict[str, Any] | None:
    scene = blinder.context.scene
    if scene is None or _SCENE_IR_PROP not in scene:
        return None
    raw = scene.get(_SCENE_IR_PROP)
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _runtime_id_matches() -> dict[str, list[Any]]:
    labels: dict[str, list[Any]] = {}
    for obj in api.list_objects():
        if _RUNTIME_ID in obj:
            labels.setdefault(str(obj[_RUNTIME_ID]), []).append(obj)
    return labels


def _fresh_runtime_id(base: str, used: set[str]) -> str:
    stem = base.strip() or "runtime"
    index = 2
    candidate = f"{stem}#{index}"
    while candidate in used:
        index += 1
        candidate = f"{stem}#{index}"
    return candidate


def repair_duplicate_runtime_ids() -> list[dict[str, str]]:
    """Uniquify duplicated runtime IDs so extract/save can keep metadata.

    Object duplication copies ``blinder_runtime_id``. The original node name
    keeps the authored ID when that object is still present; remaining copies
    receive deterministic ``id#N`` suffixes. Runtime metadata is never dropped.
    """
    runtime = (_stored_scene_ir() or {}).get("runtime")
    if not isinstance(runtime, dict):
        return []
    labels = _runtime_id_matches()
    used = set(labels)
    repairs: list[dict[str, str]] = []
    nodes = runtime.get("nodes") if isinstance(runtime.get("nodes"), list) else []
    claimed: dict[str, str] = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        matches = labels.get(node["id"], [])
        if len(matches) <= 1:
            continue
        keep = next((obj for obj in matches if obj.name == node.get("name")), None)
        if keep is None:
            keep = sorted(matches, key=lambda obj: obj.name)[0]
        claimed[node["id"]] = keep.name
        for obj in sorted(matches, key=lambda item: item.name):
            if obj is keep:
                continue
            new_id = _fresh_runtime_id(node["id"], used)
            obj[_RUNTIME_ID] = new_id
            used.add(new_id)
            repairs.append({"id": node["id"], "kept": keep.name, "object": obj.name, "new_id": new_id})
    # Objects that share an ID not listed in runtime.nodes still block extract.
    labels = _runtime_id_matches()
    for runtime_id, matches in sorted(labels.items()):
        if len(matches) <= 1:
            continue
        keep_name = claimed.get(runtime_id)
        keep = next((obj for obj in matches if obj.name == keep_name), None)
        if keep is None:
            keep = sorted(matches, key=lambda obj: obj.name)[0]
        for obj in sorted(matches, key=lambda item: item.name):
            if obj is keep:
                continue
            new_id = _fresh_runtime_id(runtime_id, used)
            obj[_RUNTIME_ID] = new_id
            used.add(new_id)
            repairs.append({"id": runtime_id, "kept": keep.name, "object": obj.name, "new_id": new_id})
    return repairs


def live_runtime_metadata():
    """Resolve labels by ID after renames. Never rebind a missing object by name."""
    runtime = (_stored_scene_ir() or {}).get("runtime")
    if runtime is None:
        return None
    labels = {}
    for obj in api.list_objects():
        if _RUNTIME_ID in obj:
            labels.setdefault(obj[_RUNTIME_ID], []).append(obj.name)
    for node in runtime["nodes"]:
        matches = labels.get(node["id"], [])
        if len(matches) != 1:
            raise ValueError(
                f"Runtime ID {node['id']!r} must resolve to exactly one live object; "
                f"found {matches}. Duplicate IDs usually appear after object duplication. "
                "Extract or save after uniquifying the copies, or call "
                "repair_duplicate_runtime_ids()."
            )
        node["name"] = matches[0]
    return runtime


def _recipe_revision(spec: dict[str, Any]) -> str:
    return _sha256_bytes(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode())


def revise_motion(*, tracks=None, components=None, expected_revision=None, preview=False, surface_lock=None):
    """Replace authored transform tracks and related runtime events as a single edit."""
    from . import animation

    spec = _stored_scene_ir()
    if not spec or not (tracks or components):
        raise ValueError("Load a recipe and supply tracks or runtime components")
    before = _recipe_revision(spec)
    if expected_revision is not None and before != expected_revision:
        raise ValueError(f"Stale recipe revision; current revision is {before}")
    scene = blinder.context.scene
    changes = {}
    affected = set()
    for name, replacement in (tracks or {}).items():
        indices = [i for i, track in enumerate(spec["animation"])
                   if track["type"] == "keyframes" and track["target"] == name]
        if len(indices) != 1:
            raise ValueError(f"Expected one authored transform track for {name!r}")
        idx = indices[0]
        old = spec["animation"][idx]
        new, = _validate_animation([{**old, **replacement, "target": name, "type": "keyframes"}])
        frames = [key["frame"] for key in new["keyframes"]]
        if frames != sorted(set(frames)) or frames[0] < scene.frame_start or frames[-1] > scene.frame_end:
            raise ValueError(f"{name}: use strictly increasing keys within the current scene range")

        def channels(track):
            return {"rotation" if k == "rotation_degrees" else k
                    for key in track["keyframes"] for k in key if k != "frame"}

        if channels(old) != channels(new):
            raise ValueError(f"{name}: keep the existing transform channels or recompile the scene")
        obj = api.get_object(name)
        data = obj.animation_data
        if (not data or not data.action or data.action.users != 1 or data.nla_tracks or data.drivers or obj.type == "ARMATURE"
                or any(c.data_path not in animation._TRANSFORM_PATHS or c.modifiers
                       for c in animation._action_fcurves(obj))
                or not _authored_keyframes_match_live(old, animation._extract_keyframe_spec(obj) or {})):
            raise ValueError(f"{name}: live action differs from the editable recipe track")
        if old != new:
            changes[name] = (obj, new)
            affected.update(child.name for child in obj.children_recursive)
            affected.add(name)
            spec["animation"][idx] = new

    changed_ids = []
    if components:
        runtime = spec.get("runtime")
        if not runtime:
            raise ValueError("No runtime metadata in this recipe")
        live_runtime_metadata()  # Check every binding still resolves exactly once.
        entities = {entity["id"]: entity for entity in [runtime["scene"], *runtime["nodes"]]}
        for key, value in components.items():
            if key not in entities:
                raise ValueError(f"Unknown runtime ID {key!r}")
            if entities[key]["components"] != value:
                entities[key]["components"] = value
                changed_ids.append(key)
        from .runtime_metadata import _normalize_metadata
        spec["runtime"] = _normalize_metadata(runtime)
    report = {"before": before, "revision": _recipe_revision(spec), "preview": preview,
              "tracks": sorted(changes), "objects": sorted(affected), "runtime_ids": sorted(changed_ids)}
    if surface_lock is None and (preview or report["revision"] == before):
        return report
    if not preview and expected_revision is None:
        raise ValueError("Preview first and pass before as expected_revision")
    if surface_lock is not None:
        from . import surface_anchor
        baseline = surface_anchor.lock_samples(surface_lock["anchors"], surface_lock["frames"])

    # Build actions on unlinked objects: no partial key insertions in the
    # accepted actions, even when a provider supplied a bad second track.
    original = scene[_SCENE_IR_PROP]
    frame, subframe = scene.frame_current, scene.frame_subframe
    staged = {}
    previous = {}
    accepted = False
    try:
        for name, (_, track) in changes.items():
            temp = blinder.data.objects.new(".motion_revision", None)
            try:
                animation.set_keyframes(temp, track["keyframes"], interpolation=track["interpolation"])
                if not _authored_keyframes_match_live(track, animation._extract_keyframe_spec(temp) or {}):
                    raise ValueError(f"{name}: staged action could not reproduce supplied keys")
            finally:
                if temp.animation_data and temp.animation_data.action:
                    staged[name] = temp.animation_data.action
                blinder.data.objects.remove(temp)
        for name, action in staged.items():
            data = changes[name][0].animation_data
            previous[name] = (data, data.action, data.action_slot)
            data.action = action
            data.action_slot = action.slots[0]
        scene[_SCENE_IR_PROP] = json.dumps(spec)
        if changes:
            scene.frame_set(frame, subframe=subframe)
        if surface_lock is not None:
            check = surface_anchor.check_lock(baseline, **surface_lock)
            report["surface_lock"] = check
            if not preview and not check["ok"]:
                raise ValueError(f"Surface lock exceeded; motion not applied: {check['first_violation']}")
        accepted = not preview
    finally:
        # A protected preview must evaluate the actual staged actions, including
        # constraints and moving descendants. Discard it just like a failed edit.
        if not accepted:
            scene[_SCENE_IR_PROP] = original
            for data, action, slot in previous.values():
                data.action = action
                data.action_slot = slot
            for action in staged.values():
                if not action.users:
                    blinder.data.actions.remove(action)
            if previous:
                scene.frame_set(frame, subframe=subframe)
    if preview:
        return report
    for name, (_, old_action, _) in previous.items():
        label = old_action.name
        if not old_action.users:
            blinder.data.actions.remove(old_action)
        staged[name].name = label
    return report


def revise_materials(
    materials: dict[str, Any], *, expected_revision: str | None = None, preview: bool = False,
) -> dict[str, Any]:
    """Replace whole authored PBR definitions without rebuilding geometry or animation."""
    spec = _stored_scene_ir()
    if not spec:
        raise ValueError("Compile or load a Scene IR recipe before revising its materials")
    if not materials:
        raise ValueError("At least one material definition is required")
    before = _recipe_revision(spec)
    if expected_revision is not None and before != expected_revision:
        raise ValueError(f"Stale recipe revision; current revision is {before}")

    changed = {}
    for name, definition in materials.items():
        if name not in spec["materials"] or name not in blinder.data.materials:
            raise ValueError(f"No live authored material {name!r}")
        if not isinstance(definition, dict) or "pbr" not in definition:
            raise ValueError(f"{name!r}: expected a complete pbr definition")
        if spec["materials"][name] != definition:
            changed[name] = definition
            spec["materials"][name] = definition
    validate_scene_ir(spec)
    affected = sorted(obj.name for obj in api.list_objects()
                      if any(slot.material and slot.material.name in changed for slot in obj.material_slots))
    result = {
        "before": before, "revision": _recipe_revision(spec), "preview": preview,
        "materials": sorted(changed), "objects": affected,
    }
    if preview or not changed:
        return result

    # Stage every replacement before touching any user. Roll back a partial
    # swap even for the worker's timeout signal (a BaseException).
    scene = blinder.context.scene
    original = scene[_SCENE_IR_PROP]
    pool = blinder.data.materials
    images = blinder.data.images
    prior_images = {image.as_pointer() for image in images}
    temporary = {name: f".revision_{uuid.uuid4().hex}" for name in changed}
    staged = {}
    swapped = []
    try:
        for name, definition in changed.items():
            staged[name] = _build_material(temporary[name], definition)
        for name, replacement in staged.items():
            old = pool[name]
            swapped.append((name, old, replacement))
            old.name = f".prior_{uuid.uuid4().hex}"
            replacement.name = name
            old.user_remap(replacement)
        scene[_SCENE_IR_PROP] = json.dumps(spec)
        api.sync()
    except BaseException:
        scene[_SCENE_IR_PROP] = original
        for name, old, replacement in reversed(swapped):
            replacement.user_remap(old)
            replacement.name = temporary[name]
            old.name = name
        for temp in temporary.values():
            if temp in pool:
                pool.remove(pool[temp])
        for image in list(images):
            if image.as_pointer() not in prior_images and image.users == 0:
                images.remove(image)
        raise
    # Retire only orphaned maps from our own authored materials, never
    # unrelated images in the session. Free the old labels before naming
    # replacements so an A -> B -> A edit doesn't accumulate .001 suffixes.
    retired = {node.image for _, old, _ in swapped if old.node_tree for node in old.node_tree.nodes
               if node.type == "TEX_IMAGE" and node.get("blinder_expected_colorspace") and node.image}
    for _, old, _ in swapped:
        if old.users == 0:
            pool.remove(old)
    for image in retired:
        if image.users == 0:
            images.remove(image)
    for name, _, replacement in swapped:
        # glTF derives packed image names from the contributing datablocks.
        # Keep staging UUIDs out of published filenames and content hashes.
        for node in replacement.node_tree.nodes:
            image = getattr(node, "image", None)
            if image and image.name.startswith(temporary[name]):
                image.name = name + image.name[len(temporary[name]):]
    return result


def _extract_modifier_params(mod: blinder.types.Modifier) -> dict[str, Any]:
    skip = {
        "rna_type",
        "name",
        "type",
        "show_viewport",
        "show_render",
        "show_in_editmode",
        "show_on_cage",
        "show_expanded",
        "is_active",
        "use_pin_to_last",
        "is_override_data",
        "execution_time",
        "persistent_uid",
    }
    params: dict[str, Any] = {}
    for prop in mod.bl_rna.properties:
        pid = prop.identifier
        if pid in skip or prop.is_readonly:
            continue
        if prop.type in ("BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"):
            val = getattr(mod, pid)
            if prop.type == "FLOAT" and getattr(prop, "array_length", 0) > 0:
                params[pid] = [round(float(x), 6) for x in val]
            elif prop.type == "INT" and getattr(prop, "array_length", 0) > 0:
                params[pid] = [int(x) for x in val]
            elif prop.type == "BOOLEAN" and getattr(prop, "array_length", 0) > 0:
                params[pid] = [bool(x) for x in val]
            elif prop.type == "FLOAT":
                params[pid] = round(float(val), 6)
            elif prop.type == "INT":
                params[pid] = int(val)
            elif prop.type == "BOOLEAN":
                params[pid] = bool(val)
            elif prop.type == "ENUM":
                if getattr(prop, "is_enum_flag", False):
                    params[pid] = sorted(str(x) for x in val)
                else:
                    params[pid] = str(val)
            elif prop.type == "STRING":
                params[pid] = str(val)
    return params


def _channel_radians(key: dict[str, Any], channel: str) -> list[float] | None:
    if channel == "rotation":
        if "rotation" in key:
            return [float(v) for v in key["rotation"]]
        if "rotation_degrees" in key:
            return [math.radians(float(v)) for v in key["rotation_degrees"]]
        return None
    if channel in key:
        return [float(v) for v in key[channel]]
    return None


def _authored_keyframes_match_live(stored: dict[str, Any], live: dict[str, Any]) -> bool:
    """True when a stored Scene IR clip still describes the live transform fcurves."""
    if str(stored.get("interpolation", "LINEAR")).upper() != str(live.get("interpolation", "LINEAR")).upper():
        return False
    stored_keys = stored.get("keyframes") or []
    live_keys = live.get("keyframes") or []
    if len(stored_keys) != len(live_keys):
        return False
    for stored_key, live_key in zip(stored_keys, live_keys):
        if int(stored_key.get("frame", -1)) != int(live_key.get("frame", -2)):
            return False
        for channel in ("location", "rotation", "scale"):
            authored = _channel_radians(stored_key, channel)
            sampled = live_key.get(channel)
            if authored is None and sampled is None:
                continue
            if authored is None or sampled is None or len(authored) != len(sampled):
                return False
            if any(abs(float(a) - float(b)) > 1e-4 for a, b in zip(authored, sampled)):
                return False
    return True


def _rig_still_animated(entry: dict[str, Any]) -> bool:
    rig_name = str(entry.get("rig_name") or _DEFAULT_TURNTABLE_RIG)
    rig = blinder.data.objects.get(rig_name)
    return bool(rig is not None and rig.animation_data is not None and rig.animation_data.action is not None)


def _extract_shared_node_groups() -> dict[str, Any]:
    """Serialize GeometryNodeGroup targets that are not an object's own modifier group."""
    referenced: set[str] = set()
    for obj in blinder.data.objects:
        if bool(obj.get(api.INTERNAL_PROP)):
            continue
        for mod in obj.modifiers:
            if mod.type != "NODES" or mod.node_group is None:
                continue
            if mod.name == api.EVALUATED_NORMALS_MODIFIER:
                continue
            for node in mod.node_group.nodes:
                other = getattr(node, "node_tree", None)
                if node.bl_idname == "GeometryNodeGroup" and other is not None and other != mod.node_group:
                    referenced.add(other.name)

    groups_out: dict[str, Any] = {}
    pending = list(referenced)
    while pending:
        name = pending.pop()
        if name in groups_out or name.startswith("BlinderNormals_"):
            continue
        ng = blinder.data.node_groups.get(name)
        if ng is None or ng.bl_idname != "GeometryNodeTree":
            continue
        inspected = nodes.inspect_node_tree(name, tree_type="GEOMETRY")
        spec: dict[str, Any] = {
            "nodes": inspected["nodes"],
            "links": inspected["links"],
        }
        if "interface" in inspected:
            spec["interface"] = inspected["interface"]
        groups_out[name] = spec
        for node in inspected["nodes"]:
            if not isinstance(node, dict) or node.get("type") != "GeometryNodeGroup":
                continue
            ref = node.get("node_tree") or node.get("node_group")
            if isinstance(ref, str):
                pending.append(ref)
    return groups_out


def _mesh_has_sculpt_layers(obj: blinder.types.Object) -> bool:
    from .sculpt.layers import PROP

    data = getattr(obj, "data", None)
    return data is not None and hasattr(data, "keys") and PROP in data.keys()


def extract_scene_ir(*, include_node_graphs: bool = True, freeze_uvs: bool = False) -> dict[str, Any]:
    """Extract the current live Blinder scene into a plain-text `.blinder.json` Scene IR dict.

    Preserves parametric primitives, constraints, and animation for objects compiled from a Scene IR,
    while syncing live transforms, materials, modifiers, Geometry Nodes, and any newly
    created meshes so round-trip `extract_scene_ir` -> `compile_scene_ir` is lossless.
    """
    api.sync()
    repair_duplicate_runtime_ids()
    stored = _stored_scene_ir() or {}
    stored_objs_by_name = {
        o["name"]: o
        for o in (stored.get("objects") or [])
        if isinstance(o, dict) and isinstance(o.get("name"), str)
    }
    stored_booleans = [op for op in (stored.get("booleans") or []) if isinstance(op, dict)]
    if freeze_uvs and stored_booleans:
        raise ValueError("Cannot freeze UVs while boolean operations replay on load")
    boolean_names: set[str] = set()
    for op in stored_booleans:
        if isinstance(op.get("target"), str):
            boolean_names.add(op["target"])
        cutters = op.get("cutters")
        if isinstance(cutters, str):
            cutters = [cutters]
        if isinstance(cutters, list):
            boolean_names.update(name for name in cutters if isinstance(name, str))
    stored_mats = stored.get("materials") if isinstance(stored.get("materials"), dict) else {}
    stored_animation = stored.get("animation") if isinstance(stored.get("animation"), list) else []
    turntable_rigs = {
        str(entry.get("rig_name") or _DEFAULT_TURNTABLE_RIG)
        for entry in stored_animation
        if isinstance(entry, dict) and entry.get("type") == "turntable" and _rig_still_animated(entry)
    }

    materials_out: dict[str, Any] = {}
    for mat in blinder.data.materials:
        if bool(mat.get(lighting.RIG_PROP)):
            continue
        if mat.name in stored_mats and not include_node_graphs:
            materials_out[mat.name] = copy.deepcopy(stored_mats[mat.name])
            continue
        if mat.node_tree is not None:
            if mat.name in stored_mats and ("preset" in stored_mats[mat.name] or "pbr" in stored_mats[mat.name]):
                # Keep concise preset/pbr spec when present, or emit full inspected graph if custom.
                materials_out[mat.name] = copy.deepcopy(stored_mats[mat.name])
            else:
                inspected = nodes.inspect_node_tree(mat.name, tree_type="SHADER")
                shader_spec: dict[str, Any] = {
                    "nodes": inspected["nodes"],
                    "links": inspected["links"],
                }
                if "interface" in inspected:
                    shader_spec["interface"] = inspected["interface"]
                materials_out[mat.name] = {"graph": shader_spec}
        else:
            col = list(mat.diffuse_color)
            materials_out[mat.name] = {
                "pbr": {
                    "base_color": [round(float(c), 6) for c in col[:4]],
                    "metallic": round(float(mat.metallic), 6),
                    "roughness": round(float(mat.roughness), 6),
                }
            }

    objects_out: list[dict[str, Any]] = []
    for obj in api.list_objects():
        if bool(obj.get(api.INTERNAL_PROP)):
            continue
        if bool(obj.get(lighting.RIG_PROP)) or bool(obj.get(rigging.RIG_PROP)):
            continue
        if obj.name in turntable_rigs and obj.type in ("EMPTY", "CAMERA"):
            continue
        if obj.get("blinder_generated_part") or obj.get("blinder_scatter_instance"):
            continue
        if obj.get("blinder_collision"):
            continue
        base_rec = copy.deepcopy(stored_objs_by_name.get(obj.name, {}))
        if bool(obj.get(boolean.BAKED_PROP)) and obj.name not in boolean_names:
            base_rec = {}
        if obj.get("blinder_generator") and not (base_rec and base_rec.get("kind") == "generator"):
            raw_params = obj.get("blinder_generator_params")
            parsed_params: dict[str, Any] = {}
            if isinstance(raw_params, str) and raw_params:
                try:
                    loaded = json.loads(raw_params)
                    if isinstance(loaded, dict):
                        parsed_params = loaded
                except json.JSONDecodeError:
                    parsed_params = {}
            base_rec = {
                "kind": "generator",
                "generator": str(obj["blinder_generator"]),
                "params": parsed_params,
            }
        if obj.name in boolean_names and base_rec.get("kind") in _VALID_OBJECT_KINDS:
            entry = copy.deepcopy(base_rec)
            entry["name"] = obj.name
            entry["location"] = _round_vec(obj.location)
            entry["rotation"] = _round_vec(obj.rotation_euler)
            if obj.type not in ("CAMERA", "LIGHT"):
                entry["scale"] = _round_vec(obj.scale)
            if obj.parent is not None and obj.parent.name not in turntable_rigs:
                entry["parent"] = obj.parent.name
                entry["parent_inverse"] = [list(row) for row in obj.matrix_parent_inverse]
            socket_parent = obj.get("blinder_socket_parent")
            if isinstance(socket_parent, str) and socket_parent and socket_parent != obj.name:
                entry["socket_parent"] = socket_parent
            objects_out.append(entry)
            continue

        entry: dict[str, Any] = {"name": obj.name}

        if freeze_uvs and (base_rec.get("kind") in {"generator", "import", "geometry_nodes"}
                           or (obj.type == "MESH" and api.has_live_geometry_nodes(obj))):
            raise ValueError(f"Cannot freeze UVs on {obj.name!r}: convert procedural geometry to a mesh first")
        if obj.type == "MESH" and (
            obj.data.shape_keys or freeze_uvs or _mesh_has_sculpt_layers(obj)
        ) and base_rec.get("kind") in _PRIMITIVE_BUILDERS:
            # Vertex IDs are meaningful only on the actual base mesh.
            base_rec = {}
        if base_rec and base_rec.get("kind") in _VALID_OBJECT_KINDS:
            entry["kind"] = base_rec["kind"]
            if "params" in base_rec:
                entry["params"] = base_rec["params"]
            if base_rec.get("kind") == "generator":
                entry["generator"] = base_rec.get("generator")
                if "materials" in base_rec:
                    entry["materials"] = copy.deepcopy(base_rec["materials"])
            if "filepath" in base_rec:
                entry["filepath"] = base_rec["filepath"]
            if "uv_project" in base_rec:
                entry["uv_project"] = base_rec["uv_project"]
            if "apply_scale" in base_rec:
                entry["apply_scale"] = base_rec["apply_scale"]
            if base_rec["kind"] != "mesh" and obj.type == "MESH" and (
                base_rec.get("apply_scale")
                or any(
                    isinstance(g, dict) and g.get("apply_modifier")
                    for g in (base_rec.get("geometry_nodes") or [])
                )
            ):
                # Geometry already has scale or applied GN baked into vertices; extract mesh directly
                # so save -> load round-trip preserves exact geometry and UVs.
                entry["kind"] = "mesh"
                entry.pop("params", None)
                entry.pop("apply_scale", None)
        elif obj.type == "MESH":
            entry["kind"] = "mesh"
        elif obj.type == "EMPTY":
            entry["kind"] = "empty"
            entry["params"] = {
                "display_type": str(obj.empty_display_type),
                "display_size": round(float(obj.empty_display_size), 6),
            }
        elif obj.type == "CAMERA":
            entry["kind"] = "camera"
            entry["params"] = {
                "lens": round(float(obj.data.lens), 6),
                "clip_start": round(float(obj.data.clip_start), 6),
                "clip_end": round(float(obj.data.clip_end), 6),
                "look_at_point": None,
            }
            _overlay_camera_optics(entry, obj)
        elif obj.type == "CURVES":
            from .groom import extract_groom_fields

            groom_fields = extract_groom_fields(obj)
            if groom_fields is None:
                continue
            entry.update(groom_fields)
        elif obj.type == "META":
            from .metaball import extract_params

            entry["kind"] = "metaball"
            entry["params"] = extract_params(obj)
            if obj.data.materials and obj.data.materials[0] is not None:
                entry["material"] = obj.data.materials[0].name
        elif obj.type == "LIGHT":
            entry["kind"] = "light"
            light_params: dict[str, Any] = {
                "light_type": str(obj.data.type),
                "energy": round(float(obj.data.energy), 6),
                "color": _round_vec(obj.data.color),
            }
            if hasattr(obj.data, "size"):
                light_params["size"] = round(float(obj.data.size), 6)
            entry["params"] = light_params
        else:
            continue

        if obj.type == "CURVES":
            from .groom import extract_groom_fields

            groom_fields = extract_groom_fields(obj)
            if groom_fields is None:
                continue
            entry["kind"] = "groom"
            for stale in ("params", "generator", "filepath", "uv_project", "apply_scale"):
                entry.pop(stale, None)
            entry.update(groom_fields)

        rig_parent = obj.parent is not None and bool(obj.parent.get(rigging.RIG_PROP))
        if rig_parent or obj.get(rigging._BIND_ARMATURE):
            location, rotation, scale = rigging.bind_rest_transform(obj)
            entry["location"] = location
            entry["rotation"] = rotation
            if obj.type not in ("CAMERA", "LIGHT"):
                entry["scale"] = scale
        else:
            entry["location"] = _round_vec(obj.location)
            entry["rotation"] = _round_vec(obj.rotation_euler)
            if obj.type not in ("CAMERA", "LIGHT"):
                entry["scale"] = _round_vec(obj.scale)

        if not rig_parent and not obj.get(rigging._BIND_ARMATURE):
            if obj.parent is not None and obj.parent.name in turntable_rigs:
                world = obj.matrix_world
                entry["location"] = _round_vec(world.to_translation())
                entry["rotation"] = _round_vec(world.to_euler("XYZ"))
                if obj.type not in ("CAMERA", "LIGHT"):
                    entry["scale"] = _round_vec(world.to_scale())
            elif obj.parent is not None:
                entry["parent"] = obj.parent.name
                entry["parent_inverse"] = [list(row) for row in obj.matrix_parent_inverse]

        socket_parent = obj.get("blinder_socket_parent")
        if isinstance(socket_parent, str) and socket_parent and socket_parent != obj.name:
            entry["socket_parent"] = socket_parent

        if obj.type == "MESH":
            if obj.data.polygons:
                entry["shade_smooth"] = bool(obj.data.polygons[0].use_smooth)
            if entry.get("kind") == "mesh":
                mesh = obj.data
                entry["faces"] = [list(p.vertices) for p in mesh.polygons]
                if freeze_uvs:
                    # The UVs belong to these exact vertex positions and corner order.
                    entry["verts"] = [list(v.co) for v in mesh.vertices]
                    loose_edges = [list(edge.vertices) for edge in mesh.edges if edge.is_loose]
                    if loose_edges:
                        entry["edges"] = loose_edges
                    entry.pop("uv_project", None)
                    entry.pop("apply_scale", None)
                else:
                    entry["verts"] = [_round_vec(v.co) for v in mesh.vertices]
                _snapshot_uv_layers(obj.data, entry)
                if not obj.data.uv_layers and not api.has_live_geometry_nodes(obj):
                    entry["auto_uv"] = False
                if obj.data.shape_keys:
                    entry["morph_targets"] = shape_keys.extract_targets(obj.data)
                surface = _extract_mesh_surface(obj.data)
                if "material" not in surface and base_rec.get("material"):
                    surface["material"] = base_rec["material"]
                entry.update(surface)
                from .sculpt.layers import document_from_mesh

                sculpt_layers = document_from_mesh(obj.data)
                if sculpt_layers is not None:
                    entry["sculpt_layers"] = sculpt_layers
            elif obj.data.materials and obj.data.materials[0] is not None:
                entry["material"] = obj.data.materials[0].name
            elif base_rec.get("material"):
                entry["material"] = base_rec["material"]

            mods_out: list[dict[str, Any]] = []
            gn_out: list[dict[str, Any]] = []
            seen_geometry_nodes = False
            for mod in obj.modifiers:
                if mod.name in (api.EVALUATED_UV_MODIFIER, api.EVALUATED_NORMALS_MODIFIER):
                    continue
                if mod.type == "NODES" and mod.node_group is not None and include_node_graphs:
                    seen_geometry_nodes = True
                    inspected_gn = nodes.inspect_node_tree(obj, tree_type="GEOMETRY", modifier_name=mod.name)
                    gn_spec: dict[str, Any] = {
                        "nodes": inspected_gn["nodes"],
                        "links": inspected_gn["links"],
                    }
                    if "interface" in inspected_gn:
                        gn_spec["interface"] = inspected_gn["interface"]
                    gn_rec: dict[str, Any] = {
                        "name": mod.name,
                        "group_name": mod.node_group.name,
                        "spec": gn_spec,
                    }
                    if inspected_gn.get("modifier_inputs"):
                        gn_rec["inputs"] = inspected_gn["modifier_inputs"]
                    gn_out.append(gn_rec)
                elif mod.type == "ARMATURE" and getattr(mod, "object", None) is not None and bool(mod.object.get(rigging.RIG_PROP)):
                    continue
                elif mod.type != "NODES":
                    mod_rec = {
                        "type": mod.type,
                        "name": mod.name,
                        "params": _extract_modifier_params(mod),
                    }
                    if seen_geometry_nodes:
                        mod_rec["after_geometry_nodes"] = True
                    mods_out.append(mod_rec)
            if mods_out:
                entry["modifiers"] = mods_out
            if gn_out:
                entry["geometry_nodes"] = gn_out
            elif entry.get("kind") == "geometry_nodes" and obj.type == "MESH":
                # The geometry-nodes modifier was applied, so the live object is a mesh.
                mesh = obj.data
                entry["kind"] = "mesh"
                entry.pop("params", None)
                entry["verts"] = [_round_vec(v.co) for v in mesh.vertices]
                entry["faces"] = [list(p.vertices) for p in mesh.polygons]

        raw_collision = obj.get("blinder_collision_spec")
        if isinstance(raw_collision, str) and raw_collision:
            try:
                loaded_collision = json.loads(raw_collision)
            except json.JSONDecodeError:
                loaded_collision = None
            if isinstance(loaded_collision, dict):
                entry["collision"] = loaded_collision

        if obj.type == "CAMERA":
            _overlay_camera_optics(entry, obj)

        objects_out.append(entry)

    emitted = {entry["name"] for entry in objects_out if isinstance(entry.get("name"), str)}
    for name in sorted(boolean_names - emitted):
        stored_obj = stored_objs_by_name.get(name)
        if isinstance(stored_obj, dict) and stored_obj.get("kind") in _VALID_OBJECT_KINDS:
            objects_out.append(copy.deepcopy(stored_obj))

    live_obj_names = {o["name"] for o in objects_out}
    constraints_out: list[dict[str, Any]] = []
    for c in stored.get("constraints", []):
        if not isinstance(c, dict):
            continue
        if c.get("target") and c["target"] not in live_obj_names:
            continue
        if c.get("support") and c["support"] not in live_obj_names:
            continue
        if isinstance(c.get("targets"), list):
            kept = [t for t in c["targets"] if t in live_obj_names]
            if not kept:
                continue
            c = copy.deepcopy(c)
            c["targets"] = kept
        else:
            c = copy.deepcopy(c)
        constraints_out.append(c)

    from . import animation as animation_mod

    animation_out: list[dict[str, Any]] = []
    covered_keyframes: set[str] = set()
    for entry in stored_animation:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "keyframes":
            target_name = entry.get("target")
            if target_name not in live_obj_names:
                continue
            live_keys = animation_mod._extract_keyframe_spec(target_name)
            if live_keys is None:
                continue
            if _authored_keyframes_match_live(entry, live_keys):
                animation_out.append(copy.deepcopy(entry))
            else:
                animation_out.append(live_keys)
            covered_keyframes.add(str(target_name))
            continue
        if entry.get("type") != "turntable" or not _rig_still_animated(entry):
            continue
        targets = entry.get("targets")
        if targets is None:
            if any(obj.type == "MESH" for obj in api.list_objects()):
                animation_out.append(copy.deepcopy(entry))
            continue
        if isinstance(targets, list):
            kept_targets = [name for name in targets if name in live_obj_names]
            if not kept_targets:
                continue
            cloned = copy.deepcopy(entry)
            cloned["targets"] = kept_targets
            animation_out.append(cloned)
    for obj in api.list_objects():
        if obj.name in covered_keyframes or obj.name in turntable_rigs:
            continue
        extracted_keys = animation_mod._extract_keyframe_spec(obj)
        if extracted_keys is not None:
            animation_out.append(extracted_keys)

    stored_version = str(stored.get("schema_version") or SCENE_IR_VERSION)
    extracted: dict[str, Any] = {
        "schema_version": stored_version if stored_version in SCENE_IR_VERSIONS else SCENE_IR_VERSION,
        "name": str(stored.get("name", blinder.context.scene.name if blinder.context.scene else "blinder_scene")),
        "units": str(stored.get("units", "meters")),
        "qa_preset": str(stored.get("qa_preset", "web_gltf")),
        "auto_uv": bool(stored.get("auto_uv", True)),
        "materials": materials_out,
        "objects": objects_out,
        "constraints": constraints_out,
        "animation": animation_out,
        "rigs": rigging.extract_rigs(),
        "lighting": lighting.current_lighting_spec(),
        # Boolean ops stay in the document so save, load, and rebuild replay the
        # cut from the stored operands instead of the baked vertices.
        "booleans": copy.deepcopy(stored_booleans),
        "exports": copy.deepcopy(stored.get("exports", [])),
    }
    render = blinder.context.scene.render
    base = render.fps_base
    # The kernel stores a float32. Keep the author's decimal (e.g. 1.001)
    # when it rounds to that exact value; retain live edits otherwise.
    authored = stored.get("frame_rate", {}).get("fps_base", 1.0)
    if struct.pack("f", authored) == struct.pack("f", base):
        base = authored
    rate = {"fps": render.fps, "fps_base": max(1e-5, base)}
    if "frame_rate" in stored or rate != _DEFAULT_RATE:
        extracted["frame_rate"] = rate
    if not freeze_uvs and isinstance(stored.get("lightmap"), dict):
        extracted["lightmap"] = copy.deepcopy(stored["lightmap"])
    if "runtime" in stored:
        extracted["runtime"] = live_runtime_metadata()
    if isinstance(stored.get("texture_presets"), list) and stored["texture_presets"]:
        extracted["texture_presets"] = copy.deepcopy(stored["texture_presets"])
    if include_node_graphs:
        shared_groups = _extract_shared_node_groups()
        if shared_groups:
            extracted["node_groups"] = shared_groups
    assembly = _extract_solid_assembly()
    if assembly is not None:
        extracted["assembly"] = assembly
    lookdev = _extract_lookdev()
    if lookdev is not None:
        extracted["lookdev"] = lookdev
    cameras = _extract_cameras(objects_out)
    if cameras:
        extracted["cameras"] = cameras
    solids = _extract_solids()
    if solids is not None:
        extracted["solids"] = solids
    metadata = _extract_scene_metadata("metadata")
    if metadata is not None:
        extracted["metadata"] = metadata
    simulation = _extract_scene_metadata("simulation")
    if simulation is not None:
        extracted["simulation"] = simulation
    motion_blur = _extract_motion_blur()
    if motion_blur is not None:
        extracted["motion_blur"] = motion_blur
    return extracted


def _apply_assembly(assembly: dict[str, Any] | None, *, clear: bool) -> None:
    """Replay a stored assembly graph, including when the solids section is omitted.

    Datums and mates are restored onto live solids when those bodies exist.
    The scene property is always rewritten so extract can round-trip assembly
    even if the CAD kernel is unavailable or the bodies were not recompiled.
    """
    scene = blinder.context.scene
    if scene is None:
        return
    if not isinstance(assembly, dict):
        if clear and "blinder_solid_assembly" in scene:
            del scene["blinder_solid_assembly"]
        return
    try:
        from .solid import store as solid_store
        from .solid.assembly import _persist_assembly
    except ImportError:
        scene["blinder_solid_assembly"] = json.dumps(assembly)
        return
    datums = assembly.get("datums")
    restored_live = False
    if isinstance(datums, dict):
        for solid_name, named in datums.items():
            if not isinstance(solid_name, str) or solid_name not in solid_store.names():
                continue
            if not isinstance(named, dict):
                continue
            for datum_name, datum in named.items():
                if isinstance(datum_name, str) and isinstance(datum, dict):
                    solid_store.set_datum(solid_name, datum_name, copy.deepcopy(datum))
                    restored_live = True
    mates = assembly.get("mates")
    if isinstance(mates, list):
        existing = {
            (item.get("name"), item.get("kind"), item.get("target"))
            for item in solid_store.mates()
        }
        for mate in mates:
            if not isinstance(mate, dict):
                continue
            key = (mate.get("name"), mate.get("kind"), mate.get("target"))
            if key in existing:
                continue
            if isinstance(mate.get("name"), str) and mate["name"] not in solid_store.names():
                continue
            solid_store.add_mate(copy.deepcopy(mate))
            existing.add(key)
            restored_live = True
    if restored_live or solid_store.names() or solid_store.mates():
        _persist_assembly()
        return
    scene["blinder_solid_assembly"] = json.dumps(assembly)


def _extract_solid_assembly() -> dict[str, Any] | None:
    """Return the solid datum and mate graph stored on the scene, if any."""
    scene = blinder.context.scene
    if scene is None:
        return None
    raw = scene.get("blinder_solid_assembly")
    if isinstance(raw, str) and raw:
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict):
            return loaded
    try:
        from .solid.assembly import assembly_graph
        from .solid import store as solid_store
    except ImportError:
        return None
    if not solid_store.names() and not solid_store.mates():
        return None
    return assembly_graph()


def save_scene_ir(
    filepath: str,
    *,
    spec: dict[str, Any] | None = None,
    include_node_graphs: bool = True,
    freeze_uvs: bool = False,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Save the current scene (or a supplied Scene IR dict) as formatted `.blinder.json`."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if create_dirs:
        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    if spec is not None and freeze_uvs:
        raise ValueError("freeze_uvs requires a live scene, not an explicit spec")
    doc = validate_scene_ir(spec) if spec is not None else extract_scene_ir(
        include_node_graphs=include_node_graphs, freeze_uvs=freeze_uvs)
    if freeze_uvs:
        validate_scene_ir(doc)
    raw = (json.dumps(doc, indent=2, sort_keys=False) + "\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(abs_path), delete=False) as fh:
        try:
            fh.write(raw)
            fh.close()
            if os.path.isfile(abs_path):
                os.chmod(fh.name, os.stat(abs_path).st_mode & 0o777)
            os.replace(fh.name, abs_path)
        finally:
            if os.path.exists(fh.name):
                os.unlink(fh.name)

    return {
        "filepath": abs_path,
        "bytes": len(raw),
        "sha256": _sha256_bytes(raw),
        "schema_version": doc["schema_version"],
        "name": doc["name"],
        "object_count": len(doc["objects"]),
        "material_count": len(doc["materials"]),
        "constraint_count": len(doc["constraints"]),
    }


def load_scene_ir(
    filepath: str,
    *,
    clear: bool = True,
    run_exports: bool = False,
) -> dict[str, Any]:
    """Load a `.blinder.json` file from disk and compile it into the live Blinder scene."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Scene IR file not found: {abs_path}")

    with open(abs_path, "r", encoding="utf-8") as fh:
        spec = json.load(fh)

    res = compile_scene_ir(spec, clear=clear, base_dir=os.path.dirname(abs_path), run_exports=run_exports)
    res["filepath"] = abs_path
    return res


def patch_scene_ir(
    spec_or_path: dict[str, Any] | str | None,
    patch: dict[str, Any],
    *,
    save: bool = True,
    recompile: bool = True,
    clear: bool = True,
) -> dict[str, Any]:
    """Apply a surgical patch to a Scene IR dict, `.blinder.json` file, or the active scene IR.

    Supported `patch` keys:
      - `metadata`: dict updating `name`, `units`, `qa_preset`
      - `upsert_materials`: `{mat_name: mat_def, ...}`
      - `remove_materials`: `[mat_name, ...]`
      - `upsert_objects`: `[{name: ..., ...}, ...]` (shallow-merges by `name`, or appends new)
      - `remove_objects`: `[obj_name, ...]`
      - `set_constraints`: replace entire constraints list
      - `add_constraints`: append constraints
      - `set_animation`: replace the entire animation list (keyframes and turntables)
      - `set_frame_rate`: replace the scene clock without moving keys, or null for 24 fps
      - `set_rigs`: replace the articulated rig list, or null to clear it
      - `set_runtime`: replace engine bindings, or null to clear them
      - `set_lighting`: replace the lighting preset dict, or null to clear it
      - `set_booleans`: replace the boolean operation list, or null to clear it
      - `set_exports`: replace entire exports list
      - `set_lookdev`: replace lookdev / color management, or null to clear it
      - `set_cameras`: replace camera optics overlays, or null to clear them
      - `set_solids`: replace the CAD B-Rep solids section, or null to clear it
      - `set_scene_metadata`: replace scene metadata, or null to clear it
      - `set_simulation`: replace simulation / groom / audio metadata, or null to clear it
      - `set_motion_blur`: replace scene motion blur, or null to clear it
    """
    if not isinstance(patch, dict):
        raise TypeError("'patch' must be a dict")
    allowed_keys = {
        "metadata",
        "upsert_materials",
        "remove_materials",
        "upsert_objects",
        "remove_objects",
        "set_constraints",
        "add_constraints",
        "set_animation",
        "set_frame_rate",
        "set_rigs",
        "set_runtime",
        "set_lighting",
        "set_booleans",
        "set_exports",
        "set_lookdev",
        "set_cameras",
        "set_solids",
        "set_scene_metadata",
        "set_simulation",
        "set_motion_blur",
    }
    unknown = set(patch.keys()) - allowed_keys
    if unknown:
        raise ValueError(f"Unknown patch keys: {sorted(unknown)}")

    src_path: str | None = None
    if isinstance(spec_or_path, str):
        src_path = os.path.abspath(spec_or_path)
        with open(src_path, "r", encoding="utf-8") as fh:
            base = json.load(fh)
    elif isinstance(spec_or_path, dict):
        base = copy.deepcopy(spec_or_path)
    elif spec_or_path is None:
        base = extract_scene_ir()
    else:
        raise TypeError("'spec_or_path' must be a Scene IR dict, filepath string, or None")

    doc = validate_scene_ir(base)
    before = copy.deepcopy(doc)

    if "metadata" in patch:
        meta = patch["metadata"]
        if not isinstance(meta, dict):
            raise TypeError("'metadata' must be a dict")
        for k in ("name", "units", "qa_preset"):
            if k in meta:
                doc[k] = str(meta[k])

    for mname in patch.get("remove_materials") or []:
        doc["materials"].pop(mname, None)

    for mname, mdef in (patch.get("upsert_materials") or {}).items():
        doc["materials"][mname] = copy.deepcopy(mdef)

    remove_set = set(patch.get("remove_objects") or [])
    if remove_set:
        doc["objects"] = [o for o in doc["objects"] if o.get("name") not in remove_set]
        if "set_constraints" not in patch:
            pruned: list[dict[str, Any]] = []
            for c in doc["constraints"]:
                if c.get("target") in remove_set or c.get("support") in remove_set:
                    continue
                if isinstance(c.get("targets"), list):
                    rem = [t for t in c["targets"] if t not in remove_set]
                    if not rem:
                        continue
                    c = copy.deepcopy(c)
                    c["targets"] = rem
                pruned.append(c)
            doc["constraints"] = pruned
        if "set_animation" not in patch:
            mesh_left = any(
                isinstance(obj, dict) and obj.get("kind") in _MESHLIKE_KINDS for obj in doc["objects"]
            )
            pruned_anim: list[dict[str, Any]] = []
            for entry in doc.get("animation", []):
                if entry.get("type") == "keyframes" and entry.get("target") in remove_set:
                    continue
                if entry.get("type") == "turntable":
                    targets = entry.get("targets")
                    if isinstance(targets, list):
                        kept_targets = [name for name in targets if name not in remove_set]
                        if not kept_targets:
                            continue
                        entry = copy.deepcopy(entry)
                        entry["targets"] = kept_targets
                    elif not mesh_left:
                        continue
                pruned_anim.append(entry)
            doc["animation"] = pruned_anim
        if "set_rigs" not in patch:
            pruned_rigs: list[dict[str, Any]] = []
            for rig in doc.get("rigs", []):
                if not isinstance(rig, dict):
                    continue
                cloned = copy.deepcopy(rig)
                cloned["bindings"] = [
                    binding
                    for binding in cloned.get("bindings", [])
                    if not (isinstance(binding, dict) and binding.get("mesh") in remove_set)
                ]
                if cloned.get("name") in remove_set:
                    continue
                pruned_rigs.append(cloned)
            doc["rigs"] = pruned_rigs
        if "set_booleans" not in patch:
            pruned_booleans: list[dict[str, Any]] = []
            for op in doc.get("booleans", []):
                if not isinstance(op, dict):
                    continue
                if op.get("target") in remove_set:
                    continue
                cutters = op.get("cutters")
                if isinstance(cutters, str):
                    cutters = [cutters]
                if not isinstance(cutters, list):
                    continue
                kept_cutters = [name for name in cutters if name not in remove_set]
                if not kept_cutters:
                    continue
                if len(kept_cutters) != len(cutters):
                    op = copy.deepcopy(op)
                    op["cutters"] = kept_cutters
                pruned_booleans.append(op)
            doc["booleans"] = pruned_booleans

    by_name = {o["name"]: i for i, o in enumerate(doc["objects"])}
    for obj_patch in patch.get("upsert_objects") or []:
        if not isinstance(obj_patch, dict) or not obj_patch.get("name"):
            raise ValueError(f"Each upsert_objects entry must have a 'name': {obj_patch!r}")
        oname = obj_patch["name"]
        if oname in by_name:
            idx = by_name[oname]
            merged = copy.deepcopy(doc["objects"][idx])
            if "parent" in obj_patch and obj_patch["parent"] != merged.get("parent"):
                merged.pop("parent_inverse", None)
            for k, v in obj_patch.items():
                if k == "params" and isinstance(v, dict) and isinstance(merged.get("params"), dict):
                    merged["params"].update(copy.deepcopy(v))
                else:
                    merged[k] = copy.deepcopy(v)
            doc["objects"][idx] = merged
        else:
            by_name[oname] = len(doc["objects"])
            doc["objects"].append(copy.deepcopy(obj_patch))

    if "set_constraints" in patch:
        doc["constraints"] = copy.deepcopy(patch["set_constraints"])
    if "add_constraints" in patch:
        doc["constraints"].extend(copy.deepcopy(patch["add_constraints"]))
    if "set_animation" in patch:
        doc["animation"] = copy.deepcopy(patch["set_animation"])
    if "set_frame_rate" in patch:
        if patch["set_frame_rate"] is None:
            doc.pop("frame_rate", None)
        else:
            doc["frame_rate"] = copy.deepcopy(patch["set_frame_rate"])
    if "set_rigs" in patch:
        doc["rigs"] = copy.deepcopy(patch["set_rigs"])
    if "set_runtime" in patch:
        if patch["set_runtime"] is None:
            doc.pop("runtime", None)
        else:
            doc["runtime"] = copy.deepcopy(patch["set_runtime"])
    if "set_lighting" in patch:
        doc["lighting"] = copy.deepcopy(patch["set_lighting"])
    if "set_booleans" in patch:
        doc["booleans"] = [] if patch["set_booleans"] is None else copy.deepcopy(patch["set_booleans"])
    if "set_exports" in patch:
        doc["exports"] = copy.deepcopy(patch["set_exports"])
    if "set_lookdev" in patch:
        if patch["set_lookdev"] is None:
            doc.pop("lookdev", None)
        else:
            doc["lookdev"] = copy.deepcopy(patch["set_lookdev"])
    if "set_cameras" in patch:
        if patch["set_cameras"] is None:
            doc.pop("cameras", None)
        else:
            doc["cameras"] = copy.deepcopy(patch["set_cameras"])
    if "set_solids" in patch:
        if patch["set_solids"] is None:
            doc.pop("solids", None)
        else:
            doc["solids"] = copy.deepcopy(patch["set_solids"])
    if "set_scene_metadata" in patch:
        if patch["set_scene_metadata"] is None:
            doc.pop("metadata", None)
        else:
            doc["metadata"] = copy.deepcopy(patch["set_scene_metadata"])
    if "set_simulation" in patch:
        if patch["set_simulation"] is None:
            doc.pop("simulation", None)
        else:
            doc["simulation"] = copy.deepcopy(patch["set_simulation"])
    if "set_motion_blur" in patch:
        if patch["set_motion_blur"] is None:
            doc.pop("motion_blur", None)
        else:
            doc["motion_blur"] = copy.deepcopy(patch["set_motion_blur"])

    doc = validate_scene_ir(doc)
    diff = diff_scene_ir(before, doc)

    compiled_info = None
    if recompile:
        base_dir = os.path.dirname(src_path) if src_path else None
        compiled_info = compile_scene_ir(doc, clear=clear, base_dir=base_dir)

    saved_info = None
    if src_path is not None and save:
        saved_info = save_scene_ir(src_path, spec=doc)

    return {
        "diff": diff,
        "saved": saved_info,
        "compiled": compiled_info,
        "spec": doc,
    }


def diff_scene_ir(spec_a: dict[str, Any], spec_b: dict[str, Any]) -> dict[str, Any]:
    """Compute a structured semantic diff between two Scene IR specs."""
    a = validate_scene_ir(spec_a)
    b = validate_scene_ir(spec_b)

    mats_a, mats_b = a["materials"], b["materials"]
    objs_a = {o["name"]: o for o in a["objects"]}
    objs_b = {o["name"]: o for o in b["objects"]}

    return {
        "metadata_changed": {
            k: {"before": a[k], "after": b[k]}
            for k in ("name", "units", "qa_preset")
            if a[k] != b[k]
        },
        "materials": {
            "added": sorted(set(mats_b) - set(mats_a)),
            "removed": sorted(set(mats_a) - set(mats_b)),
            "modified": sorted(k for k in (set(mats_a) & set(mats_b)) if mats_a[k] != mats_b[k]),
        },
        "objects": {
            "added": sorted(set(objs_b) - set(objs_a)),
            "removed": sorted(set(objs_a) - set(objs_b)),
            "modified": sorted(k for k in (set(objs_a) & set(objs_b)) if objs_a[k] != objs_b[k]),
        },
        "constraints_changed": a["constraints"] != b["constraints"],
        "animation_changed": a["animation"] != b["animation"],
        "frame_rate_changed": a.get("frame_rate", _DEFAULT_RATE) != b.get("frame_rate", _DEFAULT_RATE),
        "rigs_changed": a.get("rigs") != b.get("rigs"),
        "runtime_changed": a.get("runtime") != b.get("runtime"),
        "lighting_changed": a.get("lighting") != b.get("lighting"),
        "booleans_changed": a.get("booleans") != b.get("booleans"),
        "exports_changed": a["exports"] != b["exports"],
        "lookdev_changed": a.get("lookdev") != b.get("lookdev"),
        "cameras_changed": a.get("cameras") != b.get("cameras"),
        "solids_changed": a.get("solids") != b.get("solids"),
        "metadata_changed_v11": a.get("metadata") != b.get("metadata"),
        "simulation_changed": a.get("simulation") != b.get("simulation"),
        "motion_blur_changed": a.get("motion_blur") != b.get("motion_blur"),
    }


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite")
    return number


def _round_float(value: Any, ndigits: int = 6) -> float:
    return round(float(value), ndigits)


def _nearly_equal(left: Any, right: Any, tol: float = 1e-5) -> bool:
    try:
        return abs(float(left) - float(right)) <= tol
    except (TypeError, ValueError):
        return left == right


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "to_list"):
        try:
            return _jsonable(value.to_list())
        except Exception:
            return str(value)
    return str(value)


def _normalize_lookdev(spec: Any) -> dict[str, Any] | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError("'lookdev' must be an object or null")
    out: dict[str, Any] = {}
    for key in ("view_transform", "look", "display_device", "engine"):
        if key in spec and spec[key] is not None:
            if not isinstance(spec[key], str) or not spec[key].strip():
                raise ValueError(f"lookdev.{key} must be a non-empty string")
            out[key] = spec[key]
    for key in ("exposure", "gamma"):
        if key in spec and spec[key] is not None:
            out[key] = _finite_number(spec[key], f"lookdev.{key}")
    if "samples" in spec and spec["samples"] is not None:
        samples = spec["samples"]
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
            raise ValueError("lookdev.samples must be an integer >= 1")
        out["samples"] = samples
    world = spec.get("world")
    if world is not None:
        if not isinstance(world, dict):
            raise TypeError("lookdev.world must be an object")
        world_out: dict[str, Any] = {}
        if "color" in world and world["color"] is not None:
            color = world["color"]
            if not isinstance(color, (list, tuple)) or len(color) < 3:
                raise ValueError("lookdev.world.color must be an RGB or RGBA array")
            world_out["color"] = [float(c) for c in color[:4]]
        if "strength" in world and world["strength"] is not None:
            world_out["strength"] = _finite_number(world["strength"], "lookdev.world.strength")
        hdri = world.get("hdri", world.get("hdri_path", world.get("image")))
        if hdri is not None:
            if not isinstance(hdri, str) or not hdri.strip():
                raise ValueError("lookdev.world HDRI path must be a non-empty string")
            world_out["hdri"] = hdri
        if world_out:
            out["world"] = world_out
    if "motion_blur" in spec:
        blur = _normalize_motion_blur(spec.get("motion_blur"))
        if blur is not None:
            out["motion_blur"] = blur
    return out


def _normalize_motion_blur(spec: Any) -> dict[str, Any] | None:
    if spec is None:
        return None
    if isinstance(spec, bool):
        return {"use_motion_blur": spec, "shutter": _DEFAULT_MOTION_BLUR["shutter"]}
    if not isinstance(spec, dict):
        raise TypeError("'motion_blur' must be an object, boolean, or null")
    use = spec.get("use_motion_blur", spec.get("enabled", False))
    if not isinstance(use, bool):
        raise TypeError("motion_blur.use_motion_blur must be a boolean")
    shutter = spec.get("shutter", _DEFAULT_MOTION_BLUR["shutter"])
    shutter_v = _finite_number(shutter, "motion_blur.shutter")
    if shutter_v <= 0.0:
        raise ValueError("motion_blur.shutter must be > 0")
    return {"use_motion_blur": use, "shutter": shutter_v}


def _normalize_dof(spec: Any, label: str) -> dict[str, Any] | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError(f"{label} must be an object")
    out: dict[str, Any] = {}
    if "use_dof" in spec:
        if not isinstance(spec["use_dof"], bool):
            raise TypeError(f"{label}.use_dof must be a boolean")
        out["use_dof"] = spec["use_dof"]
    if "focus_distance" in spec and spec["focus_distance"] is not None:
        out["focus_distance"] = _finite_number(spec["focus_distance"], f"{label}.focus_distance")
    if "aperture_fstop" in spec and spec["aperture_fstop"] is not None:
        fstop = _finite_number(spec["aperture_fstop"], f"{label}.aperture_fstop")
        if fstop <= 0.0:
            raise ValueError(f"{label}.aperture_fstop must be > 0")
        out["aperture_fstop"] = fstop
    if "focus_object" in spec:
        focus = spec["focus_object"]
        if focus is not None and (not isinstance(focus, str) or not focus.strip()):
            raise ValueError(f"{label}.focus_object must be a camera/object name or null")
        out["focus_object"] = focus
    return out


def _normalize_cameras(spec: Any) -> list[dict[str, Any]] | None:
    if spec is None:
        return None
    if not isinstance(spec, list):
        raise TypeError("'cameras' must be a list or null")
    cameras: list[dict[str, Any]] = []
    for idx, item in enumerate(spec):
        if not isinstance(item, dict):
            raise TypeError(f"cameras[{idx}] must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"cameras[{idx}] requires a non-empty 'name'")
        entry: dict[str, Any] = {"name": name}
        for key in ("sensor_width", "clip_start", "clip_end", "lens"):
            if key in item and item[key] is not None:
                entry[key] = _finite_number(item[key], f"cameras[{idx}].{key}")
        if "dof" in item:
            dof = _normalize_dof(item.get("dof"), f"cameras[{idx}].dof")
            if dof is not None:
                entry["dof"] = dof
        for key in ("plate", "background", "background_image", "image", "filepath"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                entry[key] = value
        cameras.append(entry)
    return cameras


def _normalize_solids(spec: Any) -> dict[str, Any] | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError("'solids' must be an object or null")
    sketches_in = spec.get("sketches", [])
    bodies_in = spec.get("bodies", spec.get("solids", []))
    mates_in = spec.get("mates", [])
    if sketches_in is None:
        sketches_in = []
    if bodies_in is None:
        bodies_in = []
    if mates_in is None:
        mates_in = []
    if not isinstance(sketches_in, list) or not isinstance(bodies_in, list) or not isinstance(mates_in, list):
        raise TypeError("solids.sketches, solids.bodies, and solids.mates must be lists")
    sketches: list[dict[str, Any]] = []
    for idx, item in enumerate(sketches_in):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError(f"solids.sketches[{idx}] requires a non-empty name")
        sketches.append(copy.deepcopy(item))
    bodies: list[dict[str, Any]] = []
    for idx, item in enumerate(bodies_in):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError(f"solids.bodies[{idx}] requires a non-empty name")
        bodies.append(copy.deepcopy(item))
    mates: list[dict[str, Any]] = []
    for idx, item in enumerate(mates_in):
        if not isinstance(item, dict):
            raise TypeError(f"solids.mates[{idx}] must be an object")
        mates.append(copy.deepcopy(item))
    return {"sketches": sketches, "bodies": bodies, "mates": mates}


def _normalize_scene_metadata(spec: Any, label: str) -> dict[str, Any] | None:
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise TypeError(f"'{label}' must be an object or null")
    return copy.deepcopy(spec)


def _reset_lookdev_defaults() -> None:
    scene = blinder.context.scene
    if scene is None:
        return
    try:
        scene.view_settings.view_transform = _DEFAULT_LOOKDEV["view_transform"]
    except (TypeError, ValueError):
        pass
    try:
        scene.view_settings.look = _DEFAULT_LOOKDEV["look"]
    except (TypeError, ValueError):
        pass
    scene.view_settings.exposure = float(_DEFAULT_LOOKDEV["exposure"])
    scene.view_settings.gamma = float(_DEFAULT_LOOKDEV["gamma"])
    try:
        scene.display_settings.display_device = _DEFAULT_LOOKDEV["display_device"]
    except (TypeError, ValueError):
        pass
    scene.render.use_motion_blur = bool(_DEFAULT_MOTION_BLUR["use_motion_blur"])
    scene.render.motion_blur_shutter = float(_DEFAULT_MOTION_BLUR["shutter"])
    if _METADATA_PROP in scene:
        del scene[_METADATA_PROP]
    if _SIMULATION_PROP in scene:
        del scene[_SIMULATION_PROP]


def _apply_lookdev(spec: dict[str, Any], *, base_dir: str | None) -> None:
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    if spec.get("view_transform"):
        try:
            scene.view_settings.view_transform = str(spec["view_transform"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Unknown view_transform {spec['view_transform']!r}") from exc
    if spec.get("look") is not None:
        try:
            scene.view_settings.look = str(spec["look"])
        except (TypeError, ValueError):
            pass
    if "exposure" in spec:
        scene.view_settings.exposure = float(spec["exposure"])
    if "gamma" in spec:
        scene.view_settings.gamma = float(spec["gamma"])
    if spec.get("display_device"):
        try:
            scene.display_settings.display_device = str(spec["display_device"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Unknown display_device {spec['display_device']!r}") from exc
    if spec.get("engine"):
        try:
            scene.render.engine = str(spec["engine"])
        except (TypeError, ValueError):
            pass
    if "samples" in spec and hasattr(scene, "cycles"):
        scene.cycles.samples = int(spec["samples"])
    world_spec = spec.get("world")
    if isinstance(world_spec, dict):
        _apply_world_lookdev(world_spec, base_dir=base_dir)
    if isinstance(spec.get("motion_blur"), dict):
        _apply_motion_blur(spec["motion_blur"])


def _apply_world_lookdev(world_spec: dict[str, Any], *, base_dir: str | None) -> None:
    scene = blinder.context.scene
    world = scene.world
    if world is None:
        world = blinder.data.worlds.new("World")
        scene.world = world
    color = world_spec.get("color")
    strength = world_spec.get("strength")
    hdri = world_spec.get("hdri")
    if color is not None and hasattr(world, "color"):
        rgba = list(color) + [1.0] * (4 - len(color))
        world.color = tuple(float(c) for c in rgba[:3])
    tree = world.node_tree
    if tree is None:
        return
    background = next((node for node in tree.nodes if node.type == "BACKGROUND"), None)
    output = next((node for node in tree.nodes if node.type == "OUTPUT_WORLD"), None)
    if background is None:
        background = tree.nodes.new("ShaderNodeBackground")
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputWorld")
    if not background.outputs["Background"].is_linked:
        tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    if color is not None:
        rgba = list(color) + [1.0] * max(0, 4 - len(color))
        background.inputs["Color"].default_value = tuple(float(c) for c in rgba[:4])
    if strength is not None:
        background.inputs["Strength"].default_value = float(strength)
    if isinstance(hdri, str) and hdri.strip():
        hdri_path = _resolve_rel_path(hdri, base_dir)
        image = blinder.data.images.load(hdri_path, check_existing=True)
        env = next((node for node in tree.nodes if node.type == "TEX_ENVIRONMENT"), None)
        if env is None:
            env = tree.nodes.new("ShaderNodeTexEnvironment")
        env.image = image
        tree.links.new(env.outputs["Color"], background.inputs["Color"])


def _apply_motion_blur(spec: dict[str, Any]) -> None:
    scene = blinder.context.scene
    if scene is None:
        return
    scene.render.use_motion_blur = bool(spec.get("use_motion_blur", False))
    if "shutter" in spec:
        scene.render.motion_blur_shutter = float(spec["shutter"])


def _camera_optics_from_def(obj_def: dict[str, Any]) -> dict[str, Any]:
    params = obj_def.get("params") if isinstance(obj_def.get("params"), dict) else {}
    optics: dict[str, Any] = {}
    for key in ("sensor_width", "clip_start", "clip_end", "lens"):
        if key in obj_def and obj_def[key] is not None:
            optics[key] = obj_def[key]
        elif key in params and params[key] is not None:
            optics[key] = params[key]
    dof = obj_def.get("dof")
    if not isinstance(dof, dict):
        dof = {}
        for key in ("use_dof", "focus_distance", "aperture_fstop", "focus_object"):
            if key in obj_def:
                dof[key] = obj_def[key]
            elif key in params:
                dof[key] = params[key]
    if dof:
        optics["dof"] = dof
    return optics


def _apply_camera_optics(normalized: dict[str, Any], objects_map: dict[str, Any]) -> None:
    overlays = {item["name"]: item for item in (normalized.get("cameras") or []) if isinstance(item, dict) and item.get("name")}
    for obj_def in normalized.get("objects") or []:
        if not isinstance(obj_def, dict) or obj_def.get("kind") != "camera":
            continue
        name = obj_def.get("name")
        obj = objects_map.get(name) or (api.get_object(name) if isinstance(name, str) else None)
        if obj is None or obj.type != "CAMERA":
            continue
        optics = _camera_optics_from_def(obj_def)
        overlay = overlays.get(name)
        if isinstance(overlay, dict):
            merged = dict(optics)
            merged.update({k: v for k, v in overlay.items() if k != "name" and v is not None})
            if isinstance(overlay.get("dof"), dict):
                dof = dict(optics.get("dof") or {})
                dof.update(overlay["dof"])
                merged["dof"] = dof
            optics = merged
        _write_camera_optics(obj, optics)
    for name, overlay in overlays.items():
        if name in objects_map:
            continue
        obj = blinder.data.objects.get(name)
        if obj is not None and obj.type == "CAMERA":
            _write_camera_optics(obj, overlay)


def _write_camera_optics(obj: Any, optics: dict[str, Any]) -> None:
    data = obj.data
    if "lens" in optics:
        data.lens = float(optics["lens"])
    if "clip_start" in optics:
        data.clip_start = float(optics["clip_start"])
    if "clip_end" in optics:
        data.clip_end = float(optics["clip_end"])
    if "sensor_width" in optics:
        data.sensor_width = float(optics["sensor_width"])
    dof = optics.get("dof") if isinstance(optics.get("dof"), dict) else {}
    if "use_dof" in dof:
        data.dof.use_dof = bool(dof["use_dof"])
    if "focus_distance" in dof and dof["focus_distance"] is not None:
        data.dof.focus_distance = float(dof["focus_distance"])
    if "aperture_fstop" in dof and dof["aperture_fstop"] is not None:
        data.dof.aperture_fstop = float(dof["aperture_fstop"])
    if "focus_object" in dof:
        focus_name = dof.get("focus_object")
        data.dof.focus_object = blinder.data.objects.get(focus_name) if isinstance(focus_name, str) and focus_name else None


def _overlay_camera_optics(entry: dict[str, Any], obj: Any) -> None:
    data = obj.data
    params = dict(entry.get("params") or {})
    params["lens"] = _round_float(data.lens)
    params["clip_start"] = _round_float(data.clip_start)
    params["clip_end"] = _round_float(data.clip_end)
    sensor = _round_float(data.sensor_width)
    if not _nearly_equal(sensor, _DEFAULT_CAMERA_OPTICS["sensor_width"]):
        params["sensor_width"] = sensor
        entry["sensor_width"] = sensor
    if not _nearly_equal(params["clip_start"], _DEFAULT_CAMERA_OPTICS["clip_start"]):
        entry["clip_start"] = params["clip_start"]
    if not _nearly_equal(params["clip_end"], _DEFAULT_CAMERA_OPTICS["clip_end"]):
        entry["clip_end"] = params["clip_end"]
    dof = {
        "use_dof": bool(data.dof.use_dof),
        "focus_distance": _round_float(data.dof.focus_distance),
        "aperture_fstop": _round_float(data.dof.aperture_fstop),
        "focus_object": None if data.dof.focus_object is None else data.dof.focus_object.name,
    }
    non_default = (
        dof["use_dof"]
        or not _nearly_equal(dof["focus_distance"], _DEFAULT_CAMERA_OPTICS["focus_distance"])
        or not _nearly_equal(dof["aperture_fstop"], _DEFAULT_CAMERA_OPTICS["aperture_fstop"])
        or dof["focus_object"] is not None
    )
    if non_default:
        entry["dof"] = dof
        params["use_dof"] = dof["use_dof"]
        params["focus_distance"] = dof["focus_distance"]
        params["aperture_fstop"] = dof["aperture_fstop"]
        if dof["focus_object"] is not None:
            params["focus_object"] = dof["focus_object"]
    entry["params"] = params


def _extract_cameras(objects_out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cameras: list[dict[str, Any]] = []
    for entry in objects_out:
        if not isinstance(entry, dict) or entry.get("kind") != "camera":
            continue
        item: dict[str, Any] = {"name": entry["name"]}
        params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
        interesting = False
        for key in ("sensor_width", "clip_start", "clip_end"):
            value = entry.get(key, params.get(key))
            if value is None:
                continue
            default = _DEFAULT_CAMERA_OPTICS.get(key)
            if default is None or not _nearly_equal(value, default):
                item[key] = value
                interesting = True
        if isinstance(entry.get("dof"), dict):
            item["dof"] = copy.deepcopy(entry["dof"])
            interesting = True
        if interesting:
            cameras.append(item)
    return cameras


def _extract_lookdev() -> dict[str, Any] | None:
    scene = blinder.context.scene
    if scene is None:
        return None
    lookdev: dict[str, Any] = {
        "view_transform": str(scene.view_settings.view_transform),
        "look": str(scene.view_settings.look or "None"),
        "exposure": _round_float(scene.view_settings.exposure),
        "gamma": _round_float(scene.view_settings.gamma),
        "display_device": str(scene.display_settings.display_device),
        "engine": str(scene.render.engine),
    }
    if hasattr(scene, "cycles"):
        lookdev["samples"] = int(scene.cycles.samples)
    world = _extract_world_lookdev()
    if world is not None:
        lookdev["world"] = world
    non_default = (
        lookdev["view_transform"] != _DEFAULT_LOOKDEV["view_transform"]
        or lookdev["look"] not in {_DEFAULT_LOOKDEV["look"], "NONE", "None"}
        or not _nearly_equal(lookdev["exposure"], _DEFAULT_LOOKDEV["exposure"])
        or not _nearly_equal(lookdev["gamma"], _DEFAULT_LOOKDEV["gamma"])
        or lookdev["display_device"] != _DEFAULT_LOOKDEV["display_device"]
        or lookdev.get("engine") not in {None, "CYCLES"}
        or (lookdev.get("samples") not in {None, 4096})
        or world is not None
    )
    stored = _stored_scene_ir() or {}
    if not non_default and not isinstance(stored.get("lookdev"), dict):
        return None
    return lookdev


def _extract_world_lookdev() -> dict[str, Any] | None:
    scene = blinder.context.scene
    if scene is None or scene.world is None:
        return None
    world = scene.world
    out: dict[str, Any] = {}
    if world.node_tree is not None:
        background = next((node for node in world.node_tree.nodes if node.type == "BACKGROUND"), None)
        env = next((node for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT"), None)
        if background is not None:
            color = list(background.inputs["Color"].default_value)
            out["color"] = [_round_float(c) for c in color[:4]]
            out["strength"] = _round_float(background.inputs["Strength"].default_value)
        if env is not None and getattr(env, "image", None) is not None:
            path = getattr(env.image, "filepath", None) or getattr(env.image, "filepath_raw", None)
            if isinstance(path, str) and path:
                out["hdri"] = path
    elif hasattr(world, "color"):
        out["color"] = [_round_float(c) for c in list(world.color)[:3]]
        out["strength"] = 1.0
    return out or None


def _extract_motion_blur() -> dict[str, Any] | None:
    scene = blinder.context.scene
    if scene is None:
        return None
    spec = {
        "use_motion_blur": bool(scene.render.use_motion_blur),
        "shutter": _round_float(scene.render.motion_blur_shutter),
    }
    stored = _stored_scene_ir() or {}
    if (
        spec["use_motion_blur"] == _DEFAULT_MOTION_BLUR["use_motion_blur"]
        and _nearly_equal(spec["shutter"], _DEFAULT_MOTION_BLUR["shutter"])
        and "motion_blur" not in stored
    ):
        return None
    return spec


def _extract_solids() -> dict[str, Any] | None:
    try:
        from .solid import store as solid_store
    except ImportError:
        return None
    sketches = []
    for name in solid_store.sketch_names():
        record = solid_store.get_sketch(name)
        sketches.append({
            "name": record.name,
            "plane": _jsonable(record.plane),
            "recipe": _jsonable(record.recipe),
        })
    bodies = []
    for name in solid_store.names():
        record = solid_store.get(name)
        bodies.append({
            "name": record.name,
            "kind": record.kind,
            "recipe": _jsonable(record.recipe),
            "face_tags": {str(index): tag for index, tag in record.face_tags.items()},
            "datums": _jsonable(record.datums),
            "color": None if record.color is None else list(record.color),
            "layer": record.layer,
        })
    mates = [_jsonable(item) for item in solid_store.mates()]
    if not sketches and not bodies and not mates:
        stored = _stored_scene_ir() or {}
        if isinstance(stored.get("solids"), dict):
            return copy.deepcopy(stored["solids"])
        return None
    return {"sketches": sketches, "bodies": bodies, "mates": mates}


def _extract_scene_metadata(section: str) -> dict[str, Any] | None:
    stored = _stored_scene_ir() or {}
    collected: dict[str, Any] = {}
    if isinstance(stored.get(section), dict):
        collected.update(copy.deepcopy(stored[section]))
    scene = blinder.context.scene
    if scene is None:
        return collected or None
    prop = _METADATA_PROP if section == "metadata" else _SIMULATION_PROP
    raw = scene.get(prop)
    if isinstance(raw, str) and raw:
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict):
            collected.update(loaded)
    elif isinstance(raw, dict):
        collected.update(raw)
    if section == "metadata":
        custom: dict[str, Any] = {}
        for key in scene.keys():
            if key in _INTERNAL_SCENE_PROPS or str(key).startswith("_"):
                continue
            custom[str(key)] = _jsonable(scene.get(key))
        if custom:
            existing = collected.get("custom_properties")
            if isinstance(existing, dict):
                merged = dict(existing)
                merged.update(custom)
                collected["custom_properties"] = merged
            else:
                collected["custom_properties"] = custom
        tags = collected.get("tags")
        if tags is None and isinstance(scene.get("blinder_scene_tags"), (list, tuple)):
            collected["tags"] = list(scene.get("blinder_scene_tags"))
    return collected or None


def _apply_scene_metadata(metadata: Any, simulation: Any) -> None:
    scene = blinder.context.scene
    if scene is None:
        return
    if isinstance(metadata, dict):
        scene[_METADATA_PROP] = json.dumps(metadata)
        custom = metadata.get("custom_properties")
        if isinstance(custom, dict):
            for key, value in custom.items():
                if not isinstance(key, str) or key in _INTERNAL_SCENE_PROPS:
                    continue
                scene[key] = _jsonable(value)
        tags = metadata.get("tags")
        if isinstance(tags, list):
            scene["blinder_scene_tags"] = list(tags)
        for key in ("cloth", "groom", "audio"):
            if key in metadata:
                scene[f"blinder_{key}_ref"] = _jsonable(metadata[key])
    if isinstance(simulation, dict):
        scene[_SIMULATION_PROP] = json.dumps(simulation)
        for key, value in simulation.items():
            if isinstance(key, str) and key not in _INTERNAL_SCENE_PROPS:
                scene[f"blinder_sim_{key}"] = _jsonable(value)


def _solid_warning(name: str, kind: str, message: str) -> dict[str, Any]:
    return {"code": "solid_replay", "name": name, "kind": kind, "message": message}


def _compile_solids(solids: dict[str, Any], *, clear_existing: bool, base_dir: str | None) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    try:
        from . import solid as solid_mod
        from .solid import store as solid_store
    except ImportError as exc:
        return [_solid_warning("", "solids", f"solid kernel unavailable: {exc}")]
    if clear_existing:
        solid_mod.clear()
    for sketch in solids.get("sketches") or []:
        try:
            _replay_sketch(solid_mod, sketch)
        except Exception as exc:
            warnings.append(_solid_warning(str(sketch.get("name", "")), "sketch", str(exc)))
    pending = [body for body in (solids.get("bodies") or []) if isinstance(body, dict)]
    safety = 0
    while pending and safety < max(8, len(pending) * 3):
        safety += 1
        remaining: list[dict[str, Any]] = []
        progressed = False
        for body in pending:
            try:
                if _replay_body(solid_mod, solid_store, body, base_dir=base_dir):
                    progressed = True
                    _restore_body_attrs(solid_store, body)
                else:
                    remaining.append(body)
            except Exception as exc:
                kind = str(body.get("kind") or (body.get("recipe") or {}).get("kind") or "")
                warnings.append(_solid_warning(str(body.get("name", "")), kind, str(exc)))
                progressed = True
        if not progressed:
            for body in remaining:
                kind = str(body.get("kind") or "")
                warnings.append(_solid_warning(str(body.get("name", "")), kind, "recipe dependencies were not ready"))
            remaining = []
        pending = remaining
    for mate in solids.get("mates") or []:
        if not isinstance(mate, dict):
            continue
        try:
            _replay_mate(solid_mod, mate)
        except Exception as exc:
            warnings.append(_solid_warning(str(mate.get("name", "")), str(mate.get("kind", "mate")), str(exc)))
    for body in solids.get("bodies") or []:
        if isinstance(body, dict):
            try:
                _restore_body_attrs(solid_store, body)
            except Exception as exc:
                warnings.append(_solid_warning(str(body.get("name", "")), str(body.get("kind", "")), str(exc)))
    return warnings


def _replay_sketch(solid_mod: Any, sketch: dict[str, Any]) -> None:
    recipe = sketch.get("recipe") if isinstance(sketch.get("recipe"), dict) else {}
    action = str(recipe.get("action") or "create")
    name = sketch["name"]
    plane = sketch.get("plane")
    kwargs: dict[str, Any] = {"name": name}
    if isinstance(plane, dict):
        kwargs["plane"] = plane
        if plane.get("origin_mm") is not None:
            kwargs["origin_mm"] = plane.get("origin_mm")
        if plane.get("normal") is not None:
            kwargs["normal"] = plane.get("normal")
        if plane.get("x_dir") is not None:
            kwargs["x_dir"] = plane.get("x_dir")
    elif isinstance(plane, str):
        kwargs["plane"] = plane
    if action == "offset":
        solid_mod.sketch(
            "offset",
            name=recipe.get("source") or recipe.get("name"),
            distance_mm=recipe.get("distance_mm"),
            join=recipe.get("join", "arc"),
            result_name=name,
        )
        return
    if action == "from_svg":
        solid_mod.sketch(
            "from_svg",
            name=name,
            filepath=recipe.get("filepath"),
            scale=recipe.get("scale"),
            fit_width_mm=recipe.get("fit_width_mm"),
            **{k: kwargs[k] for k in ("plane", "origin_mm", "normal", "x_dir") if k in kwargs},
        )
        return
    profile = recipe.get("profile")
    segments = recipe.get("segments")
    holes = recipe.get("holes")
    if profile is None and segments is None:
        profile = sketch.get("profile")
        segments = sketch.get("segments")
        holes = sketch.get("holes")
    solid_mod.sketch(
        "create",
        profile=profile,
        segments=segments,
        holes=holes,
        **kwargs,
    )


def _recipe_kind(body: dict[str, Any]) -> str:
    recipe = body.get("recipe") if isinstance(body.get("recipe"), dict) else {}
    for key in ("kind", "operation"):
        value = recipe.get(key) or body.get(key)
        if isinstance(value, str) and value:
            return value
    return str(body.get("kind") or "")


def _replay_body(solid_mod: Any, solid_store: Any, body: dict[str, Any], *, base_dir: str | None) -> bool:
    name = body["name"]
    recipe = dict(body.get("recipe") or {})
    kind = _recipe_kind(body)
    if kind in _SOLID_PRIMITIVE_KINDS or kind == "primitive":
        prim = recipe.get("kind") if recipe.get("kind") in _SOLID_PRIMITIVE_KINDS - {"primitive"} else kind
        if prim == "primitive":
            prim = str(recipe.get("primitive") or recipe.get("shape") or "box")
        solid_mod.create(
            name,
            prim,
            size_mm=recipe.get("size_mm"),
            radius_mm=recipe.get("radius_mm"),
            radius2_mm=recipe.get("radius2_mm"),
            height_mm=recipe.get("height_mm"),
            major_radius_mm=recipe.get("major_radius_mm"),
            minor_radius_mm=recipe.get("minor_radius_mm"),
            sides=recipe.get("sides"),
            origin_mm=recipe.get("origin_mm"),
            rotation_deg=recipe.get("rotation_deg"),
            material=recipe.get("material"),
        )
        return True
    if kind in _SOLID_GEAR_KINDS:
        gear_kind = recipe.get("kind") if recipe.get("kind") in _SOLID_GEAR_KINDS - {"gear"} else kind
        if gear_kind == "gear":
            gear_kind = "involute"
        solid_mod.gear(
            gear_kind,
            name=name,
            teeth=recipe.get("teeth"),
            module_mm=recipe.get("module_mm"),
            thickness_mm=recipe.get("thickness_mm"),
            pressure_angle_deg=recipe.get("pressure_angle_deg"),
            bore_radius_mm=recipe.get("bore_radius_mm"),
            spokes=recipe.get("spokes"),
            rim_width_mm=recipe.get("rim_width_mm"),
            hub_radius_mm=recipe.get("hub_radius_mm"),
            backlash_mm=recipe.get("backlash_mm"),
            mate_teeth=recipe.get("mate_teeth"),
            outer_radius_mm=recipe.get("outer_radius_mm"),
            center_to_escape_mm=recipe.get("center_to_escape_mm"),
            length_mm=recipe.get("length_mm"),
            origin_mm=recipe.get("origin_mm"),
            rotation_deg=recipe.get("rotation_deg"),
        )
        return True
    if kind in _SOLID_FASTENER_KINDS:
        fastener_kind = recipe.get("kind") if recipe.get("kind") in _SOLID_FASTENER_KINDS - {"fastener"} else kind
        solid_mod.fastener(
            fastener_kind,
            name=name,
            head_radius_mm=recipe.get("head_radius_mm"),
            head_height_mm=recipe.get("head_height_mm"),
            shank_radius_mm=recipe.get("shank_radius_mm"),
            shank_length_mm=recipe.get("shank_length_mm"),
            slot_width_mm=recipe.get("slot_width_mm"),
            slot_depth_mm=recipe.get("slot_depth_mm"),
            head_chamfer_mm=recipe.get("head_chamfer_mm"),
            head_style=recipe.get("head_style"),
            tip_chamfer_mm=recipe.get("tip_chamfer_mm"),
            outer_radius_mm=recipe.get("outer_radius_mm"),
            bore_radius_mm=recipe.get("bore_radius_mm"),
            inner_radius_mm=recipe.get("inner_radius_mm"),
            height_mm=recipe.get("height_mm"),
            oil_sink_radius_mm=recipe.get("oil_sink_radius_mm"),
            oil_sink_depth_mm=recipe.get("oil_sink_depth_mm"),
            flange_radius_mm=recipe.get("flange_radius_mm"),
            flange_height_mm=recipe.get("flange_height_mm"),
            size=recipe.get("size"),
            length_mm=recipe.get("length_mm"),
            across_flats_mm=recipe.get("across_flats_mm"),
            diameter_mm=recipe.get("diameter_mm"),
            thickness_mm=recipe.get("thickness_mm"),
            inner_diameter_mm=recipe.get("inner_diameter_mm"),
            outer_diameter_mm=recipe.get("outer_diameter_mm"),
            origin_mm=recipe.get("origin_mm"),
            rotation_deg=recipe.get("rotation_deg"),
        )
        return True
    if kind in {"extrude", "revolve", "pocket", "loft", "sweep", "shell"}:
        sketch_name = recipe.get("sketch")
        if kind != "loft" and kind != "shell" and isinstance(sketch_name, str):
            if sketch_name not in solid_store.sketch_names():
                return False
        if kind == "pocket":
            target = recipe.get("target")
            if isinstance(target, str) and target not in solid_store.names():
                return False
        if kind == "shell":
            target = recipe.get("target") or recipe.get("name")
            if isinstance(target, str) and target not in solid_store.names() and target != name:
                return False
        solid_mod.feature(
            kind,
            name=name,
            sketch=recipe.get("sketch"),
            sketches=recipe.get("sketches"),
            target=recipe.get("target"),
            distance_mm=recipe.get("distance_mm"),
            depth_mm=recipe.get("depth_mm"),
            through_all=bool(recipe.get("through_all", False)),
            symmetric=bool(recipe.get("symmetric", False)),
            draft_angle_deg=recipe.get("draft_angle_deg"),
            direction=recipe.get("direction"),
            axis_origin=recipe.get("axis_origin"),
            axis_direction=recipe.get("axis_direction"),
            angle_deg=recipe.get("angle_deg"),
            ruled=bool(recipe.get("ruled", False)),
            solid=bool(recipe.get("solid", True)),
            thickness_mm=recipe.get("thickness_mm"),
            remove_faces=recipe.get("remove_faces"),
        )
        return True
    if kind in _SOLID_BOOLEAN_KINDS:
        operation = recipe.get("operation") or kind
        if operation == "boolean":
            operation = str(recipe.get("kind") or "union")
        base = recipe.get("base") or recipe.get("name")
        tools = recipe.get("tools") or recipe.get("tool")
        if isinstance(base, str) and base not in solid_store.names():
            return False
        tool_names = tools if isinstance(tools, list) else ([tools] if isinstance(tools, str) else [])
        if any(tool not in solid_store.names() for tool in tool_names):
            return False
        kwargs: dict[str, Any] = {
            "name": base,
            "output_name": name,
            "fuzzy_mm": recipe.get("fuzzy_mm"),
            "simplify": bool(recipe.get("simplify", True)),
            "keep_tools": True,
        }
        if len(tool_names) == 1:
            kwargs["tool"] = tool_names[0]
        else:
            kwargs["tools"] = tool_names
        solid_mod.boolean(operation, **kwargs)
        return True
    if kind in _SOLID_FINISH_KINDS:
        operation = recipe.get("operation") or kind
        if operation == "finish":
            operation = "fillet" if recipe.get("radius_mm") is not None else "chamfer"
        source = recipe.get("name") or recipe.get("source") or recipe.get("target") or name
        if source not in solid_store.names():
            if name in solid_store.names():
                source = name
            else:
                return False
        solid_mod.finish(
            operation,
            name=source,
            output_name=name,
            selector=recipe.get("selector", "all"),
            indices=recipe.get("indices"),
            radius_mm=recipe.get("radius_mm"),
            distance_mm=recipe.get("distance_mm"),
            distance1_mm=recipe.get("distance1_mm"),
            distance2_mm=recipe.get("distance2_mm"),
            angle_deg=recipe.get("angle_deg"),
        )
        return True
    if kind in {"step", "import_step"} or recipe.get("filepath"):
        filepath = recipe.get("filepath")
        if not isinstance(filepath, str) or not filepath:
            raise ValueError("STEP recipe is missing filepath")
        solid_mod.import_step(
            _resolve_rel_path(filepath, base_dir),
            name=name,
            split_solids=bool(recipe.get("split_solids", True)),
            auto_tessellate=False,
        )
        return True
    if kind in {"polar", "linear", "pattern"}:
        source = recipe.get("source")
        if isinstance(source, str) and source not in solid_store.names():
            return False
        solid_mod.pattern(
            recipe.get("kind") if recipe.get("kind") in {"polar", "linear"} else kind,
            name=name,
            source=source,
            count=recipe.get("count"),
            fuse=bool(recipe.get("fuse", False)),
        )
        return True
    raise ValueError(f"unsupported solid recipe kind {kind!r}")


def _restore_body_attrs(solid_store: Any, body: dict[str, Any]) -> None:
    name = body.get("name")
    if not isinstance(name, str) or name not in solid_store.names():
        return
    tags = body.get("face_tags") or {}
    if isinstance(tags, dict):
        for key, tag in tags.items():
            if tag is None:
                continue
            solid_store.set_face_tag(name, int(key), str(tag))
    datums = body.get("datums") or {}
    if isinstance(datums, dict):
        for datum_name, datum in datums.items():
            if isinstance(datum_name, str) and isinstance(datum, dict):
                solid_store.set_datum(name, datum_name, datum)
    color = body.get("color")
    if isinstance(color, (list, tuple)) and len(color) == 3:
        solid_store.set_color(name, list(color))
    layer = body.get("layer")
    if isinstance(layer, str) and layer:
        solid_store.set_layer(name, layer)


def _replay_mate(solid_mod: Any, mate: dict[str, Any]) -> None:
    kind = mate.get("kind")
    if not isinstance(kind, str) or not kind:
        raise ValueError("mate record requires kind")
    kwargs = {key: mate[key] for key in _MATE_KWARGS if key in mate}
    solid_mod.mate(kind, **kwargs)


__all__ = [
    "SCENE_IR_VERSION",
    "SCENE_IR_VERSIONS",
    "compile_scene_ir",
    "diff_scene_ir",
    "extract_scene_ir",
    "load_scene_ir",
    "repair_duplicate_runtime_ids",
    "patch_scene_ir",
    "save_scene_ir",
    "validate_scene_ir",
]

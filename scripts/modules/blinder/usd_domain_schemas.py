# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author, override, and inspect OpenUSD domain schemas.

Concrete typed schemas are prim types on ``blinder_create_stage``. Applied
APIs ride on those prims or on an optional ``domain`` object, which any prim
can carry. ``AuthorshipAPI`` and ``HydraPrimAPI`` were added in OpenUSD 26.11
and are not in Blinder's embedded 26.08 schema registry. They are written as
``apiSchemas`` list-ops plus non-custom attributes, which both versions round-trip.
"""

from __future__ import annotations

import math
import re
from typing import Any

_PATH_RE = re.compile(r"^/(?:[A-Za-z_][A-Za-z0-9_]*)(?:/[A-Za-z_][A-Za-z0-9_]*)*$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOKEN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_RI_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*(?::[A-Za-z_][A-Za-z0-9_.]*)*$")

_NUM = {"type": "number"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
_STR = {"type": "string", "minLength": 1}
_VEC3 = {"type": "array", "minItems": 3, "maxItems": 3, "items": _NUM}
_QUAT = {"type": "array", "minItems": 4, "maxItems": 4, "items": _NUM}
_INT2 = {"type": "array", "minItems": 2, "maxItems": 2, "items": _INT}
_PATHS = {"type": "array", "minItems": 1, "items": _STR}
_FLOATS = {"type": "array", "minItems": 1, "items": _NUM}
_POINTS = {"type": "array", "minItems": 1, "items": _VEC3}
_QUATS = {"type": "array", "minItems": 1, "items": _QUAT}

_AXES = ("X", "Y", "Z")
_APPROX = (
    "none",
    "convexDecomposition",
    "convexHull",
    "boundingSphere",
    "boundingCube",
    "meshSimplification",
)
_DRIVE_TYPES = ("force", "acceleration")
_DRIVE_NAMES = ("angular", "linear", "rotX", "rotY", "rotZ", "transX", "transY", "transZ", "distance")
_KERNELS = {
    "gaussianSurflet": "ParticleFieldKernelGaussianSurfletAPI",
    "constantSurflet": "ParticleFieldKernelConstantSurfletAPI",
    "gaussianEllipsoid": "ParticleFieldKernelGaussianEllipsoidAPI",
}
_ASPECTS = (
    "expandAperture",
    "cropAperture",
    "adjustApertureWidth",
    "adjustApertureHeight",
    "adjustPixelAspectRatio",
)
_PURPOSES = ("default", "render", "proxy", "guide")
_PRODUCT_TYPES = ("raster", "deepRaster")
_SOURCE_TYPES = ("raw", "primvar", "lpe", "intrinsic")
_AURAL = ("spatial", "nonSpatial")
_PLAYBACK = (
    "onceFromStart",
    "onceFromStartToEnd",
    "loopFromStart",
    "loopFromStartToEnd",
    "loopFromStage",
)
_LOD_MODES = ("inherited", "noOverride", "indexedLOD", "noLOD", "allLOD")
_PROJECTIONS = ("projectedExtent", "projectedSphere")
_EXPANSION = ("open", "closed", "minimized")
_PRIORITY = ("low", "standard", "high")
_DEGRADATION = ("hard", "soft", "enhancement")
_SPLINE_BASIS = ("linear", "bspline", "catmullRom")
_RI_TYPES = ("int", "float", "string", "token")

_TYPED = (
    "PhysicsScene",
    "PhysicsCollisionGroup",
    "PhysicsJoint",
    "PhysicsFixedJoint",
    "PhysicsRevoluteJoint",
    "PhysicsPrismaticJoint",
    "PhysicsSphericalJoint",
    "PhysicsDistanceJoint",
    "ParticleField",
    "ParticleField3DGaussianSplat",
    "RenderSettings",
    "RenderProduct",
    "RenderVar",
    "RenderPass",
    "SpatialAudio",
    "Backdrop",
    "LODDistanceHeuristic",
    "LODScreenSizeHeuristic",
    "GenerativeProcedural",
    "DomainMaterial",
)
_JOINTS = (
    "PhysicsJoint",
    "PhysicsFixedJoint",
    "PhysicsRevoluteJoint",
    "PhysicsPrismaticJoint",
    "PhysicsSphericalJoint",
    "PhysicsDistanceJoint",
)
_API_FAMILIES = {
    "PhysicsArticulationRootAPI",
    "PhysicsDriveAPI",
    "PhysicsFilteredPairsAPI",
    "PhysicsLimitAPI",
    "PhysicsMassAPI",
    "PhysicsMaterialAPI",
    "PhysicsMeshCollisionAPI",
    "PhysicsRigidBodyAPI",
    "ParticleFieldKernelBaseAPI",
    "ParticleFieldKernelConstantSurfletAPI",
    "ParticleFieldKernelGaussianEllipsoidAPI",
    "ParticleFieldKernelGaussianSurfletAPI",
    "ParticleFieldOpacityAttributeAPI",
    "ParticleFieldOrientationAttributeAPI",
    "ParticleFieldPositionAttributeAPI",
    "ParticleFieldPositionBaseAPI",
    "ParticleFieldRadianceBaseAPI",
    "ParticleFieldScaleAttributeAPI",
    "ParticleFieldSphericalHarmonicsAttributeAPI",
    "AssetPreviewsAPI",
    "AuthorshipAPI",
    "AccessibilityAPI",
    "NodeGraphNodeAPI",
    "SceneGraphPrimAPI",
    "LODOverrideAPI",
    "LODRootAPI",
    "HydraGenerativeProceduralAPI",
    "HydraPrimAPI",
    "HydraRenderPassAPI",
    "RiMaterialAPI",
    "RiSplineAPI",
    "StatementsAPI",
    "SemanticsLabelsAPI",
    "ClaimsAPI",
}
COVERED = (
    "PhysicsArticulationRootAPI",
    "PhysicsCollisionGroup",
    "PhysicsDistanceJoint",
    "PhysicsDriveAPI",
    "PhysicsFilteredPairsAPI",
    "PhysicsFixedJoint",
    "PhysicsJoint",
    "PhysicsLimitAPI",
    "PhysicsMassAPI",
    "PhysicsMaterialAPI",
    "PhysicsMeshCollisionAPI",
    "PhysicsPrismaticJoint",
    "PhysicsRevoluteJoint",
    "PhysicsRigidBodyAPI",
    "PhysicsScene",
    "PhysicsSphericalJoint",
    "ParticleField",
    "ParticleField3DGaussianSplat",
    "ParticleFieldKernelBaseAPI",
    "ParticleFieldKernelConstantSurfletAPI",
    "ParticleFieldKernelGaussianEllipsoidAPI",
    "ParticleFieldKernelGaussianSurfletAPI",
    "ParticleFieldOpacityAttributeAPI",
    "ParticleFieldOrientationAttributeAPI",
    "ParticleFieldPositionAttributeAPI",
    "ParticleFieldPositionBaseAPI",
    "ParticleFieldRadianceBaseAPI",
    "ParticleFieldScaleAttributeAPI",
    "ParticleFieldSphericalHarmonicsAttributeAPI",
    "RenderPass",
    "RenderProduct",
    "RenderSettings",
    "RenderSettingsBase",
    "RenderVar",
    "AssetPreviewsAPI",
    "AuthorshipAPI",
    "SpatialAudio",
    "AccessibilityAPI",
    "Backdrop",
    "NodeGraphNodeAPI",
    "SceneGraphPrimAPI",
    "LODDistanceHeuristic",
    "LODHeuristic",
    "LODOverrideAPI",
    "LODRootAPI",
    "LODScreenSizeHeuristic",
    "GenerativeProcedural",
    "HydraGenerativeProceduralAPI",
    "HydraPrimAPI",
    "HydraRenderPassAPI",
    "RiMaterialAPI",
    "RiSplineAPI",
    "StatementsAPI",
    "SemanticsLabelsAPI",
    "ClaimsAPI",
)

PRIM_TYPES = _TYPED


def _enum(values: tuple[str, ...]) -> dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def _obj(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
    }
    if required:
        schema["required"] = list(required)
    return schema


_DRIVE = _obj(
    {
        "instance": _enum(_DRIVE_NAMES),
        "type": _enum(_DRIVE_TYPES),
        "stiffness": _NUM,
        "damping": _NUM,
        "max_force": _NUM,
        "target_position": _NUM,
        "target_velocity": _NUM,
    },
    ("instance",),
)
_LIMIT = _obj({"instance": _enum(_DRIVE_NAMES), "low": _NUM, "high": _NUM}, ("instance", "low", "high"))
_JOINT_FIELDS = {
    "body0": _STR,
    "body1": _STR,
    "local_pos0": _VEC3,
    "local_pos1": _VEC3,
    "local_rot0": _QUAT,
    "local_rot1": _QUAT,
    "collision_enabled": _BOOL,
    "joint_enabled": _BOOL,
    "break_force": _NUM,
    "break_torque": _NUM,
    "exclude_from_articulation": _BOOL,
    "drives": {"type": "array", "minItems": 1, "items": _DRIVE},
    "limits": {"type": "array", "minItems": 1, "items": _LIMIT},
}
_EXTENT = {"type": "array", "minItems": 2, "maxItems": 2, "items": _VEC3}
_PARTICLE_FIELDS = {
    "extent": _EXTENT,
    "positions": _POINTS,
    "orientations": _QUATS,
    "scales": _POINTS,
    "opacities": _FLOATS,
    "sh_degree": {"type": "integer", "minimum": 0, "maximum": 3},
    "sh_coefficients": _POINTS,
}


def _joint_extra(kind: str) -> dict[str, Any]:
    fields = dict(_JOINT_FIELDS)
    if kind in ("PhysicsRevoluteJoint", "PhysicsPrismaticJoint", "PhysicsSphericalJoint"):
        fields["axis"] = _enum(_AXES)
    if kind in ("PhysicsRevoluteJoint", "PhysicsPrismaticJoint"):
        fields["lower_limit"] = _NUM
        fields["upper_limit"] = _NUM
    if kind == "PhysicsSphericalJoint":
        fields["cone_angle0_limit"] = _NUM
        fields["cone_angle1_limit"] = _NUM
    if kind == "PhysicsDistanceJoint":
        fields["min_distance"] = _NUM
        fields["max_distance"] = _NUM
    return fields


TYPE_EXTRA: dict[str, dict[str, Any]] = {
    "PhysicsScene": {
        "gravity_direction": _VEC3,
        "gravity_magnitude": _NUM,
        "kilograms_per_unit": {"type": "number", "exclusiveMinimum": 0},
    },
    "PhysicsCollisionGroup": {
        "includes": _PATHS,
        "filtered_groups": _PATHS,
        "merge_group": _STR,
        "invert_filtered_groups": _BOOL,
    },
    **{kind: _joint_extra(kind) for kind in _JOINTS},
    "ParticleField": {**_PARTICLE_FIELDS, "kernels": {"type": "array", "minItems": 1, "items": _enum(tuple(_KERNELS))}},
    "ParticleField3DGaussianSplat": {
        **_PARTICLE_FIELDS,
        "projection_mode": _enum(("perspective", "tangential")),
        "sorting_mode": _enum(("zDepth", "cameraDistance", "rayHitDistance")),
    },
    "RenderSettings": {
        "resolution": _INT2,
        "camera": _STR,
        "products": _PATHS,
        "pixel_aspect_ratio": {"type": "number", "exclusiveMinimum": 0},
        "aspect_ratio_conform_policy": _enum(_ASPECTS),
        "included_purposes": {"type": "array", "minItems": 1, "items": _enum(_PURPOSES)},
        "rendering_color_space": _STR,
    },
    "RenderProduct": {
        "product_name": _STR,
        "product_type": _enum(_PRODUCT_TYPES),
        "camera": _STR,
        "ordered_vars": _PATHS,
        "resolution": _INT2,
        "pixel_aspect_ratio": {"type": "number", "exclusiveMinimum": 0},
    },
    "RenderVar": {
        "source_name": _STR,
        "source_type": _enum(_SOURCE_TYPES),
        "data_type": _STR,
    },
    "RenderPass": {
        "pass_type": _STR,
        "render_source": _STR,
        "input_passes": _PATHS,
        "file_name": _STR,
        "command": {"type": "array", "minItems": 1, "items": _STR},
        "hydra_renderer": _STR,
    },
    "SpatialAudio": {
        "file_path": _STR,
        "gain": {"type": "number", "minimum": 0},
        "aural_mode": _enum(_AURAL),
        "playback_mode": _enum(_PLAYBACK),
        "media_offset": _NUM,
        "start_time": _NUM,
        "end_time": _NUM,
    },
    "Backdrop": {"description": _STR},
    "LODDistanceHeuristic": {
        "thresholds": _FLOATS,
        "blend_thresholds": _FLOATS,
        "center": _VEC3,
        "lod_domain": _STR,
    },
    "LODScreenSizeHeuristic": {
        "thresholds": _FLOATS,
        "blend_thresholds": _FLOATS,
        "extent": _EXTENT,
        "projection_method": _enum(_PROJECTIONS),
        "lod_domain": _STR,
    },
    "GenerativeProcedural": {
        "procedural_type": _STR,
        "procedural_system": _STR,
        "extent": _EXTENT,
        "expand_instances": _BOOL,
    },
    "DomainMaterial": {},
}
REQUIRED = {
    "PhysicsScene": ("gravity_direction", "gravity_magnitude"),
    "PhysicsCollisionGroup": ("includes",),
    **{kind: ("body0", "body1") for kind in _JOINTS},
    "ParticleField": ("extent",),
    "ParticleField3DGaussianSplat": (
        "positions",
        "orientations",
        "scales",
        "opacities",
        "sh_degree",
        "sh_coefficients",
        "extent",
    ),
    "RenderSettings": ("resolution", "camera", "products"),
    "RenderProduct": ("product_name", "camera", "ordered_vars"),
    "RenderVar": ("source_name",),
    "RenderPass": ("pass_type", "render_source"),
    "SpatialAudio": ("file_path",),
    "Backdrop": ("description",),
    "LODDistanceHeuristic": ("thresholds",),
    "LODScreenSizeHeuristic": ("thresholds", "extent"),
    "GenerativeProcedural": ("procedural_type", "extent"),
    "DomainMaterial": (),
}
COMMON_PROPERTIES = {
    "domain": {
        "type": "object",
        "additionalProperties": False,
        "description": (
            "Applied domain APIs. Keys: rigid_body, mass, articulation_root, filtered_pairs, "
            "collision, mesh_collision, physics_material, asset_previews, claims, authorship, "
            "scene_graph, accessibility, semantics, node_graph, lod_root, lod_override, "
            "ri_material, ri_spline, ri_statements, hydra_prim."
        ),
        "properties": {
            "rigid_body": {"type": "object"},
            "mass": {"type": "object"},
            "articulation_root": _BOOL,
            "filtered_pairs": _PATHS,
            "collision": {"type": "object"},
            "mesh_collision": {"type": "object"},
            "physics_material": {"type": "object"},
            "asset_previews": {"type": "object"},
            "claims": {"type": "object"},
            "authorship": {"type": "object"},
            "scene_graph": {"type": "object"},
            "accessibility": {"type": "object"},
            "semantics": {"type": "object"},
            "node_graph": {"type": "object"},
            "lod_root": {"type": "object"},
            "lod_override": {"type": "object"},
            "ri_material": {"type": "object"},
            "ri_spline": {"type": "object"},
            "ri_statements": {"type": "object"},
            "hydra_prim": {"type": "object"},
        },
    }
}


def _fail(message: str) -> None:
    raise ValueError(message)


def _num(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail(f"{label} must be a finite number")
    return float(value)


def _int(value: Any, label: str, low: int | None = None, high: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{label} must be an integer")
    if low is not None and value < low:
        _fail(f"{label} must be >= {low}")
    if high is not None and value > high:
        _fail(f"{label} must be <= {high}")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(ch) < 32 or ch in "@" for ch in value):
        _fail(f"{label} must be a non-empty string without '@'")
    return value


def _ident(value: Any, label: str) -> str:
    text = _text(value, label)
    if not _IDENT_RE.match(text):
        _fail(f"{label} must be a USD identifier")
    return text


def _token(value: Any, label: str) -> str:
    text = _text(value, label)
    if not _TOKEN_RE.match(text):
        _fail(f"{label} must be a USD token")
    return text


def _ri_name(value: Any, label: str) -> str:
    text = _text(value, label)
    if not _RI_NAME_RE.match(text):
        _fail(f"{label} must be a USD token")
    return text


def _choice(value: Any, allowed: tuple[str, ...], label: str) -> str:
    if value not in allowed:
        _fail(f"{label} must be one of {list(allowed)}")
    return str(value)


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        _fail(f"{label} must be a boolean")
    return value


def _vec(value: Any, width: int, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != width:
        _fail(f"{label} must be {width} numbers")
    return [_num(item, label) for item in value]


def _path(value: Any, label: str) -> str:
    text = _text(value, label)
    if not _PATH_RE.match(text):
        _fail(f"{label} must be an absolute prim path")
    return text


def _paths(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        _fail(f"{label} must be a non-empty list of prim paths")
    return [_path(item, label) for item in value]


def _floats(value: Any, label: str, *, ascending: bool = False) -> list[float]:
    if not isinstance(value, list) or not value:
        _fail(f"{label} must be a non-empty list of numbers")
    numbers = [_num(item, label) for item in value]
    if ascending and any(numbers[index] >= numbers[index + 1] for index in range(len(numbers) - 1)):
        _fail(f"{label} must be strictly increasing")
    return numbers


def _points(value: Any, label: str) -> list[list[float]]:
    if not isinstance(value, list) or not value:
        _fail(f"{label} must be a non-empty list of points")
    return [_vec(item, 3, label) for item in value]


def _quats(value: Any, label: str) -> list[list[float]]:
    if not isinstance(value, list) or not value:
        _fail(f"{label} must be a non-empty list of quaternions")
    return [_vec(item, 4, label) for item in value]


def _extent(value: Any, label: str) -> list[list[float]]:
    if not isinstance(value, list) or len(value) != 2:
        _fail(f"{label} must be two points")
    box = [_vec(corner, 3, label) for corner in value]
    if any(box[0][index] > box[1][index] for index in range(3)):
        _fail(f"{label} min must be <= max")
    return box


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{label} must be an object")
    return value


def _reject(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        _fail(f"unknown {label} field {unknown[0]!r}")


def _optional(data: dict[str, Any], key: str, convert: Any) -> Any:
    if key not in data:
        return None
    return convert(data[key], key)


def payload(kind: str, prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    """Normalize a concrete domain prim. ``times`` is unused; samples stay on attributes."""
    del times
    if kind == "PhysicsScene":
        return {
            "gravity_direction": _vec(prim["gravity_direction"], 3, "gravity_direction"),
            "gravity_magnitude": _num(prim["gravity_magnitude"], "gravity_magnitude"),
            "kilograms_per_unit": _num(prim["kilograms_per_unit"], "kilograms_per_unit")
            if "kilograms_per_unit" in prim
            else 1.0,
        }
    if kind == "PhysicsCollisionGroup":
        return {
            "includes": _paths(prim["includes"], "includes"),
            "filtered_groups": _paths(prim["filtered_groups"], "filtered_groups") if "filtered_groups" in prim else [],
            "merge_group": _text(prim["merge_group"], "merge_group") if "merge_group" in prim else None,
            "invert_filtered_groups": _bool(prim["invert_filtered_groups"], "invert_filtered_groups")
            if "invert_filtered_groups" in prim
            else False,
        }
    if kind in _JOINTS:
        return _joint_payload(kind, prim)
    if kind in ("ParticleField", "ParticleField3DGaussianSplat"):
        return _particle_payload(kind, prim)
    if kind == "RenderSettings":
        return _render_settings_payload(prim)
    if kind == "RenderProduct":
        return _render_product_payload(prim)
    if kind == "RenderVar":
        return {
            "source_name": _text(prim["source_name"], "source_name"),
            "source_type": _choice(prim.get("source_type", "raw"), _SOURCE_TYPES, "source_type"),
            "data_type": _token(prim.get("data_type", "color3f"), "data_type"),
        }
    if kind == "RenderPass":
        return _render_pass_payload(prim)
    if kind == "SpatialAudio":
        return _audio_payload(prim)
    if kind == "Backdrop":
        return {"description": _text(prim["description"], "description")}
    if kind in ("LODDistanceHeuristic", "LODScreenSizeHeuristic"):
        return _lod_payload(kind, prim)
    if kind == "GenerativeProcedural":
        expand = prim.get("expand_instances", False)
        return {
            "procedural_type": _token(prim["procedural_type"], "procedural_type"),
            "procedural_system": _token(prim.get("procedural_system", "hydraGenerativeProcedural"), "procedural_system"),
            "extent": _extent(prim["extent"], "extent"),
            "expand_instances": _bool(expand, "expand_instances"),
        }
    if kind == "DomainMaterial":
        return {}
    _fail(f"unsupported domain prim {kind}")
    return {}


def _joint_payload(kind: str, prim: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "body0": _path(prim["body0"], "body0"),
        "body1": _path(prim["body1"], "body1"),
        "local_pos0": _vec(prim.get("local_pos0", [0, 0, 0]), 3, "local_pos0"),
        "local_pos1": _vec(prim.get("local_pos1", [1, 0, 0]), 3, "local_pos1"),
        "local_rot0": _vec(prim.get("local_rot0", [1, 0, 0, 0]), 4, "local_rot0"),
        "local_rot1": _vec(prim.get("local_rot1", [1, 0, 0, 0]), 4, "local_rot1"),
        "collision_enabled": _bool(prim.get("collision_enabled", False), "collision_enabled"),
        "joint_enabled": _bool(prim.get("joint_enabled", True), "joint_enabled"),
        "break_force": _positive(prim.get("break_force", 1.0e6), "break_force"),
        "break_torque": _positive(prim.get("break_torque", 1.0e6), "break_torque"),
        "exclude_from_articulation": _bool(prim.get("exclude_from_articulation", False), "exclude_from_articulation"),
        "drives": _drives(prim.get("drives")),
        "limits": _limits(prim.get("limits")),
    }
    if data["body0"] == data["body1"]:
        _fail("joint body0 and body1 must differ")
    if kind in ("PhysicsRevoluteJoint", "PhysicsPrismaticJoint", "PhysicsSphericalJoint"):
        data["axis"] = _choice(prim.get("axis", "X"), _AXES, "axis")
    if kind in ("PhysicsRevoluteJoint", "PhysicsPrismaticJoint"):
        low = _num(prim["lower_limit"], "lower_limit") if "lower_limit" in prim else None
        high = _num(prim["upper_limit"], "upper_limit") if "upper_limit" in prim else None
        if low is not None and high is not None and low > high:
            _fail("lower_limit must be <= upper_limit")
        data["lower_limit"] = low
        data["upper_limit"] = high
    if kind == "PhysicsSphericalJoint":
        data["cone_angle0_limit"] = _angle(prim.get("cone_angle0_limit"), "cone_angle0_limit")
        data["cone_angle1_limit"] = _angle(prim.get("cone_angle1_limit"), "cone_angle1_limit")
    if kind == "PhysicsDistanceJoint":
        low = _distance(prim.get("min_distance"), "min_distance")
        high = _distance(prim.get("max_distance"), "max_distance")
        if low is not None and high is not None and low >= 0 and high >= 0 and low > high:
            _fail("min_distance must be <= max_distance")
        data["min_distance"] = low
        data["max_distance"] = high
    return data


def _positive(value: Any, label: str) -> float:
    number = _num(value, label)
    if number <= 0:
        _fail(f"{label} must be > 0")
    return number


def _angle(value: Any, label: str) -> float | None:
    if value is None:
        return None
    number = _num(value, label)
    if number < -1:
        _fail(f"{label} must be -1 or >= 0")
    return number


def _distance(value: Any, label: str) -> float | None:
    if value is None:
        return None
    number = _num(value, label)
    if number < -1:
        _fail(f"{label} must be -1 or >= 0")
    return number


def _drives(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not value:
        _fail("drives must be a non-empty list")
    drives = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        label = f"drives[{index}]"
        data = _object(item, label)
        _reject(data, {"instance", "type", "stiffness", "damping", "max_force", "target_position", "target_velocity"}, label)
        instance = _choice(data.get("instance"), _DRIVE_NAMES, f"{label}.instance")
        if instance in seen:
            _fail(f"duplicate drive {instance}")
        seen.add(instance)
        drives.append(
            {
                "instance": instance,
                "type": _choice(data.get("type", "force"), _DRIVE_TYPES, f"{label}.type"),
                "stiffness": _num(data.get("stiffness", 0), f"{label}.stiffness"),
                "damping": _num(data.get("damping", 0), f"{label}.damping"),
                "max_force": _positive(data.get("max_force", 1.0e6), f"{label}.max_force")
                if "max_force" in data
                else 1.0e6,
                "target_position": _num(data.get("target_position", 0), f"{label}.target_position"),
                "target_velocity": _num(data.get("target_velocity", 0), f"{label}.target_velocity"),
            }
        )
    return drives


def _limits(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not value:
        _fail("limits must be a non-empty list")
    limits = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        label = f"limits[{index}]"
        data = _object(item, label)
        _reject(data, {"instance", "low", "high"}, label)
        instance = _choice(data.get("instance"), _DRIVE_NAMES, f"{label}.instance")
        if instance in seen:
            _fail(f"duplicate limit {instance}")
        seen.add(instance)
        low = _num(data.get("low"), f"{label}.low")
        high = _num(data.get("high"), f"{label}.high")
        if low > high:
            _fail(f"{label} low must be <= high")
        limits.append({"instance": instance, "low": low, "high": high})
    return limits


def _same_count(count: int | None, values: list[Any] | None, label: str) -> int | None:
    if values is None:
        return count
    if count is None:
        return len(values)
    if len(values) != count:
        _fail(f"{label} has {len(values)} values, expected {count}")
    return count


def _particle_payload(kind: str, prim: dict[str, Any]) -> dict[str, Any]:
    positions = _points(prim["positions"], "positions") if "positions" in prim else None
    orientations = _quats(prim["orientations"], "orientations") if "orientations" in prim else None
    scales = _points(prim["scales"], "scales") if "scales" in prim else None
    opacities = _floats(prim["opacities"], "opacities") if "opacities" in prim else None
    count = None
    for label, values in (
        ("positions", positions),
        ("orientations", orientations),
        ("scales", scales),
        ("opacities", opacities),
    ):
        count = _same_count(count, values, label)
    degree = _int(prim["sh_degree"], "sh_degree", 0, 3) if "sh_degree" in prim else None
    coefficients = _points(prim["sh_coefficients"], "sh_coefficients") if "sh_coefficients" in prim else None
    if degree is not None and count is not None and coefficients is not None:
        expected = count * (degree + 1) * (degree + 1)
        if len(coefficients) != expected:
            _fail(f"sh_coefficients has {len(coefficients)} values, expected {expected}")
    elif coefficients is not None and degree is None:
        _fail("sh_coefficients require sh_degree")
    kernels = []
    if "kernels" in prim:
        if kind != "ParticleField":
            _fail("kernels belong on ParticleField")
        raw = prim["kernels"]
        if not isinstance(raw, list) or not raw:
            _fail("kernels must be a non-empty list")
        seen: set[str] = set()
        for name in raw:
            kernel = _choice(name, tuple(_KERNELS), "kernel")
            if kernel in seen:
                _fail(f"duplicate kernel {kernel}")
            seen.add(kernel)
            kernels.append(kernel)
    data = {
        "extent": _extent(prim["extent"], "extent"),
        "positions": positions,
        "orientations": orientations,
        "scales": scales,
        "opacities": opacities,
        "sh_degree": degree,
        "sh_coefficients": coefficients,
        "kernels": kernels,
    }
    if kind == "ParticleField3DGaussianSplat":
        data["projection_mode"] = _choice(prim.get("projection_mode", "perspective"), ("perspective", "tangential"), "projection_mode")
        data["sorting_mode"] = _choice(
            prim.get("sorting_mode", "zDepth"), ("zDepth", "cameraDistance", "rayHitDistance"), "sorting_mode"
        )
    return data


def _render_settings_payload(prim: dict[str, Any]) -> dict[str, Any]:
    resolution = prim["resolution"]
    if not isinstance(resolution, list) or len(resolution) != 2:
        _fail("resolution must be two integers")
    width = _int(resolution[0], "resolution", 1, None)
    height = _int(resolution[1], "resolution", 1, None)
    purposes = prim.get("included_purposes", ["default", "render"])
    if not isinstance(purposes, list) or not purposes:
        _fail("included_purposes must be a non-empty list")
    return {
        "resolution": [width, height],
        "camera": _path(prim["camera"], "camera"),
        "products": _paths(prim["products"], "products"),
        "pixel_aspect_ratio": _positive(prim.get("pixel_aspect_ratio", 1), "pixel_aspect_ratio"),
        "aspect_ratio_conform_policy": _choice(
            prim.get("aspect_ratio_conform_policy", "expandAperture"), _ASPECTS, "aspect_ratio_conform_policy"
        ),
        "included_purposes": [_choice(item, _PURPOSES, "included_purposes") for item in purposes],
        "rendering_color_space": _token(prim["rendering_color_space"], "rendering_color_space")
        if "rendering_color_space" in prim
        else None,
    }


def _render_product_payload(prim: dict[str, Any]) -> dict[str, Any]:
    resolution = None
    if "resolution" in prim:
        raw = prim["resolution"]
        if not isinstance(raw, list) or len(raw) != 2:
            _fail("resolution must be two integers")
        resolution = [_int(raw[0], "resolution", 1, None), _int(raw[1], "resolution", 1, None)]
    return {
        "product_name": _token(prim["product_name"], "product_name"),
        "product_type": _choice(prim.get("product_type", "raster"), _PRODUCT_TYPES, "product_type"),
        "camera": _path(prim["camera"], "camera"),
        "ordered_vars": _paths(prim["ordered_vars"], "ordered_vars"),
        "resolution": resolution,
        "pixel_aspect_ratio": _positive(prim["pixel_aspect_ratio"], "pixel_aspect_ratio")
        if "pixel_aspect_ratio" in prim
        else None,
    }


def _render_pass_payload(prim: dict[str, Any]) -> dict[str, Any]:
    command = None
    if "command" in prim:
        raw = prim["command"]
        if not isinstance(raw, list) or not raw:
            _fail("command must be a non-empty list of strings")
        command = [_text(item, "command") for item in raw]
    return {
        "pass_type": _token(prim["pass_type"], "pass_type"),
        "render_source": _path(prim["render_source"], "render_source"),
        "input_passes": _paths(prim["input_passes"], "input_passes") if "input_passes" in prim else [],
        "file_name": _text(prim["file_name"], "file_name") if "file_name" in prim else None,
        "command": command,
        "hydra_renderer": _token(prim["hydra_renderer"], "hydra_renderer") if "hydra_renderer" in prim else None,
    }


def _audio_payload(prim: dict[str, Any]) -> dict[str, Any]:
    start = _num(prim["start_time"], "start_time") if "start_time" in prim else None
    end = _num(prim["end_time"], "end_time") if "end_time" in prim else None
    if start is not None and end is not None and end < start:
        _fail("end_time must be >= start_time")
    gain = _num(prim["gain"], "gain") if "gain" in prim else None
    if gain is not None and gain < 0:
        _fail("gain must be >= 0")
    return {
        "file_path": _text(prim["file_path"], "file_path"),
        "gain": gain,
        "aural_mode": _choice(prim["aural_mode"], _AURAL, "aural_mode") if "aural_mode" in prim else None,
        "playback_mode": _choice(prim["playback_mode"], _PLAYBACK, "playback_mode") if "playback_mode" in prim else None,
        "media_offset": _num(prim["media_offset"], "media_offset") if "media_offset" in prim else None,
        "start_time": start,
        "end_time": end,
    }


def _lod_payload(kind: str, prim: dict[str, Any]) -> dict[str, Any]:
    thresholds = _floats(prim["thresholds"], "thresholds", ascending=True)
    blend = _floats(prim["blend_thresholds"], "blend_thresholds", ascending=True) if "blend_thresholds" in prim else None
    if blend is not None and len(blend) != len(thresholds):
        _fail("blend_thresholds must match thresholds")
    data: dict[str, Any] = {
        "thresholds": thresholds,
        "blend_thresholds": blend,
        "lod_domain": _token(prim.get("lod_domain", "imaging"), "lod_domain"),
    }
    if kind == "LODDistanceHeuristic":
        data["center"] = _vec(prim.get("center", [0, 0, 0]), 3, "center")
    else:
        data["extent"] = _extent(prim["extent"], "extent")
        data["projection_method"] = _choice(
            prim.get("projection_method", "projectedSphere"), _PROJECTIONS, "projection_method"
        )
    return data


def parse_domain(value: Any) -> dict[str, Any] | None:
    """Validate an optional applied-API block. Absent means no applied APIs."""
    if value is None:
        return None
    data = _object(value, "domain")
    if not data:
        _fail("domain must contain at least one API")
    _reject(
        data,
        {
            "rigid_body",
            "mass",
            "articulation_root",
            "filtered_pairs",
            "collision",
            "mesh_collision",
            "physics_material",
            "asset_previews",
            "claims",
            "authorship",
            "scene_graph",
            "accessibility",
            "semantics",
            "node_graph",
            "lod_root",
            "lod_override",
            "ri_material",
            "ri_spline",
            "ri_statements",
            "hydra_prim",
        },
        "domain",
    )
    parsed: dict[str, Any] = {}
    if "rigid_body" in data:
        parsed["rigid_body"] = _rigid_body(data["rigid_body"])
    if "mass" in data:
        parsed["mass"] = _mass(data["mass"])
    if "articulation_root" in data:
        if data["articulation_root"] is not True:
            _fail("articulation_root must be true")
        parsed["articulation_root"] = True
    if "filtered_pairs" in data:
        parsed["filtered_pairs"] = _paths(data["filtered_pairs"], "filtered_pairs")
    if "collision" in data:
        parsed["collision"] = _collision(data["collision"])
    if "mesh_collision" in data:
        parsed["mesh_collision"] = _mesh_collision(data["mesh_collision"])
    if "physics_material" in data:
        parsed["physics_material"] = _physics_material(data["physics_material"])
    if "asset_previews" in data:
        parsed["asset_previews"] = _previews(data["asset_previews"])
    if "claims" in data:
        parsed["claims"] = _claims(data["claims"])
    if "authorship" in data:
        parsed["authorship"] = _authorship(data["authorship"])
    if "scene_graph" in data:
        parsed["scene_graph"] = _scene_graph(data["scene_graph"])
    if "accessibility" in data:
        parsed["accessibility"] = _accessibility(data["accessibility"])
    if "semantics" in data:
        parsed["semantics"] = _semantics(data["semantics"])
    if "node_graph" in data:
        parsed["node_graph"] = _node_graph(data["node_graph"])
    if "lod_root" in data:
        parsed["lod_root"] = _lod_root(data["lod_root"])
    if "lod_override" in data:
        parsed["lod_override"] = _lod_override(data["lod_override"])
    if "ri_material" in data:
        parsed["ri_material"] = _ri_material(data["ri_material"])
    if "ri_spline" in data:
        parsed["ri_spline"] = _ri_spline(data["ri_spline"])
    if "ri_statements" in data:
        parsed["ri_statements"] = _ri_statements(data["ri_statements"])
    if "hydra_prim" in data:
        parsed["hydra_prim"] = _hydra_prim(data["hydra_prim"])
    return parsed


def _rigid_body(value: Any) -> dict[str, Any]:
    data = _object(value, "rigid_body")
    _reject(data, {"enabled", "kinematic", "velocity", "angular_velocity", "simulation_owner"}, "rigid_body")
    return {
        "enabled": _bool(data.get("enabled", True), "rigid_body.enabled"),
        "kinematic": _bool(data.get("kinematic", False), "rigid_body.kinematic"),
        "velocity": _vec(data.get("velocity", [0, 0, 0]), 3, "rigid_body.velocity"),
        "angular_velocity": _vec(data.get("angular_velocity", [0, 0, 0]), 3, "rigid_body.angular_velocity"),
        "simulation_owner": _path(data["simulation_owner"], "rigid_body.simulation_owner")
        if "simulation_owner" in data
        else None,
    }


def _mass(value: Any) -> dict[str, Any]:
    data = _object(value, "mass")
    _reject(data, {"mass", "density", "center_of_mass", "diagonal_inertia", "principal_axes"}, "mass")
    if "mass" not in data:
        _fail("mass requires mass")
    mass = _num(data["mass"], "mass.mass")
    density = _num(data.get("density", 0), "mass.density")
    if mass < 0 or density < 0:
        _fail("mass and density must be >= 0")
    return {
        "mass": mass,
        "density": density,
        "center_of_mass": _vec(data.get("center_of_mass", [0, 0, 0]), 3, "mass.center_of_mass"),
        "diagonal_inertia": _vec(data.get("diagonal_inertia", [0, 0, 0]), 3, "mass.diagonal_inertia"),
        "principal_axes": _vec(data.get("principal_axes", [1, 0, 0, 0]), 4, "mass.principal_axes"),
    }


def _collision(value: Any) -> dict[str, Any]:
    data = _object(value, "collision")
    _reject(data, {"enabled"}, "collision")
    return {"enabled": _bool(data.get("enabled", True), "collision.enabled")}


def _mesh_collision(value: Any) -> dict[str, Any]:
    data = _object(value, "mesh_collision")
    _reject(data, {"approximation"}, "mesh_collision")
    if "approximation" not in data:
        _fail("mesh_collision requires approximation")
    return {"approximation": _choice(data["approximation"], _APPROX, "approximation")}


def _physics_material(value: Any) -> dict[str, Any]:
    data = _object(value, "physics_material")
    _reject(data, {"dynamic_friction", "static_friction", "restitution", "density"}, "physics_material")
    parsed = {
        "dynamic_friction": _num(data.get("dynamic_friction", 0), "physics_material.dynamic_friction"),
        "static_friction": _num(data.get("static_friction", 0), "physics_material.static_friction"),
        "restitution": _num(data.get("restitution", 0), "physics_material.restitution"),
        "density": _num(data.get("density", 0), "physics_material.density"),
    }
    if any(item < 0 for item in parsed.values()):
        _fail("physics material coefficients must be >= 0")
    if not any(key in data for key in parsed):
        _fail("physics_material requires a coefficient")
    return parsed


def _previews(value: Any) -> dict[str, Any]:
    data = _object(value, "asset_previews")
    _reject(data, {"default_image"}, "asset_previews")
    if "default_image" not in data:
        _fail("asset_previews requires default_image")
    return {"default_image": _text(data["default_image"], "asset_previews.default_image")}


def _claims(value: Any) -> dict[str, Any]:
    data = _object(value, "claims")
    _reject(data, {"capability_usages"}, "claims")
    usages = data.get("capability_usages")
    if not isinstance(usages, dict) or not usages:
        _fail("claims.capability_usages must be a non-empty object")
    parsed = {}
    for name, level in usages.items():
        parsed[_token(name, "claims.capability_usages")] = _choice(level, _DEGRADATION, "claims.capability_usages")
    return {"capability_usages": parsed}


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        _fail(f"{label} must be a non-empty list of strings")
    return [_text(item, label) for item in value]


def _authorship(value: Any) -> dict[str, Any]:
    data = _object(value, "authorship")
    allowed = {
        "instance",
        "creator",
        "description",
        "created",
        "copyright_owner",
        "software_package",
        "software_version",
        "contact",
        "inputs",
        "instance_id",
        "digital_source_type",
        "usage_terms",
    }
    _reject(data, allowed, "authorship")
    if "instance" not in data:
        _fail("authorship requires instance")
    parsed: dict[str, Any] = {"instance": _ident(data["instance"], "authorship.instance")}
    for key in ("description", "created", "software_package", "software_version", "instance_id", "digital_source_type", "usage_terms"):
        if key in data:
            parsed[key] = _text(data[key], f"authorship.{key}")
    for key in ("creator", "copyright_owner", "contact", "inputs"):
        if key in data:
            parsed[key] = _string_list(data[key], f"authorship.{key}")
    if len(parsed) == 1:
        _fail("authorship requires a credit attribute")
    return parsed


def _scene_graph(value: Any) -> dict[str, Any]:
    data = _object(value, "scene_graph")
    _reject(data, {"display_name", "display_group"}, "scene_graph")
    if "display_name" not in data and "display_group" not in data:
        _fail("scene_graph requires display_name or display_group")
    return {
        "display_name": _token(data["display_name"], "scene_graph.display_name") if "display_name" in data else None,
        "display_group": _token(data["display_group"], "scene_graph.display_group") if "display_group" in data else None,
    }


def _accessibility(value: Any) -> dict[str, Any]:
    data = _object(value, "accessibility")
    _reject(data, {"instance", "label", "description", "priority"}, "accessibility")
    if "instance" not in data or "label" not in data:
        _fail("accessibility requires instance and label")
    return {
        "instance": _ident(data["instance"], "accessibility.instance"),
        "label": _text(data["label"], "accessibility.label"),
        "description": _text(data["description"], "accessibility.description") if "description" in data else None,
        "priority": _choice(data.get("priority", "standard"), _PRIORITY, "accessibility.priority"),
    }


def _semantics(value: Any) -> dict[str, Any]:
    data = _object(value, "semantics")
    _reject(data, {"instance", "labels"}, "semantics")
    if "instance" not in data or "labels" not in data:
        _fail("semantics requires instance and labels")
    labels = data["labels"]
    if not isinstance(labels, list) or not labels:
        _fail("semantics.labels must be a non-empty list")
    return {
        "instance": _ident(data["instance"], "semantics.instance"),
        "labels": [_token(item, "semantics.labels") for item in labels],
    }


def _node_graph(value: Any) -> dict[str, Any]:
    data = _object(value, "node_graph")
    _reject(data, {"pos", "size", "display_color", "stacking_order", "expansion_state", "doc_uri", "icon"}, "node_graph")
    if "pos" not in data or "size" not in data:
        _fail("node_graph requires pos and size")
    return {
        "pos": _vec(data["pos"], 2, "node_graph.pos"),
        "size": _vec(data["size"], 2, "node_graph.size"),
        "display_color": _vec(data["display_color"], 3, "node_graph.display_color") if "display_color" in data else None,
        "stacking_order": _int(data["stacking_order"], "node_graph.stacking_order") if "stacking_order" in data else None,
        "expansion_state": _choice(data["expansion_state"], _EXPANSION, "node_graph.expansion_state")
        if "expansion_state" in data
        else None,
        "doc_uri": _text(data["doc_uri"], "node_graph.doc_uri") if "doc_uri" in data else None,
        "icon": _text(data["icon"], "node_graph.icon") if "icon" in data else None,
    }


def _lod_root(value: Any) -> dict[str, Any]:
    data = _object(value, "lod_root")
    _reject(data, {"default_index", "heuristics"}, "lod_root")
    if "heuristics" not in data:
        _fail("lod_root requires heuristics")
    return {
        "default_index": _int(data.get("default_index", 0), "lod_root.default_index", 0, None),
        "heuristics": _paths(data["heuristics"], "lod_root.heuristics"),
    }


def _lod_override(value: Any) -> dict[str, Any]:
    data = _object(value, "lod_override")
    _reject(data, {"mode", "index"}, "lod_override")
    if "mode" not in data:
        _fail("lod_override requires mode")
    return {
        "mode": _choice(data["mode"], _LOD_MODES, "lod_override.mode"),
        "index": _num(data.get("index", 0), "lod_override.index"),
    }


def _ri_material(value: Any) -> dict[str, Any]:
    data = _object(value, "ri_material")
    _reject(data, {"surface", "displacement", "volume"}, "ri_material")
    parsed = {key: _token(data[key], f"ri_material.{key}") for key in ("surface", "displacement", "volume") if key in data}
    if not parsed:
        _fail("ri_material requires surface, displacement, or volume")
    return parsed


def _ri_spline(value: Any) -> dict[str, Any]:
    data = _object(value, "ri_spline")
    _reject(data, {"name", "interpolation", "positions", "values"}, "ri_spline")
    for key in ("name", "positions", "values"):
        if key not in data:
            _fail(f"ri_spline requires {key}")
    positions = _floats(data["positions"], "ri_spline.positions")
    values = _floats(data["values"], "ri_spline.values")
    if len(positions) < 2 or len(positions) != len(values):
        _fail("ri_spline positions and values must be the same length, at least 2")
    return {
        "name": _ident(data["name"], "ri_spline.name"),
        "interpolation": _choice(data.get("interpolation", "linear"), _SPLINE_BASIS, "ri_spline.interpolation"),
        "positions": positions,
        "values": values,
    }


def _ri_statements(value: Any) -> dict[str, Any]:
    data = _object(value, "ri_statements")
    _reject(data, {"attributes", "coordinate_system"}, "ri_statements")
    attributes = []
    if "attributes" in data:
        raw = data["attributes"]
        if not isinstance(raw, list) or not raw:
            _fail("ri_statements.attributes must be a non-empty list")
        for index, item in enumerate(raw):
            label = f"ri_statements.attributes[{index}]"
            attr = _object(item, label)
            _reject(attr, {"name", "type", "value"}, label)
            name = _ri_name(attr.get("name"), f"{label}.name")
            type_name = _choice(attr.get("type"), _RI_TYPES, f"{label}.type")
            attributes.append({"name": name, "type": type_name, "value": _ri_value(attr.get("value"), type_name, label)})
    coordinate = _ident(data["coordinate_system"], "ri_statements.coordinate_system") if "coordinate_system" in data else None
    if not attributes and coordinate is None:
        _fail("ri_statements requires attributes or coordinate_system")
    return {"attributes": attributes, "coordinate_system": coordinate}


def _ri_value(value: Any, type_name: str, label: str) -> Any:
    if type_name == "int":
        return _int(value, f"{label}.value")
    if type_name == "float":
        return _num(value, f"{label}.value")
    if type_name == "token":
        return _token(value, f"{label}.value")
    return _text(value, f"{label}.value")


def _hydra_prim(value: Any) -> dict[str, Any]:
    data = _object(value, "hydra_prim")
    _reject(data, {"expand_instances"}, "hydra_prim")
    if "expand_instances" not in data:
        _fail("hydra_prim requires expand_instances")
    return {"expand_instances": _bool(data["expand_instances"], "hydra_prim.expand_instances")}


def define_prim(stage: Any, path: str, kind: str, data: dict[str, Any]) -> Any:
    """Define one concrete domain prim and its typed attributes."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt, UsdPhysics, UsdVol, UsdRender, UsdMedia, UsdLod, UsdProc, UsdHydra

    if kind == "PhysicsScene":
        scene = UsdPhysics.Scene.Define(stage, path)
        scene.CreateGravityDirectionAttr(Gf.Vec3f(*data["gravity_direction"]))
        scene.CreateGravityMagnitudeAttr(data["gravity_magnitude"])
        UsdPhysics.SetStageKilogramsPerUnit(stage, data["kilograms_per_unit"])
        return scene.GetPrim()
    if kind == "PhysicsCollisionGroup":
        group = UsdPhysics.CollisionGroup.Define(stage, path)
        collection = Usd.CollectionAPI.Apply(group.GetPrim(), "colliders")
        collection.CreateIncludesRel().SetTargets([Sdf.Path(item) for item in data["includes"]])
        if data["filtered_groups"]:
            group.CreateFilteredGroupsRel().SetTargets([Sdf.Path(item) for item in data["filtered_groups"]])
        group.CreateInvertFilteredGroupsAttr(data["invert_filtered_groups"])
        if data["merge_group"] is not None:
            group.CreateMergeGroupNameAttr(data["merge_group"])
        return group.GetPrim()
    if kind in _JOINTS:
        return _define_joint(kind, stage, path, data, Gf, Sdf, UsdPhysics)
    if kind == "ParticleField":
        field = UsdVol.ParticleField.Define(stage, path)
        _author_particles(field, data, Gf, Vt, UsdVol, splat=False)
        return field.GetPrim()
    if kind == "ParticleField3DGaussianSplat":
        splat = UsdVol.ParticleField3DGaussianSplat.Define(stage, path)
        _author_particles(splat, data, Gf, Vt, UsdVol, splat=True)
        splat.CreateProjectionModeHintAttr(data["projection_mode"])
        splat.CreateSortingModeHintAttr(data["sorting_mode"])
        return splat.GetPrim()
    if kind == "RenderSettings":
        settings = UsdRender.Settings.Define(stage, path)
        settings.CreateResolutionAttr(Gf.Vec2i(*data["resolution"]))
        settings.CreatePixelAspectRatioAttr(data["pixel_aspect_ratio"])
        settings.CreateAspectRatioConformPolicyAttr(data["aspect_ratio_conform_policy"])
        settings.CreateCameraRel().SetTargets([Sdf.Path(data["camera"])])
        settings.CreateProductsRel().SetTargets([Sdf.Path(item) for item in data["products"]])
        settings.CreateIncludedPurposesAttr(Vt.TokenArray(data["included_purposes"]))
        settings.CreateMaterialBindingPurposesAttr(Vt.TokenArray(["full", ""]))
        if data["rendering_color_space"] is not None:
            settings.CreateRenderingColorSpaceAttr(data["rendering_color_space"])
        return settings.GetPrim()
    if kind == "RenderProduct":
        product = UsdRender.Product.Define(stage, path)
        product.CreateProductNameAttr(data["product_name"])
        product.CreateProductTypeAttr(data["product_type"])
        product.CreateCameraRel().SetTargets([Sdf.Path(data["camera"])])
        product.CreateOrderedVarsRel().SetTargets([Sdf.Path(item) for item in data["ordered_vars"]])
        if data["resolution"] is not None:
            product.CreateResolutionAttr(Gf.Vec2i(*data["resolution"]))
        if data["pixel_aspect_ratio"] is not None:
            product.CreatePixelAspectRatioAttr(data["pixel_aspect_ratio"])
        return product.GetPrim()
    if kind == "RenderVar":
        var = UsdRender.Var.Define(stage, path)
        var.CreateSourceNameAttr(data["source_name"])
        var.CreateSourceTypeAttr(data["source_type"])
        var.CreateDataTypeAttr(data["data_type"])
        return var.GetPrim()
    if kind == "RenderPass":
        render_pass = UsdRender.Pass.Define(stage, path)
        render_pass.CreatePassTypeAttr(data["pass_type"])
        render_pass.CreateRenderSourceRel().SetTargets([Sdf.Path(data["render_source"])])
        if data["input_passes"]:
            render_pass.CreateInputPassesRel().SetTargets([Sdf.Path(item) for item in data["input_passes"]])
        if data["file_name"] is not None:
            render_pass.CreateFileNameAttr(Sdf.AssetPath(data["file_name"]))
        if data["command"] is not None:
            render_pass.CreateCommandAttr(Vt.StringArray(data["command"]))
        if data["hydra_renderer"] is not None:
            UsdHydra.RenderPassAPI.Apply(render_pass.GetPrim()).CreateHydraRendererNameAttr(data["hydra_renderer"])
        return render_pass.GetPrim()
    if kind == "SpatialAudio":
        audio = UsdMedia.SpatialAudio.Define(stage, path)
        audio.CreateFilePathAttr(Sdf.AssetPath(data["file_path"]))
        if data["gain"] is not None:
            audio.CreateGainAttr(data["gain"])
        if data["aural_mode"] is not None:
            audio.CreateAuralModeAttr(data["aural_mode"])
        if data["playback_mode"] is not None:
            audio.CreatePlaybackModeAttr(data["playback_mode"])
        if data["media_offset"] is not None:
            audio.CreateMediaOffsetAttr(data["media_offset"])
        if data["start_time"] is not None:
            audio.CreateStartTimeAttr(Gf.TimeCode(data["start_time"]))
        if data["end_time"] is not None:
            audio.CreateEndTimeAttr(Gf.TimeCode(data["end_time"]))
        return audio.GetPrim()
    if kind == "Backdrop":
        from pxr import UsdUI

        backdrop = UsdUI.Backdrop.Define(stage, path)
        backdrop.CreateDescriptionAttr(data["description"])
        return backdrop.GetPrim()
    if kind == "LODDistanceHeuristic":
        heuristic = UsdLod.DistanceHeuristic.Define(stage, path)
        _author_lod(heuristic, data, Gf, Vt)
        heuristic.CreateCenterAttr(Gf.Vec3f(*data["center"]))
        return heuristic.GetPrim()
    if kind == "LODScreenSizeHeuristic":
        heuristic = UsdLod.ScreenSizeHeuristic.Define(stage, path)
        _author_lod(heuristic, data, Gf, Vt)
        heuristic.CreateExtentAttr(_vec3_array(data["extent"], Gf, Vt))
        heuristic.CreateProjectionMethodAttr(data["projection_method"])
        return heuristic.GetPrim()
    if kind == "GenerativeProcedural":
        procedural = UsdProc.GenerativeProcedural.Define(stage, path)
        procedural.CreateExtentAttr(_vec3_array(data["extent"], Gf, Vt))
        procedural.CreateProceduralSystemAttr(data["procedural_system"])
        hydra = UsdHydra.GenerativeProceduralAPI.Apply(procedural.GetPrim())
        hydra.CreateProceduralTypeAttr(data["procedural_type"])
        hydra.CreateProceduralSystemAttr(data["procedural_system"])
        _author_unregistered_api(
            procedural.GetPrim(),
            "HydraPrimAPI",
            {"hydra:expandInstances": ("bool", data["expand_instances"])},
            Sdf,
            Vt,
        )
        return procedural.GetPrim()
    if kind == "DomainMaterial":
        return UsdShade.Material.Define(stage, path).GetPrim()
    del UsdGeom
    _fail(f"unsupported domain prim {kind}")
    return None


def _quat(values: list[float], gf: Any) -> Any:
    return gf.Quatf(values[0], values[1], values[2], values[3])


def _vec3_array(points: list[list[float]], gf: Any, vt: Any) -> Any:
    return vt.Vec3fArray([gf.Vec3f(*point) for point in points])


def _define_joint(kind: str, stage: Any, path: str, data: dict[str, Any], gf: Any, sdf: Any, physics: Any) -> Any:
    schema = getattr(physics, kind.removeprefix("Physics"))
    joint = schema.Define(stage, path)
    joint.CreateBody0Rel().SetTargets([sdf.Path(data["body0"])])
    joint.CreateBody1Rel().SetTargets([sdf.Path(data["body1"])])
    joint.CreateLocalPos0Attr(gf.Vec3f(*data["local_pos0"]))
    joint.CreateLocalPos1Attr(gf.Vec3f(*data["local_pos1"]))
    joint.CreateLocalRot0Attr(_quat(data["local_rot0"], gf))
    joint.CreateLocalRot1Attr(_quat(data["local_rot1"], gf))
    joint.CreateCollisionEnabledAttr(data["collision_enabled"])
    joint.CreateJointEnabledAttr(data["joint_enabled"])
    joint.CreateBreakForceAttr(data["break_force"])
    joint.CreateBreakTorqueAttr(data["break_torque"])
    joint.CreateExcludeFromArticulationAttr(data["exclude_from_articulation"])
    if "axis" in data:
        joint.CreateAxisAttr(data["axis"])
    if data.get("lower_limit") is not None:
        joint.CreateLowerLimitAttr(data["lower_limit"])
    if data.get("upper_limit") is not None:
        joint.CreateUpperLimitAttr(data["upper_limit"])
    if data.get("cone_angle0_limit") is not None:
        joint.CreateConeAngle0LimitAttr(data["cone_angle0_limit"])
    if data.get("cone_angle1_limit") is not None:
        joint.CreateConeAngle1LimitAttr(data["cone_angle1_limit"])
    if data.get("min_distance") is not None:
        joint.CreateMinDistanceAttr(data["min_distance"])
    if data.get("max_distance") is not None:
        joint.CreateMaxDistanceAttr(data["max_distance"])
    for drive_data in data["drives"]:
        drive = physics.DriveAPI.Apply(joint.GetPrim(), drive_data["instance"])
        drive.CreateTypeAttr(drive_data["type"])
        drive.CreateStiffnessAttr(drive_data["stiffness"])
        drive.CreateDampingAttr(drive_data["damping"])
        drive.CreateMaxForceAttr(drive_data["max_force"])
        drive.CreateTargetPositionAttr(drive_data["target_position"])
        drive.CreateTargetVelocityAttr(drive_data["target_velocity"])
    for limit_data in data["limits"]:
        limit = physics.LimitAPI.Apply(joint.GetPrim(), limit_data["instance"])
        limit.CreateLowAttr(limit_data["low"])
        limit.CreateHighAttr(limit_data["high"])
    return joint.GetPrim()


def _author_particles(schema: Any, data: dict[str, Any], gf: Any, vt: Any, vol: Any, *, splat: bool) -> None:
    from pxr import UsdGeom

    prim = schema.GetPrim()
    UsdGeom.Boundable(prim).CreateExtentAttr(_vec3_array(data["extent"], gf, vt))
    # Defining a 3D Gaussian splat already applies the attribute APIs and the
    # gaussian-ellipsoid kernel. A plain field applies only the kernels and
    # attributes the caller asked for.
    if not splat:
        for kernel in data["kernels"]:
            getattr(vol, _KERNELS[kernel]).Apply(prim)
        if data["positions"] is not None:
            vol.ParticleFieldPositionAttributeAPI.Apply(prim)
        if data["orientations"] is not None:
            vol.ParticleFieldOrientationAttributeAPI.Apply(prim)
        if data["scales"] is not None:
            vol.ParticleFieldScaleAttributeAPI.Apply(prim)
        if data["opacities"] is not None:
            vol.ParticleFieldOpacityAttributeAPI.Apply(prim)
        if data["sh_degree"] is not None or data["sh_coefficients"] is not None:
            vol.ParticleFieldSphericalHarmonicsAttributeAPI.Apply(prim)
    if data["positions"] is not None:
        vol.ParticleFieldPositionAttributeAPI(prim).CreatePositionsAttr(_vec3_array(data["positions"], gf, vt))
    if data["orientations"] is not None:
        vol.ParticleFieldOrientationAttributeAPI(prim).CreateOrientationsAttr(
            vt.QuatfArray([_quat(item, gf) for item in data["orientations"]])
        )
    if data["scales"] is not None:
        vol.ParticleFieldScaleAttributeAPI(prim).CreateScalesAttr(_vec3_array(data["scales"], gf, vt))
    if data["opacities"] is not None:
        vol.ParticleFieldOpacityAttributeAPI(prim).CreateOpacitiesAttr(vt.FloatArray(data["opacities"]))
    if data["sh_degree"] is not None or data["sh_coefficients"] is not None:
        harmonics = vol.ParticleFieldSphericalHarmonicsAttributeAPI(prim)
        if data["sh_degree"] is not None:
            harmonics.CreateRadianceSphericalHarmonicsDegreeAttr(data["sh_degree"])
        if data["sh_coefficients"] is not None:
            harmonics.CreateRadianceSphericalHarmonicsCoefficientsAttr(_vec3_array(data["sh_coefficients"], gf, vt))


def _author_lod(heuristic: Any, data: dict[str, Any], gf: Any, vt: Any) -> None:
    del gf
    heuristic.CreateLodDomainAttr(data["lod_domain"])
    heuristic.CreateThresholdsAttr(vt.FloatArray(data["thresholds"]))
    if data["blend_thresholds"] is not None:
        heuristic.CreateBlendThresholdsAttr(vt.FloatArray(data["blend_thresholds"]))


def _author_unregistered_api(prim: Any, schema: str, attributes: dict[str, tuple[str, Any]], sdf: Any, vt: Any) -> None:
    """Write a schema that this OpenUSD build may not have registered yet.

    ``AuthorshipAPI`` and ``HydraPrimAPI`` arrived in OpenUSD 26.11. A prepended
    ``apiSchemas`` token plus non-custom uniform attributes round-trips in 26.08
    and resolves to the real schema class in 26.11.
    """
    if not prim.AddAppliedSchema(schema):
        _fail(f"failed to apply {schema}")
    types = {
        "bool": sdf.ValueTypeNames.Bool,
        "string": sdf.ValueTypeNames.String,
        "string[]": sdf.ValueTypeNames.StringArray,
        "token": sdf.ValueTypeNames.Token,
    }
    for name, (type_name, value) in attributes.items():
        attr = prim.CreateAttribute(name, types[type_name], False, sdf.VariabilityUniform)
        if type_name == "string[]":
            attr.Set(vt.StringArray(value))
        else:
            attr.Set(value)


def apply_domain(prim: Any, domain: dict[str, Any]) -> None:
    """Apply normalized domain APIs onto an existing prim."""
    from pxr import Gf, Sdf, Usd, Vt, UsdPhysics, UsdMedia, UsdProfiles, UsdUI, UsdLod, UsdRi

    if "rigid_body" in domain:
        _apply_rigid_body(prim, domain["rigid_body"], Gf, Sdf, UsdPhysics)
    if "mass" in domain:
        _apply_mass(prim, domain["mass"], Gf, UsdPhysics)
    if domain.get("articulation_root"):
        UsdPhysics.ArticulationRootAPI.Apply(prim)
    if "filtered_pairs" in domain:
        api = UsdPhysics.FilteredPairsAPI.Apply(prim)
        api.CreateFilteredPairsRel().SetTargets([Sdf.Path(item) for item in domain["filtered_pairs"]])
    if "collision" in domain or "mesh_collision" in domain:
        collision = UsdPhysics.CollisionAPI.Apply(prim)
        enabled = domain.get("collision", {}).get("enabled", True)
        collision.CreateCollisionEnabledAttr(enabled)
    if "mesh_collision" in domain:
        mesh = UsdPhysics.MeshCollisionAPI.Apply(prim)
        mesh.CreateApproximationAttr(domain["mesh_collision"]["approximation"])
    if "physics_material" in domain:
        _apply_physics_material(prim, domain["physics_material"], UsdPhysics)
    if "asset_previews" in domain:
        previews = UsdMedia.AssetPreviewsAPI.Apply(prim)
        thumbs = UsdMedia.AssetPreviewsAPI.Thumbnails()
        thumbs.defaultImage = Sdf.AssetPath(domain["asset_previews"]["default_image"])
        previews.SetDefaultThumbnails(thumbs)
    if "claims" in domain:
        UsdProfiles.ClaimsAPI.Apply(prim)
        claims = UsdProfiles.ClaimsAPI(prim)
        for name, level in domain["claims"]["capability_usages"].items():
            claims.SetCapabilityUsage(name, level)
    if "authorship" in domain:
        _apply_authorship(prim, domain["authorship"], Sdf, Vt)
    if "scene_graph" in domain:
        api = UsdUI.SceneGraphPrimAPI.Apply(prim)
        info = domain["scene_graph"]
        if info["display_name"] is not None:
            api.CreateDisplayNameAttr(info["display_name"])
        if info["display_group"] is not None:
            api.CreateDisplayGroupAttr(info["display_group"])
    if "accessibility" in domain:
        info = domain["accessibility"]
        api = UsdUI.AccessibilityAPI.Apply(prim, info["instance"])
        api.CreateLabelAttr(info["label"])
        if info["description"] is not None:
            api.CreateDescriptionAttr(info["description"])
        api.CreatePriorityAttr(info["priority"])
    if "semantics" in domain:
        from pxr import UsdSemantics

        info = domain["semantics"]
        api = UsdSemantics.LabelsAPI.Apply(prim, info["instance"])
        api.CreateLabelsAttr(Vt.TokenArray(info["labels"]))
    if "node_graph" in domain:
        _apply_node(prim, domain["node_graph"], Gf, Sdf, UsdUI)
    if "lod_root" in domain:
        info = domain["lod_root"]
        api = UsdLod.RootAPI.Apply(prim)
        api.CreateLodDefaultIndexAttr(info["default_index"])
        api.CreateLodHeuristicsRel().SetTargets([Sdf.Path(item) for item in info["heuristics"]])
    if "lod_override" in domain:
        info = domain["lod_override"]
        api = UsdLod.OverrideAPI.Apply(prim)
        api.CreateLodOverrideModeAttr(info["mode"])
        api.CreateLodOverrideIndexAttr(info["index"])
    if "ri_material" in domain:
        api = UsdRi.MaterialAPI.Apply(prim)
        info = domain["ri_material"]
        if "surface" in info:
            api.CreateSurfaceAttr().Set(info["surface"])
        if "displacement" in info:
            api.CreateDisplacementAttr().Set(info["displacement"])
        if "volume" in info:
            api.CreateVolumeAttr().Set(info["volume"])
    if "ri_spline" in domain:
        _apply_spline(prim, domain["ri_spline"], Sdf, Vt, UsdRi)
    if "ri_statements" in domain:
        _apply_statements(prim, domain["ri_statements"], UsdRi)
    if "hydra_prim" in domain:
        _author_unregistered_api(
            prim,
            "HydraPrimAPI",
            {"hydra:expandInstances": ("bool", domain["hydra_prim"]["expand_instances"])},
            Sdf,
            Vt,
        )
    del Usd


def _apply_rigid_body(prim: Any, info: dict[str, Any], gf: Any, sdf: Any, physics: Any) -> None:
    rigid = physics.RigidBodyAPI.Apply(prim)
    rigid.CreateRigidBodyEnabledAttr(info["enabled"])
    rigid.CreateKinematicEnabledAttr(info["kinematic"])
    rigid.CreateVelocityAttr(gf.Vec3f(*info["velocity"]))
    rigid.CreateAngularVelocityAttr(gf.Vec3f(*info["angular_velocity"]))
    if info["simulation_owner"] is not None:
        rigid.CreateSimulationOwnerRel().SetTargets([sdf.Path(info["simulation_owner"])])


def _apply_mass(prim: Any, info: dict[str, Any], gf: Any, physics: Any) -> None:
    mass = physics.MassAPI.Apply(prim)
    mass.CreateMassAttr(info["mass"])
    mass.CreateDensityAttr(info["density"])
    mass.CreateCenterOfMassAttr(gf.Vec3f(*info["center_of_mass"]))
    mass.CreateDiagonalInertiaAttr(gf.Vec3f(*info["diagonal_inertia"]))
    mass.CreatePrincipalAxesAttr(_quat(info["principal_axes"], gf))


def _apply_physics_material(prim: Any, info: dict[str, Any], physics: Any) -> None:
    material = physics.MaterialAPI.Apply(prim)
    material.CreateDynamicFrictionAttr(info["dynamic_friction"])
    material.CreateStaticFrictionAttr(info["static_friction"])
    material.CreateRestitutionAttr(info["restitution"])
    material.CreateDensityAttr(info["density"])


def _apply_authorship(prim: Any, info: dict[str, Any], sdf: Any, vt: Any) -> None:
    instance = info["instance"]
    fields: dict[str, tuple[str, Any]] = {}
    arrays = {"creator", "copyright_owner", "contact", "inputs"}
    names = {
        "creator": "creator",
        "description": "description",
        "created": "created",
        "copyright_owner": "copyrightOwner",
        "software_package": "softwarePackage",
        "software_version": "softwareVersion",
        "contact": "contact",
        "inputs": "inputs",
        "instance_id": "instanceID",
        "digital_source_type": "digitalSourceType",
        "usage_terms": "usageTerms",
    }
    for key, usd_name in names.items():
        if key not in info:
            continue
        type_name = "string[]" if key in arrays else "string"
        fields[f"authorship:{instance}:{usd_name}"] = (type_name, info[key])
    _author_unregistered_api(prim, f"AuthorshipAPI:{instance}", fields, sdf, vt)


def _apply_node(prim: Any, info: dict[str, Any], gf: Any, sdf: Any, ui: Any) -> None:
    api = ui.NodeGraphNodeAPI.Apply(prim)
    api.CreatePosAttr(gf.Vec2f(*info["pos"]))
    api.CreateSizeAttr(gf.Vec2f(*info["size"]))
    if info["display_color"] is not None:
        api.CreateDisplayColorAttr(gf.Vec3f(*info["display_color"]))
    if info["stacking_order"] is not None:
        api.CreateStackingOrderAttr(info["stacking_order"])
    if info["expansion_state"] is not None:
        api.CreateExpansionStateAttr(info["expansion_state"])
    if info["doc_uri"] is not None:
        api.CreateDocURIAttr(info["doc_uri"])
    if info["icon"] is not None:
        api.CreateIconAttr(sdf.AssetPath(info["icon"]))


def _apply_spline(prim: Any, info: dict[str, Any], sdf: Any, vt: Any, ri: Any) -> None:
    del sdf
    ri.SplineAPI.Apply(prim)
    spline = ri.SplineAPI(prim, info["name"], __import__("pxr").Sdf.ValueTypeNames.FloatArray, False)
    spline.CreateInterpolationAttr(info["interpolation"])
    spline.CreatePositionsAttr(vt.FloatArray(info["positions"]))
    spline.CreateValuesAttr(vt.FloatArray(info["values"]))
    valid, reason = spline.Validate()
    if not valid:
        _fail(reason or "RiSplineAPI is invalid")


def _apply_statements(prim: Any, info: dict[str, Any], ri: Any) -> None:
    statements = ri.StatementsAPI.Apply(prim)
    for attr in info["attributes"]:
        authored = statements.CreateRiAttribute(attr["name"], attr["type"])
        authored.Set(attr["value"])
    if info["coordinate_system"] is not None:
        statements.SetCoordinateSystem(info["coordinate_system"])
        coordinate = prim.GetAttribute("ri:coordinateSystem")
        if coordinate and coordinate.IsValid():
            coordinate.Set(info["coordinate_system"])


def summarize_prim(prim: Any) -> dict[str, Any] | None:
    """Structured readback for domain schemas, including 26.11 list-ops."""
    from pxr import UsdRender, UsdLod, UsdProfiles, UsdMedia

    found: set[str] = set()
    type_name = str(prim.GetTypeName())
    if type_name in _TYPED and type_name != "DomainMaterial":
        found.add(type_name)
    if type_name in ("RenderSettings", "RenderProduct") and prim.IsA(UsdRender.SettingsBase):
        found.add("RenderSettingsBase")
    if type_name in ("LODDistanceHeuristic", "LODScreenSizeHeuristic") and prim.IsA(UsdLod.Heuristic):
        found.add("LODHeuristic")
    applied = [str(token) for token in prim.GetAppliedSchemas()]
    applied.extend(_listop_tokens(prim))
    for token in applied:
        family = token.split(":", 1)[0]
        if family in _API_FAMILIES:
            found.add(family)
    if not found:
        return None
    values: dict[str, Any] = {}
    for name, key in (
        ("physics:gravityDirection", "gravity_direction"),
        ("physics:gravityMagnitude", "gravity_magnitude"),
        ("physics:mass", "mass"),
        ("physics:density", "density"),
        ("physics:approximation", "approximation"),
        ("physics:dynamicFriction", "dynamic_friction"),
        ("physics:axis", "axis"),
        ("positions", "positions"),
        ("opacities", "opacities"),
        ("radiance:sphericalHarmonicsDegree", "sh_degree"),
        ("productName", "product_name"),
        ("gain", "gain"),
        ("ui:description", "description"),
        ("ui:displayName", "display_name"),
        ("lod:override:mode", "lod_mode"),
        ("lod:override:index", "lod_index"),
        ("primvars:hdGp:proceduralType", "procedural_type"),
        ("hydra:expandInstances", "expand_instances"),
        ("hydra:rendererName", "renderer"),
        ("outputs:ri:surface", "surface"),
        ("falloff:spline:values", "spline_values"),
        ("authorship:primary:creator", "creator"),
        ("authorship:primary:description", "authorship_description"),
    ):
        authored = _authored(prim, name)
        if authored is not None:
            values[key] = authored
    labels = _authored(prim, "semantics:labels:class")
    if labels is not None:
        values["semantics_labels"] = labels
    access = _authored(prim, "accessibility:default:label")
    if access is not None:
        values["accessibility_label"] = access
    kernels = []
    for token in applied:
        for name, schema in _KERNELS.items():
            if token == schema and name not in kernels:
                kernels.append(name)
    if kernels:
        values["kernels"] = kernels
    if "ClaimsAPI" in found:
        info = UsdProfiles.ClaimsAPI(prim).GetProfilesInfo() or {}
        usages = info.get("capabilityUsages") or {}
        values["capability_usages"] = {str(key): str(item) for key, item in usages.items()}
    if "AssetPreviewsAPI" in found:
        thumbs = UsdMedia.AssetPreviewsAPI(prim).GetDefaultThumbnails()
        path = getattr(getattr(thumbs, "defaultImage", None), "path", "")
        if path:
            values["default_image"] = path
    return {"schemas": sorted(found), "values": values}


def _listop_tokens(prim: Any) -> list[str]:
    if not prim.HasMetadata("apiSchemas"):
        return []
    opinion = prim.GetMetadata("apiSchemas")
    # A composed stage may already resolve the list-op to a token vector.
    # An unresolved spec still exposes prepended and explicit items. 26.08
    # drops unregistered schemas from GetAppliedSchemas, so this list is how
    # AuthorshipAPI and HydraPrimAPI stay visible.
    items = getattr(opinion, "prependedItems", None)
    if items is None and getattr(opinion, "explicitItems", None) is None:
        try:
            return [str(item) for item in opinion]
        except TypeError:
            return []
    tokens: list[str] = []
    for name in ("explicitItems", "prependedItems", "appendedItems", "addedItems"):
        values = getattr(opinion, name, None)
        if values:
            tokens.extend(str(item) for item in values)
    return tokens


def _authored(prim: Any, name: str) -> Any:
    attr = prim.GetAttribute(name)
    if not attr or not attr.IsValid() or not attr.HasAuthoredValueOpinion():
        return None
    return _json(attr.Get())


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if isinstance(value, float) else int(value)
    if type(value).__name__ == "Token":
        return str(value)
    if hasattr(value, "GetReal") and hasattr(value, "GetImaginary"):
        imaginary = value.GetImaginary()
        return [float(value.GetReal()), float(imaginary[0]), float(imaginary[1]), float(imaginary[2])]
    asset = getattr(value, "path", None)
    if isinstance(asset, str) and type(value).__name__ == "AssetPath":
        return asset
    if type(value).__name__ == "TimeCode":
        return float(value)
    try:
        return [_json(item) for item in value]
    except TypeError:
        return str(value)

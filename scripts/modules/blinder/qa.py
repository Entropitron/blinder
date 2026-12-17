# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pre-export 3D asset QA validation for headless AI-agent pipelines."""

from __future__ import annotations

from collections import deque
import math
import os
from typing import Any, Iterable

import blinder
from mathutils import Vector

from . import api, inspect

_VALID_SEVERITIES = {None, "warning", "error"}

_VALID_RULE_KEYS = frozenset(
    {
        "require_meshes",
        "disallow_empty_mesh",
        "non_finite_geometry",
        "require_watertight",
        "disallow_non_manifold",
        "disallow_open_boundary",
        "disallow_inverted_normals",
        "disallow_degenerate_faces",
        "disallow_zero_length_edges",
        "disallow_loose_geometry",
        "disallow_ngons",
        "require_single_component",
        "require_uvs",
        "require_uv_in_unit_square",
        "disallow_zero_area_uv_faces",
        "disallow_overlapping_uvs",
        "disallow_uv_stretch",
        "disallow_texel_density_spread",
        "require_materials",
        "disallow_empty_material_slots",
        "require_principled_bsdf",
        "disallow_missing_textures",
        "disallow_negative_scale",
        "disallow_unapplied_scale",
        "disallow_unapplied_rotation",
        "max_triangles",
        "max_vertices",
        "max_material_slots_per_mesh",
        "min_dimension",
        "max_dimension",
    }
)

QA_PRESETS: dict[str, dict[str, Any]] = {
    "game_realtime": {
        "description": "Real-time game engines (Unreal, Unity, Godot): PBR materials, UVs, positive scale, clean normals.",
        "limits": {
            "max_triangles": 100_000,
            "max_vertices": None,
            "max_material_slots_per_mesh": 8,
            "min_dimension": 1e-4,
            "max_dimension": None,
        },
        "rules": {
            "require_meshes": "error",
            "disallow_empty_mesh": "error",
            "non_finite_geometry": "error",
            "require_watertight": None,
            "disallow_non_manifold": "warning",
            "disallow_open_boundary": None,
            "disallow_inverted_normals": "error",
            "disallow_degenerate_faces": "warning",
            "disallow_zero_length_edges": "warning",
            "disallow_loose_geometry": "warning",
            "disallow_ngons": "warning",
            "require_single_component": None,
            "require_uvs": "error",
            "require_uv_in_unit_square": "warning",
            "disallow_zero_area_uv_faces": "warning",
            "require_materials": "error",
            "disallow_empty_material_slots": "error",
            "require_principled_bsdf": "warning",
            "disallow_missing_textures": "error",
            "disallow_negative_scale": "error",
            "disallow_unapplied_scale": "warning",
            "disallow_unapplied_rotation": None,
            "max_triangles": "warning",
            "max_vertices": "error",
            "max_material_slots_per_mesh": "warning",
            "min_dimension": "warning",
            "max_dimension": "warning",
        },
    },
    "web_gltf": {
        "description": "Web / AR glTF 2.0 & USDZ assets: strict Principled BSDF PBR, UVs, tighter triangle budget.",
        "limits": {
            "max_triangles": 50_000,
            "max_vertices": None,
            "max_material_slots_per_mesh": 8,
            "min_dimension": 1e-4,
            "max_dimension": None,
        },
        "rules": {
            "require_meshes": "error",
            "disallow_empty_mesh": "error",
            "non_finite_geometry": "error",
            "require_watertight": None,
            "disallow_non_manifold": "warning",
            "disallow_open_boundary": None,
            "disallow_inverted_normals": "error",
            "disallow_degenerate_faces": "warning",
            "disallow_zero_length_edges": "warning",
            "disallow_loose_geometry": "warning",
            "disallow_ngons": "warning",
            "require_single_component": None,
            "require_uvs": "error",
            "require_uv_in_unit_square": "warning",
            "disallow_zero_area_uv_faces": "warning",
            "require_materials": "error",
            "disallow_empty_material_slots": "error",
            "require_principled_bsdf": "error",
            "disallow_missing_textures": "error",
            "disallow_negative_scale": "error",
            "disallow_unapplied_scale": "warning",
            "disallow_unapplied_rotation": None,
            "max_triangles": "warning",
            "max_vertices": "error",
            "max_material_slots_per_mesh": "warning",
            "min_dimension": "warning",
            "max_dimension": "warning",
        },
    },
    "print_3d": {
        "description": "3D printing & fabrication (STL): watertight closed manifold, positive outward normals, no degenerate/loose geometry.",
        "limits": {
            "max_triangles": None,
            "max_vertices": None,
            "max_material_slots_per_mesh": None,
            "min_dimension": 1e-3,
            "max_dimension": 10.0,
        },
        "rules": {
            "require_meshes": "error",
            "disallow_empty_mesh": "error",
            "non_finite_geometry": "error",
            "require_watertight": "error",
            "disallow_non_manifold": "error",
            "disallow_open_boundary": "error",
            "disallow_inverted_normals": "error",
            "disallow_degenerate_faces": "error",
            "disallow_zero_length_edges": "warning",
            "disallow_loose_geometry": "error",
            "disallow_ngons": None,
            "require_single_component": None,
            "require_uvs": None,
            "require_uv_in_unit_square": None,
            "disallow_zero_area_uv_faces": None,
            "require_materials": None,
            "disallow_empty_material_slots": None,
            "require_principled_bsdf": None,
            "disallow_missing_textures": None,
            "disallow_negative_scale": "error",
            "disallow_unapplied_scale": "warning",
            "disallow_unapplied_rotation": None,
            "max_triangles": "error",
            "max_vertices": "error",
            "max_material_slots_per_mesh": None,
            "min_dimension": "warning",
            "max_dimension": "warning",
        },
    },
    "film_vfx": {
        "description": "Offline VFX & DCC interchange (USD): clean topology, valid textures, positive scale, unbounded polycount.",
        "limits": {
            "max_triangles": None,
            "max_vertices": None,
            "max_material_slots_per_mesh": None,
            "min_dimension": 1e-5,
            "max_dimension": None,
        },
        "rules": {
            "require_meshes": "error",
            "disallow_empty_mesh": "error",
            "non_finite_geometry": "error",
            "require_watertight": None,
            "disallow_non_manifold": "warning",
            "disallow_open_boundary": None,
            "disallow_inverted_normals": "error",
            "disallow_degenerate_faces": "warning",
            "disallow_zero_length_edges": "warning",
            "disallow_loose_geometry": "warning",
            "disallow_ngons": None,
            "require_single_component": None,
            "require_uvs": "warning",
            "require_uv_in_unit_square": None,
            "disallow_zero_area_uv_faces": "warning",
            "require_materials": "warning",
            "disallow_empty_material_slots": "warning",
            "require_principled_bsdf": None,
            "disallow_missing_textures": "error",
            "disallow_negative_scale": "error",
            "disallow_unapplied_scale": "warning",
            "disallow_unapplied_rotation": None,
            "max_triangles": "error",
            "max_vertices": "error",
            "max_material_slots_per_mesh": None,
            "min_dimension": "warning",
            "max_dimension": "warning",
        },
    },
    "raw_mesh": {
        "description": "Lightweight geometry interchange (OBJ, PLY): validates non-empty finite geometry with advisory topology checks.",
        "limits": {
            "max_triangles": None,
            "max_vertices": None,
            "max_material_slots_per_mesh": None,
            "min_dimension": None,
            "max_dimension": None,
        },
        "rules": {
            "require_meshes": "error",
            "disallow_empty_mesh": "error",
            "non_finite_geometry": "error",
            "require_watertight": None,
            "disallow_non_manifold": "warning",
            "disallow_open_boundary": None,
            "disallow_inverted_normals": "warning",
            "disallow_degenerate_faces": "warning",
            "disallow_zero_length_edges": None,
            "disallow_loose_geometry": "warning",
            "disallow_ngons": None,
            "require_single_component": None,
            "require_uvs": None,
            "require_uv_in_unit_square": None,
            "disallow_zero_area_uv_faces": None,
            "require_materials": None,
            "disallow_empty_material_slots": "warning",
            "require_principled_bsdf": None,
            "disallow_missing_textures": "warning",
            "disallow_negative_scale": "warning",
            "disallow_unapplied_scale": None,
            "disallow_unapplied_rotation": None,
            "max_triangles": "error",
            "max_vertices": "error",
            "max_material_slots_per_mesh": None,
            "min_dimension": "warning",
            "max_dimension": "warning",
        },
    },
}


def finding_brief(report: dict[str, Any], limit: int = 5) -> str:
    """The first findings an agent should read, codes plus the human message."""
    findings = report.get("findings") or []
    errors = [item for item in findings if item.get("severity") == "error"]
    warnings = [item for item in findings if item.get("severity") == "warning"]
    chosen = errors or warnings
    parts: list[str] = []
    for item in chosen[:limit]:
        obj = item.get("object")
        label = f"{item.get('code')}({obj})" if obj else str(item.get("code"))
        message = item.get("message")
        if isinstance(message, str) and message:
            label = f"{label}: {message}"
        parts.append(label)
    extra = len(chosen) - len(parts)
    text = "; ".join(parts)
    if extra:
        text = f"{text}; and {extra} more" if text else f"{extra} more"
    return text


class AssetValidationError(ValueError):
    """Raised when strict pre-export QA fails."""

    def __init__(self, report: dict[str, Any], *, preset_source: str | None = None) -> None:
        self.report = report
        errors = [f for f in report.get("findings", []) if f.get("severity") == "error"]
        warnings = [f for f in report.get("findings", []) if f.get("severity") == "warning"]
        brief = finding_brief(report)
        suffix = f": {brief}" if brief else ""
        source = f" ({preset_source})" if preset_source else ""
        super().__init__(
            f"Asset QA failed under preset {report.get('preset')!r}{source} "
            f"({len(errors)} error(s), {len(warnings)} warning(s)){suffix}"
        )


def _has_non_finite_geometry(obj: blinder.types.Object, obj_eval: blinder.types.Object, evaluated: bool) -> list[str]:
    reasons: list[str] = []
    mat = obj_eval.matrix_world
    for row in mat:
        for val in row:
            if not math.isfinite(float(val)):
                reasons.append("non_finite_matrix_world")
                break
        if reasons:
            break

    eval_mesh = None
    try:
        if evaluated:
            eval_mesh = obj_eval.to_mesh()
            mesh = eval_mesh
        else:
            mesh = obj.data
        for v in mesh.vertices:
            co = v.co
            if not (math.isfinite(co.x) and math.isfinite(co.y) and math.isfinite(co.z)):
                reasons.append("non_finite_vertex_coords")
                break
        active_uv = mesh.uv_layers.active
        if active_uv is not None:
            for item in active_uv.data:
                uv = item.uv
                if not (math.isfinite(uv.x) and math.isfinite(uv.y)):
                    reasons.append("non_finite_uv_coords")
                    break
    finally:
        if eval_mesh is not None:
            obj_eval.to_mesh_clear()

    return reasons


def _active_output_nodes(node_tree: blinder.types.NodeTree) -> list[blinder.types.Node]:
    outputs = [n for n in node_tree.nodes if n.type == "OUTPUT_MATERIAL"]
    active = [n for n in outputs if getattr(n, "is_active_output", False)]
    return active if active else outputs


def _upstream_nodes(
    start_sockets: Iterable[blinder.types.NodeSocket],
    *,
    _visited_trees: set[int] | None = None,
) -> list[blinder.types.Node]:
    import blinder
    visited: set[int] = set()
    visited_trees = set() if _visited_trees is None else _visited_trees
    queue: deque[blinder.types.Node] = deque()
    result: list[blinder.types.Node] = []

    for sock in start_sockets:
        for link in getattr(sock, "links", ()):
            src = link.from_node
            if src is not None and src.as_pointer() not in visited:
                visited.add(src.as_pointer())
                queue.append(src)

    while queue:
        node = queue.popleft()
        result.append(node)
        if node.type == "GROUP":
            sub_tree = getattr(node, "node_tree", None)
            if sub_tree is not None and sub_tree.as_pointer() not in visited_trees:
                visited_trees.add(sub_tree.as_pointer())
                group_outputs = [n for n in sub_tree.nodes if n.type == "GROUP_OUTPUT"]
                sub_sockets = [inp for out in group_outputs for inp in out.inputs]
                result.extend(_upstream_nodes(sub_sockets, _visited_trees=visited_trees))
        for inp in node.inputs:
            for link in getattr(inp, "links", ()):
                src = link.from_node
                if src is not None and src.as_pointer() not in visited:
                    visited.add(src.as_pointer())
                    queue.append(src)

    return result


def _inspect_material_graph(mat: blinder.types.Material) -> dict[str, Any]:
    """Inspect a material's node graph for Principled BSDF linkage and missing textures."""
    has_principled = False
    missing_textures: list[dict[str, Any]] = []

    if not mat.use_nodes or mat.node_tree is None:
        return {"has_principled_bsdf": False, "missing_textures": []}

    nt = mat.node_tree
    outputs = _active_output_nodes(nt)
    surface_sockets = [out.inputs["Surface"] for out in outputs if "Surface" in out.inputs]
    all_out_sockets = [inp for out in outputs for inp in out.inputs]

    surface_upstream = _upstream_nodes(surface_sockets)
    has_principled = any(n.type == "BSDF_PRINCIPLED" for n in surface_upstream)

    graph_nodes = _upstream_nodes(all_out_sockets) if all_out_sockets else list(nt.nodes)
    for node in graph_nodes:
        if node.type != "TEX_IMAGE":
            continue
        img = getattr(node, "image", None)
        if img is None:
            missing_textures.append(
                {
                    "material": mat.name,
                    "node": node.name,
                    "reason": "no_image_assigned",
                    "filepath": None,
                }
            )
            continue
        if img.packed_file is not None:
            continue
        if img.source == "FILE":
            raw_path = img.filepath or ""
            resolved = blinder.path.abspath(raw_path, library=img.library) if raw_path else ""
            if not raw_path or not os.path.isfile(resolved):
                missing_textures.append(
                    {
                        "material": mat.name,
                        "node": node.name,
                        "image": img.name,
                        "reason": "file_not_found",
                        "filepath": raw_path,
                    }
                )

    return {
        "has_principled_bsdf": has_principled,
        "missing_textures": missing_textures,
    }


def _add_finding(
    findings: list[dict[str, Any]],
    severity: str | None,
    code: str,
    message: str,
    *,
    obj_name: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    if severity is None:
        return
    findings.append(
        {
            "code": code,
            "severity": severity,
            "object": obj_name,
            "message": message,
            "details": details if details is not None else {},
        }
    )


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} must be a boolean")
    return value


def _require_positive_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0.0:
        raise ValueError(f"{label} must be a finite number > 0")
    return float(value)


def validate_asset(
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    *,
    preset: str = "game_realtime",
    evaluated: bool = True,
    max_triangles: int | None = None,
    max_vertices: int | None = None,
    min_dimension: float | None = None,
    max_dimension: float | None = None,
    max_material_slots_per_mesh: int | None = None,
    rules: dict[str, str | None] | None = None,
    fail_on_warnings: bool = False,
    include_mesh_reports: bool = False,
    allow_exact_uv_stacks: bool = True,
    cross_material_uv_overlaps: bool = False,
    max_uv_stretch: float = 8.0,
    max_texel_density_spread: float = 8.0,
    per_material_texel_density: bool = True,
    stacked_materials: list[Any] | None = None,
    tiled_uv_layers: list[Any] | None = None,
    check_frame_obstruction: bool = False,
    max_obstructed_fraction: float = 0.05,
    obstruction_grid: int = 8,
) -> dict[str, Any]:
    """Run deterministic pre-export QA validation on target objects (or the entire scene).

    Returns a JSON-serializable QA report with `passed`, `summary`, `checks`, and `findings`.
    """
    if not isinstance(preset, str) or preset not in QA_PRESETS:
        raise ValueError(f"Unknown QA preset {preset!r}. Expected one of {sorted(QA_PRESETS)}")

    preset_cfg = QA_PRESETS[preset]
    resolved_rules = dict(preset_cfg["rules"])
    resolved_limits = dict(preset_cfg["limits"])

    if max_triangles is not None:
        if not isinstance(max_triangles, int) or isinstance(max_triangles, bool) or max_triangles < 1:
            raise ValueError("'max_triangles' must be a positive integer")
        resolved_limits["max_triangles"] = max_triangles
        resolved_rules["max_triangles"] = "error"

    if max_vertices is not None:
        if not isinstance(max_vertices, int) or isinstance(max_vertices, bool) or max_vertices < 1:
            raise ValueError("'max_vertices' must be a positive integer")
        resolved_limits["max_vertices"] = max_vertices
        resolved_rules["max_vertices"] = "error"

    if max_material_slots_per_mesh is not None:
        if (
            not isinstance(max_material_slots_per_mesh, int)
            or isinstance(max_material_slots_per_mesh, bool)
            or max_material_slots_per_mesh < 1
        ):
            raise ValueError("'max_material_slots_per_mesh' must be a positive integer")
        resolved_limits["max_material_slots_per_mesh"] = max_material_slots_per_mesh
        resolved_rules["max_material_slots_per_mesh"] = "error"

    if min_dimension is not None:
        if (
            not isinstance(min_dimension, (int, float))
            or isinstance(min_dimension, bool)
            or not math.isfinite(float(min_dimension))
            or min_dimension < 0
        ):
            raise ValueError("'min_dimension' must be a finite non-negative number")
        resolved_limits["min_dimension"] = float(min_dimension)
        resolved_rules["min_dimension"] = "error"

    if max_dimension is not None:
        if (
            not isinstance(max_dimension, (int, float))
            or isinstance(max_dimension, bool)
            or not math.isfinite(float(max_dimension))
            or max_dimension <= 0
        ):
            raise ValueError("'max_dimension' must be a finite positive number")
        resolved_limits["max_dimension"] = float(max_dimension)
        resolved_rules["max_dimension"] = "error"

    check_frame_obstruction = _require_bool(check_frame_obstruction, "check_frame_obstruction")
    allow_exact_uv_stacks = _require_bool(allow_exact_uv_stacks, "allow_exact_uv_stacks")
    cross_material_uv_overlaps = _require_bool(cross_material_uv_overlaps, "cross_material_uv_overlaps")
    per_material_texel_density = _require_bool(per_material_texel_density, "per_material_texel_density")
    max_uv_stretch = _require_positive_float(max_uv_stretch, "max_uv_stretch")
    max_texel_density_spread = _require_positive_float(max_texel_density_spread, "max_texel_density_spread")
    if stacked_materials is not None and (isinstance(stacked_materials, (str, bytes)) or not isinstance(stacked_materials, (list, tuple))):
        raise TypeError("stacked_materials must be a list of material indices or names")
    if tiled_uv_layers is not None and (isinstance(tiled_uv_layers, (str, bytes)) or not isinstance(tiled_uv_layers, (list, tuple))):
        raise TypeError("tiled_uv_layers must be a list of UV layer names or indices")

    if rules is not None:
        if not isinstance(rules, dict):
            raise TypeError("'rules' must be a dict mapping rule name to 'error', 'warning', or None")
        for key, sev in rules.items():
            if key not in _VALID_RULE_KEYS:
                raise ValueError(f"Unknown QA rule {key!r}. Valid rules: {sorted(_VALID_RULE_KEYS)}")
            if sev not in _VALID_SEVERITIES:
                raise ValueError(f"Invalid severity {sev!r} for rule {key!r}; expected 'error', 'warning', or None")
            resolved_rules[key] = sev

    if targets is None:
        objs = api.list_objects()
    else:
        objs = api._resolve_objects(targets)
        if not objs:
            raise ValueError("targets must not be empty; pass targets=None to validate the entire scene")
        objs.sort(key=lambda o: o.name)

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()

    mesh_objs = [o for o in objs if o.type == "MESH" and o.data is not None]
    findings: list[dict[str, Any]] = []
    mesh_reports: list[dict[str, Any]] = []

    total_verts = 0
    total_tris = 0
    total_ngons = 0
    referenced_materials: set[str] = set()
    material_graph_cache: dict[int, dict[str, Any]] = {}

    scene_min = Vector((float("inf"), float("inf"), float("inf")))
    scene_max = Vector((float("-inf"), float("-inf"), float("-inf")))
    has_bounds = False

    if not mesh_objs:
        _add_finding(
            findings,
            resolved_rules["require_meshes"],
            "no_meshes",
            "No mesh objects found in target selection",
            details={"target_object_count": len(objs)},
        )

    for obj in mesh_objs:
        obj_eval = obj.evaluated_get(depsgraph) if evaluated else obj

        # Guard against NaN / Inf vertex coordinates or transform matrices first.
        non_finite = _has_non_finite_geometry(obj, obj_eval, evaluated=evaluated)
        if non_finite:
            _add_finding(
                findings,
                resolved_rules["non_finite_geometry"],
                "non_finite_geometry",
                f"Mesh {obj.name!r} contains NaN/Inf coordinates or transform values",
                obj_name=obj.name,
                details={"reasons": non_finite},
            )
            continue

        rep = inspect.inspect_mesh_geometry(
            obj,
            evaluated=evaluated,
            _depsgraph=depsgraph,
            allow_exact_uv_stacks=allow_exact_uv_stacks,
            cross_material=cross_material_uv_overlaps,
            stacked_materials=None if stacked_materials is None else list(stacked_materials),
            tiled_uv_layers=None if tiled_uv_layers is None else list(tiled_uv_layers),
        )
        if include_mesh_reports:
            mesh_reports.append(rep)

        counts = rep["counts"]
        topo = rep["topology"]
        metrics = rep["metrics"]
        uvs = rep["uvs"]
        shading = rep["shading"]
        xform = rep["transform"]

        verts = counts["vertices"]
        faces = counts["faces"]
        tris = counts["triangles"]
        ngons = counts["ngons"]
        total_verts += verts
        total_tris += tris
        total_ngons += ngons

        if verts > 0:
            b = metrics["bounds_world"]
            bmin = Vector(b["min"])
            bmax = Vector(b["max"])
            scene_min.x = min(scene_min.x, bmin.x)
            scene_min.y = min(scene_min.y, bmin.y)
            scene_min.z = min(scene_min.z, bmin.z)
            scene_max.x = max(scene_max.x, bmax.x)
            scene_max.y = max(scene_max.y, bmax.y)
            scene_max.z = max(scene_max.z, bmax.z)
            has_bounds = True

        if verts == 0 or faces == 0:
            _add_finding(
                findings,
                resolved_rules["disallow_empty_mesh"],
                "empty_mesh",
                f"Mesh {obj.name!r} has no faces ({verts} verts, {faces} faces)",
                obj_name=obj.name,
                details={"vertices": verts, "faces": faces},
            )
            continue

        if not topo["is_watertight"]:
            _add_finding(
                findings,
                resolved_rules["require_watertight"],
                "not_watertight",
                f"Mesh {obj.name!r} is not watertight (boundary_edges={topo['boundary_edges']}, "
                f"non_manifold_edges={topo['non_manifold_edges']}, non_manifold_verts={topo['non_manifold_verts']})",
                obj_name=obj.name,
                details={
                    "boundary_edges": topo["boundary_edges"],
                    "non_manifold_edges": topo["non_manifold_edges"],
                    "non_manifold_verts": topo["non_manifold_verts"],
                    "non_contiguous_edges": topo["non_contiguous_edges"],
                    "loose_vertices": counts["loose_vertices"],
                    "loose_edges": counts["loose_edges"],
                },
            )

        if not topo["is_manifold"]:
            _add_finding(
                findings,
                resolved_rules["disallow_non_manifold"],
                "non_manifold",
                f"Mesh {obj.name!r} has non-manifold topology "
                f"(edges={topo['non_manifold_edges']}, verts={topo['non_manifold_verts']}, "
                f"non_contiguous={topo['non_contiguous_edges']})",
                obj_name=obj.name,
                details={
                    "non_manifold_edges": topo["non_manifold_edges"],
                    "non_manifold_verts": topo["non_manifold_verts"],
                    "non_contiguous_edges": topo["non_contiguous_edges"],
                },
            )

        if topo["boundary_edges"] > 0:
            _add_finding(
                findings,
                resolved_rules["disallow_open_boundary"],
                "open_boundary",
                f"Mesh {obj.name!r} has {topo['boundary_edges']} open boundary edge(s)",
                obj_name=obj.name,
                details={"boundary_edges": topo["boundary_edges"]},
            )

        if metrics["inverted_normals_suspected"]:
            _add_finding(
                findings,
                resolved_rules["disallow_inverted_normals"],
                "inverted_normals",
                f"Watertight mesh {obj.name!r} has negative signed volume ({metrics['signed_volume']}), indicating inward-facing normals",
                obj_name=obj.name,
                details={"signed_volume": metrics["signed_volume"]},
            )

        if topo["degenerate_faces"] > 0:
            _add_finding(
                findings,
                resolved_rules["disallow_degenerate_faces"],
                "degenerate_faces",
                f"Mesh {obj.name!r} has {topo['degenerate_faces']} degenerate zero-area face(s)",
                obj_name=obj.name,
                details={"degenerate_faces": topo["degenerate_faces"]},
            )

        if topo["zero_length_edges"] > 0:
            _add_finding(
                findings,
                resolved_rules["disallow_zero_length_edges"],
                "zero_length_edges",
                f"Mesh {obj.name!r} has {topo['zero_length_edges']} zero-length edge(s)",
                obj_name=obj.name,
                details={"zero_length_edges": topo["zero_length_edges"]},
            )

        if counts["loose_vertices"] > 0 or counts["loose_edges"] > 0:
            _add_finding(
                findings,
                resolved_rules["disallow_loose_geometry"],
                "loose_geometry",
                f"Mesh {obj.name!r} has loose geometry ({counts['loose_vertices']} loose vert(s), {counts['loose_edges']} loose edge(s))",
                obj_name=obj.name,
                details={"loose_vertices": counts["loose_vertices"], "loose_edges": counts["loose_edges"]},
            )

        if ngons > 0:
            _add_finding(
                findings,
                resolved_rules["disallow_ngons"],
                "ngons",
                f"Mesh {obj.name!r} contains {ngons} n-gon face(s) (>4 vertices)",
                obj_name=obj.name,
                details={"ngons": ngons},
            )

        if topo["connected_components"] > 1:
            _add_finding(
                findings,
                resolved_rules["require_single_component"],
                "multiple_components",
                f"Mesh {obj.name!r} has {topo['connected_components']} disconnected shell(s)",
                obj_name=obj.name,
                details={"connected_components": topo["connected_components"]},
            )

        # UV checks
        if not uvs["has_uvs"]:
            _add_finding(
                findings,
                resolved_rules["require_uvs"],
                "missing_uvs",
                f"Mesh {obj.name!r} has no UV map",
                obj_name=obj.name,
            )
        else:
            layer_details = []
            for layer_name, layer_info in (uvs.get("by_layer") or {}).items():
                if not isinstance(layer_info, dict):
                    continue
                layer_details.append(
                    {
                        "name": layer_name,
                        "index": layer_info.get("index"),
                        "role": layer_info.get("role"),
                        "tiled": bool(layer_info.get("tiled")),
                        "unit_square_enforced": bool(layer_info.get("unit_square_enforced")),
                        "out_of_unit_square": bool(layer_info.get("out_of_unit_square")),
                    }
                )
            if uvs["out_of_unit_square"]:
                _add_finding(
                    findings,
                    resolved_rules["require_uv_in_unit_square"],
                    "uv_out_of_unit_square",
                    f"Mesh {obj.name!r} has UV coordinates outside [0, 1] on a primary atlas layer",
                    obj_name=obj.name,
                    details={"uv_bounds": uvs["bounds"], "layers": layer_details},
                )
            if uvs["zero_area_uv_faces"] > 0:
                _add_finding(
                    findings,
                    resolved_rules["disallow_zero_area_uv_faces"],
                    "zero_area_uv_faces",
                    f"Mesh {obj.name!r} has {uvs['zero_area_uv_faces']} degenerate zero-area UV face(s)",
                    obj_name=obj.name,
                    details={"zero_area_uv_faces": uvs["zero_area_uv_faces"]},
                )
            by_material = uvs.get("by_material") if isinstance(uvs.get("by_material"), dict) else {}
            emitted_overlap = False
            for entry in by_material.values():
                if not isinstance(entry, dict):
                    continue
                overlap = int(entry.get("overlapping_uv_faces") or 0)
                if overlap <= 0:
                    continue
                emitted_overlap = True
                mat_name = entry.get("material")
                mat_index = entry.get("material_index")
                label = mat_name if mat_name else f"slot {mat_index}"
                _add_finding(
                    findings,
                    resolved_rules.get("disallow_overlapping_uvs", "warning"),
                    "overlapping_uvs",
                    f"Mesh {obj.name!r} material {label!r} has {overlap} UV face(s) that overlap another island",
                    obj_name=obj.name,
                    details={
                        "material": mat_name,
                        "material_index": mat_index,
                        "offending_faces": list(entry.get("offending_faces") or []),
                        "offending_islands": list(entry.get("offending_islands") or []),
                        "exact_stack_faces": int(entry.get("exact_stack_faces") or 0),
                        "unintentional_overlap_faces": int(entry.get("unintentional_overlap_faces") or 0),
                        "overlapping_uv_faces": overlap,
                    },
                )
            if not emitted_overlap:
                overlap = int(uvs.get("overlapping_uv_faces") or 0)
                if overlap > 0:
                    _add_finding(
                        findings,
                        resolved_rules.get("disallow_overlapping_uvs", "warning"),
                        "overlapping_uvs",
                        f"Mesh {obj.name!r} has {overlap} UV face(s) that overlap another island",
                        obj_name=obj.name,
                        details={
                            "overlapping_uv_faces": overlap,
                            "exact_stack_faces": int(uvs.get("exact_stack_faces") or 0),
                            "unintentional_overlap_faces": int(uvs.get("unintentional_overlap_faces") or 0),
                        },
                    )
            stretch_targets: list[tuple[str | None, int | None, dict[str, Any]]] = []
            density_targets: list[tuple[str | None, int | None, dict[str, Any]]] = []
            if per_material_texel_density and by_material:
                for entry in by_material.values():
                    if not isinstance(entry, dict):
                        continue
                    stretch_targets.append(
                        (entry.get("material"), entry.get("material_index"), entry.get("stretch") if isinstance(entry.get("stretch"), dict) else {})
                    )
                    density_targets.append(
                        (
                            entry.get("material"),
                            entry.get("material_index"),
                            entry.get("texel_density") if isinstance(entry.get("texel_density"), dict) else {},
                        )
                    )
            else:
                stretch_targets.append((None, None, uvs.get("stretch") if isinstance(uvs.get("stretch"), dict) else {}))
                density_targets.append(
                    (None, None, uvs.get("texel_density") if isinstance(uvs.get("texel_density"), dict) else {})
                )
            for mat_name, mat_index, stretch in stretch_targets:
                stretch_ratio = float(stretch.get("p95_over_median") or 1.0)
                if stretch_ratio > max_uv_stretch:
                    where = f" material {mat_name!r}" if mat_name else ""
                    _add_finding(
                        findings,
                        resolved_rules.get("disallow_uv_stretch", "warning"),
                        "uv_stretch",
                        f"Mesh {obj.name!r}{where} UV stretch p95/median is {stretch_ratio:.3g}",
                        obj_name=obj.name,
                        details={"stretch": stretch, "material": mat_name, "material_index": mat_index, "max_uv_stretch": max_uv_stretch},
                    )
            for mat_name, mat_index, density in density_targets:
                density_spread = float(density.get("spread") or 1.0)
                if density_spread > max_texel_density_spread:
                    where = f" material {mat_name!r}" if mat_name else ""
                    _add_finding(
                        findings,
                        resolved_rules.get("disallow_texel_density_spread", "warning"),
                        "texel_density_spread",
                        f"Mesh {obj.name!r}{where} texel density max/min is {density_spread:.3g}",
                        obj_name=obj.name,
                        details={
                            "texel_density": density,
                            "material": mat_name,
                            "material_index": mat_index,
                            "max_texel_density_spread": max_texel_density_spread,
                            "per_material": per_material_texel_density,
                        },
                    )

        # Material & texture checks. `shading` already read the evaluated mesh,
        # so Geometry Nodes Set Material counts even when the object slots are empty.
        mat_names = list(shading.get("materials") or [])
        empty_slot_indices = [idx for idx, name in enumerate(mat_names) if not name]
        non_empty_mats = []
        for name in mat_names:
            if not name:
                continue
            mat = blinder.data.materials.get(name)
            if mat is None:
                continue
            non_empty_mats.append(mat)
            referenced_materials.add(mat.name)

        if not shading["has_material"]:
            _add_finding(
                findings,
                resolved_rules["require_materials"],
                "missing_material",
                f"Mesh {obj.name!r} has no assigned material",
                obj_name=obj.name,
            )

        if empty_slot_indices:
            _add_finding(
                findings,
                resolved_rules["disallow_empty_material_slots"],
                "empty_material_slot",
                f"Mesh {obj.name!r} has {len(empty_slot_indices)} empty material slot(s)",
                obj_name=obj.name,
                details={"empty_slots": empty_slot_indices},
            )

        slot_limit = resolved_limits.get("max_material_slots_per_mesh")
        if slot_limit is not None and len(mat_names) > slot_limit:
            _add_finding(
                findings,
                resolved_rules["max_material_slots_per_mesh"],
                "too_many_material_slots",
                f"Mesh {obj.name!r} has {len(mat_names)} material slots (limit: {slot_limit})",
                obj_name=obj.name,
                details={"material_slots": len(mat_names), "limit": slot_limit},
            )

        for mat in non_empty_mats:
            ptr = mat.as_pointer()
            ginfo = material_graph_cache.get(ptr)
            if ginfo is None:
                ginfo = _inspect_material_graph(mat)
                material_graph_cache[ptr] = ginfo
            if not ginfo["has_principled_bsdf"]:
                _add_finding(
                    findings,
                    resolved_rules["require_principled_bsdf"],
                    "missing_principled_bsdf",
                    f"Material {mat.name!r} on {obj.name!r} does not connect a Principled BSDF to Material Output",
                    obj_name=obj.name,
                    details={"material": mat.name},
                )
            for tex_issue in ginfo["missing_textures"]:
                _add_finding(
                    findings,
                    resolved_rules["disallow_missing_textures"],
                    "missing_texture",
                    f"Material {mat.name!r} on {obj.name!r} has missing texture on node {tex_issue['node']!r} ({tex_issue['reason']})",
                    obj_name=obj.name,
                    details=tex_issue,
                )

        # Transform checks
        if xform["has_negative_scale"]:
            _add_finding(
                findings,
                resolved_rules["disallow_negative_scale"],
                "negative_scale",
                f"Object {obj.name!r} has negative scale {xform['scale']} (flips face winding in downstream engines)",
                obj_name=obj.name,
                details={"scale": xform["scale"]},
            )
        elif xform["has_unapplied_scale"]:
            _add_finding(
                findings,
                resolved_rules["disallow_unapplied_scale"],
                "unapplied_scale",
                f"Object {obj.name!r} has non-unit scale {xform['scale']}",
                obj_name=obj.name,
                details={"scale": xform["scale"]},
            )

        if xform["has_unapplied_rotation"]:
            _add_finding(
                findings,
                resolved_rules["disallow_unapplied_rotation"],
                "unapplied_rotation",
                f"Object {obj.name!r} has unapplied rotation {xform['rotation_euler']}",
                obj_name=obj.name,
                details={"rotation_euler": xform["rotation_euler"]},
            )

    # Asset-wide budget and dimension checks.
    tri_limit = resolved_limits.get("max_triangles")
    if tri_limit is not None and total_tris > tri_limit:
        _add_finding(
            findings,
            resolved_rules["max_triangles"],
            "triangle_budget_exceeded",
            f"Total triangle count {total_tris} exceeds limit {tri_limit}",
            details={"triangles": total_tris, "limit": tri_limit},
        )

    vert_limit = resolved_limits.get("max_vertices")
    if vert_limit is not None and total_verts > vert_limit:
        _add_finding(
            findings,
            resolved_rules["max_vertices"],
            "vertex_budget_exceeded",
            f"Total vertex count {total_verts} exceeds limit {vert_limit}",
            details={"vertices": total_verts, "limit": vert_limit},
        )

    bounds_world: dict[str, Any] | None = None
    max_dim = 0.0
    if has_bounds:
        dims = scene_max - scene_min
        center = (scene_min + scene_max) * 0.5
        max_dim = float(max(dims.x, dims.y, dims.z))
        bounds_world = {
            "min": [round(scene_min.x, 6), round(scene_min.y, 6), round(scene_min.z, 6)],
            "max": [round(scene_max.x, 6), round(scene_max.y, 6), round(scene_max.z, 6)],
            "center": [round(center.x, 6), round(center.y, 6), round(center.z, 6)],
            "dimensions": [round(dims.x, 6), round(dims.y, 6), round(dims.z, 6)],
        }
        min_dim_limit = resolved_limits.get("min_dimension")
        if min_dim_limit is not None and max_dim < min_dim_limit:
            _add_finding(
                findings,
                resolved_rules["min_dimension"],
                "dimension_too_small",
                f"Asset max dimension {max_dim:.6g}m is smaller than minimum {min_dim_limit}m",
                details={"max_dimension": round(max_dim, 6), "min_dimension": min_dim_limit},
            )
        max_dim_limit = resolved_limits.get("max_dimension")
        if max_dim_limit is not None and max_dim > max_dim_limit:
            _add_finding(
                findings,
                resolved_rules["max_dimension"],
                "dimension_too_large",
                f"Asset max dimension {max_dim:.6g}m exceeds maximum {max_dim_limit}m",
                details={"max_dimension": round(max_dim, 6), "max_dimension_limit": max_dim_limit},
            )

    severity_order = {"error": 0, "warning": 1}
    findings.sort(key=lambda f: (severity_order.get(f["severity"], 2), f["object"] or "", f["code"]))

    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    passed = (error_count == 0) and (not fail_on_warnings or warning_count == 0)

    report: dict[str, Any] = {
        "passed": passed,
        "preset": preset,
        "evaluated": bool(evaluated),
        "fail_on_warnings": bool(fail_on_warnings),
        "uv_options": {
            "allow_exact_uv_stacks": allow_exact_uv_stacks,
            "cross_material_uv_overlaps": cross_material_uv_overlaps,
            "max_uv_stretch": max_uv_stretch,
            "max_texel_density_spread": max_texel_density_spread,
            "per_material_texel_density": per_material_texel_density,
            "stacked_materials": None if stacked_materials is None else list(stacked_materials),
            "tiled_uv_layers": None if tiled_uv_layers is None else list(tiled_uv_layers),
        },
        "target_objects": [o.name for o in objs],
        "summary": {
            "mesh_count": len(mesh_objs),
            "total_vertices": total_verts,
            "total_triangles": total_tris,
            "total_ngons": total_ngons,
            "material_count": len(referenced_materials),
            "error_count": error_count,
            "warning_count": warning_count,
            "bounds_world": bounds_world,
            "max_dimension": round(max_dim, 6),
        },
        "checks": {
            "limits": resolved_limits,
            "rules": resolved_rules,
        },
        "findings": findings,
    }
    if include_mesh_reports:
        report["meshes"] = mesh_reports
    if check_frame_obstruction:
        from .render import check_frame_obstruction as _check_frame_obstruction

        report["frame_obstruction"] = _check_frame_obstruction(
            targets,
            grid=obstruction_grid,
            max_obstructed_fraction=max_obstructed_fraction,
        )
    return report


__all__ = [
    "AssetValidationError",
    "QA_PRESETS",
    "finding_brief",
    "validate_asset",
]

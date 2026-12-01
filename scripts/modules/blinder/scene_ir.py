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
import os
from typing import Any

import bpy

from . import api, export, inspect as inspect_mod, nodes, spatial

SCENE_IR_VERSION = "1.0"
_SCENE_IR_PROP = "blinder_scene_ir"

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

_VALID_OBJECT_KINDS = frozenset(set(_PRIMITIVE_BUILDERS.keys()) | {"mesh", "import"})
_VALID_CONSTRAINT_TYPES = frozenset({"snap_to_ground", "place_on_top", "align"})


def _vec3(val: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if val is None:
        return default
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        raise ValueError(f"Expected 3-element vector, got {val!r}")
    return (float(val[0]), float(val[1]), float(val[2]))


def _round_vec(vec: Any, ndigits: int = 6) -> list[float]:
    return [round(float(v), ndigits) for v in vec]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_scene_ir(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a Scene IR dict without mutating the scene."""
    if not isinstance(spec, dict):
        raise TypeError("Scene IR spec must be a dict")

    ver = str(spec.get("schema_version", SCENE_IR_VERSION))
    if ver != SCENE_IR_VERSION:
        raise ValueError(f"Unsupported schema_version {ver!r} (expected {SCENE_IR_VERSION!r})")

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
        kind = obj_def.get("kind")
        if kind not in _VALID_OBJECT_KINDS:
            raise ValueError(
                f"Object {name!r} has unknown kind {kind!r}. Valid kinds: {sorted(_VALID_OBJECT_KINDS)}"
            )
        if kind == "mesh":
            if not isinstance(obj_def.get("verts"), list) or not isinstance(obj_def.get("faces"), list):
                raise ValueError(f"Mesh object {name!r} requires 'verts' and 'faces' lists")
        elif kind == "import":
            fp = obj_def.get("filepath")
            if not isinstance(fp, str) or not fp.strip():
                raise ValueError(f"Import object {name!r} requires a non-empty 'filepath'")
        mat_ref = obj_def.get("material")
        if mat_ref is not None and not isinstance(mat_ref, str):
            raise TypeError(f"Object {name!r} 'material' must be a string or null")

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

    exports = spec.get("exports", [])
    if not isinstance(exports, list):
        raise TypeError("'exports' must be a list")
    for idx, ex in enumerate(exports):
        if not isinstance(ex, dict) or not ex.get("filepath"):
            raise ValueError(f"exports[{idx}] must be a dict with 'filepath'")

    normalized = {
        "schema_version": SCENE_IR_VERSION,
        "name": str(spec.get("name", "blinder_scene")),
        "units": str(spec.get("units", "meters")),
        "qa_preset": str(spec.get("qa_preset", "web_gltf")),
        "materials": copy.deepcopy(materials),
        "objects": copy.deepcopy(objects),
        "constraints": copy.deepcopy(constraints),
        "exports": copy.deepcopy(exports),
    }
    return normalized


def _resolve_rel_path(filepath: str, base_dir: str | None) -> str:
    if os.path.isabs(filepath) or not base_dir:
        return os.path.abspath(filepath)
    return os.path.abspath(os.path.join(base_dir, filepath))


def _build_material(mat_name: str, mat_def: dict[str, Any]) -> bpy.types.Material:
    if "preset" in mat_def:
        params = mat_def.get("params") if "params" in mat_def else mat_def.get("overrides")
        res = nodes.create_material_preset(mat_def["preset"], name=mat_name, params=params, replace=True)
        return bpy.data.materials[res["material"]]
    if "pbr" in mat_def:
        pbr = dict(mat_def["pbr"])
        if "base_color" in pbr and isinstance(pbr["base_color"], list):
            pbr["base_color"] = tuple(float(c) for c in pbr["base_color"])
        if "emission_color" in pbr and isinstance(pbr["emission_color"], list):
            pbr["emission_color"] = tuple(float(c) for c in pbr["emission_color"])
        return api.create_pbr_material(mat_name, **pbr)
    if "graph" in mat_def:
        res = nodes.build_shader_graph(mat_name, mat_def["graph"], replace=True)
        return bpy.data.materials[res["material"]]
    raise ValueError(f"Unsupported material definition for {mat_name!r}")


def _build_object(
    obj_def: dict[str, Any],
    *,
    base_dir: str | None,
    materials_map: dict[str, bpy.types.Material],
) -> bpy.types.Object:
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
        obj = builder(name, **call_kwargs)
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
        if isinstance(obj_def.get("uvs"), list) and len(obj_def["uvs"]) == len(obj.data.loops):
            uv_layer = obj.data.uv_layers.active or obj.data.uv_layers.new(name="UVMap")
            for idx_loop, uv in enumerate(obj_def["uvs"]):
                uv_layer.data[idx_loop].uv = (float(uv[0]), float(uv[1]))

    for mod_def in obj_def.get("modifiers") or []:
        if not isinstance(mod_def, dict) or not mod_def.get("type"):
            raise ValueError(f"Invalid modifier spec on {name!r}: {mod_def!r}")
        mod_params = dict(mod_def.get("params") or {})
        mod = api.add_modifier(obj, mod_def["type"], name=mod_def.get("name"), **mod_params)
        if mod_def.get("apply"):
            api.apply_modifier(obj, mod.name)

    for gn_def in obj_def.get("geometry_nodes") or []:
        if not isinstance(gn_def, dict) or not isinstance(gn_def.get("spec"), dict):
            raise ValueError(f"Invalid geometry_nodes spec on {name!r}: {gn_def!r}")
        gn_name = str(gn_def.get("name") or f"{name}_GN")
        group_name = str(gn_def.get("group_name") or gn_name)
        gn_inputs = gn_def.get("inputs") if "inputs" in gn_def else gn_def.get("modifier_inputs")
        nodes.build_geometry_nodes(
            group_name,
            gn_def["spec"],
            target=obj,
            modifier_name=gn_name,
            modifier_inputs=gn_inputs if isinstance(gn_inputs, dict) else None,
            apply_modifier=bool(gn_def.get("apply_modifier", False)),
            replace=True,
        )

    if obj.type == "MESH":
        uv_mode = obj_def.get("uv_project")
        if uv_mode == "smart":
            api.uv_smart_project(obj)
        elif uv_mode == "unwrap":
            api.uv_unwrap(obj)

    mat_ref = obj_def.get("material")
    if mat_ref is not None:
        mat = materials_map.get(mat_ref) or bpy.data.materials.get(mat_ref)
        if mat is None:
            raise KeyError(f"Object {name!r} references unknown material {mat_ref!r}")
        if obj.type == "MESH":
            api.assign_material(obj, mat)

    return obj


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
    raise ValueError(f"Unknown constraint type: {ctype!r}")


def compile_scene_ir(
    spec: dict[str, Any],
    *,
    clear: bool = True,
    base_dir: str | None = None,
    run_exports: bool = False,
) -> dict[str, Any]:
    """Compile a declarative Scene IR dict into the live Blinder scene."""
    normalized = validate_scene_ir(spec)

    # Pre-validate material references before mutating the scene so bad specs fail cleanly.
    defined_mats = set(normalized["materials"].keys())
    existing_mats = set(bpy.data.materials.keys()) if not clear else set()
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

    created_objs: list[bpy.types.Object] = []
    created_mats: list[bpy.types.Material] = []

    if clear:
        api.clear_scene()

    try:
        materials_map: dict[str, bpy.types.Material] = {}
        for mat_name, mat_def in normalized["materials"].items():
            mat = _build_material(mat_name, mat_def)
            materials_map[mat_name] = mat
            created_mats.append(mat)

        objects_map: dict[str, bpy.types.Object] = {}
        with api.batch():
            for obj_def in normalized["objects"]:
                obj = _build_object(obj_def, base_dir=base_dir, materials_map=materials_map)
                objects_map[obj_def["name"]] = obj
                created_objs.append(obj)

            # Resolve parent links once all objects exist.
            for obj_def in normalized["objects"]:
                parent_name = obj_def.get("parent")
                if parent_name:
                    child = objects_map[obj_def["name"]]
                    parent = objects_map.get(parent_name) or api.get_object(parent_name)
                    api.set_parent(child, parent, keep_transform=True)

        api.sync()

        constraints_applied: list[dict[str, Any]] = []
        for c in normalized["constraints"]:
            constraints_applied.append(_apply_constraint(c))

        api.sync()

        if bpy.context.scene is not None:
            bpy.context.scene[_SCENE_IR_PROP] = json.dumps(normalized)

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
            "schema_version": SCENE_IR_VERSION,
            "name": normalized["name"],
            "materials_created": list(materials_map.keys()),
            "objects_created": list(objects_map.keys()),
            "constraints_applied": constraints_applied,
            "scene_bounds": scene_info.get("bounds"),
            "object_count": scene_info.get("object_count", len(objects_map)),
            "exports": export_results,
        }
    except Exception:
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
                        bpy.data.materials.remove(mat)
                except Exception:
                    pass
        raise


def _stored_scene_ir() -> dict[str, Any] | None:
    scene = bpy.context.scene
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


def _extract_modifier_params(mod: bpy.types.Modifier) -> dict[str, Any]:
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


def extract_scene_ir(*, include_node_graphs: bool = True) -> dict[str, Any]:
    """Extract the current live Blinder scene into a plain-text `.blinder.json` Scene IR dict.

    Preserves parametric primitives & constraints for objects compiled from a Scene IR,
    while syncing live transforms, materials, modifiers, Geometry Nodes, and any newly
    created meshes so round-trip `extract_scene_ir` -> `compile_scene_ir` is lossless.
    """
    api.sync()
    stored = _stored_scene_ir() or {}
    stored_objs_by_name = {
        o["name"]: o
        for o in (stored.get("objects") or [])
        if isinstance(o, dict) and isinstance(o.get("name"), str)
    }
    stored_mats = stored.get("materials") if isinstance(stored.get("materials"), dict) else {}

    materials_out: dict[str, Any] = {}
    for mat in bpy.data.materials:
        if mat.name in stored_mats and not include_node_graphs:
            materials_out[mat.name] = copy.deepcopy(stored_mats[mat.name])
            continue
        if mat.use_nodes and mat.node_tree is not None:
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
        base_rec = copy.deepcopy(stored_objs_by_name.get(obj.name, {}))
        entry: dict[str, Any] = {"name": obj.name}

        if base_rec and base_rec.get("kind") in _VALID_OBJECT_KINDS:
            entry["kind"] = base_rec["kind"]
            if "params" in base_rec:
                entry["params"] = base_rec["params"]
            if "filepath" in base_rec:
                entry["filepath"] = base_rec["filepath"]
            if "uv_project" in base_rec:
                entry["uv_project"] = base_rec["uv_project"]
            if "apply_scale" in base_rec:
                entry["apply_scale"] = base_rec["apply_scale"]
            if base_rec["kind"] == "mesh" and obj.type == "MESH":
                mesh = obj.data
                entry["verts"] = [_round_vec(v.co) for v in mesh.vertices]
                entry["faces"] = [list(p.vertices) for p in mesh.polygons]
                if mesh.uv_layers.active is not None and len(mesh.uv_layers.active.data) == len(mesh.loops):
                    entry["uvs"] = [[round(float(d.uv[0]), 5), round(float(d.uv[1]), 5)] for d in mesh.uv_layers.active.data]
            elif obj.type == "MESH" and (
                base_rec.get("apply_scale")
                or any(
                    isinstance(g, dict) and g.get("apply_modifier")
                    for g in (base_rec.get("geometry_nodes") or [])
                )
            ):
                # Geometry already has scale or applied GN baked into vertices; extract mesh directly
                # so save -> load round-trip preserves exact geometry and UVs.
                mesh = obj.data
                entry["kind"] = "mesh"
                entry.pop("params", None)
                entry.pop("apply_scale", None)
                entry["verts"] = [_round_vec(v.co) for v in mesh.vertices]
                entry["faces"] = [list(p.vertices) for p in mesh.polygons]
                if mesh.uv_layers.active is not None and len(mesh.uv_layers.active.data) == len(mesh.loops):
                    entry["uvs"] = [[round(float(d.uv[0]), 5), round(float(d.uv[1]), 5)] for d in mesh.uv_layers.active.data]
        elif obj.type == "MESH":
            mesh = obj.data
            entry["kind"] = "mesh"
            entry["verts"] = [_round_vec(v.co) for v in mesh.vertices]
            entry["faces"] = [list(p.vertices) for p in mesh.polygons]
            if mesh.uv_layers.active is not None and len(mesh.uv_layers.active.data) == len(mesh.loops):
                entry["uvs"] = [[round(float(d.uv[0]), 5), round(float(d.uv[1]), 5)] for d in mesh.uv_layers.active.data]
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

        entry["location"] = _round_vec(obj.location)
        entry["rotation"] = _round_vec(obj.rotation_euler)
        if obj.type not in ("CAMERA", "LIGHT"):
            entry["scale"] = _round_vec(obj.scale)

        if obj.parent is not None:
            entry["parent"] = obj.parent.name

        if obj.type == "MESH":
            if obj.data.polygons:
                entry["shade_smooth"] = bool(obj.data.polygons[0].use_smooth)
            if obj.data.materials and obj.data.materials[0] is not None:
                entry["material"] = obj.data.materials[0].name
            elif base_rec.get("material"):
                entry["material"] = base_rec["material"]

            mods_out: list[dict[str, Any]] = []
            gn_out: list[dict[str, Any]] = []
            for mod in obj.modifiers:
                if mod.type == "NODES" and mod.node_group is not None and include_node_graphs:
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
                elif mod.type != "NODES":
                    mods_out.append(
                        {
                            "type": mod.type,
                            "name": mod.name,
                            "params": _extract_modifier_params(mod),
                        }
                    )
            if mods_out:
                entry["modifiers"] = mods_out
            if gn_out:
                entry["geometry_nodes"] = gn_out

        objects_out.append(entry)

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

    return {
        "schema_version": SCENE_IR_VERSION,
        "name": str(stored.get("name", bpy.context.scene.name if bpy.context.scene else "blinder_scene")),
        "units": str(stored.get("units", "meters")),
        "qa_preset": str(stored.get("qa_preset", "web_gltf")),
        "materials": materials_out,
        "objects": objects_out,
        "constraints": constraints_out,
        "exports": copy.deepcopy(stored.get("exports", [])),
    }


def save_scene_ir(
    filepath: str,
    *,
    spec: dict[str, Any] | None = None,
    include_node_graphs: bool = True,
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

    doc = validate_scene_ir(spec) if spec is not None else extract_scene_ir(include_node_graphs=include_node_graphs)
    raw = (json.dumps(doc, indent=2, sort_keys=False) + "\n").encode("utf-8")
    with open(abs_path, "wb") as fh:
        fh.write(raw)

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
      - `set_exports`: replace entire exports list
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
        "set_exports",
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

    by_name = {o["name"]: i for i, o in enumerate(doc["objects"])}
    for obj_patch in patch.get("upsert_objects") or []:
        if not isinstance(obj_patch, dict) or not obj_patch.get("name"):
            raise ValueError(f"Each upsert_objects entry must have a 'name': {obj_patch!r}")
        oname = obj_patch["name"]
        if oname in by_name:
            idx = by_name[oname]
            merged = copy.deepcopy(doc["objects"][idx])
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
    if "set_exports" in patch:
        doc["exports"] = copy.deepcopy(patch["set_exports"])

    doc = validate_scene_ir(doc)
    diff = diff_scene_ir(before, doc)

    saved_info = None
    if src_path is not None and save:
        saved_info = save_scene_ir(src_path, spec=doc)

    compiled_info = None
    if recompile:
        base_dir = os.path.dirname(src_path) if src_path else None
        compiled_info = compile_scene_ir(doc, clear=clear, base_dir=base_dir)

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
        "exports_changed": a["exports"] != b["exports"],
    }


__all__ = [
    "SCENE_IR_VERSION",
    "compile_scene_ir",
    "diff_scene_ir",
    "extract_scene_ir",
    "load_scene_ir",
    "patch_scene_ir",
    "save_scene_ir",
    "validate_scene_ir",
]

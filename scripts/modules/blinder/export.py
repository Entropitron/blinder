# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Standardized multi-format export profiles and QA-gated asset export for Blinder."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Iterable

import bpy

from . import api, qa

# Standardized export profiles targeting production engines, web/AR viewers, VFX, and 3D printing.
EXPORT_PROFILES: dict[str, dict[str, Any]] = {
    "gltf_glb": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": "Self-contained binary glTF 2.0 (.glb), Y-up meters, modifiers applied, Principled PBR.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "web_gltf",
        "operator": "export_scene.gltf",
        "selection_kwarg": "use_selection",
        "options": {
            "export_format": "GLB",
            "export_yup": True,
            "export_apply": True,
            "export_texcoords": True,
            "export_normals": True,
            "export_tangents": False,
            "export_materials": "EXPORT",
            "export_image_format": "AUTO",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
        },
    },
    "gltf_separate": {
        "format": "GLTF",
        "extension": ".gltf",
        "allowed_extensions": [".gltf"],
        "description": "Unpacked glTF 2.0 (.gltf + .bin + textures) for asset inspection and web CDNs.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "web_gltf",
        "operator": "export_scene.gltf",
        "selection_kwarg": "use_selection",
        "options": {
            "export_format": "GLTF_SEPARATE",
            "export_yup": True,
            "export_apply": True,
            "export_texcoords": True,
            "export_normals": True,
            "export_tangents": False,
            "export_materials": "EXPORT",
            "export_image_format": "AUTO",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
        },
    },
    "gltf_game": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": "Real-time game engine glTF 2.0 (.glb) with baked modifiers, MikkTSpace tangents, and deform skins.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "game_realtime",
        "operator": "export_scene.gltf",
        "selection_kwarg": "use_selection",
        "options": {
            "export_format": "GLB",
            "export_yup": True,
            "export_apply": True,
            "export_texcoords": True,
            "export_normals": True,
            "export_tangents": True,
            "export_materials": "EXPORT",
            "export_image_format": "AUTO",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
            "export_skins": True,
            "export_def_bones": True,
        },
    },
    "gltf_draco": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": "Draco-compressed binary glTF 2.0 (.glb) with KHR_draco_mesh_compression, Y-up meters, modifiers applied, Principled PBR.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "web_gltf",
        "operator": "export_scene.gltf",
        "selection_kwarg": "use_selection",
        "options": {
            "export_format": "GLB",
            "export_yup": True,
            "export_apply": True,
            "export_texcoords": True,
            "export_normals": True,
            "export_tangents": False,
            "export_materials": "EXPORT",
            "export_image_format": "AUTO",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
            "export_draco_mesh_compression_enable": True,
            "export_draco_mesh_compression_level": 6,
        },
    },
    "usd_standard": {
        "format": "USD",
        "extension": ".usdc",
        "allowed_extensions": [".usd", ".usdc", ".usda", ".usdz"],
        "description": "OpenUSD binary crate (.usdc) with UsdPreviewSurface + MaterialX shader networks, Y-up meters, render evaluation.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "film_vfx",
        "operator": "wm.usd_export",
        "selection_kwarg": "selected_objects_only",
        "options": {
            "export_animation": False,
            "export_uvmaps": True,
            "rename_uvmaps": True,
            "export_mesh_colors": True,
            "export_normals": True,
            "export_materials": True,
            "generate_preview_surface": True,
            "generate_materialx_network": True,
            "export_textures_mode": "NEW",
            "relative_paths": True,
            "evaluation_mode": "RENDER",
            "convert_orientation": True,
            "export_global_forward_selection": "NEGATIVE_Z",
            "export_global_up_selection": "Y",
            "convert_scene_units": "METERS",
            "export_cameras": False,
            "export_lights": False,
        },
    },
    "usd_ascii": {
        "format": "USD",
        "extension": ".usda",
        "allowed_extensions": [".usda", ".usd"],
        "description": "Plain-text, git-diffable OpenUSD ASCII (.usda) with UsdPreviewSurface + MaterialX shader networks, Y-up meters, render evaluation.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "film_vfx",
        "operator": "wm.usd_export",
        "selection_kwarg": "selected_objects_only",
        "options": {
            "export_animation": False,
            "export_uvmaps": True,
            "rename_uvmaps": True,
            "export_mesh_colors": True,
            "export_normals": True,
            "export_materials": True,
            "generate_preview_surface": True,
            "generate_materialx_network": True,
            "export_textures_mode": "NEW",
            "relative_paths": True,
            "evaluation_mode": "RENDER",
            "convert_orientation": True,
            "export_global_forward_selection": "NEGATIVE_Z",
            "export_global_up_selection": "Y",
            "convert_scene_units": "METERS",
            "export_cameras": False,
            "export_lights": False,
        },
    },
    "usd_arkit": {
        "format": "USD",
        "extension": ".usdz",
        "allowed_extensions": [".usdz"],
        "description": "Apple RealityKit / AR Quick Look (.usdz), triangulated Y-up meters with UsdPreviewSurface and 2K max textures.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "web_gltf",
        "operator": "wm.usd_export",
        "selection_kwarg": "selected_objects_only",
        "options": {
            "export_animation": False,
            "export_uvmaps": True,
            "rename_uvmaps": True,
            "export_normals": True,
            "export_materials": True,
            "generate_preview_surface": True,
            "triangulate_meshes": True,
            "evaluation_mode": "RENDER",
            "convert_orientation": True,
            "export_global_forward_selection": "NEGATIVE_Z",
            "export_global_up_selection": "Y",
            "convert_scene_units": "METERS",
            "usdz_downscale_size": "2048",
            "export_cameras": False,
            "export_lights": False,
        },
    },
    "fbx_standard": {
        "format": "FBX",
        "extension": ".fbx",
        "allowed_extensions": [".fbx"],
        "description": "General DCC binary FBX (.fbx), Y-up -Z-forward, face smoothing, modifiers applied, no leaf bones.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "game_realtime",
        "operator": "export_scene.fbx",
        "selection_kwarg": "use_selection",
        "options": {
            "global_scale": 1.0,
            "apply_unit_scale": True,
            "apply_scale_options": "FBX_SCALE_NONE",
            "use_space_transform": True,
            "bake_space_transform": False,
            "axis_forward": "-Z",
            "axis_up": "Y",
            "object_types": ["ARMATURE", "EMPTY", "MESH"],
            "use_mesh_modifiers": True,
            "use_mesh_modifiers_render": True,
            "mesh_smooth_type": "FACE",
            "use_tspace": False,
            "add_leaf_bones": False,
            "path_mode": "AUTO",
            "embed_textures": False,
        },
    },
    "fbx_unreal": {
        "format": "FBX",
        "extension": ".fbx",
        "allowed_extensions": [".fbx"],
        "description": "Unreal Engine 5 FBX (.fbx): Z-up -Y-forward, face smoothing, tangent space, embedded textures, no leaf bones.",
        "coordinate_system": {"up": "+Z", "forward": "-Y", "units": "meters"},
        "default_qa_preset": "game_realtime",
        "operator": "export_scene.fbx",
        "selection_kwarg": "use_selection",
        "options": {
            "global_scale": 1.0,
            "apply_unit_scale": True,
            "apply_scale_options": "FBX_SCALE_NONE",
            "use_space_transform": True,
            "bake_space_transform": False,
            "axis_forward": "-Y",
            "axis_up": "Z",
            "object_types": ["ARMATURE", "EMPTY", "MESH"],
            "use_mesh_modifiers": True,
            "use_mesh_modifiers_render": True,
            "mesh_smooth_type": "FACE",
            "use_tspace": True,
            "add_leaf_bones": False,
            "path_mode": "COPY",
            "embed_textures": True,
        },
    },
    "fbx_unity": {
        "format": "FBX",
        "extension": ".fbx",
        "allowed_extensions": [".fbx"],
        "description": "Unity FBX (.fbx): Y-up -Z-forward, FBX_SCALE_ALL with baked space transform, face smoothing, embedded textures.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "game_realtime",
        "operator": "export_scene.fbx",
        "selection_kwarg": "use_selection",
        "options": {
            "global_scale": 1.0,
            "apply_unit_scale": True,
            "apply_scale_options": "FBX_SCALE_ALL",
            "use_space_transform": True,
            "bake_space_transform": True,
            "axis_forward": "-Z",
            "axis_up": "Y",
            "object_types": ["ARMATURE", "EMPTY", "MESH"],
            "use_mesh_modifiers": True,
            "use_mesh_modifiers_render": True,
            "mesh_smooth_type": "FACE",
            "use_tspace": False,
            "add_leaf_bones": False,
            "path_mode": "COPY",
            "embed_textures": True,
        },
    },
    "obj_standard": {
        "format": "OBJ",
        "extension": ".obj",
        "allowed_extensions": [".obj"],
        "description": "Wavefront OBJ + MTL with PBR extensions, Y-up -Z-forward, modifiers applied, smooth groups.",
        "coordinate_system": {"up": "+Y", "forward": "-Z", "units": "meters"},
        "default_qa_preset": "raw_mesh",
        "operator": "wm.obj_export",
        "selection_kwarg": "export_selected_objects",
        "options": {
            "forward_axis": "NEGATIVE_Z",
            "up_axis": "Y",
            "global_scale": 1.0,
            "apply_modifiers": True,
            "export_eval_mode": "DAG_EVAL_RENDER",
            "export_uv": True,
            "export_normals": True,
            "export_materials": True,
            "export_pbr_extensions": True,
            "export_triangulated_mesh": False,
            "export_smooth_groups": True,
            "path_mode": "RELATIVE",
        },
    },
    "stl_standard": {
        "format": "STL",
        "extension": ".stl",
        "allowed_extensions": [".stl"],
        "description": "Binary STL (.stl) in meters (global_scale=1.0), Z-up Y-forward, modifiers applied.",
        "coordinate_system": {"up": "+Z", "forward": "+Y", "units": "meters"},
        "default_qa_preset": "print_3d",
        "operator": "wm.stl_export",
        "selection_kwarg": "export_selected_objects",
        "options": {
            "ascii_format": False,
            "global_scale": 1.0,
            "forward_axis": "Y",
            "up_axis": "Z",
            "apply_modifiers": True,
            "evaluation_mode": "DAG_EVAL_RENDER",
        },
    },
    "stl_print_mm": {
        "format": "STL",
        "extension": ".stl",
        "allowed_extensions": [".stl"],
        "description": "Binary 3D-printing STL (.stl) scaled from meters to millimeters (global_scale=1000.0), Z-up Y-forward.",
        "coordinate_system": {"up": "+Z", "forward": "+Y", "units": "millimeters"},
        "default_qa_preset": "print_3d",
        "operator": "wm.stl_export",
        "selection_kwarg": "export_selected_objects",
        "options": {
            "ascii_format": False,
            "global_scale": 1000.0,
            "forward_axis": "Y",
            "up_axis": "Z",
            "apply_modifiers": True,
            "evaluation_mode": "DAG_EVAL_RENDER",
        },
    },
    "ply_standard": {
        "format": "PLY",
        "extension": ".ply",
        "allowed_extensions": [".ply"],
        "description": "Binary Stanford PLY (.ply) with UVs, normals, sRGB vertex colors, and custom attributes.",
        "coordinate_system": {"up": "+Z", "forward": "+Y", "units": "meters"},
        "default_qa_preset": "raw_mesh",
        "operator": "wm.ply_export",
        "selection_kwarg": "export_selected_objects",
        "options": {
            "ascii_format": False,
            "forward_axis": "Y",
            "up_axis": "Z",
            "global_scale": 1.0,
            "apply_modifiers": True,
            "evaluation_mode": "DAG_EVAL_RENDER",
            "export_uv": True,
            "export_normals": True,
            "export_colors": "SRGB",
            "export_attributes": True,
            "export_triangulated_mesh": False,
        },
    },
}

_EXTENSION_DEFAULT_PROFILE: dict[str, str] = {
    ".glb": "gltf_glb",
    ".gltf": "gltf_separate",
    ".usd": "usd_standard",
    ".usdc": "usd_standard",
    ".usda": "usd_ascii",
    ".usdz": "usd_arkit",
    ".fbx": "fbx_standard",
    ".obj": "obj_standard",
    ".stl": "stl_standard",
    ".ply": "ply_standard",
}


def _draco_available() -> bool:
    try:
        import io_scene_gltf2  # type: ignore[import-not-found]
        return bool(io_scene_gltf2.is_draco_available())
    except Exception:
        return False


def _operator_availability(operator_id: str) -> tuple[bool, str | None]:
    cat_name, op_name = operator_id.split(".", 1)
    # C operators such as WM_OT_usd_export are not published on bpy.types
    # (their RNA base, OperatorProperties, is not in the public namespace).
    # Registration is visible through bpy.ops.*.get_rna_type(), which raises
    # KeyError when the operator was not compiled in.
    if operator_id == "wm.usd_export" and not bool(getattr(bpy.app.build_options, "usd", False)):
        return False, "USD export is disabled in this Blinder build (WITH_USD=OFF)"

    bo = bpy.app.build_options
    build_flag_map = {
        "wm.obj_export": ("io_wavefront_obj", "OBJ export is disabled in this Blinder build"),
        "wm.stl_export": ("io_stl", "STL export is disabled in this Blinder build"),
        "wm.ply_export": ("io_ply", "PLY export is disabled in this Blinder build"),
    }
    if operator_id in build_flag_map:
        flag, reason = build_flag_map[operator_id]
        if not bool(getattr(bo, flag, False)):
            return False, reason

    cat = getattr(bpy.ops, cat_name, None)
    op_fn = getattr(cat, op_name, None) if cat is not None else None
    if op_fn is None:
        return False, f"Operator {operator_id!r} is not registered"
    try:
        op_fn.get_rna_type()
    except KeyError:
        return False, f"Operator {operator_id!r} is not registered in this Blinder build"
    return True, None


def _profile_availability(cfg: dict[str, Any]) -> tuple[bool, str | None]:
    available, reason = _operator_availability(cfg["operator"])
    if not available:
        return False, reason
    if cfg.get("options", {}).get("export_draco_mesh_compression_enable"):
        if not _draco_available():
            return False, "Draco glTF mesh compression is disabled in this Blinder build (WITH_DRACO=OFF)"
    return True, None


def _profile_public_dict(name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    available, reason = _profile_availability(cfg)
    return {
        "name": name,
        "format": cfg["format"],
        "extension": cfg["extension"],
        "allowed_extensions": list(cfg["allowed_extensions"]),
        "description": cfg["description"],
        "coordinate_system": dict(cfg["coordinate_system"]),
        "default_qa_preset": cfg["default_qa_preset"],
        "operator": cfg["operator"],
        "available": available,
        "unavailable_reason": reason,
        "options": {k: (list(v) if isinstance(v, (list, tuple, set)) else v) for k, v in cfg["options"].items()},
    }


def list_export_profiles() -> dict[str, dict[str, Any]]:
    """Return all standardized export profiles with live format availability."""
    return {name: _profile_public_dict(name, cfg) for name, cfg in EXPORT_PROFILES.items()}


def get_export_profile(name: str) -> dict[str, Any]:
    """Return the descriptor for a single named export profile."""
    if not isinstance(name, str) or name not in EXPORT_PROFILES:
        raise KeyError(f"Unknown export profile {name!r}. Available: {sorted(EXPORT_PROFILES)}")
    return _profile_public_dict(name, EXPORT_PROFILES[name])


def _resolve_profile_and_path(filepath: str, profile: str | None) -> tuple[str, dict[str, Any], str]:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty path")

    base, ext = os.path.splitext(filepath)
    ext_lower = ext.lower()

    if profile is None:
        if not ext_lower or ext_lower not in _EXTENSION_DEFAULT_PROFILE:
            raise ValueError(
                f"Cannot infer export profile from extension {ext!r}. "
                f"Specify 'profile' explicitly ({sorted(EXPORT_PROFILES)}) or use a supported extension."
            )
        profile_name = _EXTENSION_DEFAULT_PROFILE[ext_lower]
    else:
        if not isinstance(profile, str) or profile not in EXPORT_PROFILES:
            raise ValueError(f"Unknown export profile {profile!r}. Expected one of {sorted(EXPORT_PROFILES)}")
        profile_name = profile

    cfg = EXPORT_PROFILES[profile_name]
    if not ext_lower:
        resolved_path = filepath + cfg["extension"]
    elif ext_lower not in cfg["allowed_extensions"]:
        raise ValueError(
            f"File extension {ext!r} does not match profile {profile_name!r} "
            f"(expected one of {cfg['allowed_extensions']})"
        )
    else:
        resolved_path = filepath

    return profile_name, cfg, os.path.abspath(resolved_path)


def _prepare_operator_kwargs(
    op_fn,
    base_options: dict[str, Any],
    overrides: dict[str, Any] | None,
    selection_kwarg: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    merged = dict(base_options)
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise TypeError("'options' must be a dict of exporter keyword overrides")
        forbidden = {"filepath", selection_kwarg}
        bad_forbidden = forbidden & set(overrides.keys())
        if bad_forbidden:
            raise ValueError(f"Cannot override managed export keys via 'options': {sorted(bad_forbidden)}")
        merged.update(overrides)

    rna = op_fn.get_rna_type()
    rna_props = {p.identifier: p for p in rna.properties if p.identifier != "rna_type"}

    op_kwargs: dict[str, Any] = {}
    json_kwargs: dict[str, Any] = {}
    for key, val in merged.items():
        prop = rna_props.get(key)
        if prop is None:
            raise ValueError(f"Unknown option {key!r} for operator {rna.identifier!r}")
        if prop.type == "ENUM" and getattr(prop, "is_enum_flag", False):
            if isinstance(val, (list, tuple, set, frozenset)) and all(isinstance(x, str) for x in val):
                op_kwargs[key] = set(val)
                json_kwargs[key] = sorted(val)
            else:
                raise TypeError(f"Option {key!r} expects a collection of string enum identifiers")
        else:
            op_kwargs[key] = val
            json_kwargs[key] = val

    return op_kwargs, json_kwargs


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _detect_sidecar_files(primary_path: str, fmt: str, export_opts: dict[str, Any]) -> list[str]:
    stem, _ = os.path.splitext(primary_path)
    base_dir = os.path.dirname(primary_path)
    candidates: list[str] = []
    if fmt == "OBJ":
        candidates.append(stem + ".mtl")
    elif fmt == "GLTF" and export_opts.get("export_format") == "GLTF_SEPARATE":
        try:
            with open(primary_path, "r", encoding="utf-8") as fh:
                gltf_doc = json.load(fh)
            for section in ("buffers", "images"):
                for entry in gltf_doc.get(section, ()):
                    uri = entry.get("uri") if isinstance(entry, dict) else None
                    if isinstance(uri, str) and uri and not uri.startswith("data:"):
                        candidates.append(os.path.normpath(os.path.join(base_dir, uri)))
        except (OSError, ValueError):
            candidates.append(stem + ".bin")

    seen: set[str] = set()
    found: list[str] = []
    for path in candidates:
        abs_p = os.path.abspath(path)
        if abs_p not in seen and os.path.isfile(abs_p):
            seen.add(abs_p)
            found.append(abs_p)
    return found


def export_asset(
    filepath: str,
    *,
    profile: str | None = None,
    targets: api.ObjectRef | Iterable[api.ObjectRef] | None = None,
    qa_enabled: bool = True,
    qa_preset: str | None = None,
    qa_strict: bool = True,
    qa_options: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    create_dirs: bool = True,
    write_manifest: bool = False,
) -> dict[str, Any]:
    """Export scene or target objects using a standardized profile with optional pre-export QA gating.

    When `qa_enabled=True` and `qa_strict=True`, raises `AssetValidationError` (carrying `.report`)
    without writing the export file if validation fails.
    """
    profile_name, cfg, abs_path = _resolve_profile_and_path(filepath, profile)

    # Validate format availability before touching the filesystem.
    available, reason = _profile_availability(cfg)
    if not available:
        raise RuntimeError(reason or f"Export profile {profile_name!r} is unavailable in this build")
    if isinstance(options, dict) and options.get("export_draco_mesh_compression_enable") and not _draco_available():
        raise RuntimeError("Draco glTF mesh compression is disabled in this Blinder build (WITH_DRACO=OFF)")

    # Resolve targets up front so invalid names fail cleanly before QA or export.
    if targets is not None:
        resolved_objs = api._resolve_objects(targets)
        if not resolved_objs:
            raise ValueError("targets must not be empty; pass targets=None to export the entire scene")
    else:
        resolved_objs = api.list_objects()

    cat_name, op_name = cfg["operator"].split(".", 1)
    op_fn = getattr(getattr(bpy.ops, cat_name), op_name)
    op_kwargs, json_kwargs = _prepare_operator_kwargs(
        op_fn,
        cfg["options"],
        options,
        cfg["selection_kwarg"],
    )

    # Validate effective glTF export_format / extension consistency when user overrides export_format.
    if cfg["format"] == "GLTF":
        eff_fmt = op_kwargs.get("export_format", "GLB")
        ext_lower = os.path.splitext(abs_path)[1].lower()
        if eff_fmt == "GLB" and ext_lower != ".glb":
            raise ValueError(f"glTF export_format='GLB' requires '.glb' extension, got {ext_lower!r}")
        if eff_fmt in ("GLTF_SEPARATE", "GLTF_EMBEDDED") and ext_lower != ".gltf":
            raise ValueError(f"glTF export_format={eff_fmt!r} requires '.gltf' extension, got {ext_lower!r}")

    # Sync depsgraph before QA & export so batched edits are always reflected.
    api.sync()

    qa_report: dict[str, Any] | None = None
    if qa_enabled:
        preset_to_use = qa_preset if qa_preset is not None else cfg["default_qa_preset"]
        if qa_options is not None and not isinstance(qa_options, dict):
            raise TypeError("'qa_options' must be a dict")
        extra_qa = dict(qa_options) if qa_options is not None else {}
        if "targets" in extra_qa or "preset" in extra_qa:
            raise ValueError("Pass 'targets' and 'qa_preset' directly to export_asset, not inside 'qa_options'")
        qa_report = qa.validate_asset(
            targets=resolved_objs if targets is not None else None,
            preset=preset_to_use,
            **extra_qa,
        )
        if qa_strict and not qa_report["passed"]:
            raise qa.AssetValidationError(qa_report)

    parent_dir = os.path.dirname(abs_path)
    if create_dirs and parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    api._run_scoped_export(
        op_fn,
        abs_path,
        targets=resolved_objs if targets is not None else None,
        selection_kwarg=cfg["selection_kwarg"],
        kwargs=op_kwargs,
    )

    if not os.path.isfile(abs_path):
        raise RuntimeError(f"Exporter {cfg['operator']!r} finished but output file was not created: {abs_path!r}")
    size_bytes = os.path.getsize(abs_path)
    if size_bytes <= 0:
        raise RuntimeError(f"Exporter {cfg['operator']!r} wrote an empty file: {abs_path!r}")

    sidecar_files = _detect_sidecar_files(abs_path, cfg["format"], op_kwargs)
    sha256 = _sha256_file(abs_path)

    result: dict[str, Any] = {
        "filepath": abs_path,
        "profile": profile_name,
        "format": cfg["format"],
        "coordinate_system": dict(cfg["coordinate_system"]),
        "size_bytes": size_bytes,
        "sha256": sha256,
        "sidecar_files": sidecar_files,
        "target_objects": sorted(o.name for o in resolved_objs),
        "options_applied": json_kwargs,
        "qa": qa_report,
        "manifest_path": None,
    }

    if write_manifest:
        manifest_path = abs_path + ".blinder.json"
        manifest_payload = {
            "blinder_version": bpy.app.version_string,
            "filepath": abs_path,
            "profile": profile_name,
            "format": cfg["format"],
            "coordinate_system": dict(cfg["coordinate_system"]),
            "size_bytes": size_bytes,
            "sha256": sha256,
            "sidecar_files": sidecar_files,
            "target_objects": result["target_objects"],
            "options_applied": json_kwargs,
            "qa": qa_report,
        }
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest_payload, fh, indent=2)
            fh.write("\n")
        result["manifest_path"] = manifest_path
        result["sidecar_files"] = sidecar_files + [manifest_path]

    return result


__all__ = [
    "EXPORT_PROFILES",
    "export_asset",
    "get_export_profile",
    "list_export_profiles",
]

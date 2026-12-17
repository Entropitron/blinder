# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Standardized multi-format export profiles and QA-gated asset export for Blinder."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import tempfile
from typing import Any, Iterable

import blinder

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
            "export_morph": True,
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
            "export_morph": True,
        },
    },
    "gltf_game": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": (
            "Real-time game engine glTF 2.0 (.glb) with baked modifiers, full-precision "
            "orthogonalized MikkTSpace tangents, degenerate tangent repair, and deform skins."
        ),
        "audit_gltf": False,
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
            "export_normal_tangent_rounding": -1,
            "export_orthogonalize_tangents": True,
            "export_repair_degenerate_tangents": True,
            "export_materials": "EXPORT",
            "export_image_format": "AUTO",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
            "export_anim_slide_to_zero": True,
            "export_morph": True,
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
            "export_morph": True,
            "export_draco_mesh_compression_enable": True,
            "export_draco_mesh_compression_level": 6,
        },
    },
    "gltf_meshopt": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": (
            "Binary glTF 2.0 (.glb) with EXT_meshopt_compression. "
            "Positions use the encoder's 12-bit exponential filter, normals and quaternions use 8-bit filters."
        ),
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
            "export_morph": True,
            "export_meshopt_compression_enable": True,
            "export_meshopt_extension": "EXT_meshopt_compression",
        },
    },
    "gltf_webp": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": "Binary glTF 2.0 (.glb) that encodes textures as WebP.",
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
            "export_image_format": "WEBP",
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
            "export_morph": True,
        },
    },
    "gltf_ktx2": {
        "format": "GLTF",
        "extension": ".glb",
        "allowed_extensions": [".glb"],
        "description": (
            "Binary glTF 2.0 (.glb). Keep fallback textures and add KHR_texture_basisu "
            "with stored mip levels. Set export_ktx_mipmaps=false for base only. Needs WITH_KTX."
        ),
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
            "export_image_add_compressed_images": True,
            "export_compressed_images_type": "KTX2",
            "export_compressed_images_fallback": True,
            "export_ktx_mipmaps": True,
            "export_cameras": False,
            "export_lights": False,
            "export_animations": True,
            "export_morph": True,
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
            "export_shapekeys": True,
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
            # Curves objects use export_curves. Particle hair uses export_hair, which
            # defaults to false, so profiles set both explicitly.
            "export_curves": True,
            "export_hair": True,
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
            "export_shapekeys": True,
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
            "export_curves": True,
            "export_hair": True,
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
            "export_mesh_colors": True,
            "export_shapekeys": True,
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
            "export_curves": True,
            "export_hair": True,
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
}


def _draco_available() -> bool:
    try:
        import io_scene_gltf2  # type: ignore[import-not-found]
        return bool(io_scene_gltf2.is_draco_available())
    except Exception:
        return False


def _meshopt_available() -> bool:
    try:
        import io_scene_gltf2  # type: ignore[import-not-found]
        return bool(io_scene_gltf2.is_meshopt_available())
    except Exception:
        return False


def _operator_availability(operator_id: str) -> tuple[bool, str | None]:
    import blinder
    cat_name, op_name = operator_id.split(".", 1)
    # C operators such as WM_OT_usd_export are not published on blinder.types
    # (their RNA base, OperatorProperties, is not in the public namespace).
    # Registration is visible through blinder.ops.*.get_rna_type(), which raises
    # KeyError when the operator was not compiled in.
    if operator_id == "wm.usd_export" and not bool(getattr(blinder.app.build_options, "usd", False)):
        return False, "USD export is disabled in this Blinder build (WITH_USD=OFF)"

    cat = getattr(blinder.ops, cat_name, None)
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
    if cfg.get("options", {}).get("export_meshopt_compression_enable"):
        if not _meshopt_available():
            return False, "Meshopt glTF compression is disabled in this Blinder build (WITH_MESHOPTIMIZER=OFF)"
    if cfg.get("options", {}).get("export_compressed_images_type") == "KTX2":
        try:
            from io_scene_gltf2.io.exp.ktx import KtxEncoder
            settings = {}
            KtxEncoder.load_library(settings)
            if cfg["options"].get("export_ktx_mipmaps") and not hasattr(settings["ktx_encoder"], "encodeMipChainToFile"):
                return False, "KTX2 mip export needs an updated libktx bridge"
        except (ImportError, RuntimeError, OSError, AttributeError) as exc:
            return False, f"KTX2 compression needs a working libktx bridge (WITH_KTX): {exc}"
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


def _physics_payloads(objects: Iterable[blinder.types.Object]) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for obj in objects:
        raw = obj.get("blinder_physics")
        if not isinstance(raw, str) or not raw.strip():
            continue
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        data["name"] = obj.name
        payloads.append(data)
    return payloads


def _gltf_implicit_shape(payload: dict[str, Any], *, yup: bool) -> dict[str, Any] | None:
    """Implicit shape in the file's axis. Capsules stay implicit only when their long axis is Y in that file."""
    shape = payload.get("shape")
    size = [float(v) for v in payload.get("size", [0.0, 0.0, 0.0])]
    axis = int(payload.get("axis", -1))
    if yup:
        size = [size[0], size[2], size[1]]
        if axis == 2:
            axis = 1
        elif axis == 1:
            axis = 2
    if shape == "box":
        return {"type": "box", "box": {"size": [max(component, 1e-6) for component in size]}}
    if shape == "sphere":
        return {"type": "sphere", "sphere": {"radius": max(float(payload.get("radius", 0.0)), 1e-6)}}
    if shape == "capsule" and axis == 1:
        return {
            "type": "capsule",
            "capsule": {
                "height": max(float(payload.get("height", 0.0)), 1e-6),
                "radiusBottom": max(float(payload.get("radius", 0.0)), 0.0),
                "radiusTop": max(float(payload.get("radius", 0.0)), 0.0),
            },
        }
    return None


def _replace_glb_json(path: str, doc: dict[str, Any]) -> None:
    """Replace only the first chunk. Mesh, texture and vendor chunks can be gigabytes."""
    new_json = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    new_json += b" " * (-len(new_json) % 4)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(path))) as tmp:
        output = os.path.join(tmp, "revision.glb")
        with open(path, "rb") as source, open(output, "wb") as dest:
            header = source.read(20)
            if len(header) != 20:
                raise RuntimeError(f"{path} has a truncated GLB header")
            magic, version, total, json_len, tag = struct.unpack("<4sIII4s", header)
            if (magic != b"glTF" or version != 2 or tag != b"JSON" or json_len % 4
                    or total != os.fstat(source.fileno()).st_size or 20 + json_len > total):
                raise RuntimeError(f"{path} has an invalid GLB header or JSON chunk")
            size = total - json_len + len(new_json)
            if size > 0xffffffff:
                raise ValueError("Revised asset exceeds the GLB 4 GiB size limit")
            dest.write(struct.pack("<4sIII4s", magic, version, size, len(new_json), tag))
            dest.write(new_json)
            source.seek(20 + json_len)
            shutil.copyfileobj(source, dest, length=1024 * 1024)
            if dest.tell() != size:
                raise RuntimeError("GLB length changed during revision")
        shutil.copymode(path, output)
        os.replace(output, path)


def _annotate_gltf_physics(path: str, payloads: list[dict[str, Any]], *, yup: bool) -> dict[str, Any]:
    doc = _read_gltf_document(path)
    nodes = doc.get("nodes") or []
    by_name = {node.get("name"): node for node in nodes if isinstance(node, dict)}
    shapes: list[dict[str, Any]] = []
    written: list[str] = []
    for payload in payloads:
        node = by_name.get(payload["name"])
        if node is None:
            raise RuntimeError(f"glTF export is missing collision node {payload['name']!r}")
        inertia = [float(v) for v in payload["inertia"]]
        if yup:
            inertia = [inertia[0], inertia[2], inertia[1]]
        implicit = _gltf_implicit_shape(payload, yup=yup)
        if implicit is not None:
            shape_index = len(shapes)
            shapes.append(implicit)
            geometry: dict[str, Any] = {"shape": shape_index}
        else:
            if "mesh" not in node:
                raise RuntimeError(f"collision node {payload['name']!r} has no mesh")
            geometry = {"mesh": node["mesh"], "convexHull": payload.get("shape") == "hull"}
        node.setdefault("extensions", {})["KHR_physics_rigid_bodies"] = {
            "collider": {"geometry": geometry},
            "motion": {"mass": float(payload["mass"]), "inertiaDiagonal": inertia},
        }
        written.append(payload["name"])
    if shapes:
        doc.setdefault("extensions", {})["KHR_implicit_shapes"] = {"shapes": shapes}
    used = doc.setdefault("extensionsUsed", [])
    for name in ("KHR_implicit_shapes", "KHR_physics_rigid_bodies"):
        if name == "KHR_implicit_shapes" and not shapes:
            continue
        if name not in used:
            used.append(name)
    if path.lower().endswith(".gltf"):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"))
    else:
        _replace_glb_json(path, doc)
    return {"nodes": written, "shapes": len(shapes)}


def _usd_mesh_prim(stage: Any, name: str) -> Any:
    for prim in stage.Traverse():
        if prim.GetName() == name:
            if prim.GetTypeName() == "Mesh":
                return prim
            for child in prim.GetChildren():
                if child.GetTypeName() == "Mesh":
                    return child
    for prim in stage.Traverse():
        if prim.GetName() == f"{name}_Mesh" and prim.GetTypeName() == "Mesh":
            return prim
    return None


def _repack_usdz(path: str, member_name: str, member_path: str) -> None:
    """Recompute 64-byte alignment after the edited crate changes length."""
    import zipfile

    from pxr import Sdf

    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(path))) as tmp:
        packed = os.path.join(tmp, "asset.usdz")
        with zipfile.ZipFile(path) as src, Sdf.ZipFileWriter.CreateNew(packed) as dst:
            if member_name not in src.namelist():
                raise ValueError(f"USDZ member {member_name!r} is missing")
            for i, info in enumerate(src.infolist()):
                source = member_path
                if info.filename != member_name:
                    source = os.path.join(tmp, str(i))
                    with src.open(info) as incoming, open(source, "wb") as out:
                        shutil.copyfileobj(incoming, out)
                if dst.AddFile(source, info.filename) != info.filename:
                    raise RuntimeError(f"Failed to repackage USDZ member {info.filename!r}")
        os.replace(packed, path)


def _annotate_usd_physics(path: str, payloads: list[dict[str, Any]]) -> dict[str, Any]:
    """Author collision, rigid-body, and mass schemas with pxr.Usd. Do not import pxr.UsdPhysics."""
    import zipfile

    from pxr import Sdf, Usd

    usdz = path.lower().endswith(".usdz")
    edit_path = path
    member_name = ""
    if usdz:
        with zipfile.ZipFile(path, "r") as src:
            crates = [info.filename for info in src.infolist() if info.filename.lower().endswith((".usdc", ".usda"))]
            if len(crates) != 1:
                raise RuntimeError(f"USDZ physics annotation needs one USD crate, found {crates!r}")
            member_name = crates[0]
            edit_path = path + ".tmp.usdc"
            with src.open(member_name) as src_file, open(edit_path, "wb") as dst_file:
                dst_file.write(src_file.read())
    stage = Usd.Stage.Open(edit_path)
    if stage is None:
        raise RuntimeError(f"USD stage did not open: {edit_path}")
    approximations = {
        "box": "boundingCube",
        "sphere": "boundingSphere",
        "hull": "convexHull",
        "capsule": "none",
    }
    written: list[str] = []
    for payload in payloads:
        prim = _usd_mesh_prim(stage, payload["name"])
        if prim is None:
            raise RuntimeError(f"USD export is missing collision mesh {payload['name']!r}")
        prim.AddAppliedSchema("PhysicsCollisionAPI")
        prim.CreateAttribute("physics:collisionEnabled", Sdf.ValueTypeNames.Bool).Set(True)
        prim.AddAppliedSchema("PhysicsRigidBodyAPI")
        prim.CreateAttribute("physics:rigidBodyEnabled", Sdf.ValueTypeNames.Bool).Set(True)
        prim.AddAppliedSchema("PhysicsMassAPI")
        prim.CreateAttribute("physics:mass", Sdf.ValueTypeNames.Float).Set(float(payload["mass"]))
        prim.CreateAttribute("physics:diagonalInertia", Sdf.ValueTypeNames.Float3).Set(
            tuple(float(v) for v in payload["inertia"])
        )
        prim.AddAppliedSchema("PhysicsMeshCollisionAPI")
        prim.CreateAttribute("physics:approximation", Sdf.ValueTypeNames.Token).Set(
            approximations.get(str(payload.get("shape")), "none")
        )
        written.append(payload["name"])
    stage.GetRootLayer().Save()
    if usdz:
        _repack_usdz(path, member_name, edit_path)
        os.remove(edit_path)
    return {"prims": written}


def _annotate_exported_physics(
    path: str,
    objects: Iterable[blinder.types.Object],
    *,
    yup: bool,
    file_format: str,
) -> dict[str, Any] | None:
    payloads = _physics_payloads(objects)
    if not payloads:
        return None
    if file_format == "GLTF":
        return _annotate_gltf_physics(path, payloads, yup=yup)
    if file_format == "USD":
        return _annotate_usd_physics(path, payloads)
    return None


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _read_gltf_document(path: str) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    if path.lower().endswith(".gltf"):
        doc = json.loads(data.decode("utf-8"))
        if not isinstance(doc, dict):
            raise RuntimeError(f"{path} is not a glTF JSON object")
        return doc
    if data[:4] != b"glTF":
        raise RuntimeError(f"{path} is not a GLB file")
    offset = 12
    while offset + 8 <= len(data):
        length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset : offset + length]
        offset += length
        if chunk_type == 0x4E4F534A:
            doc = json.loads(chunk.decode("utf-8"))
            if not isinstance(doc, dict):
                raise RuntimeError(f"{path} JSON chunk is not an object")
            return doc
    raise RuntimeError(f"{path} has no glTF JSON chunk")


def _units_name(meters_per_unit: float) -> str:
    if abs(meters_per_unit - 1.0) <= 1e-4:
        return "meters"
    if abs(meters_per_unit - 0.01) <= 1e-6:
        return "centimeters"
    if abs(meters_per_unit - 0.001) <= 1e-7:
        return "millimeters"
    return f"{meters_per_unit:g} meters"


def _describe_gltf(path: str) -> dict[str, Any]:
    """glTF 2.0 stores no up-axis or units fields. asset.version 2.x is the spec statement: +Y, meters."""
    doc = _read_gltf_document(path)
    asset = doc.get("asset") if isinstance(doc.get("asset"), dict) else {}
    version = str(asset.get("version") or "")
    if not version.startswith("2"):
        raise RuntimeError(f"{path} asset.version {version!r} is not glTF 2.0 (+Y, meters)")
    primitives = 0
    for mesh in doc.get("meshes") or []:
        if isinstance(mesh, dict):
            primitives += len(mesh.get("primitives") or [])
    return {
        "primitive_count": primitives,
        "material_count": len(doc.get("materials") or []),
        "image_count": len(doc.get("images") or []),
        "up_axis": "+Y",
        "units": "meters",
    }


def _usd_shader_id(shader: Any) -> str:
    getter = getattr(shader, "GetShaderId", None)
    if getter is not None:
        try:
            ident = getter()
        except TypeError:
            ident = None
        if ident:
            return str(ident)
    attr = shader.GetIdAttr()
    if attr is not None:
        value = attr.Get()
        if value:
            return str(value)
    return ""


def _usd_asset_path(value: Any) -> str:
    if value is None:
        return ""
    for name in ("resolvedPath", "path"):
        text = getattr(value, name, None)
        if text:
            return str(text)
    text = str(value).strip().strip("@")
    if not text or text == "None":
        return ""
    return text


def _describe_usd(path: str) -> dict[str, Any]:
    from pxr import Usd, UsdGeom, UsdShade

    stage = Usd.Stage.Open(path)
    if not stage:
        raise RuntimeError(f"USD stage did not open: {path}")
    up = str(UsdGeom.GetStageUpAxis(stage))
    if up in {"X", "Y", "Z"}:
        up = f"+{up}"
    meters = float(UsdGeom.GetStageMetersPerUnit(stage))
    primitives = 0
    materials = 0
    images: set[str] = set()
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh):
            primitives += 1
        if prim.IsA(UsdShade.Material):
            materials += 1
        if not prim.IsA(UsdShade.Shader):
            continue
        shader = UsdShade.Shader(prim)
        if _usd_shader_id(shader) != "UsdUVTexture":
            continue
        file_input = shader.GetInput("file")
        asset = _usd_asset_path(file_input.Get()) if file_input is not None else ""
        images.add(asset or str(prim.GetPath()))
    return {
        "primitive_count": primitives,
        "material_count": materials,
        "image_count": len(images),
        "up_axis": up,
        "units": _units_name(meters),
    }


def _describe_written_file(path: str, file_format: str) -> dict[str, Any]:
    if file_format == "GLTF":
        return _describe_gltf(path)
    if file_format == "USD":
        return _describe_usd(path)
    raise RuntimeError(f"Cannot read export counts from format {file_format!r}: {path}")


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


def _auto_uv_if_missing(obj: blinder.types.Object) -> bool:
    """Smart-project UVs when a mesh has faces and no UV map. Uses the same operators as blinder_uv."""
    if obj.type != "MESH" or bool(obj.get(api.INTERNAL_PROP)):
        return False
    if api.has_live_geometry_nodes(obj):
        counts = api.evaluated_mesh_counts(obj)
        if counts["polygons"] > 0 and counts["uv_layers"] == 0:
            api.project_uvs_after_geometry_nodes(obj)
            return True
        return False
    mesh = obj.data
    if mesh is not None and len(mesh.polygons) > 0 and len(mesh.uv_layers) == 0:
        api.uv_smart_project(obj)
        return True
    return False


def _bool_option(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a boolean")
    return value


def _pop_named_bool(options: dict[str, Any] | None, name: str) -> bool | None:
    if not options or name not in options:
        return None
    return _bool_option(name, options.pop(name))


def _operator_flag(op_kwargs: dict[str, Any], key: str, default: bool) -> bool:
    if key not in op_kwargs:
        return default
    return bool(op_kwargs[key])


def _gltf_tangents_requested(cfg: dict[str, Any], op_kwargs: dict[str, Any]) -> bool:
    """True when the glTF exporter will call ``mesh.calc_tangents()``."""
    if cfg.get("format") != "GLTF":
        return False
    # Operator defaults: tangents off, normals on. Profiles override both.
    return _operator_flag(op_kwargs, "export_tangents", False) and _operator_flag(op_kwargs, "export_normals", True)


def _caller_enabled_tangents(cfg: dict[str, Any], options: dict[str, Any] | None) -> bool:
    """True when this call turns tangents on and the profile left them off.

    ``gltf_game`` already sets ``export_tangents``. ``blinder_publish_asset`` forwards
    that full operator dict, so a copied ``True`` is the profile, not a new request.
    N-gon caps on those scenes stay a warning: ``game_realtime`` already allows them,
    and the glTF exporter omits ``TANGENT`` when ``mesh.calc_tangents()`` cannot run.
    Setting ``export_tangents=True`` on a profile that leaves tangents off, such as
    ``gltf_glb``, is explicit. ``qa_strict`` then fails before the file is written.
    """
    if not options or "export_tangents" not in options:
        return False
    if bool(cfg.get("options", {}).get("export_tangents", False)):
        return False
    return bool(options["export_tangents"])


def _count_ngons(mesh: Any) -> int:
    polygons = getattr(mesh, "polygons", None)
    if not polygons:
        return 0
    return sum(1 for poly in polygons if poly.loop_total > 4)


def _exported_mesh_is_evaluated(obj: Any, export_apply: bool) -> bool:
    """Match the glTF exporter: modifiers select the evaluated mesh when apply is on."""
    return bool(export_apply and len(getattr(obj, "modifiers", ())) > 0)


def _ngons_on_exported_mesh(obj: Any, *, export_apply: bool) -> int:
    if getattr(obj, "type", None) != "MESH":
        return 0
    data = getattr(obj, "data", None)
    if data is None or not hasattr(data, "polygons"):
        return 0
    if not _exported_mesh_is_evaluated(obj, export_apply):
        return _count_ngons(data)
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        return _count_ngons(mesh)
    finally:
        evaluated.to_mesh_clear()


def _tangent_ngon_offenders(objects: Iterable[Any], op_kwargs: dict[str, Any]) -> list[dict[str, Any]]:
    export_apply = _operator_flag(op_kwargs, "export_apply", False)
    found: list[dict[str, Any]] = []
    for obj in objects:
        count = _ngons_on_exported_mesh(obj, export_apply=export_apply)
        if count <= 0:
            continue
        found.append(
            {
                "name": obj.name,
                "ngons": count,
                "object": obj,
                "evaluated": _exported_mesh_is_evaluated(obj, export_apply),
            }
        )
    found.sort(key=lambda item: item["name"])
    return found


_TANGENT_NGON_REMEDY = (
    "Pass triangulate_ngons=True or run blinder_optimize_mesh(action='cleanup', triangulate=True)."
)


def _tangent_ngon_finding(item: dict[str, Any], severity: str) -> dict[str, Any]:
    name = item["name"]
    count = int(item["ngons"])
    return {
        "code": "tangent_ngons",
        "severity": severity,
        "object": name,
        "message": (
            f"Mesh {name!r} has {count} n-gon face(s) (>4 vertices). "
            "glTF tangent export calls mesh.calc_tangents(), which fails on n-gons and omits TANGENT. "
            + _TANGENT_NGON_REMEDY
        ),
        "details": {"ngons": count},
    }


def _merge_qa_findings(report: dict[str, Any], findings: list[dict[str, Any]]) -> None:
    report["findings"].extend(findings)
    severity_order = {"error": 0, "warning": 1}
    report["findings"].sort(
        key=lambda finding: (
            severity_order.get(finding["severity"], 2),
            finding.get("object") or "",
            finding["code"],
        )
    )
    error_count = sum(1 for finding in report["findings"] if finding["severity"] == "error")
    warning_count = sum(1 for finding in report["findings"] if finding["severity"] == "warning")
    summary = report.setdefault("summary", {})
    summary["error_count"] = error_count
    summary["warning_count"] = warning_count
    report["passed"] = error_count == 0 and (not report.get("fail_on_warnings") or warning_count == 0)


def _tangent_preflight_report(findings: list[dict[str, Any]]) -> dict[str, Any]:
    errors = [finding for finding in findings if finding["severity"] == "error"]
    warnings = [finding for finding in findings if finding["severity"] == "warning"]
    return {
        "passed": not errors,
        "preset": "tangent_preflight",
        "evaluated": True,
        "fail_on_warnings": False,
        "target_objects": [finding["object"] for finding in findings if finding.get("object")],
        "summary": {
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
        "checks": {"limits": {}, "rules": {"tangent_ngons": "error" if errors else "warning"}},
        "findings": findings,
    }


def _triangulate_ngon_faces(obj: Any) -> int:
    """Split only n-gon faces on ``obj.data``. Quads, triangles, UVs, and materials stay put."""
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        ngons = [face for face in bm.faces if len(face.verts) > 4]
        count = len(ngons)
        if not ngons:
            return 0
        bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return count


def _add_ngon_triangulate_modifier(obj: Any) -> Any:
    """Evaluated export keeps the modifier stack. Triangulate only faces with 5 or more vertices."""
    name = "blinder_triangulate_ngons"
    existing = {modifier.name for modifier in obj.modifiers}
    index = 1
    while name in existing:
        index += 1
        name = f"blinder_triangulate_ngons.{index:03d}"
    modifier = obj.modifiers.new(name, "TRIANGULATE")
    if hasattr(modifier, "quad_method"):
        modifier.quad_method = "BEAUTY"
    if hasattr(modifier, "ngon_method"):
        modifier.ngon_method = "BEAUTY"
    if hasattr(modifier, "min_vertices"):
        modifier.min_vertices = 5
    if hasattr(modifier, "keep_custom_normals"):
        modifier.keep_custom_normals = True
    return modifier


def _triangulate_tangent_ngons(
    offenders: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[tuple[Any, Any]]]:
    """Triangulate the mesh ``calc_tangents`` will see.

    Base meshes are edited in place, matching ``auto_uv``. Modifier stacks are left intact
    and gain a temporary triangulate modifier for this export only.
    """
    done: list[dict[str, Any]] = []
    temporary: list[tuple[Any, Any]] = []
    for item in offenders:
        obj = item["object"]
        if item["evaluated"]:
            temporary.append((obj, _add_ngon_triangulate_modifier(obj)))
            method = "modifier"
        else:
            _triangulate_ngon_faces(obj)
            method = "bmesh"
        done.append({"object": item["name"], "ngons": int(item["ngons"]), "method": method})
    return done, temporary


def _remove_temporary_modifiers(entries: list[tuple[Any, Any]]) -> None:
    for obj, modifier in entries:
        modifiers = getattr(obj, "modifiers", None)
        name = getattr(modifier, "name", None)
        if modifiers is None or not name:
            continue
        current = {item.name: item for item in modifiers}
        if name not in current:
            continue
        modifiers.remove(current[name])


def _tangent_precision_digits(value: Any) -> int:
    """Map ``tangent_precision`` to exporter rounding digits. ``0`` and ``-1`` keep float32."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("tangent_precision must be an integer decimal count, 0, or -1")
    if isinstance(value, float) and not value.is_integer():
        raise TypeError("tangent_precision must be an integer decimal count, 0, or -1")
    digits = int(value)
    if digits == 0:
        return -1
    if digits < -1 or digits > 17:
        raise ValueError("tangent_precision must be from -1 to 17, or 0 for full float32")
    return digits


def _pop_gltf_export_aliases(options: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Translate friendly glTF keys into operator properties and audit settings."""
    if options is None:
        return None, {}
    if not isinstance(options, dict):
        raise TypeError("'options' must be a dict of exporter keyword overrides")
    options = dict(options)
    audit: dict[str, Any] = {}
    if "post_export_audit" in options:
        audit["post_export_audit"] = _bool_option("post_export_audit", options.pop("post_export_audit"))
    if "audit_gltf" in options:
        audit["post_export_audit"] = _bool_option("audit_gltf", options.pop("audit_gltf"))
    if "audit_strict" in options:
        audit["audit_strict"] = _bool_option("audit_strict", options.pop("audit_strict"))
    for key in ("max_normal_tangent_dot", "max_unit_error", "require_tangents_for_normal_map"):
        if key in options:
            audit[key] = options.pop(key)
    if "tangent_precision" in options:
        digits = _tangent_precision_digits(options.pop("tangent_precision"))
        options.setdefault("export_normal_tangent_rounding", digits)
        options.setdefault("export_orthogonalize_tangents", True)
    if "repair_degenerate_tangents" in options:
        options["export_repair_degenerate_tangents"] = _bool_option(
            "repair_degenerate_tangents", options.pop("repair_degenerate_tangents"),
        )
    if "orthogonalize_tangents" in options:
        options["export_orthogonalize_tangents"] = _bool_option(
            "orthogonalize_tangents", options.pop("orthogonalize_tangents"),
        )
    return options, audit


def _collect_udim_tiles(objects: list[Any]) -> list[int]:
    found: list[int] = []
    seen: set[int] = set()
    for obj in objects:
        data = getattr(obj, "data", None)
        materials = getattr(data, "materials", None)
        if not materials:
            continue
        for mat in materials:
            node_tree = None if mat is None else mat.node_tree
            if node_tree is None:
                continue
            for node in node_tree.nodes:
                image = getattr(node, "image", None)
                if image is None or getattr(image, "source", None) != "TILED":
                    continue
                for tile in image.tiles:
                    number = int(tile.number)
                    if number not in seen:
                        seen.add(number)
                        found.append(number)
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
    auto_uv: bool = True,
    post_export_audit: bool | None = None,
    audit_strict: bool = False,
    triangulate_ngons: bool = False,
) -> dict[str, Any]:
    """Export scene or target objects using a standardized profile with optional pre-export QA gating.

    When `qa_enabled=True` and `qa_strict=True`, raises `AssetValidationError` (carrying `.report`)
    without writing the export file if validation fails.

    `triangulate_ngons` (also accepted inside `options`, which wins when both are set) splits n-gon
    faces before glTF tangent export. The default is false. An explicit `export_tangents=True` on a
    profile that does not already export tangents fails `qa_strict` when n-gons remain. `gltf_game`
    already exports tangents, and publish forwards that profile, so those n-gon caps are a warning
    and the file is still written. The exporter omits `TANGENT` on the primitives it cannot calculate.
    """
    import blinder
    if not isinstance(triangulate_ngons, bool):
        raise TypeError("triangulate_ngons must be a boolean")
    profile_name, cfg, abs_path = _resolve_profile_and_path(filepath, profile)
    options, audit_aliases = _pop_gltf_export_aliases(options)
    option_triangulate = _pop_named_bool(options, "triangulate_ngons")
    if option_triangulate is not None:
        triangulate_ngons = option_triangulate
    if post_export_audit is not None and not isinstance(post_export_audit, bool):
        raise TypeError("post_export_audit must be a boolean")
    if not isinstance(audit_strict, bool):
        raise TypeError("audit_strict must be a boolean")
    if "post_export_audit" in audit_aliases:
        post_export_audit = audit_aliases["post_export_audit"]
    if post_export_audit is None:
        post_export_audit = bool(cfg.get("audit_gltf", False))
    if "audit_strict" in audit_aliases:
        audit_strict = audit_aliases["audit_strict"]
    tangent_keys = (
        "export_normal_tangent_rounding", "export_orthogonalize_tangents", "export_repair_degenerate_tangents",
    )
    explicit_tangent = bool(audit_aliases) or bool(post_export_audit) or any(key in (options or {}) for key in tangent_keys)
    if cfg["format"] != "GLTF" and explicit_tangent:
        raise ValueError("Tangent precision and glTF geometry audit require a glTF export profile")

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

    omitted_curves: list[str] = []
    if cfg["format"] == "GLTF":
        omitted_curves = [obj.name for obj in resolved_objs if obj.type == "CURVES"]
        if omitted_curves and targets is not None:
            resolved_objs = [obj for obj in resolved_objs if obj.type != "CURVES"]
            if not resolved_objs:
                raise ValueError(
                    "glTF has no curve primitive. Export hair cards as a mesh, "
                    "or export the groom with a USD profile."
                )

    if not isinstance(auto_uv, bool):
        raise TypeError("auto_uv must be a boolean")
    auto_uv_objects: list[str] = []
    if auto_uv:
        for obj in resolved_objs:
            if _auto_uv_if_missing(obj):
                auto_uv_objects.append(obj.name)

    cat_name, op_name = cfg["operator"].split(".", 1)
    op_fn = getattr(getattr(blinder.ops, cat_name), op_name)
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

    # Sync depsgraph before tangent preflight, QA, and export so batched edits are reflected.
    api.sync()

    triangulated_ngons: list[dict[str, Any]] = []
    tangent_findings: list[dict[str, Any]] = []
    temporary_modifiers: list[tuple[Any, Any]] = []
    try:
        if _gltf_tangents_requested(cfg, op_kwargs):
            offenders = _tangent_ngon_offenders(resolved_objs, op_kwargs)
            if offenders and triangulate_ngons:
                triangulated_ngons, temporary_modifiers = _triangulate_tangent_ngons(offenders)
                api.sync()
            elif offenders:
                # Profile tangents (gltf_game, including the dict publish forwards) warn.
                # Only a caller who turns tangents on fails qa_strict.
                severity = "error" if qa_strict and _caller_enabled_tangents(cfg, options) else "warning"
                tangent_findings = [_tangent_ngon_finding(item, severity) for item in offenders]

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
            if tangent_findings:
                _merge_qa_findings(qa_report, tangent_findings)
            if qa_strict and not qa_report["passed"]:
                source = None if qa_preset is not None else f"default for export profile {profile_name}"
                raise qa.AssetValidationError(qa_report, preset_source=source)
        elif qa_strict and any(finding["severity"] == "error" for finding in tangent_findings):
            raise qa.AssetValidationError(_tangent_preflight_report(tangent_findings))

        parent_dir = os.path.dirname(abs_path)
        if create_dirs and parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        # USD skips hide_render objects, which would drop collision proxies out of the file.
        revealed = [obj for obj in resolved_objs if obj.get("blinder_physics") and obj.hide_render]
        for obj in revealed:
            obj.hide_render = False
        hidden_layers: list = []
        hidden_masks: list = []
        try:
            from .sculpt.fields import hide_for_export as hide_masks_for_export
            from .sculpt.fields import restore_after_export as restore_masks_after_export
            from .sculpt.layers import hide_for_export, restore_after_export

            # Evaluated positions are already the layer stack. Drop the JSON properties
            # so USD does not write blinder_sculpt_layers or blinder_sculpt_masks.
            # Dot-prefixed attributes are skipped by USD, and glTF export_attributes
            # stays off unless this call turned it on. Mask weights are exported only
            # when blinder_sculpt_mask has copied them to _sculpt_mask_<name> first.
            hidden_layers = hide_for_export(resolved_objs)
            hidden_masks = hide_masks_for_export(resolved_objs)
            if hidden_layers or hidden_masks:
                api.sync()
            api._run_scoped_export(
                op_fn,
                abs_path,
                targets=resolved_objs if targets is not None else None,
                selection_kwarg=cfg["selection_kwarg"],
                kwargs=op_kwargs,
            )
        finally:
            if hidden_masks:
                restore_masks_after_export(hidden_masks)
            if hidden_layers:
                restore_after_export(hidden_layers)
            if hidden_layers or hidden_masks:
                api.sync()
            for obj in revealed:
                obj.hide_render = True

        if not os.path.isfile(abs_path):
            raise RuntimeError(f"Exporter {cfg['operator']!r} finished but output file was not created: {abs_path!r}")
        physics = _annotate_exported_physics(
            abs_path,
            resolved_objs,
            yup=bool(cfg.get("options", {}).get("export_yup")),
            file_format=cfg["format"],
        )
        size_bytes = os.path.getsize(abs_path)
        if size_bytes <= 0:
            raise RuntimeError(f"Exporter {cfg['operator']!r} wrote an empty file: {abs_path!r}")

        sidecar_files = _detect_sidecar_files(abs_path, cfg["format"], op_kwargs)
        sha256 = _sha256_file(abs_path)
        written = _describe_written_file(abs_path, cfg["format"])

        udim_tiles = _collect_udim_tiles(resolved_objs)
        result: dict[str, Any] = {
            "filepath": abs_path,
            "profile": profile_name,
            "format": cfg["format"],
            "coordinate_system": dict(cfg["coordinate_system"]),
            "primitive_count": written["primitive_count"],
            "material_count": written["material_count"],
            "image_count": written["image_count"],
            "up_axis": written["up_axis"],
            "units": written["units"],
            "size_bytes": size_bytes,
            "sha256": sha256,
            "sidecar_files": sidecar_files,
            "target_objects": sorted(o.name for o in resolved_objs),
            "options_applied": json_kwargs,
            "qa": qa_report,
            "manifest_path": None,
            "auto_uv": auto_uv_objects,
            "warnings": [finding["message"] for finding in tangent_findings if finding["severity"] == "warning"],
            "physics": physics,
        }
        if triangulated_ngons:
            result["triangulated_ngons"] = triangulated_ngons
        if udim_tiles:
            if cfg["format"] == "GLTF":
                result["udim"] = {
                    "tiles": udim_tiles,
                    "gltf_fallback": "one_material_per_tile",
                    "note": (
                        "glTF 2.0 has no UDIM. Each tile is exported as its own material and mesh primitive. "
                        "UV 0-1 selects tile 1001 and UV 1-2 selects tile 1002."
                    ),
                }
            elif cfg["format"] == "USD":
                result["udim"] = {
                    "tiles": udim_tiles,
                    "asset_path": "<UDIM>",
                    "note": "USD writes one texture path containing the <UDIM> token and copies each tile file.",
                }
        if omitted_curves:
            result["warnings"].append(
                "glTF has no curve primitive; omitted groom curves: "
                + ", ".join(omitted_curves)
                + ". Hair cards are the mesh."
            )

        if post_export_audit:
            from .gltf_audit import GlTFAuditError, audit_gltf

            audit_kwargs = {
                key: audit_aliases[key]
                for key in ("max_normal_tangent_dot", "max_unit_error", "require_tangents_for_normal_map")
                if key in audit_aliases
            }
            gltf_report = audit_gltf(abs_path, **audit_kwargs)
            result["gltf_audit"] = gltf_report
            if not gltf_report["ok"]:
                codes = [
                    f"{item['code']} x{item.get('count', 1)}"
                    for item in gltf_report["findings"]
                    if item.get("severity") == "error"
                ]
                result["warnings"].append("glTF geometry audit failed: " + ", ".join(codes))
                if audit_strict:
                    raise GlTFAuditError(gltf_report)

        if write_manifest:
            manifest_path = abs_path + ".blinder.json"
            manifest_payload = {
                "blinder_version": blinder.app.version_string,
                "filepath": abs_path,
                "profile": profile_name,
                "format": cfg["format"],
                "coordinate_system": dict(cfg["coordinate_system"]),
                "primitive_count": written["primitive_count"],
                "material_count": written["material_count"],
                "image_count": written["image_count"],
                "up_axis": written["up_axis"],
                "units": written["units"],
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
    finally:
        _remove_temporary_modifiers(temporary_modifiers)


__all__ = [
    "EXPORT_PROFILES",
    "export_asset",
    "get_export_profile",
    "list_export_profiles",
]

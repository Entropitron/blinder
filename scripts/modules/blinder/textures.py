# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake procedural Cycles materials into portable image-backed PBR materials.

The resulting Principled graph uses file textures only (base color, optional
glTF ORM packing, and a tangent normal map) so glTF/GLB, USD/MaterialX, Unity,
and Unreal import the same look as the baked Cycles material.
"""

from __future__ import annotations

import os
import struct
import zlib
from typing import Any, Iterable, Sequence

import blinder
import numpy as np

from . import api, bake, lighting

_GLTF_OUTPUT_NAME = "glTF Material Output"

_PROCEDURAL_NODE_TYPES = frozenset(
    {
        "TEX_NOISE",
        "TEX_VORONOI",
        "TEX_WAVE",
        "TEX_MAGIC",
        "TEX_CHECKER",
        "TEX_BRICK",
        "TEX_GRADIENT",
        "TEX_GABOR",
        "TEX_WHITE_NOISE",
        "TEX_MUSGRAVE",
    }
)

_DEFAULT_MAPS = ("base_color", "roughness", "metallic", "normal", "ao")

_PRINCIPLED_ROLE = {
    "Base Color": "base_color",
    "Roughness": "roughness",
    "Metallic": "metallic",
    "Normal": "normal",
}


def _safe_token(name: str) -> str:
    token = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(name))
    return token.strip("_") or "object"


def _require_positive_int(value: Any, name: str, *, minimum: int = 1, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        upper = f"..{maximum}" if maximum is not None else ""
        raise ValueError(f"{name} must be an integer in [{minimum}{upper}]")
    return value


def _output_socket(node: blinder.types.Node, *names: str) -> blinder.types.NodeSocket:
    for name in names:
        sock = node.outputs.get(name)
        if sock is not None:
            return sock
    raise KeyError(f"Node {node.name!r} ({node.bl_idname}) has no output named {names!r}")


def _input_socket(node: blinder.types.Node, *names: str) -> blinder.types.NodeSocket:
    for name in names:
        sock = node.inputs.get(name)
        if sock is not None:
            return sock
    raise KeyError(f"Node {node.name!r} ({node.bl_idname}) has no input named {names!r}")


def _gltf_material_output_group() -> blinder.types.NodeTree:
    """Return the glTF exporter's Material Output node group, creating it if needed.

    Blinder's glTF 2.0 exporter reads ambient occlusion from a node group whose
    name starts with ``glTF Material Output`` (socket ``Occlusion``). That group
    is not a shader and is not connected to Material Output.
    """
    try:
        from io_scene_gltf2.blender.com.material_helpers import (
            create_settings_group,
            get_gltf_node_name,
        )
    except Exception:
        create_settings_group = None
        get_gltf_node_name = None

    name = get_gltf_node_name() if get_gltf_node_name is not None else _GLTF_OUTPUT_NAME
    existing = blinder.data.node_groups.get(name)
    if existing is not None:
        return existing
    if create_settings_group is not None:
        return create_settings_group(name)

    group = blinder.data.node_groups.new(name, "ShaderNodeTree")
    group.interface.new_socket("Occlusion", socket_type="NodeSocketFloat")
    group.nodes.new("NodeGroupOutput")
    group_input = group.nodes.new("NodeGroupInput")
    group_input.location = (-200, 0)
    return group


def _load_texture(filepath: str, *, colorspace: str, datablock_name: str, pack: bool) -> blinder.types.Image:
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Baked texture does not exist: {filepath}")
    image = blinder.data.images.load(filepath, check_existing=True)
    try:
        image.reload()
    except Exception:
        pass
    # Set colorspace after load/reload. Doing this on an unsaved generated image
    # wipes pixels, but a file-backed image keeps its buffer.
    image.colorspace_settings.name = colorspace
    image.name = datablock_name
    if pack:
        image.pack()
    return image


def _new_tex_node(
    nt: blinder.types.NodeTree,
    image: blinder.types.Image,
    *,
    location: tuple[float, float],
    label: str,
) -> blinder.types.Node:
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.location = location
    node.label = label
    node.name = label
    node.interpolation = "Smart"
    if hasattr(node, "extension"):
        node.extension = "REPEAT"
    return node


def _link(nt: blinder.types.NodeTree, src: blinder.types.NodeSocket, dst: blinder.types.NodeSocket) -> None:
    nt.links.new(src, dst)


def _build_portable_material(
    mat_name: str,
    baked: dict[str, Any],
    *,
    pack_orm: bool,
    pack_into_blend: bool,
) -> blinder.types.Material:
    existing = blinder.data.materials.get(mat_name)
    mat = existing if existing is not None else blinder.data.materials.new(name=mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    if nt is None:
        raise RuntimeError(f"Material {mat.name!r} has no node tree")
    nt.nodes.clear()

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (280, 160)
    output = nt.nodes.new("ShaderNodeOutputMaterial")
    output.location = (560, 160)
    output.is_active_output = True
    _link(nt, _output_socket(bsdf, "BSDF"), _input_socket(output, "Surface"))

    maps: dict[str, dict[str, Any]] = baked["maps"]
    prefix = mat.name

    if "base_color" in maps:
        image = _load_texture(
            maps["base_color"]["filepath"],
            colorspace="sRGB",
            datablock_name=f"{prefix}_BaseColor",
            pack=pack_into_blend,
        )
        tex = _new_tex_node(nt, image, location=(-680, 320), label="Base Color")
        _link(nt, _output_socket(tex, "Color"), _input_socket(bsdf, "Base Color"))

    orm_info = baked.get("orm") if pack_orm else None
    orm_channels = set((orm_info or {}).get("channels_baked") or [])
    use_orm = bool(orm_info and orm_info.get("filepath") and orm_channels)

    if use_orm:
        image = _load_texture(
            orm_info["filepath"],
            colorspace="Non-Color",
            datablock_name=f"{prefix}_ORM",
            pack=pack_into_blend,
        )
        tex = _new_tex_node(nt, image, location=(-680, 40), label="ORM")
        separate = nt.nodes.new("ShaderNodeSeparateColor")
        separate.location = (-380, 40)
        separate.label = "ORM Separate"
        _link(nt, _output_socket(tex, "Color"), _input_socket(separate, "Color"))
        if "roughness" in orm_channels:
            _link(nt, _output_socket(separate, "Green", "G"), _input_socket(bsdf, "Roughness"))
        if "metallic" in orm_channels:
            _link(nt, _output_socket(separate, "Blue", "B"), _input_socket(bsdf, "Metallic"))
        if "ao" in orm_channels:
            group = nt.nodes.new("ShaderNodeGroup")
            group.node_tree = _gltf_material_output_group()
            group.location = (-40, -180)
            group.label = "glTF Material Output"
            group.name = "glTF Material Output"
            _link(nt, _output_socket(separate, "Red", "R"), _input_socket(group, "Occlusion"))
    else:
        scalar_targets = (
            ("roughness", "Roughness", "Roughness", (-680, 40)),
            ("metallic", "Metallic", "Metallic", (-680, -140)),
        )
        for map_name, label, socket_name, location in scalar_targets:
            if map_name not in maps:
                continue
            image = _load_texture(
                maps[map_name]["filepath"],
                colorspace="Non-Color",
                datablock_name=f"{prefix}_{label}",
                pack=pack_into_blend,
            )
            tex = _new_tex_node(nt, image, location=location, label=label)
            separate = nt.nodes.new("ShaderNodeSeparateColor")
            separate.location = (location[0] + 280, location[1])
            _link(nt, _output_socket(tex, "Color"), _input_socket(separate, "Color"))
            _link(nt, _output_socket(separate, "Red", "R"), _input_socket(bsdf, socket_name))
        if "ao" in maps:
            image = _load_texture(
                maps["ao"]["filepath"],
                colorspace="Non-Color",
                datablock_name=f"{prefix}_AO",
                pack=pack_into_blend,
            )
            tex = _new_tex_node(nt, image, location=(-680, -320), label="AO")
            separate = nt.nodes.new("ShaderNodeSeparateColor")
            separate.location = (-400, -320)
            _link(nt, _output_socket(tex, "Color"), _input_socket(separate, "Color"))
            group = nt.nodes.new("ShaderNodeGroup")
            group.node_tree = _gltf_material_output_group()
            group.location = (-40, -320)
            group.label = "glTF Material Output"
            group.name = "glTF Material Output"
            _link(nt, _output_socket(separate, "Red", "R"), _input_socket(group, "Occlusion"))

    if "normal" in maps:
        image = _load_texture(
            maps["normal"]["filepath"],
            colorspace="Non-Color",
            datablock_name=f"{prefix}_Normal",
            pack=pack_into_blend,
        )
        tex = _new_tex_node(nt, image, location=(-680, -520), label="Normal")
        normal_map = nt.nodes.new("ShaderNodeNormalMap")
        normal_map.location = (-360, -520)
        normal_map.space = "TANGENT"
        _link(nt, _output_socket(tex, "Color"), _input_socket(normal_map, "Color"))
        _link(nt, _output_socket(normal_map, "Normal"), _input_socket(bsdf, "Normal"))

    return mat


def _is_lighting_rig(obj: blinder.types.Object) -> bool:
    prop = lighting.RIG_PROP
    if bool(obj.get(prop)):
        return True
    for collection in obj.users_collection:
        if bool(collection.get(prop)):
            return True
    return False


def _iter_nodes(tree: blinder.types.NodeTree, seen: set[int] | None = None):
    seen = seen if seen is not None else set()
    ptr = tree.as_pointer()
    if ptr in seen:
        return
    seen.add(ptr)
    for node in tree.nodes:
        yield node
        if node.type == "GROUP" and getattr(node, "node_tree", None) is not None:
            yield from _iter_nodes(node.node_tree, seen)


def _image_roles(tex_node: blinder.types.Node) -> list[str]:
    roles: list[str] = []
    seen: set[int] = set()
    stack = [tex_node]
    while stack:
        node = stack.pop()
        marker = node.as_pointer()
        if marker in seen:
            continue
        seen.add(marker)
        for output in node.outputs:
            for link in output.links:
                dst_node = link.to_node
                dst_sock = link.to_socket
                if dst_node is None or dst_sock is None:
                    continue
                role = None
                if dst_node.type == "BSDF_PRINCIPLED":
                    role = _PRINCIPLED_ROLE.get(dst_sock.name)
                elif dst_node.type == "NORMAL_MAP":
                    role = "normal"
                elif dst_node.type == "GROUP" and dst_sock.name == "Occlusion":
                    group = getattr(dst_node, "node_tree", None)
                    group_name = "" if group is None else group.name
                    if group_name.lower().startswith("gltf material output") or group_name.lower().startswith(
                        "gltf settings"
                    ):
                        role = "ao"
                if role is not None and role not in roles:
                    roles.append(role)
                stack.append(dst_node)
    return roles


def _texture_entry(node: blinder.types.Node) -> dict[str, Any]:
    image = getattr(node, "image", None)
    filepath = None
    exists = False
    packed = False
    colorspace = None
    width = 0
    height = 0
    image_name = None
    if image is not None:
        image_name = image.name
        colorspace = image.colorspace_settings.name
        width = int(image.size[0]) if image.size else 0
        height = int(image.size[1]) if len(image.size) > 1 else 0
        packed = image.packed_file is not None
        raw = image.filepath or ""
        if raw:
            filepath = blinder.path.abspath(raw, library=image.library)
            exists = os.path.isfile(filepath)
    return {
        "node": node.name,
        "image": image_name,
        "filepath": filepath,
        "colorspace": colorspace,
        "width": width,
        "height": height,
        "exists": exists,
        "packed": packed,
        "roles": _image_roles(node),
    }


def _audit_material(mat: blinder.types.Material) -> dict[str, Any]:
    procedural = 0
    textures: list[dict[str, Any]] = []
    has_principled = False
    if mat.use_nodes and mat.node_tree is not None:
        for node in _iter_nodes(mat.node_tree):
            if node.type in _PROCEDURAL_NODE_TYPES:
                procedural += 1
            if node.type == "BSDF_PRINCIPLED":
                has_principled = True
            if node.type == "TEX_IMAGE":
                textures.append(_texture_entry(node))
    linked_roles = [role for tex in textures for role in tex["roles"]]
    portable = bool(has_principled and textures and procedural == 0 and linked_roles)
    return {
        "name": mat.name,
        "portable": portable,
        "procedural_nodes": procedural,
        "has_principled_bsdf": has_principled,
        "textures": textures,
    }


def _resolve_inspect_target(target_or_material: Any) -> tuple[str, str, list[blinder.types.Material]]:
    import blinder
    if isinstance(target_or_material, blinder.types.Object):
        mats = [mat for mat in target_or_material.data.materials] if target_or_material.data else []
        return target_or_material.name, "OBJECT", [mat for mat in mats if mat is not None]

    if isinstance(target_or_material, blinder.types.Material):
        return target_or_material.name, "MATERIAL", [target_or_material]

    if isinstance(target_or_material, str) and target_or_material:
        obj = blinder.data.objects.get(target_or_material)
        mat = blinder.data.materials.get(target_or_material)
        if obj is not None and (mat is None or obj.type == "MESH"):
            return _resolve_inspect_target(obj)
        if mat is not None:
            return _resolve_inspect_target(mat)
        raise KeyError(f"No object or material named {target_or_material!r}")

    raise TypeError("target_or_material must be an object, a material, or their name")


def bake_material_to_pbr(
    target: api.ObjectRef,
    output_dir: str,
    *,
    resolution: int = 512,
    samples: int = 16,
    maps: Sequence[str] = _DEFAULT_MAPS,
    pack_orm: bool = True,
    material_name: str | None = None,
    assign: bool = True,
    auto_uv: bool = True,
    pack_into_blend: bool = False,
    margin: int = 8,
    per_material: bool = False,
) -> dict[str, Any]:
    """Bake `target`'s procedural material into a portable image-backed Principled material.

    When `auto_uv` is set and the mesh has no UV map, Smart UV Project runs first.
    `pack_orm` writes and wires the glTF ORM texture (R=AO, G=roughness, B=metallic)
    through a Separate Color node and the glTF Material Output occlusion socket.
    When `per_material=True` on a multi-material mesh, each material slot is baked into
    its own portable Principled material and assigned back to its respective slot.
    The original material datablock is left in `blinder.data.materials` unless the new
    material reuses its name.
    """
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a non-empty path")
    res = _require_positive_int(resolution, "resolution", minimum=4, maximum=8192)
    sample_count = _require_positive_int(samples, "samples", minimum=1, maximum=4096)
    margin_px = _require_positive_int(margin, "margin", minimum=0, maximum=64)
    if isinstance(pack_orm, bool) is False or isinstance(assign, bool) is False:
        raise TypeError("pack_orm and assign must be booleans")
    if isinstance(auto_uv, bool) is False or isinstance(pack_into_blend, bool) is False:
        raise TypeError("auto_uv and pack_into_blend must be booleans")
    if isinstance(per_material, bool) is False:
        raise TypeError("per_material must be a boolean")
    if maps is None or isinstance(maps, (str, bytes)) or not isinstance(maps, Sequence) or len(maps) == 0:
        raise ValueError("maps must be a non-empty sequence of bake map names")

    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    orig_slot_names = [mat.name if mat is not None else None for mat in mesh.materials]
    original_name = orig_slot_names[0] if orig_slot_names else None

    uv_created = False
    if auto_uv and not mesh.uv_layers:
        api.uv_smart_project(obj, scale_to_bounds=True)
        uv_created = True

    if per_material and len(mesh.materials) > 0:
        baked = bake.bake_pbr(
            obj,
            output_dir,
            maps=tuple(str(m) for m in maps),
            width=res,
            height=res,
            samples=sample_count,
            margin=margin_px,
            pack_orm=bool(pack_orm),
            per_material=True,
        )

        slot_entries = list(baked.get("by_material", {}).items())
        single_slot = len(slot_entries) == 1
        custom_base = material_name.strip() if isinstance(material_name, str) and material_name.strip() else None
        used_mat_names: set[str] = set()
        by_material: dict[str, dict[str, Any]] = {}
        created_mat_names: list[str] = []
        all_byte_paths: list[str] = []
        seen_paths: set[str] = set()

        for mat_key, slot_baked in slot_entries:
            slot_idx = int(slot_baked["slot_index"])
            if custom_base is not None:
                candidate = custom_base if single_slot else f"{custom_base}_{_safe_token(mat_key)}"
            else:
                candidate = f"{obj.name}_{_safe_token(mat_key)}_BakedPBR"
            if candidate in used_mat_names:
                candidate = f"{candidate}_slot{slot_idx}"
            used_mat_names.add(candidate)

            slot_material = _build_portable_material(
                candidate,
                slot_baked,
                pack_orm=bool(pack_orm),
                pack_into_blend=bool(pack_into_blend),
            )
            if assign:
                mesh.materials[slot_idx] = slot_material

            slot_map_paths = {name: info["filepath"] for name, info in slot_baked["maps"].items()}
            slot_orm_path = None if not slot_baked.get("orm") else slot_baked["orm"].get("filepath")
            slot_paths = list(slot_map_paths.values())
            if slot_orm_path and slot_orm_path not in slot_paths:
                slot_paths.append(slot_orm_path)
            slot_bytes = 0
            for path in slot_paths:
                if path and os.path.isfile(path):
                    slot_bytes += os.path.getsize(path)
                    if path not in seen_paths:
                        seen_paths.add(path)
                        all_byte_paths.append(path)

            orig_slot_mat = orig_slot_names[slot_idx] if slot_idx < len(orig_slot_names) else None
            created_mat_names.append(slot_material.name)
            by_material[mat_key] = {
                "slot_index": slot_idx,
                "material": slot_material.name,
                "original_material": orig_slot_mat,
                "maps": slot_map_paths,
                "orm": slot_orm_path,
                "orm_packed": bool(pack_orm and slot_orm_path),
                "texture_bytes_total": slot_bytes,
            }

        first_entry = next(iter(by_material.values()))
        total_bytes = sum(os.path.getsize(p) for p in all_byte_paths if p and os.path.isfile(p))
        return {
            "target": obj.name,
            "material": first_entry["material"],
            "materials": created_mat_names,
            "original_material": original_name,
            "resolution": [res, res],
            "maps": first_entry["maps"],
            "orm": first_entry["orm"],
            "orm_packed": bool(pack_orm and all(item["orm_packed"] for item in by_material.values())),
            "assigned": bool(assign),
            "per_material": True,
            "by_material": by_material,
            "texture_bytes_total": total_bytes,
            "uv_layer": baked.get("uv_layer"),
            "auto_uv": uv_created,
        }

    baked = bake.bake_pbr(
        obj,
        output_dir,
        maps=tuple(str(m) for m in maps),
        width=res,
        height=res,
        samples=sample_count,
        margin=margin_px,
        pack_orm=bool(pack_orm),
    )

    if isinstance(material_name, str) and material_name.strip():
        mat_name = material_name.strip()
    else:
        mat_name = f"{obj.name}_BakedPBR"

    material = _build_portable_material(
        mat_name,
        baked,
        pack_orm=bool(pack_orm),
        pack_into_blend=bool(pack_into_blend),
    )
    assigned = False
    if assign:
        api.assign_material(obj, material)
        for index in range(len(mesh.materials)):
            mesh.materials[index] = material
        assigned = True

    map_paths = {name: info["filepath"] for name, info in baked["maps"].items()}
    orm_path = None if not baked.get("orm") else baked["orm"].get("filepath")
    byte_paths = list(map_paths.values())
    if orm_path and orm_path not in byte_paths:
        byte_paths.append(orm_path)
    texture_bytes_total = 0
    for path in byte_paths:
        if path and os.path.isfile(path):
            texture_bytes_total += os.path.getsize(path)

    return {
        "target": obj.name,
        "material": material.name,
        "original_material": original_name,
        "resolution": [res, res],
        "maps": map_paths,
        "orm": orm_path,
        "orm_packed": bool(pack_orm and orm_path),
        "assigned": assigned,
        "texture_bytes_total": texture_bytes_total,
        "uv_layer": baked.get("uv_layer"),
        "auto_uv": uv_created,
    }


def bake_scene_materials(
    output_dir: str,
    *,
    targets: Iterable[api.ObjectRef] | None = None,
    resolution: int = 512,
    samples: int = 16,
    maps: Sequence[str] = _DEFAULT_MAPS,
    pack_orm: bool = True,
    assign: bool = True,
    auto_uv: bool = True,
    per_material: bool = False,
) -> dict[str, Any]:
    """Bake every mesh (or `targets`) into its own folder under `output_dir`.

    Non-mesh objects and lighting-rig objects tagged ``blinder_lighting_rig`` are skipped.
    """
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a non-empty path")
    os.makedirs(output_dir, exist_ok=True)

    if targets is None:
        objects = list(blinder.data.objects)
    else:
        objects = api._resolve_objects(targets)

    results: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    used_dirs: set[str] = set()
    for obj in sorted(objects, key=lambda item: item.name):
        if obj.type != "MESH":
            skipped.append({"name": obj.name, "reason": "not_mesh"})
            continue
        if _is_lighting_rig(obj):
            skipped.append({"name": obj.name, "reason": "lighting_rig"})
            continue
        folder = _safe_token(obj.name)
        unique = folder
        suffix = 2
        while unique in used_dirs:
            unique = f"{folder}_{suffix}"
            suffix += 1
        used_dirs.add(unique)
        subdir = os.path.join(output_dir, unique)
        baked = bake_material_to_pbr(
            obj,
            subdir,
            resolution=resolution,
            samples=samples,
            maps=maps,
            pack_orm=pack_orm,
            assign=assign,
            auto_uv=auto_uv,
            per_material=per_material,
        )
        results.append(baked)

    return {
        "output_dir": os.path.abspath(output_dir),
        "baked_count": len(results),
        "skipped": skipped,
        "results": results,
    }


def inspect_material_textures(target_or_material: Any) -> dict[str, Any]:
    """Audit image textures on a material or on every material of a mesh.

    Reports colorspace, pixel resolution, whether the file exists, and whether the
    shader is already a portable image-backed Principled material or still procedural.
    """
    name, kind, materials = _resolve_inspect_target(target_or_material)
    audited = [_audit_material(mat) for mat in materials]
    procedural = sum(item["procedural_nodes"] for item in audited)
    image_count = sum(len(item["textures"]) for item in audited)
    portable = bool(audited) and all(item["portable"] for item in audited)
    return {
        "target": name,
        "kind": kind,
        "portable": portable,
        "procedural_nodes": procedural,
        "image_count": image_count,
        "materials": audited,
    }


def _fade(t: np.ndarray) -> np.ndarray:
    return t * t * (3.0 - 2.0 * t)


def _tileable_noise(size: int, cells: int, seed: int) -> np.ndarray:
    """Value noise on a periodic lattice. The first and last pixels are the same sample."""
    rng = np.random.default_rng(seed)
    lattice = rng.random((cells + 1, cells + 1))
    lattice[cells, :] = lattice[0, :]
    lattice[:, cells] = lattice[:, 0]
    pos = np.linspace(0.0, float(cells), size)
    index = np.minimum(np.floor(pos).astype(np.int64), cells - 1)
    frac = _fade(pos - index)
    x0 = index
    x1 = index + 1
    fy = frac[:, None]
    fx = frac[None, :]
    n00 = lattice[x0[:, None], x0[None, :]]
    n01 = lattice[x0[:, None], x1[None, :]]
    n10 = lattice[x1[:, None], x0[None, :]]
    n11 = lattice[x1[:, None], x1[None, :]]
    along_x0 = n00 * (1.0 - fx) + n01 * fx
    along_x1 = n10 * (1.0 - fx) + n11 * fx
    return along_x0 * (1.0 - fy) + along_x1 * fy


def _tileable_voronoi(size: int, cells: int, seed: int) -> np.ndarray:
    """Nearest-point distance on a torus, so opposite edges are the same sample."""
    rng = np.random.default_rng(seed)
    count = max(cells * cells, 1)
    points = rng.random((count, 2))
    axis = np.linspace(0.0, 1.0, size)
    uu, vv = np.meshgrid(axis, axis, indexing="xy")
    du = np.abs(uu[..., None] - points[None, None, :, 0])
    dv = np.abs(vv[..., None] - points[None, None, :, 1])
    du = np.minimum(du, 1.0 - du)
    dv = np.minimum(dv, 1.0 - dv)
    dist = np.sqrt(du * du + dv * dv).min(axis=-1)
    return np.clip(dist / np.sqrt(0.5), 0.0, 1.0)


_TEXTURE_KINDS = (
    "noise",
    "voronoi",
    "fbm",
    "ridged",
    "crystal",
    "domain_warp",
    "bricks",
    "scratches",
    "tiles",
    "weave",
)
_PROCESS_ACTIONS = ("height_to_normal", "levels", "orm", "seamless", "resize")


def _fbm_field(size: int, cells: int, seed: int, octaves: int, persistence: float) -> np.ndarray:
    total = np.zeros((size, size), dtype=np.float64)
    weight = 0.0
    amplitude = 1.0
    frequency = max(cells, 1)
    for octave in range(octaves):
        total += amplitude * _tileable_noise(size, frequency, seed + octave * 101)
        weight += amplitude
        amplitude *= persistence
        frequency = min(frequency * 2, max(size // 2, 1))
    if weight <= 0.0:
        return total
    return np.clip(total / weight, 0.0, 1.0)


def _ridged_field(size: int, cells: int, seed: int, octaves: int, persistence: float) -> np.ndarray:
    total = np.zeros((size, size), dtype=np.float64)
    weight = 0.0
    amplitude = 1.0
    frequency = max(cells, 1)
    for octave in range(octaves):
        noise = _tileable_noise(size, frequency, seed + octave * 101)
        ridge = 1.0 - np.abs(2.0 * noise - 1.0)
        total += amplitude * ridge * ridge
        weight += amplitude
        amplitude *= persistence
        frequency = min(frequency * 2, max(size // 2, 1))
    if weight <= 0.0:
        return total
    return np.clip(total / weight, 0.0, 1.0)


def _sample_periodic(field: np.ndarray, offset_x: np.ndarray, offset_y: np.ndarray) -> np.ndarray:
    """Bilinear sample. Pixel 0 and the last pixel are the same lattice point."""
    size = int(field.shape[0])
    period = size - 1
    xs = np.arange(size, dtype=np.float64)[None, :]
    ys = np.arange(size, dtype=np.float64)[:, None]
    x = np.mod(xs + offset_x * period, period)
    y = np.mod(ys + offset_y * period, period)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    tx = x - x0
    ty = y - y0
    v00 = field[y0, x0]
    v01 = field[y0, x1]
    v10 = field[y1, x0]
    v11 = field[y1, x1]
    along0 = v00 * (1.0 - tx) + v01 * tx
    along1 = v10 * (1.0 - tx) + v11 * tx
    return along0 * (1.0 - ty) + along1 * ty


def _domain_warp_field(size: int, cells: int, seed: int, strength: float) -> np.ndarray:
    base = _tileable_noise(size, cells, seed)
    offset_x = _tileable_noise(size, max(cells // 2, 1), seed + 17) - 0.5
    offset_y = _tileable_noise(size, max(cells // 2, 1), seed + 29) - 0.5
    return np.clip(_sample_periodic(base, offset_x * (strength * 2.0), offset_y * (strength * 2.0)), 0.0, 1.0)


def _crystal_field(size: int, cells: int, seed: int) -> np.ndarray:
    """Worley F2 minus F1 on a torus. Crystal edges are the ridges between cells."""
    rng = np.random.default_rng(seed)
    count = max(cells * cells, 1)
    points = rng.random((count, 2))
    axis = np.linspace(0.0, 1.0, size)
    uu, vv = np.meshgrid(axis, axis, indexing="xy")
    du = np.abs(uu[..., None] - points[None, None, :, 0])
    dv = np.abs(vv[..., None] - points[None, None, :, 1])
    du = np.minimum(du, 1.0 - du)
    dv = np.minimum(dv, 1.0 - dv)
    dist = np.sqrt(du * du + dv * dv)
    if count == 1:
        delta = np.zeros((size, size), dtype=np.float64)
    else:
        nearest = np.partition(dist, 1, axis=-1)
        delta = nearest[..., 1] - nearest[..., 0]
    peak = float(np.max(delta)) if delta.size else 0.0
    if peak <= 1e-12:
        return np.zeros((size, size), dtype=np.float64)
    return np.clip(delta / peak, 0.0, 1.0)


def _bricks_field(size: int, cells: int, seed: int) -> np.ndarray:
    courses = max(cells, 1)
    bricks = courses * 2
    mortar = 0.08
    v_pos = np.linspace(0.0, float(courses), size)
    u_pos = np.linspace(0.0, float(bricks), size)
    v_phase = np.mod(v_pos, 1.0)
    course = np.floor(np.mod(v_pos, courses)).astype(np.int64)
    shift = (course % 2).astype(np.float64) * 0.5
    u_phase = np.mod(u_pos[None, :] + shift[:, None], 1.0)
    in_mortar = (
        (v_phase[:, None] < mortar)
        | (v_phase[:, None] > 1.0 - mortar)
        | (u_phase < mortar)
        | (u_phase > 1.0 - mortar)
    )
    grain = _tileable_noise(size, max(courses * 2, 1), seed)
    brick = 0.55 + 0.2 * grain
    return np.where(in_mortar, 0.12, brick)


def _copy_periodic_edge(field: np.ndarray) -> np.ndarray:
    """Repeat the first row and column onto the last, so opposite edges are one sample."""
    period = field.shape[0]
    out = np.empty((period + 1, period + 1), dtype=np.float64)
    out[:period, :period] = field
    out[period, :period] = field[0, :]
    out[:period, period] = field[:, 0]
    out[period, period] = field[0, 0]
    return out


def _periodic_cells(size: int, count: int) -> tuple[np.ndarray, np.ndarray]:
    """Cell index and 0..1 phase. The last sample repeats the first."""
    pos = np.linspace(0.0, float(count), size)
    phase = np.mod(pos, 1.0)
    cell = np.floor(np.mod(pos, count)).astype(np.int64)
    return cell, phase


def _tiles_field(
    size: int,
    seed: int,
    *,
    tile_size: float,
    grout: float,
    variation: float,
) -> np.ndarray:
    """Grout grid over a brick and Voronoi interior. Opposite edges are one sample."""
    tiles = max(1, int(round(1.0 / tile_size)))
    cell, phase = _periodic_cells(size, tiles)
    half = grout * 0.5
    on_line = (phase < half) | (phase > 1.0 - half)
    grout_mask = on_line[:, None] | on_line[None, :]
    rng = np.random.default_rng(seed)
    tint = 0.55 + variation * (rng.random((tiles, tiles, 3)) - 0.5)
    brick = _bricks_field(size, tiles, seed + 2)
    voronoi = _tileable_voronoi(size, tiles, seed + 1)
    interior = np.clip(0.65 * brick + 0.35 * voronoi, 0.0, 1.0)
    colored = interior[:, :, None] * tint[cell[:, None], cell[None, :], :]
    grout_color = np.array([0.12, 0.12, 0.12], dtype=np.float64)
    return np.where(grout_mask[:, :, None], grout_color, colored)


def _weave_field(size: int, seed: int, *, threads: int, thickness: float) -> np.ndarray:
    """Two perpendicular ridged bands, multiplied into one height field."""
    count = max(int(threads), 1)
    _cell, phase = _periodic_cells(size, count)
    dist = np.abs(phase - 0.5)
    half = max(float(thickness) * 0.5, 1e-4)
    band = np.clip(1.0 - dist / half, 0.0, 1.0)
    horizontal = band[:, None] * _ridged_field(size, count, seed, 3, 0.5)
    vertical = band[None, :] * _ridged_field(size, count, seed + 17, 3, 0.5)
    return np.clip(horizontal * vertical, 0.0, 1.0)


def _scratches_field(size: int, cells: int, seed: int) -> np.ndarray:
    period = size - 1
    field = np.ones((period, period), dtype=np.float64)
    rng = np.random.default_rng(seed)
    count = max(cells * 3, 1)
    for _ in range(count):
        x = float(rng.random() * period)
        y = float(rng.random() * period)
        angle = float(rng.random() * np.pi)
        length = max(3, int(period * (0.08 + 0.22 * float(rng.random()))))
        depth = 0.05 + 0.2 * float(rng.random())
        steps = np.arange(length, dtype=np.float64)
        xs = np.mod(np.rint(x + steps * np.cos(angle)).astype(np.int64), period)
        ys = np.mod(np.rint(y + steps * np.sin(angle)).astype(np.int64), period)
        field[ys, xs] = np.minimum(field[ys, xs], depth)
    return _copy_periodic_edge(field)


def _texture_field(
    kind: str,
    size: int,
    cells: int,
    seed: int,
    *,
    octaves: int,
    persistence: float,
    warp: float,
    tile_size: float,
    grout: float,
    variation: float,
    threads: int,
    thickness: float,
) -> np.ndarray:
    if kind == "noise":
        return _tileable_noise(size, cells, seed)
    if kind == "voronoi":
        return _tileable_voronoi(size, cells, seed)
    if kind == "fbm":
        return _fbm_field(size, cells, seed, octaves, persistence)
    if kind == "ridged":
        return _ridged_field(size, cells, seed, octaves, persistence)
    if kind == "crystal":
        return _crystal_field(size, cells, seed)
    if kind == "domain_warp":
        return _domain_warp_field(size, cells, seed, warp)
    if kind == "bricks":
        return _bricks_field(size, cells, seed)
    if kind == "scratches":
        return _scratches_field(size, cells, seed)
    if kind == "tiles":
        return _tiles_field(size, seed, tile_size=tile_size, grout=grout, variation=variation)
    if kind == "weave":
        return _weave_field(size, seed, threads=threads, thickness=thickness)
    raise ValueError(f"kind must be one of {list(_TEXTURE_KINDS)}, got {kind!r}")


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _encode_png_samples(sample_bytes: np.ndarray, *, width: int, height: int, channels: int, depth: int, srgb: bool = False) -> bytes:
    color_type = {1: 0, 3: 2, 4: 6}[channels]
    row_bytes = width * channels * (2 if depth == 16 else 1)
    buf = np.empty((height, row_bytes + 1), dtype=np.uint8)
    buf[:, 0] = 0
    buf[:, 1:] = sample_bytes.reshape(height, row_bytes)
    raw = buf.tobytes()
    ihdr = struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
    if srgb:
        png += _png_chunk(b"sRGB", b"\x00")
    level = 1 if height * width > 2048 * 2048 else 9
    return png + _png_chunk(b"IDAT", zlib.compress(raw, level)) + _png_chunk(b"IEND", b"")


def _quantize_samples(values: np.ndarray, *, depth: int) -> np.ndarray:
    scalar = values.dtype.type if np.issubdtype(values.dtype, np.floating) else np.float64
    scale = scalar(65535.0 if depth == 16 else 255.0)
    tmp = np.multiply(values, scale)
    np.rint(tmp, out=tmp)
    np.clip(tmp, scalar(0.0), scale, out=tmp)
    return tmp.astype(np.uint16 if depth == 16 else np.uint8)


def _encode_png(values: np.ndarray, *, depth: int, srgb: bool = False) -> bytes:
    """Encode a filter-0 PNG. ``values`` is float HxW, HxWx3, or HxWx4 in 0..1."""
    if values.ndim == 2:
        planes = values[:, :, None]
    elif values.ndim == 3 and values.shape[2] in (3, 4):
        planes = values
    else:
        raise TypeError("PNG writer expects HxW, HxWx3, or HxWx4")
    height, width, channels = int(planes.shape[0]), int(planes.shape[1]), int(planes.shape[2])
    if depth == 8:
        sample_bytes = np.ascontiguousarray(_quantize_samples(planes, depth=8))
    elif depth == 16:
        wide = _quantize_samples(planes, depth=16)
        sample_bytes = np.ascontiguousarray(wide.astype(">u2")).view(np.uint8).reshape(height, width, channels * 2)
    else:
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    return _encode_png_samples(sample_bytes, width=width, height=height, channels=channels, depth=depth, srgb=srgb)


def _write_png_quantized(path: str, samples: np.ndarray, *, depth: int, srgb: bool = False) -> None:
    """Write already-quantized uint8 (depth=8) or uint16 (depth=16) HxW[xC] samples."""
    if samples.ndim == 2:
        planes = samples[:, :, None]
    elif samples.ndim == 3 and samples.shape[2] in (3, 4):
        planes = samples
    else:
        raise TypeError("PNG writer expects HxW, HxWx3, or HxWx4")
    height, width, channels = int(planes.shape[0]), int(planes.shape[1]), int(planes.shape[2])
    if depth == 8:
        sample_bytes = np.ascontiguousarray(planes, dtype=np.uint8)
    elif depth == 16:
        sample_bytes = np.ascontiguousarray(planes.astype(">u2")).view(np.uint8).reshape(height, width, channels * 2)
    else:
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    png = _encode_png_samples(sample_bytes, width=width, height=height, channels=channels, depth=depth, srgb=srgb)
    with open(path, "wb") as handle:
        handle.write(png)


def _write_png(path: str, values: np.ndarray, *, depth: int, srgb: bool = False) -> None:
    png = _encode_png(values, depth=depth, srgb=srgb)
    with open(path, "wb") as handle:
        handle.write(png)


def _write_rgb_png(path: str, rgb: np.ndarray) -> None:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise TypeError("PNG writer expects uint8 RGB")
    _write_png(path, rgb.astype(np.float64) / 255.0, depth=8)


def _unfilter_png_rows(raw: bytes, height: int, stride: int, bpp: int) -> bytes:
    rows = bytearray()
    previous = bytearray(stride)
    cursor = 0
    for _ in range(height):
        if cursor >= len(raw):
            raise ValueError("PNG pixel data ended early")
        filter_type = raw[cursor]
        cursor += 1
        row = bytearray(raw[cursor : cursor + stride])
        cursor += stride
        if len(row) != stride:
            raise ValueError("PNG row is short")
        if filter_type == 1:
            for index in range(bpp, stride):
                row[index] = (row[index] + row[index - bpp]) & 255
        elif filter_type == 2:
            for index in range(stride):
                row[index] = (row[index] + previous[index]) & 255
        elif filter_type == 3:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                row[index] = (row[index] + ((left + previous[index]) // 2)) & 255
        elif filter_type == 4:
            for index in range(stride):
                left = row[index - bpp] if index >= bpp else 0
                up = previous[index]
                up_left = previous[index - bpp] if index >= bpp else 0
                estimate = left + up - up_left
                nearest = left
                best = abs(estimate - left)
                if abs(estimate - up) < best:
                    nearest = up
                    best = abs(estimate - up)
                if abs(estimate - up_left) < best:
                    nearest = up_left
                row[index] = (row[index] + nearest) & 255
        elif filter_type != 0:
            raise ValueError(f"Unsupported PNG filter {filter_type}")
        previous = row
        rows.extend(row)
    return bytes(rows)


def _read_png(path: str) -> np.ndarray:
    """Read an 8- or 16-bit gray, RGB, or RGBA PNG into float HxWxC in 0..1."""
    with open(path, "rb") as stream:
        return _decode_png(stream.read(), path)[:, :, :3]


def _decode_png(data: bytes, path: str, *, rgba8_size: tuple[int, int] | None = None) -> np.ndarray:
    """Decode top-down samples from a single snapshot, retaining any alpha channel."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    pos = 8
    width = height = bit = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        if rgba8_size is not None:
            checksum = data[pos + 8 + length : pos + 12 + length]
            if checksum != struct.pack(">I", zlib.crc32(tag + chunk)):
                raise ValueError(f"Invalid PNG checksum in {path}")
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if rgba8_size is not None and (width, height, bit, color) != (*rgba8_size, 8, 6):
                raise ValueError(f"{path} must be an 8-bit RGBA PNG of size {rgba8_size}")
            if comp != 0 or inter != 0:
                raise ValueError(f"{path} uses PNG compression or interlacing this reader does not support")
            if bit not in (8, 16) or color not in (0, 2, 6):
                raise ValueError(f"{path} must be 8- or 16-bit gray or RGB, got depth {bit} color {color}")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    else:
        if rgba8_size is not None:
            raise ValueError(f"{path} is missing an IEND chunk")
    if width is None or height is None or bit is None or color is None:
        raise ValueError(f"{path} is missing an IHDR chunk")
    channels = {0: 1, 2: 3, 6: 4}[color]
    bpp = channels * (2 if bit == 16 else 1)
    stride = width * bpp
    expected = (stride + 1) * height
    decoder = zlib.decompressobj()
    rows = decoder.decompress(idat, expected + 1)
    if len(rows) != expected or not decoder.eof:
        raise ValueError(f"Invalid PNG pixel data in {path}")
    pixels = _unfilter_png_rows(rows, height, stride, bpp)
    if bit == 16:
        raw = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, channels, 2)
        samples = (raw[..., 0].astype(np.uint16) << 8) | raw[..., 1].astype(np.uint16)
        values = samples.astype(np.float64) / 65535.0
    else:
        values = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, channels).astype(np.float64) / 255.0
    return values


def _as_gray(values: np.ndarray) -> np.ndarray:
    if values.ndim == 2:
        return values
    return values.mean(axis=2)


def _resize_image(values: np.ndarray, width: int, height: int) -> np.ndarray:
    source_h, source_w = int(values.shape[0]), int(values.shape[1])
    if (source_w, source_h) == (width, height):
        return values
    ys = np.linspace(0.0, source_h - 1, height)
    xs = np.linspace(0.0, source_w - 1, width)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, source_h - 1)
    x1 = np.minimum(x0 + 1, source_w - 1)
    ty = (ys - y0)[:, None]
    tx = (xs - x0)[None, :]
    planes = values if values.ndim == 3 else values[:, :, None]
    out = np.empty((height, width, planes.shape[2]), dtype=np.float64)
    for channel in range(planes.shape[2]):
        p00 = planes[y0[:, None], x0[None, :], channel]
        p01 = planes[y0[:, None], x1[None, :], channel]
        p10 = planes[y1[:, None], x0[None, :], channel]
        p11 = planes[y1[:, None], x1[None, :], channel]
        along0 = p00 * (1.0 - tx) + p01 * tx
        along1 = p10 * (1.0 - tx) + p11 * tx
        out[:, :, channel] = along0 * (1.0 - ty) + along1 * ty
    if values.ndim == 2:
        return out[:, :, 0]
    return out


def _blend_opposite_edges(values: np.ndarray, margin: float) -> np.ndarray:
    original = np.array(values, dtype=np.float64)
    out = np.array(original, copy=True)
    height, width = int(out.shape[0]), int(out.shape[1])
    band_y = max(1, min(height // 2, int(round(height * margin))))
    band_x = max(1, min(width // 2, int(round(width * margin))))
    if out.ndim == 3:
        ramp_top = np.linspace(1.0, 0.0, band_y)[:, None, None]
        ramp_bottom = np.linspace(0.0, 1.0, band_y)[:, None, None]
        ramp_left = np.linspace(1.0, 0.0, band_x)[None, :, None]
        ramp_right = np.linspace(0.0, 1.0, band_x)[None, :, None]
    else:
        ramp_top = np.linspace(1.0, 0.0, band_y)[:, None]
        ramp_bottom = np.linspace(0.0, 1.0, band_y)[:, None]
        ramp_left = np.linspace(1.0, 0.0, band_x)[None, :]
        ramp_right = np.linspace(0.0, 1.0, band_x)[None, :]
    average_row = 0.5 * (original[0] + original[-1])
    out[:band_y] = original[:band_y] * (1.0 - ramp_top) + average_row * ramp_top
    out[-band_y:] = original[-band_y:] * (1.0 - ramp_bottom) + average_row * ramp_bottom
    average_col = 0.5 * (out[:, 0] + out[:, -1])
    if out.ndim == 3:
        average_col = average_col[:, None, :]
    else:
        average_col = average_col[:, None]
    out[:, :band_x] = out[:, :band_x] * (1.0 - ramp_left) + average_col * ramp_left
    out[:, -band_x:] = out[:, -band_x:] * (1.0 - ramp_right) + average_col * ramp_right
    return np.clip(out, 0.0, 1.0)


def _periodic_neighbor(field: np.ndarray, axis: int, step: int) -> np.ndarray:
    """Step across a map whose last row and column repeat the first."""
    size = field.shape[axis]
    period = size - 1
    index = np.arange(size)
    unique = np.where(index == period, 0, index)
    nxt = (unique + step) % period
    return np.take(field, nxt, axis=axis)


def _height_to_normal(height: np.ndarray, strength: float) -> np.ndarray:
    """OpenGL tangent-space normal map. Green increases upward in the image."""
    dtype = np.float32 if height.dtype == np.float32 else np.float64
    h = np.asarray(height, dtype=dtype)
    s = dtype(strength)
    up = _periodic_neighbor(h, 0, -1)
    down = _periodic_neighbor(h, 0, 1)
    left = _periodic_neighbor(h, 1, -1)
    right = _periodic_neighbor(h, 1, 1)
    # PNG rows run down, so up - down already measures the positive V
    # derivative. A surface normal points against both height gradients.
    out = np.empty((*h.shape, 3), dtype=dtype)
    np.subtract(left, right, out=out[..., 0])
    out[..., 0] *= s
    np.subtract(down, up, out=out[..., 1])
    out[..., 1] *= s
    out[..., 2] = dtype(1.0)
    length = np.square(out[..., 0])
    length += np.square(out[..., 1])
    length += dtype(1.0)
    np.sqrt(length, out=length)
    np.maximum(length, dtype(1e-8), out=length)
    inv = dtype(0.5) / length
    out *= inv[..., None]
    out += dtype(0.5)
    np.clip(out, dtype(0.0), dtype(1.0), out=out)
    return out


def _levels(values: np.ndarray, in_min: float, in_max: float, out_min: float, out_max: float, gamma: float) -> np.ndarray:
    span = in_max - in_min
    if span <= 1e-12:
        shaped = np.zeros_like(values)
    else:
        shaped = np.clip((values - in_min) / span, 0.0, 1.0)
    if gamma != 1.0:
        shaped = np.power(shaped, gamma)
    return np.clip(out_min + shaped * (out_max - out_min), 0.0, 1.0)


def _prepare_output_path(filepath: str, create_dirs: bool) -> str:
    if not isinstance(filepath, str) or not filepath.strip():
        raise TypeError("filepath must be a non-empty path")
    if not isinstance(create_dirs, bool):
        raise TypeError("create_dirs must be a boolean")
    abs_path = os.path.abspath(filepath)
    parent = os.path.dirname(abs_path)
    if parent:
        if create_dirs:
            os.makedirs(parent, exist_ok=True)
        elif not os.path.isdir(parent):
            raise FileNotFoundError(f"Directory does not exist: {parent}")
    return abs_path


def _require_unit(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {number}")
    return number


def _unit_span(name: str, value: Any, *, upper: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    number = float(value)
    if not 0.0 < number <= upper:
        raise ValueError(f"{name} must be in (0, {upper}], got {number}")
    return number


def make_texture(
    filepath: str,
    *,
    kind: str = "noise",
    size: int = 256,
    seed: int = 0,
    minimum: float = 0.0,
    maximum: float = 1.0,
    cells: int = 8,
    octaves: int = 4,
    persistence: float = 0.5,
    warp: float = 0.2,
    tile_size: float = 0.25,
    grout: float = 0.08,
    variation: float = 0.35,
    threads: int = 8,
    thickness: float = 0.45,
    normal: str | None = None,
    strength: float = 2.0,
    grayscale: bool = False,
    depth: int = 8,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a tileable procedural texture as a PNG.

    ``kind`` is noise, voronoi, fbm, ridged, crystal (Worley F2-F1), domain_warp,
    bricks, scratches, tiles, or weave. ``tiles`` paints a grout grid over a brick
    and Voronoi interior. ``tile_size`` is the tile width as a fraction of the
    image; the count is rounded so opposite edges match. ``grout`` is the line
    width as a fraction of one tile. ``variation`` tints each tile. ``weave``
    multiplies two perpendicular ridged bands into a height field. ``threads``
    is the count along each side and ``thickness`` is the band width as a
    fraction of one thread. ``minimum`` and ``maximum`` clamp the field into
    that range. The same ``seed`` repeats the same pixels. Opposite edges are
    the same sample. ``grayscale`` writes one channel. ``depth`` is 8 or 16
    bits per sample. Byte 0 stores 0.0 and the full-scale byte stores 1.0.

    ``normal``, when set, also writes an OpenGL height-to-normal map of this
    height (green is up) and the result includes both paths. The
    ``height_to_normal`` action on ``process_texture`` is unchanged.
    """
    if kind not in _TEXTURE_KINDS:
        raise ValueError(f"kind must be one of {list(_TEXTURE_KINDS)}, got {kind!r}")
    if isinstance(size, bool) or not isinstance(size, int) or not 2 <= size <= 2048:
        raise ValueError(f"size must be an integer from 2 to 2048, got {size!r}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed must be a non-negative integer, got {seed!r}")
    if isinstance(cells, bool) or not isinstance(cells, int) or not 1 <= cells <= 256:
        raise ValueError(f"cells must be an integer from 1 to 256, got {cells!r}")
    if isinstance(octaves, bool) or not isinstance(octaves, int) or not 1 <= octaves <= 8:
        raise ValueError(f"octaves must be an integer from 1 to 8, got {octaves!r}")
    if isinstance(persistence, bool) or not isinstance(persistence, (int, float)):
        raise TypeError("persistence must be a number")
    gain = float(persistence)
    if not 0.0 <= gain <= 1.0:
        raise ValueError(f"persistence must be between 0 and 1, got {gain}")
    if isinstance(warp, bool) or not isinstance(warp, (int, float)):
        raise TypeError("warp must be a number")
    warp_amount = float(warp)
    if not 0.0 <= warp_amount <= 1.0:
        raise ValueError(f"warp must be between 0 and 1, got {warp_amount}")
    if not isinstance(grayscale, bool):
        raise TypeError("grayscale must be a boolean")
    if depth not in (8, 16):
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    tile = _unit_span("tile_size", tile_size, upper=1.0)
    grout_width = _require_unit("grout", grout)
    if grout_width >= 0.5:
        raise ValueError(f"grout must be below 0.5, got {grout_width}")
    color_variation = _require_unit("variation", variation)
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 64:
        raise ValueError(f"threads must be an integer from 1 to 64, got {threads!r}")
    thread_width = _unit_span("thickness", thickness, upper=1.0)
    if normal is not None and (not isinstance(normal, str) or not normal.strip()):
        raise TypeError("normal must be a PNG path")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or float(strength) < 0.0:
        raise ValueError(f"strength must be a non-negative number, got {strength!r}")
    low = _require_unit("minimum", minimum)
    high = _require_unit("maximum", maximum)
    if low > high:
        raise ValueError(f"minimum and maximum must satisfy minimum <= maximum, got {low}..{high}")

    field = _texture_field(
        kind,
        size,
        cells,
        seed,
        octaves=octaves,
        persistence=gain,
        warp=warp_amount,
        tile_size=tile,
        grout=grout_width,
        variation=color_variation,
        threads=threads,
        thickness=thread_width,
    )
    span = high - low
    if field.ndim == 3:
        values = np.clip(low + np.clip(field, 0.0, 1.0) * span, low, high)
        gray = values.mean(axis=2)
        stored = gray if grayscale else values
    else:
        values = np.clip(low + np.clip(field, 0.0, 1.0) * span, low, high)
        gray = values
        stored = values if grayscale else np.repeat(values[:, :, None], 3, axis=2)
    abs_path = _prepare_output_path(filepath, create_dirs)
    _write_png(abs_path, stored, depth=depth)
    result = {
        "path": abs_path,
        "kind": kind,
        "size": size,
        "seed": seed,
        "cells": cells,
        "octaves": octaves,
        "persistence": gain,
        "warp": warp_amount,
        "tile_size": tile,
        "grout": grout_width,
        "variation": color_variation,
        "threads": threads,
        "thickness": thread_width,
        "grayscale": grayscale,
        "depth": depth,
        "minimum": low,
        "maximum": high,
        "width": size,
        "height": size,
    }
    if normal is not None:
        normal_path = _prepare_output_path(normal, create_dirs)
        _write_png(normal_path, _height_to_normal(gray, float(strength)), depth=depth)
        result["normal"] = normal_path
        result["strength"] = float(strength)
    return result


def process_texture(
    filepath: str,
    output: str,
    *,
    action: str,
    strength: float = 2.0,
    in_min: float = 0.0,
    in_max: float = 1.0,
    out_min: float = 0.0,
    out_max: float = 1.0,
    gamma: float = 1.0,
    occlusion: str | None = None,
    roughness: str | None = None,
    metallic: str | None = None,
    occlusion_value: float = 1.0,
    roughness_value: float = 0.5,
    metallic_value: float = 0.0,
    width: int | None = None,
    height: int | None = None,
    margin: float = 0.15,
    grayscale: bool = False,
    depth: int = 8,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Numpy image ops: height-to-normal, levels, ORM pack, seamless edges, or resize.

    ``height_to_normal`` writes an OpenGL tangent-space normal map (green is up).
    ``orm`` packs occlusion, roughness, and metallic into R, G, and B. A missing
    map uses the matching constant. ``seamless`` blends opposite edges so the
    image tiles. ``levels`` remaps ``in_min``..``in_max`` onto ``out_min``..``out_max``
    and applies ``gamma``.
    """
    if action not in _PROCESS_ACTIONS:
        raise ValueError(f"action must be one of {list(_PROCESS_ACTIONS)}, got {action!r}")
    if not isinstance(grayscale, bool):
        raise TypeError("grayscale must be a boolean")
    if depth not in (8, 16):
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or float(strength) < 0.0:
        raise ValueError(f"strength must be a non-negative number, got {strength!r}")
    if isinstance(gamma, bool) or not isinstance(gamma, (int, float)) or float(gamma) <= 0.0:
        raise ValueError(f"gamma must be a positive number, got {gamma!r}")
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0.0 < float(margin) <= 0.5:
        raise ValueError(f"margin must be between 0 and 0.5, got {margin!r}")
    low_in = _require_unit("in_min", in_min)
    high_in = _require_unit("in_max", in_max)
    low_out = _require_unit("out_min", out_min)
    high_out = _require_unit("out_max", out_max)
    if low_in > high_in or low_out > high_out:
        raise ValueError("levels ranges must satisfy min <= max")

    def _dim(name: str, value: int | None) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4096:
            raise ValueError(f"{name} must be an integer from 1 to 4096, got {value!r}")
        return value

    out_w = _dim("width", width)
    out_h = _dim("height", height)

    if action == "orm":
        channels: list[np.ndarray] = []
        for path, constant, label in (
            (occlusion, occlusion_value, "occlusion_value"),
            (roughness, roughness_value, "roughness_value"),
            (metallic, metallic_value, "metallic_value"),
        ):
            if isinstance(path, str) and path.strip():
                channels.append(_as_gray(_read_png(path)))
            else:
                channels.append(np.full((1, 1), _require_unit(label, constant), dtype=np.float64))
        target_h, target_w = channels[0].shape
        for plane in channels[1:]:
            if plane.shape != (1, 1):
                target_h, target_w = plane.shape
                break
        if target_h == 1 and target_w == 1:
            target_w, target_h = 8, 8
        if out_w is not None and out_h is not None:
            target_w, target_h = out_w, out_h
        packed = [
            plane if plane.shape == (target_h, target_w) else _resize_image(plane, target_w, target_h)
            for plane in channels
        ]
        image = np.stack(packed, axis=-1)
    else:
        if not isinstance(filepath, str) or not filepath.strip():
            raise TypeError("filepath must be a non-empty path")
        source = _read_png(filepath)
        if action == "height_to_normal":
            image = _height_to_normal(_as_gray(source), float(strength))
        elif action == "levels":
            image = _levels(source, low_in, high_in, low_out, high_out, float(gamma))
        elif action == "seamless":
            image = _blend_opposite_edges(source, float(margin))
        else:
            if out_w is None or out_h is None:
                raise ValueError("resize requires width and height")
            image = _resize_image(source, out_w, out_h)
        if action == "resize" and (out_w is None or out_h is None):
            raise ValueError("resize requires width and height")
        if out_w is not None and out_h is not None and action not in ("resize", "orm"):
            image = _resize_image(image, out_w, out_h)

    if grayscale and image.ndim == 3 and action != "height_to_normal" and action != "orm":
        image = _as_gray(image)
    abs_path = _prepare_output_path(output, create_dirs)
    _write_png(abs_path, image, depth=depth)
    written_h, written_w = int(image.shape[0]), int(image.shape[1])
    return {
        "path": abs_path,
        "action": action,
        "width": written_w,
        "height": written_h,
        "depth": depth,
        "grayscale": bool(image.ndim == 2),
        "channels": 1 if image.ndim == 2 else int(image.shape[2]),
    }


__all__ = [
    "bake_material_to_pbr",
    "bake_scene_materials",
    "inspect_material_textures",
    "make_texture",
    "process_texture",
]

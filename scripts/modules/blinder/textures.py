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
) -> dict[str, Any]:
    """Bake `target`'s procedural material into a portable image-backed Principled material.

    When `auto_uv` is set and the mesh has no UV map, Smart UV Project runs first.
    `pack_orm` writes and wires the glTF ORM texture (R=AO, G=roughness, B=metallic)
    through a Separate Color node and the glTF Material Output occlusion socket.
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
    if maps is None or isinstance(maps, (str, bytes)) or not isinstance(maps, Sequence) or len(maps) == 0:
        raise ValueError("maps must be a non-empty sequence of bake map names")

    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    original_name = None
    if len(mesh.materials) > 0 and mesh.materials[0] is not None:
        original_name = mesh.materials[0].name

    uv_created = False
    if auto_uv and not mesh.uv_layers:
        api.uv_smart_project(obj, scale_to_bounds=True)
        uv_created = True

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


def _write_rgb_png(path: str, rgb: np.ndarray) -> None:
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise TypeError("PNG writer expects uint8 RGB")
    raw = b"".join(b"\x00" + np.ascontiguousarray(rgb[row]).tobytes() for row in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(png)


def make_texture(
    filepath: str,
    *,
    kind: str = "noise",
    size: int = 256,
    seed: int = 0,
    minimum: float = 0.0,
    maximum: float = 1.0,
    cells: int = 8,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a tileable grayscale noise or Voronoi texture as an 8-bit RGB PNG.

    ``minimum`` and ``maximum`` clamp the field into that range before it is stored,
    with byte 0 meaning 0.0 and byte 255 meaning 1.0. The same ``seed`` repeats the
    same pixels. Opposite edges are the same sample, so the image tiles.
    """
    if kind not in ("noise", "voronoi"):
        raise ValueError(f"kind must be 'noise' or 'voronoi', got {kind!r}")
    if isinstance(size, bool) or not isinstance(size, int) or not 2 <= size <= 2048:
        raise ValueError(f"size must be an integer from 2 to 2048, got {size!r}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed must be a non-negative integer, got {seed!r}")
    if isinstance(cells, bool) or not isinstance(cells, int) or not 1 <= cells <= 256:
        raise ValueError(f"cells must be an integer from 1 to 256, got {cells!r}")
    if isinstance(minimum, bool) or not isinstance(minimum, (int, float)):
        raise TypeError("minimum must be a number")
    if isinstance(maximum, bool) or not isinstance(maximum, (int, float)):
        raise TypeError("maximum must be a number")
    low = float(minimum)
    high = float(maximum)
    if not 0.0 <= low <= high <= 1.0:
        raise ValueError(f"minimum and maximum must satisfy 0 <= minimum <= maximum <= 1, got {low}..{high}")
    if not isinstance(filepath, str) or not filepath.strip():
        raise TypeError("filepath must be a non-empty path")
    if not isinstance(create_dirs, bool):
        raise TypeError("create_dirs must be a boolean")

    field = _tileable_noise(size, cells, seed) if kind == "noise" else _tileable_voronoi(size, cells, seed)
    values = np.clip(low + np.clip(field, 0.0, 1.0) * (high - low), low, high)
    channel = np.clip(np.rint(values * 255.0), 0, 255).astype(np.uint8)
    rgb = np.repeat(channel[:, :, None], 3, axis=2)

    abs_path = os.path.abspath(filepath)
    parent = os.path.dirname(abs_path)
    if parent:
        if create_dirs:
            os.makedirs(parent, exist_ok=True)
        elif not os.path.isdir(parent):
            raise FileNotFoundError(f"Directory does not exist: {parent}")
    _write_rgb_png(abs_path, rgb)
    return {
        "path": abs_path,
        "kind": kind,
        "size": size,
        "seed": seed,
        "cells": cells,
        "minimum": low,
        "maximum": high,
        "width": size,
        "height": size,
    }


__all__ = [
    "bake_material_to_pbr",
    "bake_scene_materials",
    "inspect_material_textures",
    "make_texture",
]

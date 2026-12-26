# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a material to packed ORM maps and cross-engine exports.

The bake rasterizes the mesh UV islands, samples the Principled shader,
dilates a mip-safe bleed, and writes base color plus an ORM texture
(occlusion, roughness, metallic). Outputs are a MaterialX document, glTF,
and a USDZ package. Base color is tagged sRGB and ORM is tagged linear.
"""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np

_BASE_SPACE = "sRGB"
_DATA_SPACE = "Non-Color"


def pack(
    output_dir: str,
    *,
    material: str,
    name: str,
    resolution: int = 512,
    padding: int = 8,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
) -> dict:
    """Bake ``material`` through ``name`` UVs and export MaterialX, glTF, and USDZ."""
    import blinder
    from blinder.material_publish import check_flags

    check_flags(export=export, create_object=create_object, overwrite=overwrite)

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if not isinstance(material, str) or not material:
        raise ValueError("material must name a material")
    if not isinstance(name, str) or not name:
        raise ValueError("name must name a mesh")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 512 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 512 to 4096")
    if isinstance(padding, bool) or not isinstance(padding, int) or not 0 <= padding <= 64:
        raise ValueError("padding must be an integer from 0 to 64")

    source = blinder.data.materials.get(material)
    if source is None:
        raise ValueError(f"material {material!r} was not found")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")

    mask = _coverage(obj.data, resolution)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    baked_procedural = False
    normal_path = None
    if _needs_procedural_bake(source):
        samples, errors, baked_normal = _bake_procedural(obj, source, mask, resolution, padding)
        baked_procedural = True
        if baked_normal is not None:
            normal_path = out / "normal.png"
            _write_png(normal_path, _bleed(baked_normal, padding), _DATA_SPACE)
    else:
        samples, errors = _sample(source, mask)
    base, rough, metal, occlusion = (_bleed(image, padding) for image in samples)
    orm = np.zeros_like(base)
    orm[..., 0] = occlusion[..., 0]
    orm[..., 1] = rough[..., 0]
    orm[..., 2] = metal[..., 0]
    orm[..., 3] = base[..., 3]

    base_path = out / "basecolor.png"
    orm_path = out / "orm.png"
    base_space = _write_png(base_path, base, _BASE_SPACE)
    orm_space = _write_png(orm_path, orm, _DATA_SPACE)
    mtlx_path = out / "material.mtlx"
    _write_mtlx(mtlx_path, base_path.name, orm_path.name, normal_name=None if normal_path is None else normal_path.name)
    packed = _assign(obj, base_path, orm_path, normal_path=normal_path)

    from blinder.material_publish import publish
    exported = publish(out, "material", obj, export=export, overwrite=overwrite, usdz=True)
    pixels = _pixels(mask, padding)
    valid = not errors and base_space == _BASE_SPACE and orm_space == _DATA_SPACE
    files = {
        "base_color": str(base_path),
        "orm": str(orm_path),
        "mtlx": str(mtlx_path),
        **exported,
    }
    if normal_path is not None:
        files["normal"] = str(normal_path)
    return {
        "ok": True,
        "material": source.name,
        "packed_material": packed.name,
        "object": obj.name,
        "resolution": resolution,
        "padding": padding,
        "baked_procedural": baked_procedural,
        "orm_channels": ["occlusion", "roughness", "metallic"],
        "colorspace": {
            "base_color": base_space,
            "orm": orm_space,
            "sources_valid": not errors,
            "valid": valid,
            "errors": errors,
        },
        "pixels": pixels,
        "files": files,
    }


def _needs_procedural_bake(material) -> bool:
    shader = _principled(material)
    direct = {"ShaderNodeTexImage", "ShaderNodeRGB", "ShaderNodeValue"}
    for name in ("Base Color", "Roughness", "Metallic"):
        socket = shader.inputs[name]
        if socket.is_linked:
            node = socket.links[0].from_node
            if node.bl_idname not in direct or (node.bl_idname == "ShaderNodeTexImage" and node.image is None):
                return True
    return False


def _load_topdown_png(path: str, mask: np.ndarray, channels: int) -> np.ndarray:
    import blinder

    img = blinder.data.images.load(path, check_existing=False)
    try:
        arr = _image_array(img)
    finally:
        blinder.data.images.remove(img)
    # _image_array is bottom-up; flip to top-down to match _paint/_write_png conventions.
    topdown = arr[::-1]
    if topdown.shape[:2] != mask.shape:
        ys, xs = np.mgrid[0 : mask.shape[0], 0 : mask.shape[1]]
        u = (xs + 0.5) / mask.shape[1]
        v = (ys + 0.5) / mask.shape[0]
        topdown = _lookup(topdown, u, v)
    out = np.zeros((mask.shape[0], mask.shape[1], 4), dtype=np.float64)
    if channels == 1:
        val = topdown[..., 0]
        out[..., 0] = val
        out[..., 1] = val
        out[..., 2] = val
    else:
        out[..., :3] = topdown[..., :3]
    out[..., :3] = np.clip(out[..., :3], 0.0, 1.0)
    out[..., 3] = mask.astype(np.float64)
    return out


def _bake_procedural(obj, source, mask, resolution: int, padding: int):
    import tempfile
    from blinder.textures import bake_material_to_pbr

    prev_materials = list(obj.data.materials)
    obj.data.materials.clear()
    obj.data.materials.append(source)
    try:
        with tempfile.TemporaryDirectory(prefix="blinder_pack_proc_") as tmp:
            report = bake_material_to_pbr(
                obj,
                tmp,
                resolution=resolution,
                samples=4,
                maps=("base_color", "roughness", "metallic", "ao", "normal"),
                pack_orm=False,
                assign=False,
                auto_uv=False,
                margin=max(padding, 2),
            )
            baked_maps = report.get("maps", {})
            base = _load_topdown_png(baked_maps["base_color"], mask, 3) if "base_color" in baked_maps else _paint(("value", (0.8, 0.8, 0.8)), mask, 3)
            rough = _load_topdown_png(baked_maps["roughness"], mask, 1) if "roughness" in baked_maps else _paint(("value", 0.5), mask, 1)
            metal = _load_topdown_png(baked_maps["metallic"], mask, 1) if "metallic" in baked_maps else _paint(("value", 0.0), mask, 1)
            ao = _load_topdown_png(baked_maps["ao"], mask, 1) if "ao" in baked_maps else _paint(("value", 1.0), mask, 1)
            normal = _load_topdown_png(baked_maps["normal"], mask, 3) if "normal" in baked_maps else None
            return (base, rough, metal, ao), [], normal
    finally:
        obj.data.materials.clear()
        for mat in prev_materials:
            obj.data.materials.append(mat)


def _sample(material, mask):
    shader = _principled(material)
    errors = []
    base = _paint(_socket(shader.inputs["Base Color"], errors, "base_color", _BASE_SPACE), mask, 3)
    rough = _paint(_socket(shader.inputs["Roughness"], errors, "roughness", _DATA_SPACE), mask, 1)
    metal = _paint(_socket(shader.inputs["Metallic"], errors, "metallic", _DATA_SPACE), mask, 1)
    occlusion = _paint(_occlusion(material, errors), mask, 1)
    return (base, rough, metal, occlusion), errors


def _principled(material):
    tree = material.node_tree
    if tree is None:
        raise ValueError(f"material {material.name!r} has no node tree")
    for node in tree.nodes:
        if node.bl_idname == "ShaderNodeBsdfPrincipled":
            return node
    raise ValueError(f"material {material.name!r} has no Principled BSDF")


def _socket(socket, errors, role, expected):
    if not socket.is_linked:
        return ("value", _value(socket.default_value))
    node = socket.links[0].from_node
    if node.bl_idname == "ShaderNodeTexImage" and node.image is not None:
        _audit(node.image, expected, role, errors)
        return ("image", _image_array(node.image))
    if node.bl_idname == "ShaderNodeRGB":
        return ("value", _value(node.outputs[0].default_value))
    if node.bl_idname == "ShaderNodeValue":
        return ("value", float(node.outputs[0].default_value))
    raise ValueError(f"{role} uses unsupported node {node.bl_idname}")


def _occlusion(material, errors):
    tree = material.node_tree
    for node in tree.nodes:
        if node.name != "Occlusion" and node.label != "Occlusion":
            continue
        if node.bl_idname == "ShaderNodeTexImage" and node.image is not None:
            _audit(node.image, _DATA_SPACE, "occlusion", errors)
            return ("image", _image_array(node.image))
        if node.bl_idname == "ShaderNodeValue":
            return ("value", float(node.outputs[0].default_value))
    return ("value", 1.0)


def _audit(image, expected, role, errors):
    actual = image.colorspace_settings.name
    if actual != expected:
        errors.append({"map": role, "expected": expected, "actual": actual})


def _value(value):
    try:
        return float(value)
    except TypeError:
        return tuple(float(channel) for channel in list(value)[:3])


def _paint(source, mask, channels):
    kind, data = source
    height, width = mask.shape
    image = np.zeros((height, width, 4), dtype=np.float64)
    if kind == "value":
        raw = np.atleast_1d(np.asarray(data, dtype=np.float64))
        if raw.size == 1:
            image[..., :channels] = raw[0]
        else:
            count = min(channels, raw.size)
            image[..., :count] = raw[:count]
    else:
        ys, xs = np.mgrid[0:height, 0:width]
        u = (xs + 0.5) / width
        v = (ys + 0.5) / height
        sampled = _lookup(data, u, v)
        count = min(channels, sampled.shape[-1])
        image[..., :count] = sampled[..., :count]
    image[..., :3] = np.clip(image[..., :3], 0.0, 1.0)
    image[..., 3] = mask.astype(np.float64)
    return image


def _lookup(image, u, v):
    height, width = image.shape[:2]
    x = np.clip(np.rint(u * (width - 1)).astype(np.int32), 0, width - 1)
    y = np.clip(np.rint(v * (height - 1)).astype(np.int32), 0, height - 1)
    return image[y, x]


def _image_array(image):
    width, height = map(int, image.size)
    channels = int(image.channels)
    buffer = np.empty(width * height * channels, dtype=np.float32)
    image.pixels.foreach_get(buffer)
    array = buffer.reshape(height, width, channels).astype(np.float64)
    if channels == 3:
        alpha = np.ones((height, width, 1), dtype=np.float64)
        array = np.concatenate([array, alpha], axis=-1)
    return array


def _coverage(mesh, resolution):
    layer = mesh.uv_layers.active
    if layer is None:
        raise ValueError("mesh has no UV map")
    mask = np.zeros((resolution, resolution), dtype=bool)
    ys, xs = np.mgrid[0:resolution, 0:resolution]
    points = np.stack([(xs + 0.5) / resolution, (ys + 0.5) / resolution], axis=-1)
    for poly in mesh.polygons:
        uvs = np.asarray([layer.data[index].uv[:] for index in poly.loop_indices], dtype=np.float64)
        for index in range(1, len(uvs) - 1):
            mask |= _triangle(points, uvs[0], uvs[index], uvs[index + 1])
    if not bool(mask.any()):
        raise ValueError("UV islands do not cover any texel")
    return mask


def _triangle(points, a, b, c):
    v0 = c - a
    v1 = b - a
    v2 = points - a
    dot00 = float(np.dot(v0, v0))
    dot01 = float(np.dot(v0, v1))
    dot11 = float(np.dot(v1, v1))
    denom = dot00 * dot11 - dot01 * dot01
    if abs(denom) < 1e-20:
        return np.zeros(points.shape[:2], dtype=bool)
    inv = 1.0 / denom
    dot02 = v2 @ v0
    dot12 = v2 @ v1
    uu = (dot11 * dot02 - dot01 * dot12) * inv
    vv = (dot00 * dot12 - dot01 * dot02) * inv
    return (uu >= -1e-6) & (vv >= -1e-6) & (uu + vv <= 1.0 + 1e-6)


def _bleed(image, padding):
    out = np.array(image, copy=True)
    for _ in range(padding):
        filled = out[..., 3] > 0.5
        acc = out
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            shifted = _shift(out, dy, dx)
            take = (~filled) & (shifted[..., 3] > 0.5)
            if not np.any(take):
                continue
            if acc is out:
                acc = np.array(out, copy=True)
            acc[take] = shifted[take]
            filled |= take
        out = acc
    return out


def _shift(image, dy, dx):
    shifted = np.zeros_like(image)
    height, width = image.shape[:2]
    y_src = slice(max(dy, 0), height + min(dy, 0))
    y_dst = slice(max(-dy, 0), height - max(dy, 0))
    x_src = slice(max(dx, 0), width + min(dx, 0))
    x_dst = slice(max(-dx, 0), width - max(dx, 0))
    shifted[y_dst, x_dst] = image[y_src, x_src]
    return shifted


def _pixels(mask, padding):
    ys, xs = np.nonzero(mask)
    y_mid = int(np.median(ys))
    row = xs[ys == y_mid]
    x0 = int(row.min())
    x1 = int(row.max())
    inside_x = int(round((x0 + x1) / 2))
    return {
        "inside": [inside_x, y_mid],
        "edge": [x0, y_mid],
        "near": [x0 - 1, y_mid],
        "far": [x0 - 1 - padding - 2, y_mid],
    }


def _assign(obj, base_path, orm_path, *, normal_path=None):
    import blinder

    material = blinder.data.materials.new(f"{obj.name}_Packed")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    base = tree.nodes.new("ShaderNodeTexImage")
    base.image = _load(base_path, _BASE_SPACE)
    packed = tree.nodes.new("ShaderNodeTexImage")
    packed.image = _load(orm_path, _DATA_SPACE)
    split = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(base.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(packed.outputs["Color"], split.inputs["Color"])
    tree.links.new(split.outputs["Green"], shader.inputs["Roughness"])
    tree.links.new(split.outputs["Blue"], shader.inputs["Metallic"])
    if normal_path is not None:
        normal_tex = tree.nodes.new("ShaderNodeTexImage")
        normal_tex.image = _load(normal_path, _DATA_SPACE)
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(normal_tex.outputs["Color"], normal_map.inputs["Color"])
        tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if obj.data.materials:
        obj.data.materials[0] = material
    else:
        obj.data.materials.append(material)
    return material


def _load(path, colorspace):
    import blinder

    image = blinder.data.images.load(str(path))
    image.colorspace_settings.name = colorspace
    return image


def _write_png(path: Path, rgba: np.ndarray, colorspace: str) -> str:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.colorspace_settings.name = colorspace
        image.pixels.foreach_set(np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
        return image.colorspace_settings.name
    finally:
        blinder.data.images.remove(image)


def _write_mtlx(path: Path, base_name: str, orm_name: str, *, normal_name: str | None = None) -> None:
    root = ET.Element("materialx", version="1.38")
    surface = ET.SubElement(root, "standard_surface", name="SR_pack", type="surfaceshader")
    ET.SubElement(surface, "input", name="base_color", type="color3", nodename="basecolor_tex")
    ET.SubElement(
        surface, "input", name="specular_roughness", type="float", nodename="orm_split", nodeoutput="outg",
    )
    ET.SubElement(surface, "input", name="metalness", type="float", nodename="orm_split", nodeoutput="outb")
    if normal_name:
        ET.SubElement(surface, "input", name="normal", type="vector3", nodename="normal_map")
    material = ET.SubElement(root, "surfacematerial", name="MAT_pack", type="material")
    ET.SubElement(material, "input", name="surfaceshader", type="surfaceshader", nodename="SR_pack")
    base = ET.SubElement(root, "tiledimage", name="basecolor_tex", type="color3")
    ET.SubElement(base, "input", name="file", type="filename", value=base_name, colorspace="srgb_texture")
    orm = ET.SubElement(root, "tiledimage", name="orm_tex", type="color3")
    ET.SubElement(orm, "input", name="file", type="filename", value=orm_name, colorspace="lin_rec709")
    split = ET.SubElement(root, "separate3", name="orm_split", type="color3")
    ET.SubElement(split, "input", name="in", type="color3", nodename="orm_tex")
    if normal_name:
        ntex = ET.SubElement(root, "tiledimage", name="normal_tex", type="vector3")
        ET.SubElement(ntex, "input", name="file", type="filename", value=normal_name, colorspace="lin_rec709")
        nmap = ET.SubElement(root, "normalmap", name="normal_map", type="vector3")
        ET.SubElement(nmap, "input", name="in", type="vector3", nodename="normal_tex")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)

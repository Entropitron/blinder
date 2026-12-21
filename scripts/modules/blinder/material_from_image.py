# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reference-image to seamless tileable PBR material.

De-lights a photo or swatch, estimates albedo, roughness, metallic, height,
AO, and normal maps, synthesizes a seamless tile, and writes matched
MaterialX and glTF parameters plus glTF, USD, and USDZ exports.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np

_PRESETS = ("swatch", "brick", "fabric", "metal", "wood")


def create(
    output_dir: str,
    *,
    image: str | None = None,
    preset: str = "swatch",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    seamless: bool = True,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Extract a tileable PBR material from ``image`` or a synthetic ``preset`` swatch."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    from blinder.material_graph import check_bake_resolution
    check_bake_resolution(resolution)
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    from blinder.material_graph import check_bake
    check_bake(bake)
    from blinder.material_graph import check_displacement_scale
    if displacement_scale is not None:
        check_displacement_scale(displacement_scale)
    if not isinstance(seamless, bool):
        raise ValueError("seamless must be a boolean")
    if image is not None and (not isinstance(image, str) or not image):
        raise ValueError("image must be a nonempty path")

    source = _load_source(image, preset, resolution, seed)
    maps, params = _extract(source, seamless)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(image).stem if image else preset
    paths = {}
    for key, pixels in maps.items():
        path = out / f"{stem}_{key}.png"
        _write_png(path, pixels)
        paths[key] = str(path)

    mtlx = out / f"{stem}.mtlx"
    gltf_params = out / f"{stem}_gltf.json"
    _write_mtlx(mtlx, stem, params)
    gltf_params.write_text(json.dumps(params["gltf"], indent=2) + "\n", encoding="utf-8")
    paths["mtlx"] = str(mtlx)
    paths["gltf_params"] = str(gltf_params)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, stem))
    material = _material(stem, paths, params)
    assign(target, material)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, "material_from_image", displacement_scale, height_path=paths.get("height"))

    from blinder.material_publish import publish
    exported = publish(out, stem, target, export=export, overwrite=overwrite, usdz=True)
    source_light = _lighting_span(source)
    delight_light = _lighting_span(maps["albedo"])
    return {
        "ok": True,
        "preset": preset,
        "image": image,
        "seamless": seamless,
        "object": None if target is None else target.name,
        "material": material.name,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "inputs": _wired_inputs(material),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "source_lighting_span": source_light,
        "delight_lighting_span": delight_light,
        "metallic": params["metallic"],
        "roughness": params["roughness"],
        "ior": params["ior"],
        "files": {**paths, **exported},
    }


def _load_source(image: str | None, preset: str, resolution: int, seed: int) -> np.ndarray:
    if image is None:
        return _synthetic(preset, resolution, seed)
    path = Path(image)
    if not path.is_file():
        raise ValueError(f"image {image!r} was not found")
    return _resize(_load_rgba(str(path)), resolution)


def _extract(source: np.ndarray, seamless: bool) -> tuple[dict, dict]:
    rgb = np.clip(source[..., :3], 0.0, 1.0)
    albedo = _delight(rgb)
    if seamless:
        albedo = _seamless(albedo)
    luma = _luma(albedo)
    height = np.clip(0.35 + 0.65 * luma, 0.0, 1.0)
    if seamless:
        height = _seamless(height)
    contrast = _local_contrast(luma)
    roughness = np.clip(0.28 + 0.55 * (1.0 - contrast) + 0.12 * (1.0 - luma), 0.0, 1.0)
    saturation = _saturation(albedo)
    metallic = np.clip((luma - 0.42) * (1.0 - saturation) * 2.4, 0.0, 1.0)
    ao = np.clip(0.55 + 0.45 * height - 0.25 * _local_contrast(height), 0.0, 1.0)
    maps = {
        "albedo": _rgba(albedo),
        "roughness": _gray(roughness),
        "metallic": _gray(metallic),
        "height": _gray(height),
        "ao": _gray(ao),
        "normal": _normal(height),
    }
    metal_mean = float(metallic.mean())
    rough_mean = float(roughness.mean())
    ior = 1.45 if metal_mean < 0.35 else 1.8
    params = {
        "metallic": metal_mean,
        "roughness": rough_mean,
        "ior": ior,
        "base_color": [float(albedo[..., i].mean()) for i in range(3)],
        "gltf": {
            "pbrMetallicRoughness": {
                "baseColorTexture": "albedo",
                "metallicFactor": metal_mean,
                "roughnessFactor": rough_mean,
                "metallicRoughnessTexture": "orm",
            },
            "normalTexture": "normal",
            "occlusionTexture": "ao",
            "ior": ior,
        },
    }
    return maps, params


def _delight(rgb: np.ndarray) -> np.ndarray:
    luma = _luma(rgb)
    illumination = np.maximum(_blur(luma, 5), 0.08)
    scale = float(illumination.mean()) / illumination
    return np.clip(rgb * scale[..., None], 0.0, 1.0)


def _seamless(image: np.ndarray) -> np.ndarray:
    values = image if image.ndim == 3 else image[..., None]
    height, width = values.shape[:2]
    rolled = np.roll(np.roll(values, height // 2, axis=0), width // 2, axis=1)
    yy = np.linspace(-1.0, 1.0, height)[:, None]
    xx = np.linspace(-1.0, 1.0, width)[None, :]
    wy = 0.5 + 0.5 * np.cos(np.clip(np.abs(yy), 0.0, 1.0) * math.pi)
    wx = 0.5 + 0.5 * np.cos(np.clip(np.abs(xx), 0.0, 1.0) * math.pi)
    weight = (wy * wx)[..., None]
    blended = values * weight + rolled * (1.0 - weight)
    return blended[..., 0] if image.ndim == 2 else blended


def _synthetic(preset: str, resolution: int, seed: int) -> np.ndarray:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    lighting = 0.38 + 0.62 * u
    rgb = np.zeros((resolution, resolution, 3), dtype=np.float64)
    if preset == "brick":
        row = np.floor(v * 6.0)
        shift = np.where(row.astype(np.int32) % 2 == 0, 0.0, 0.5)
        brick_u = np.mod(u * 4.0 + shift, 1.0)
        brick_v = np.mod(v * 6.0, 1.0)
        mortar = ((brick_u < 0.08) | (brick_v < 0.10)).astype(np.float64)
        rgb[..., 0] = 0.55 * (1.0 - mortar) + 0.62 * mortar
        rgb[..., 1] = 0.22 * (1.0 - mortar) + 0.58 * mortar
        rgb[..., 2] = 0.16 * (1.0 - mortar) + 0.52 * mortar
    elif preset == "fabric":
        weave = 0.5 + 0.5 * np.sin(u * 28.0 * math.tau) * np.sin(v * 28.0 * math.tau)
        rgb[..., 0] = 0.28 + 0.18 * weave
        rgb[..., 1] = 0.34 + 0.16 * weave
        rgb[..., 2] = 0.42 + 0.14 * weave
    elif preset == "metal":
        brush = 0.5 + 0.5 * np.sin((v * 36.0 + 0.15 * noise) * math.tau)
        rgb[..., 0] = 0.62 + 0.16 * brush
        rgb[..., 1] = 0.63 + 0.16 * brush
        rgb[..., 2] = 0.66 + 0.14 * brush
    elif preset == "wood":
        rings = 0.5 + 0.5 * np.sin((u * 18.0 + 1.2 * np.sin(v * 5.0)) * math.tau)
        rgb[..., 0] = 0.42 + 0.18 * rings
        rgb[..., 1] = 0.26 + 0.10 * rings
        rgb[..., 2] = 0.12 + 0.05 * rings
    else:
        rgb[..., 0] = 0.46 + 0.16 * noise
        rgb[..., 1] = 0.32 + 0.12 * noise
        rgb[..., 2] = 0.22 + 0.08 * noise
    rgb = np.clip(rgb * lighting[..., None], 0.0, 1.0)
    return _rgba(rgb)


def _lighting_span(image: np.ndarray) -> float:
    luma = _luma(image[..., :3] if image.shape[-1] >= 3 else image)
    left = float(luma[:, : max(1, luma.shape[1] // 4)].mean())
    right = float(luma[:, -max(1, luma.shape[1] // 4) :].mean())
    return abs(right - left)


def _material(stem: str, paths: dict, params: dict):
    import blinder

    material = blinder.data.materials.new(f"FromImage_{stem}")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    albedo = nodes.new("ShaderNodeTexImage")
    albedo.image = blinder.data.images.load(paths["albedo"])
    rough = nodes.new("ShaderNodeTexImage")
    rough.image = _data_image(paths["roughness"])
    metal = nodes.new("ShaderNodeTexImage")
    metal.image = _data_image(paths["metallic"])
    normal = nodes.new("ShaderNodeTexImage")
    normal.image = _data_image(paths["normal"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    links.new(metal.outputs["Color"], shader.inputs["Metallic"])
    links.new(normal.outputs["Color"], normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    _set(shader, "IOR", params["ior"])
    return material


def _write_mtlx(path: Path, stem: str, params: dict) -> None:
    root = ET.Element("materialx", version="1.38")
    surface = ET.SubElement(root, "standard_surface", name=f"SR_{stem}", type="surfaceshader")
    ET.SubElement(surface, "input", name="base_color", type="color3", nodename="albedo_tex")
    ET.SubElement(surface, "input", name="specular_roughness", type="float", nodename="rough_tex")
    ET.SubElement(surface, "input", name="metalness", type="float", nodename="metal_tex")
    ET.SubElement(surface, "input", name="specular_IOR", type="float", value=f"{params['ior']:.4f}")
    material = ET.SubElement(root, "surfacematerial", name=f"MAT_{stem}", type="material")
    ET.SubElement(material, "input", name="surfaceshader", type="surfaceshader", nodename=f"SR_{stem}")
    for name, filename, colorspace in (
        ("albedo_tex", f"{stem}_albedo.png", "srgb_texture"),
        ("rough_tex", f"{stem}_roughness.png", "lin_rec709"),
        ("metal_tex", f"{stem}_metallic.png", "lin_rec709"),
        ("normal_tex", f"{stem}_normal.png", "lin_rec709"),
    ):
        node = ET.SubElement(root, "tiledimage", name=name, type="color3")
        ET.SubElement(node, "input", name="file", type="filename", value=filename, colorspace=colorspace)
    normalmap = ET.SubElement(root, "normalmap", name="normal_map", type="vector3")
    ET.SubElement(normalmap, "input", name="in", type="vector3", nodename="normal_tex")
    ET.SubElement(surface, "input", name="normal", type="vector3", nodename="normal_map")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _wired_inputs(material) -> list[str]:
    shader = next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    names = []
    for key in ("Metallic", "IOR"):
        if key not in shader.inputs:
            continue
        value = shader.inputs[key].default_value
        linked = bool(shader.inputs[key].links)
        if linked or (not hasattr(value, "__len__") and float(value) > 0.0):
            names.append(key)
    return names


def _target(name: str | None, stem: str):
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    mesh = blinder.data.meshes.new(f"FromImage_{stem}")
    mesh.from_pydata(
        [(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        loop.uv = coord
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _load_rgba(path: str) -> np.ndarray:
    import blinder

    image = blinder.data.images.load(path, check_existing=False)
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width < 1 or height < 1:
            raise ValueError(f"{path} has no pixels")
        buffer = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
    finally:
        blinder.data.images.remove(image)
    bottom_up = buffer.reshape((height, width, 4))
    return np.ascontiguousarray(bottom_up[::-1], dtype=np.float64)


def _resize(rgba: np.ndarray, size: int) -> np.ndarray:
    height, width = rgba.shape[:2]
    if height == size and width == size:
        return rgba
    ys = (np.arange(size) + 0.5) * height / size - 0.5
    xs = (np.arange(size) + 0.5) * width / size - 0.5
    y0 = np.clip(np.floor(ys).astype(np.int32), 0, height - 1)
    x0 = np.clip(np.floor(xs).astype(np.int32), 0, width - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    x1 = np.clip(x0 + 1, 0, width - 1)
    wy = np.clip(ys - y0, 0.0, 1.0)[:, None, None]
    wx = np.clip(xs - x0, 0.0, 1.0)[None, :, None]
    top = rgba[y0][:, x0] * (1.0 - wx) + rgba[y0][:, x1] * wx
    bot = rgba[y1][:, x0] * (1.0 - wx) + rgba[y1][:, x1] * wx
    return top * (1.0 - wy) + bot * wy


def _blur(values: np.ndarray, passes: int) -> np.ndarray:
    out = values.astype(np.float64, copy=True)
    for _ in range(passes):
        padded = np.pad(out, 1, mode="edge")
        out = (
            padded[1:-1, 1:-1]
            + padded[:-2, 1:-1]
            + padded[2:, 1:-1]
            + padded[1:-1, :-2]
            + padded[1:-1, 2:]
        ) / 5.0
    return out


def _local_contrast(values: np.ndarray) -> np.ndarray:
    blur = _blur(values, 2)
    return np.clip(np.abs(values - blur) * 4.0, 0.0, 1.0)


def _luma(rgb: np.ndarray) -> np.ndarray:
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def _saturation(rgb: np.ndarray) -> np.ndarray:
    peak = rgb.max(axis=-1)
    floor = rgb.min(axis=-1)
    return np.where(peak > 1.0e-6, (peak - floor) / peak, 0.0)


def _set(shader, name, value) -> None:
    if name in shader.inputs:
        shader.inputs[name].default_value = value


def _rgba(rgb: np.ndarray) -> np.ndarray:
    image = np.zeros(rgb.shape[:2] + (4,), dtype=np.float64)
    image[..., :3] = np.clip(rgb, 0.0, 1.0)
    image[..., 3] = 1.0
    return image


def _gray(values: np.ndarray) -> np.ndarray:
    image = np.zeros(values.shape + (4,), dtype=np.float64)
    image[..., 0] = values
    image[..., 1] = values
    image[..., 2] = values
    image[..., 3] = 1.0
    return image


def _normal(height: np.ndarray) -> np.ndarray:
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, 1:-1] = height[:, 2:] - height[:, :-2]
    dy[1:-1, :] = height[2:, :] - height[:-2, :]
    normal = np.zeros(height.shape + (4,), dtype=np.float64)
    normal[..., 0] = np.clip(0.5 - dx, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal


def _data_image(path: str):
    import blinder

    image = blinder.data.images.load(path)
    image.colorspace_settings.name = "Non-Color"
    return image


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(
            np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel()
        )
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reference-image to seamless tileable PBR material.

De-lights a photo or swatch via multi-scale log-luminance Retinex filtering,
synthesizes a seamless tile via Efros-Freeman minimum-error seam quilting (or
cosine feathering), integrates periodic height via Frankot-Chellappa FFT
projection, computes normalized periodic Scharr normals and multi-radius AO,
optionally wraps samplers in 3-tap hex stochastic anti-tiling, and writes
MaterialX 1.38 (Standard Surface) or 1.39 (OpenPBR Surface) plus glTF/USD/USDZ.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .material_common import (
    data_image as _data_image,
    gray_rgba as _gray,
    height_ao as _height_ao,
    make_swatch_target,
    periodic_normal_from_height as _periodic_normal,
    rgb_to_rgba as _rgba,
    set_shader_input as _set,
    write_png as _write_png,
)
from .materialx_io import check_mtlx_schema, write_materialx

_PRESETS = ("swatch", "brick", "fabric", "metal", "wood")
_TILING_METHODS = ("quilt", "feather")


def create(
    output_dir: str,
    *,
    image: str | None = None,
    preset: str = "swatch",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    seamless: bool = True,
    tiling_method: str = "quilt",
    stochastic_tiling: bool = False,
    mtlx_schema: str = "standard_surface",
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict:
    """Extract a tileable PBR material from ``image`` or a synthetic ``preset`` swatch."""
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
    if tiling_method not in _TILING_METHODS:
        raise ValueError(f"tiling_method must be one of {list(_TILING_METHODS)}")
    if not isinstance(stochastic_tiling, bool):
        raise ValueError("stochastic_tiling must be a boolean")
    mtlx_schema = check_mtlx_schema(mtlx_schema)
    if image is not None and (not isinstance(image, str) or not image):
        raise ValueError("image must be a nonempty path")

    source = _load_source(image, preset, resolution, seed)
    maps, params = _extract(source, seamless, tiling_method)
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
    write_materialx(mtlx, stem, maps=paths, params=params, schema=mtlx_schema)
    gltf_params.write_text(json.dumps(params["gltf"], indent=2) + "\n", encoding="utf-8")
    paths["mtlx"] = str(mtlx)
    paths["gltf_params"] = str(gltf_params)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, stem))
    material = _material(stem, paths, params)
    from blinder.material_graph import apply_displacement
    apply_displacement(material, "material_from_image", displacement_scale, height_path=paths.get("height"))

    stochastic_info = None
    if stochastic_tiling:
        from blinder.stochastic_tiling import apply_stochastic_tiling
        stochastic_info = apply_stochastic_tiling(material)

    assign(target, material)

    # When stochastic_tiling is active and exporting to glTF/USDZ, temporarily swap
    # to the single-tap baked image material for clean cross-engine export.
    baked_mat = None
    if export and stochastic_tiling:
        from blinder.material_graph import baked_material
        baked_mat = baked_material(f"{material.name}_Export", paths)
        assign(target, baked_mat)

    from blinder.material_publish import publish
    exported = publish(out, stem, target, export=export, overwrite=overwrite, usdz=True)
    if baked_mat is not None:
        assign(target, material)

    source_light = _lighting_span(source)
    delight_light = _lighting_span(maps["albedo"])
    seam_err = _seam_error(maps["albedo"][..., :3])
    return {
        "ok": True,
        "preset": preset,
        "image": image,
        "seamless": seamless,
        "tiling_method": tiling_method,
        "stochastic_tiling": stochastic_tiling,
        "stochastic_info": stochastic_info,
        "mtlx_schema": mtlx_schema,
        "seam_error": seam_err,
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


def _extract(source: np.ndarray, seamless: bool, tiling_method: str) -> tuple[dict, dict]:
    rgb = np.clip(source[..., :3], 0.0, 1.0)
    albedo = _delight(rgb)
    if seamless:
        albedo = _quilt_seamless(albedo) if tiling_method == "quilt" else _feather_seamless(albedo)
    luma = _luma(albedo)
    integrated = _frankot_chellappa_height(luma)
    height = np.clip(0.30 + 0.45 * integrated + 0.25 * luma, 0.0, 1.0)
    if seamless:
        height = _quilt_seamless(height) if tiling_method == "quilt" else _feather_seamless(height)
    contrast = _local_contrast(luma)
    roughness = np.clip(0.28 + 0.55 * (1.0 - contrast) + 0.12 * (1.0 - luma), 0.0, 1.0)
    saturation = _saturation(albedo)
    metallic = np.clip((luma - 0.42) * (1.0 - saturation) * 2.4, 0.0, 1.0)
    ao = _height_ao(height, strength=0.65)
    normal = _periodic_normal(height, strength=3.0)
    maps = {
        "albedo": _rgba(albedo),
        "roughness": _gray(roughness),
        "metallic": _gray(metallic),
        "height": _gray(height),
        "ao": _gray(ao),
        "normal": normal,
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
    """Multi-scale log-luminance Retinex de-lighting preserving micro-detail."""
    luma = np.maximum(_luma(rgb), 1.0e-3)
    log_luma = np.log(luma)
    h, w = luma.shape
    r_coarse = max(3, min(h, w) // 5)
    r_mid = max(2, min(h, w) // 10)
    illum = 0.65 * _separable_box_blur(log_luma, r_coarse) + 0.35 * _separable_box_blur(log_luma, r_mid)
    gain = np.exp(float(illum.mean()) - illum)
    gain = np.clip(gain, 0.25, 4.0)
    return np.clip(rgb * gain[..., None], 0.0, 1.0)


def _separable_box_blur(values: np.ndarray, radius: int) -> np.ndarray:
    """Two-pass separable 1D box blur (approximates Gaussian without SciPy)."""
    out = values.astype(np.float64, copy=True)
    r = max(1, int(radius))
    k = 2 * r + 1
    for _ in range(2):
        # Horizontal pass
        pad_x = np.pad(out, ((0, 0), (r, r)), mode="edge")
        cs_x = np.cumsum(np.pad(pad_x, ((0, 0), (1, 0)), mode="constant"), axis=1)
        out = (cs_x[:, k:] - cs_x[:, :-k]) / float(k)
        # Vertical pass
        pad_y = np.pad(out, ((r, r), (0, 0)), mode="edge")
        cs_y = np.cumsum(np.pad(pad_y, ((1, 0), (0, 0)), mode="constant"), axis=0)
        out = (cs_y[k:, :] - cs_y[:-k, :]) / float(k)
    return out


def _dp_vertical_cut(err: np.ndarray) -> np.ndarray:
    """Find minimum-cost top-to-bottom path across an (H, B) overlap error strip."""
    h, b = err.shape
    cost = err.copy()
    back = np.zeros((h, b), dtype=np.int32)
    for y in range(1, h):
        prev = cost[y - 1]
        left = np.empty(b, dtype=np.float64)
        right = np.empty(b, dtype=np.float64)
        left[0] = np.inf
        left[1:] = prev[:-1]
        right[-1] = np.inf
        right[:-1] = prev[1:]
        stacked = np.stack([left, prev, right], axis=0)
        choice = np.argmin(stacked, axis=0)
        cost[y] += stacked[choice, np.arange(b)]
        back[y] = np.arange(b) + (choice - 1)
    path = np.empty(h, dtype=np.int32)
    path[h - 1] = int(np.argmin(cost[h - 1]))
    for y in range(h - 2, -1, -1):
        path[y] = back[y + 1, path[y + 1]]
    return path


def _quilt_axis(values: np.ndarray) -> np.ndarray:
    """Make ``values`` (H, W, C) seamless along axis 1 (horizontal) via Efros-Freeman quilting.

    Uses ``rolled`` (continuous across the outer x=0/W-1 wrap) on the outer
    quarters and ``values`` (continuous across x=W/2) in the center, stitched
    along two minimum-error DP cut paths with a 2-pixel smooth feather.
    """
    h, w, _ = values.shape
    if w < 12:
        return _feather_axis(values)
    # Pick the roll shift in [w//4, 3*w//4] where adjacent source columns have
    # minimum gradient so the wrapped outer border avoids slicing sharp edges.
    lo, hi = max(2, w // 4), min(w - 2, 3 * w // 4)
    col_grad = np.mean(np.abs(values[:, lo:hi] - values[:, lo - 1 : hi - 1]), axis=(0, 2))
    shift = lo + int(np.argmin(col_grad))
    rolled = np.roll(values, -shift, axis=1)
    diff = np.mean((values - rolled) ** 2, axis=-1)

    band = max(3, min(w // 5, 16))
    # Stitch rolled (continuous across x=0/W-1) on the outer regions to values
    # (continuous across x=w-shift) in the interior along two DP cut paths.
    seam_x = w - shift
    l0 = max(1, seam_x // 2 - band // 2)
    l1 = min(seam_x - 1, l0 + band)
    r0 = max(seam_x + 1, seam_x + (w - seam_x) // 2 - band // 2)
    r1 = min(w - 1, r0 + band)
    if l1 <= l0 + 1 or r1 <= r0 + 1:
        return _feather_axis(values)

    cut_left = l0 + _dp_vertical_cut(diff[:, l0:l1])
    cut_right = r0 + _dp_vertical_cut(diff[:, r0:r1])

    xs = np.arange(w, dtype=np.float64)[None, :]
    feather = 1.5
    # mask == 1 inside [cut_left, cut_right] -> take `values`; 0 outside -> take `rolled`
    m_left = np.clip((xs - cut_left[:, None] + feather) / (2.0 * feather), 0.0, 1.0)
    m_right = np.clip((cut_right[:, None] - xs + feather) / (2.0 * feather), 0.0, 1.0)
    mask = (m_left * m_right)[..., None]
    return values * mask + rolled * (1.0 - mask)


def _feather_axis(values: np.ndarray) -> np.ndarray:
    _, w, _ = values.shape
    rolled = np.roll(values, w // 2, axis=1)
    xx = np.linspace(-1.0, 1.0, w)[None, :, None]
    wx = 0.5 + 0.5 * np.cos(np.clip(np.abs(xx), 0.0, 1.0) * math.pi)
    return values * wx + rolled * (1.0 - wx)


def _quilt_seamless(image: np.ndarray) -> np.ndarray:
    values = image if image.ndim == 3 else image[..., None]
    h_done = _quilt_axis(values)
    v_done = np.transpose(_quilt_axis(np.transpose(h_done, (1, 0, 2))), (1, 0, 2))
    return v_done[..., 0] if image.ndim == 2 else v_done


def _feather_seamless(image: np.ndarray) -> np.ndarray:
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


def _frankot_chellappa_height(luma: np.ndarray) -> np.ndarray:
    """Integrate periodic surface gradients into a globally consistent height field via FFT."""
    h, w = luma.shape
    gx = 0.5 * (np.roll(luma, -1, axis=1) - np.roll(luma, 1, axis=1))
    gy = 0.5 * (np.roll(luma, -1, axis=0) - np.roll(luma, 1, axis=0))

    kx = 2.0 * math.pi * np.fft.fftfreq(w)[None, :]
    ky = 2.0 * math.pi * np.fft.fftfreq(h)[:, None]
    denom = kx * kx + ky * ky
    denom[0, 0] = 1.0

    gx_f = np.fft.fft2(gx)
    gy_f = np.fft.fft2(gy)
    z_f = (-1j * kx * gx_f - 1j * ky * gy_f) / denom
    z_f[0, 0] = 0.0
    z = np.real(np.fft.ifft2(z_f))

    z_min = float(z.min())
    z_max = float(z.max())
    if z_max - z_min < 1.0e-8:
        return np.full_like(luma, 0.5)
    return (z - z_min) / (z_max - z_min)


def _seam_error(rgb: np.ndarray) -> float:
    """Mean absolute color difference across the periodic horizontal and vertical tile wraps."""
    h_err = float(np.mean(np.abs(rgb[:, 0] - rgb[:, -1])))
    v_err = float(np.mean(np.abs(rgb[0, :] - rgb[-1, :])))
    return 0.5 * (h_err + v_err)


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
    return make_swatch_target(name, "FromImage", stem)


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

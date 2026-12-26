# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Substance-style multi-layer procedural material stack compositor.

Composites up to 8 material layers with BVH geometry masks (curvature, cavity,
thickness, upward exposure, height, gravity flow), height-lerp blending, and
universal physical finish overlays (wetness, dust, patina, snow, scratches).
Produces both a live multi-layer Cycles procedural node network and portable
PBR maps / glTF / USD / USDZ exports.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .material_common import (
    check_preset_create,
    gray_rgba as _gray,
    height_ao,
    make_swatch_target,
    periodic_fbm,
    periodic_gabor,
    periodic_normal_from_height,
    periodic_ridged,
    periodic_voronoi,
    set_shader_input as _set,
    write_png as _write_png,
)
from .mesh_masks import bake_vertex_masks_to_uv, compute_vertex_masks

MAX_LAYERS = 8

_MASK_MODES = (
    "full",
    "curvature",
    "convexity",
    "concavity",
    "cavity",
    "thickness",
    "up",
    "height",
    "flow",
    "noise",
    "edges",
    "streaks",
)

_OVERLAY_KEYS = ("wetness", "dust", "patina", "snow", "scratches")

_SWATCH_SPECS: dict[str, dict[str, Any]] = {
    "steel": {"base_color": (0.64, 0.66, 0.69), "roughness": 0.28, "metallic": 1.0, "scale": 8.0, "height_bias": 0.55},
    "aluminum": {"base_color": (0.82, 0.84, 0.86), "roughness": 0.24, "metallic": 1.0, "scale": 10.0, "height_bias": 0.55},
    "bronze": {"base_color": (0.58, 0.42, 0.24), "roughness": 0.34, "metallic": 1.0, "scale": 6.0, "height_bias": 0.56},
    "paint": {"base_color": (0.16, 0.30, 0.50), "roughness": 0.32, "metallic": 0.0, "scale": 5.0, "height_bias": 0.64},
    "yellow_paint": {"base_color": (0.78, 0.58, 0.10), "roughness": 0.36, "metallic": 0.0, "scale": 5.0, "height_bias": 0.64},
    "dark_coat": {"base_color": (0.11, 0.12, 0.14), "roughness": 0.42, "metallic": 0.15, "scale": 6.0, "height_bias": 0.60},
    "rust": {"base_color": (0.46, 0.18, 0.07), "roughness": 0.84, "metallic": 0.05, "scale": 9.0, "height_bias": 0.48},
    "verdigris": {"base_color": (0.24, 0.54, 0.46), "roughness": 0.78, "metallic": 0.0, "scale": 7.0, "height_bias": 0.46},
    "dirt": {"base_color": (0.26, 0.20, 0.14), "roughness": 0.88, "metallic": 0.0, "scale": 8.0, "height_bias": 0.40},
    "mud": {"base_color": (0.20, 0.14, 0.09), "roughness": 0.76, "metallic": 0.0, "scale": 7.0, "height_bias": 0.44},
    "moss": {"base_color": (0.18, 0.34, 0.12), "roughness": 0.82, "metallic": 0.0, "scale": 10.0, "height_bias": 0.58},
    "stone": {"base_color": (0.48, 0.46, 0.42), "roughness": 0.72, "metallic": 0.0, "scale": 5.0, "height_bias": 0.52},
    "wood": {"base_color": (0.42, 0.26, 0.14), "roughness": 0.52, "metallic": 0.0, "scale": 6.0, "height_bias": 0.54},
    "charred_wood": {"base_color": (0.07, 0.06, 0.06), "roughness": 0.86, "metallic": 0.0, "scale": 8.0, "height_bias": 0.46},
    "ash": {"base_color": (0.44, 0.43, 0.42), "roughness": 0.94, "metallic": 0.0, "scale": 11.0, "height_bias": 0.38},
    "snow": {"base_color": (0.88, 0.91, 0.94), "roughness": 0.62, "metallic": 0.0, "scale": 9.0, "height_bias": 0.66},
}

_PRESETS: dict[str, dict[str, Any]] = {
    "weathered_painted_metal": {
        "layers": [
            {"material": "steel", "mask": "full", "opacity": 1.0},
            {"material": "paint", "mask": "curvature", "invert": True, "threshold": 0.45, "contrast": 3.2, "height_blend": 0.35, "opacity": 0.95},
            {"material": "rust", "mask": "flow", "threshold": 0.42, "contrast": 2.6, "height_blend": 0.4, "opacity": 0.85},
            {"material": "dirt", "mask": "cavity", "threshold": 0.38, "contrast": 2.4, "height_blend": 0.3, "opacity": 0.7},
        ],
        "overlays": {"scratches": 0.3},
    },
    "aged_bronze_statue": {
        "layers": [
            {"material": "bronze", "mask": "full", "opacity": 1.0},
            {"material": "verdigris", "mask": "cavity", "threshold": 0.35, "contrast": 2.5, "height_blend": 0.35, "opacity": 0.85},
            {"material": "dirt", "mask": "flow", "threshold": 0.5, "contrast": 2.2, "height_blend": 0.25, "opacity": 0.5},
        ],
        "overlays": {"patina": 0.55},
    },
    "mossy_wet_masonry": {
        "layers": [
            {"material": "stone", "mask": "full", "opacity": 1.0},
            {"material": "dirt", "mask": "cavity", "threshold": 0.36, "contrast": 2.6, "height_blend": 0.4, "opacity": 0.8},
            {"material": "moss", "mask": "up", "threshold": 0.52, "contrast": 3.0, "height_blend": 0.45, "opacity": 0.88},
        ],
        "overlays": {"wetness": 0.45},
    },
    "muddy_chassis": {
        "layers": [
            {"material": "steel", "mask": "full", "opacity": 1.0},
            {"material": "dark_coat", "mask": "edges", "invert": True, "threshold": 0.42, "contrast": 3.0, "height_blend": 0.3, "opacity": 0.92},
            {"material": "mud", "mask": "height", "invert": True, "threshold": 0.45, "contrast": 2.8, "height_blend": 0.4, "opacity": 0.88},
        ],
        "overlays": {"dust": 0.35, "scratches": 0.25},
    },
    "frosted_industrial": {
        "layers": [
            {"material": "aluminum", "mask": "full", "opacity": 1.0},
            {"material": "yellow_paint", "mask": "noise", "threshold": 0.48, "contrast": 2.4, "height_blend": 0.3, "opacity": 0.82},
            {"material": "snow", "mask": "up", "threshold": 0.55, "contrast": 3.4, "height_blend": 0.45, "opacity": 0.9},
        ],
        "overlays": {"snow": 0.5},
    },
    "charred_timber": {
        "layers": [
            {"material": "wood", "mask": "full", "opacity": 1.0},
            {"material": "charred_wood", "mask": "curvature", "invert": True, "threshold": 0.35, "contrast": 2.8, "height_blend": 0.35, "opacity": 0.92},
            {"material": "ash", "mask": "cavity", "threshold": 0.4, "contrast": 2.4, "height_blend": 0.3, "opacity": 0.72},
        ],
        "overlays": {"dust": 0.25},
    },
}


def catalog() -> list[dict[str, Any]]:
    """Return all built-in material_stack presets."""
    return [
        {
            "name": name,
            "family": "stack",
            "layers": len(spec["layers"]),
            "overlays": sorted((spec.get("overlays") or {}).keys()),
        }
        for name, spec in _PRESETS.items()
    ]


def create(
    output_dir: str,
    *,
    preset: str = "weathered_painted_metal",
    layers: list[dict[str, Any]] | None = None,
    overlays: dict[str, float] | None = None,
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
    displacement_scale: float | None = None,
) -> dict[str, Any]:
    """Composite a multi-layer procedural material stack with BVH masks and finish overlays."""
    check_preset_create(
        output_dir,
        preset,
        _PRESETS,
        resolution=resolution,
        seed=seed,
        export=export,
        create_object=create_object,
        overwrite=overwrite,
        bake=bake,
        displacement_scale=displacement_scale,
    )

    spec = _PRESETS[preset]
    raw_layers = layers if layers is not None else spec["layers"]
    validated_layers = _validate_layers(raw_layers)
    validated_overlays = _validate_overlays(overlays if overlays is not None else spec.get("overlays"))

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: make_swatch_target(None, "Stack", preset))

    mesh_uv_masks = None
    mesh_mask_stats = None
    if target is not None and target.type == "MESH" and len(target.data.vertices) > 0:
        _ensure_uv(target)
        v_masks = compute_vertex_masks(target, seed=seed)
        scalar_keys = ("curvature", "convexity", "concavity", "cavity", "thickness", "up", "height", "flow")
        mesh_uv_masks, _ = bake_vertex_masks_to_uv(
            target,
            {k: v_masks[k] for k in scalar_keys},
            resolution,
            padding=4,
        )
        mesh_mask_stats = {
            k: {"min": float(v_masks[k].min()), "max": float(v_masks[k].max()), "mean": float(v_masks[k].mean())}
            for k in scalar_keys
        }

    resolved_specs = [_resolve_layer_spec(layer, seed + idx * 17) for idx, layer in enumerate(validated_layers)]
    maps = _composite_maps(resolved_specs, validated_overlays, resolution, seed, mesh_uv_masks)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    if bake or export:
        for key, image in maps.items():
            path = out / f"{preset}_{key}.png"
            _write_png(path, image)
            paths[key] = str(path)

    material = _build_live_stack_material(preset, resolved_specs, validated_overlays, seed, displacement_scale)
    assign(target, material)

    baked_mat = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked_mat = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked_mat)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=True)
    if baked_mat is not None:
        assign(target, material)

    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "layer_count": len(resolved_specs),
        "layers": [item["label"] for item in resolved_specs],
        "overlays": validated_overlays,
        "mesh_masks": mesh_mask_stats,
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "albedo_span": float(maps["albedo"][..., :3].max() - maps["albedo"][..., :3].min()),
        "roughness_span": float(maps["roughness"][..., 0].max() - maps["roughness"][..., 0].min()),
        "files": {**paths, **exported},
    }


def _validate_layers(raw_layers: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_layers, (list, tuple)) or not 1 <= len(raw_layers) <= MAX_LAYERS:
        raise ValueError(f"layers must be a list of 1 to {MAX_LAYERS} layer objects")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_layers):
        if not isinstance(item, dict):
            raise ValueError(f"layers[{idx}] must be a dict")
        mat_ref = item.get("material")
        if mat_ref is None:
            raise ValueError(f"layers[{idx}] missing 'material'")
        mask = str(item.get("mask", "full" if idx == 0 else "noise"))
        if mask not in _MASK_MODES:
            raise ValueError(f"layers[{idx}].mask must be one of {list(_MASK_MODES)}")
        opacity = float(item.get("opacity", 1.0))
        if not math.isfinite(opacity) or not 0.0 <= opacity <= 1.0:
            raise ValueError(f"layers[{idx}].opacity must be in [0, 1]")
        height_blend = float(item.get("height_blend", 0.35))
        if not math.isfinite(height_blend) or not 0.0 <= height_blend <= 1.0:
            raise ValueError(f"layers[{idx}].height_blend must be in [0, 1]")
        threshold = float(item.get("threshold", 0.5))
        if not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0:
            raise ValueError(f"layers[{idx}].threshold must be in [0, 1]")
        contrast = float(item.get("contrast", 2.5))
        if not math.isfinite(contrast) or not 0.1 <= contrast <= 16.0:
            raise ValueError(f"layers[{idx}].contrast must be in [0.1, 16.0]")
        invert = bool(item.get("invert", False))
        scale = float(item.get("scale", 6.0))
        if not math.isfinite(scale) or scale <= 0.0:
            raise ValueError(f"layers[{idx}].scale must be > 0")
        out.append(
            {
                "material": mat_ref,
                "mask": mask,
                "opacity": opacity,
                "height_blend": height_blend,
                "threshold": threshold,
                "contrast": contrast,
                "invert": invert,
                "scale": scale,
            }
        )
    return out


def _validate_overlays(raw: Any) -> dict[str, float]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("overlays must be a dict mapping finish name to [0, 1] strength")
    out: dict[str, float] = {}
    for key, val in raw.items():
        if key not in _OVERLAY_KEYS:
            raise ValueError(f"unknown overlay {key!r}; expected one of {list(_OVERLAY_KEYS)}")
        strength = float(val)
        if not math.isfinite(strength) or not 0.0 <= strength <= 1.0:
            raise ValueError(f"overlay {key!r} strength must be in [0, 1]")
        if strength > 0.0:
            out[key] = strength
    return out


def _resolve_layer_spec(layer: dict[str, Any], seed: int) -> dict[str, Any]:
    import blinder

    ref = layer["material"]
    if isinstance(ref, dict):
        col = ref.get("base_color", (0.5, 0.5, 0.5))
        if not isinstance(col, (list, tuple)) or len(col) < 3:
            raise ValueError("inline layer base_color must have at least 3 floats")
        return {
            **layer,
            "label": str(ref.get("name", "custom")),
            "base_color": tuple(float(np.clip(c, 0.0, 1.0)) for c in col[:3]),
            "roughness": float(np.clip(ref.get("roughness", 0.5), 0.02, 0.98)),
            "metallic": float(np.clip(ref.get("metallic", 0.0), 0.0, 1.0)),
            "scale": float(ref.get("scale", layer["scale"])),
            "height_bias": float(np.clip(ref.get("height_bias", 0.5), 0.05, 0.95)),
        }

    name = str(ref).strip()
    if name in _SWATCH_SPECS:
        sw = _SWATCH_SPECS[name]
        return {
            **layer,
            "label": name,
            "base_color": sw["base_color"],
            "roughness": sw["roughness"],
            "metallic": sw["metallic"],
            "scale": float(sw["scale"]),
            "height_bias": float(sw["height_bias"]),
        }

    mat = blinder.data.materials.get(name)
    created = None
    if mat is None and ":" in name:
        from . import material_search
        created = material_search.resolve_preset(name, name=f"_stack_tmp_{seed}", params={"seed": seed}, replace=True)
        mat = created
    if mat is None:
        raise ValueError(f"unknown layer material {name!r}")

    col = (0.5, 0.5, 0.5)
    r_val = 0.5
    m_val = 0.0
    try:
        if mat.node_tree is not None:
            shader = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
            if shader is not None:
                c = shader.inputs["Base Color"].default_value
                col = (float(c[0]), float(c[1]), float(c[2]))
                if shader.inputs["Base Color"].is_linked:
                    src = shader.inputs["Base Color"].links[0].from_node
                    if src.bl_idname == "ShaderNodeMix":
                        for s in src.inputs:
                            if s.identifier == "B_Color":
                                bc = s.default_value
                                col = (float(bc[0]), float(bc[1]), float(bc[2]))
                                break
                r_val = float(shader.inputs["Roughness"].default_value)
                m_val = float(shader.inputs["Metallic"].default_value)
    finally:
        if created is not None and created.name in blinder.data.materials:
            blinder.data.materials.remove(created)

    return {
        **layer,
        "label": name,
        "base_color": tuple(float(np.clip(c, 0.0, 1.0)) for c in col),
        "roughness": float(np.clip(r_val, 0.02, 0.98)),
        "metallic": float(np.clip(m_val, 0.0, 1.0)),
        "scale": layer["scale"],
        "height_bias": 0.5,
    }


def _layer_fields(spec: dict[str, Any], resolution: int, seed: int) -> dict[str, np.ndarray]:
    cells = max(int(round(spec["scale"])), 2)
    fbm = periodic_fbm(resolution, cells=cells, seed=seed, octaves=4)
    ridged = periodic_ridged(resolution, cells=max(cells // 2, 2), seed=seed + 31, octaves=3)
    f1, _f2, _edge, _cid = periodic_voronoi(resolution, cells=max(cells, 3), seed=seed + 59)

    base = np.asarray(spec["base_color"], dtype=np.float64)
    albedo = np.ones((resolution, resolution, 4), dtype=np.float64)
    tone = 0.80 + 0.36 * fbm + 0.10 * (ridged - 0.5)
    for ch in range(3):
        albedo[..., ch] = np.clip(base[ch] * tone, 0.0, 1.0)
    roughness = np.clip(spec["roughness"] + (fbm - 0.5) * 0.20 + (f1 - 0.5) * 0.08, 0.02, 0.98)
    metallic = np.full((resolution, resolution), spec["metallic"], dtype=np.float64)
    height = np.clip(spec["height_bias"] + (fbm - 0.5) * 0.42 + (ridged - 0.5) * 0.18, 0.0, 1.0)
    return {"albedo": albedo, "roughness": roughness, "metallic": metallic, "height": height}


def _resolve_mask_2d(
    mask_mode: str,
    base_h: np.ndarray,
    layer_h: np.ndarray,
    resolution: int,
    seed: int,
    mesh_uv_masks: dict[str, np.ndarray] | None,
) -> np.ndarray:
    if mask_mode == "full":
        return np.ones((resolution, resolution), dtype=np.float64)
    if mesh_uv_masks is not None and mask_mode in mesh_uv_masks:
        raw = mesh_uv_masks[mask_mode]
        if float(raw.max() - raw.min()) > 1e-4:
            return np.clip(raw, 0.0, 1.0)
    if mask_mode == "noise":
        return periodic_fbm(resolution, cells=4, seed=seed + 101, octaves=4)
    if mask_mode in ("curvature", "convexity", "edges"):
        gx = np.abs(np.roll(base_h, -1, axis=1) - np.roll(base_h, 1, axis=1))
        gy = np.abs(np.roll(base_h, -1, axis=0) - np.roll(base_h, 1, axis=0))
        edge = np.clip((gx + gy) * 5.0, 0.0, 1.0)
        return np.clip(0.55 * edge + 0.45 * periodic_ridged(resolution, cells=5, seed=seed + 13), 0.0, 1.0)
    if mask_mode in ("cavity", "concavity"):
        return np.clip(1.0 - height_ao(base_h, radius=3, strength=1.1), 0.0, 1.0)
    if mask_mode in ("flow", "streaks"):
        return periodic_gabor(resolution, freq_u=6, freq_v=2, angle=math.pi * 0.5, seed=seed + 41)
    if mask_mode == "up":
        yy = np.linspace(1.0, 0.0, resolution, dtype=np.float64)[:, None]
        return np.clip(yy * 0.65 + periodic_fbm(resolution, cells=4, seed=seed + 71) * 0.35, 0.0, 1.0)
    if mask_mode == "height":
        yy = np.linspace(1.0, 0.0, resolution, dtype=np.float64)[:, None]
        return np.broadcast_to(yy, (resolution, resolution)).copy()
    if mask_mode == "thickness":
        return np.clip(0.3 + 0.7 * periodic_fbm(resolution, cells=3, seed=seed + 83), 0.0, 1.0)
    return periodic_fbm(resolution, cells=4, seed=seed + 101)


def _composite_maps(
    layers: list[dict[str, Any]],
    overlays: dict[str, float],
    resolution: int,
    seed: int,
    mesh_uv_masks: dict[str, np.ndarray] | None,
) -> dict[str, np.ndarray]:
    state = _layer_fields(layers[0], resolution, seed)

    for idx, layer in enumerate(layers[1:], start=1):
        top = _layer_fields(layer, resolution, seed + idx * 97)
        raw_mask = _resolve_mask_2d(layer["mask"], state["height"], top["height"], resolution, seed + idx * 53, mesh_uv_masks)
        if layer["invert"]:
            raw_mask = 1.0 - raw_mask
        # Substance-style height-lerp blending.
        h_delta = (top["height"] - state["height"]) * layer["height_blend"]
        weight = np.clip((raw_mask + h_delta - layer["threshold"]) * layer["contrast"] + 0.5, 0.0, 1.0) * layer["opacity"]
        w3 = weight[..., None]
        state["albedo"][..., :3] = state["albedo"][..., :3] * (1.0 - w3) + top["albedo"][..., :3] * w3
        state["roughness"] = state["roughness"] * (1.0 - weight) + top["roughness"] * weight
        state["metallic"] = state["metallic"] * (1.0 - weight) + top["metallic"] * weight
        state["height"] = np.clip(state["height"] * (1.0 - weight) + top["height"] * weight, 0.0, 1.0)

    # Apply universal physical finish overlays.
    up_mask = _resolve_mask_2d("up", state["height"], state["height"], resolution, seed + 301, mesh_uv_masks)
    cav_mask = _resolve_mask_2d("cavity", state["height"], state["height"], resolution, seed + 317, mesh_uv_masks)
    curv_mask = _resolve_mask_2d("curvature", state["height"], state["height"], resolution, seed + 331, mesh_uv_masks)

    if "dust" in overlays:
        s = overlays["dust"]
        dm = np.clip((up_mask * 0.65 + cav_mask * 0.35) * s, 0.0, 1.0)
        dust_col = np.array((0.68, 0.64, 0.56), dtype=np.float64)
        state["albedo"][..., :3] = state["albedo"][..., :3] * (1.0 - dm[..., None]) + dust_col * dm[..., None]
        state["roughness"] = state["roughness"] * (1.0 - dm) + 0.92 * dm
        state["metallic"] = state["metallic"] * (1.0 - dm)

    if "patina" in overlays:
        s = overlays["patina"]
        pm = np.clip((cav_mask * 0.7 + 0.3 * periodic_fbm(resolution, cells=6, seed=seed + 409)) * s, 0.0, 1.0)
        pat_col = np.array((0.22, 0.55, 0.45), dtype=np.float64)
        state["albedo"][..., :3] = state["albedo"][..., :3] * (1.0 - pm[..., None]) + pat_col * pm[..., None]
        state["roughness"] = state["roughness"] * (1.0 - pm) + 0.80 * pm
        state["metallic"] = state["metallic"] * (1.0 - pm * 0.9)

    if "snow" in overlays:
        s = overlays["snow"]
        sm = np.clip((up_mask - (1.0 - s) * 0.55) * 3.0, 0.0, 1.0) * s
        snow_col = np.array((0.90, 0.93, 0.96), dtype=np.float64)
        state["albedo"][..., :3] = state["albedo"][..., :3] * (1.0 - sm[..., None]) + snow_col * sm[..., None]
        state["roughness"] = state["roughness"] * (1.0 - sm) + 0.58 * sm
        state["metallic"] = state["metallic"] * (1.0 - sm)
        state["height"] = np.clip(state["height"] + sm * 0.15, 0.0, 1.0)

    if "scratches" in overlays:
        s = overlays["scratches"]
        sc = periodic_gabor(resolution, freq_u=4, freq_v=28, angle=0.45, seed=seed + 503)
        sm = np.clip((sc - 0.68) * 5.0, 0.0, 1.0) * (0.45 + 0.55 * curv_mask) * s
        state["albedo"][..., :3] = np.clip(state["albedo"][..., :3] + sm[..., None] * 0.25, 0.0, 1.0)
        state["roughness"] = np.clip(state["roughness"] * (1.0 - sm * 0.45), 0.04, 0.98)
        state["height"] = np.clip(state["height"] - sm * 0.12, 0.0, 1.0)

    if "wetness" in overlays:
        s = overlays["wetness"]
        # Porous dielectrics darken when wet; bare metals keep their specular reflectance.
        porosity = 1.0 - state["metallic"]
        darken = 1.0 - 0.42 * s * porosity
        state["albedo"][..., :3] = np.clip(state["albedo"][..., :3] * darken[..., None], 0.0, 1.0)
        state["roughness"] = np.clip(state["roughness"] * (1.0 - 0.78 * s) + 0.04 * s, 0.02, 0.98)

    height = np.clip(state["height"], 0.0, 1.0)
    ao = height_ao(height, radius=3, strength=0.7)
    normal = periodic_normal_from_height(height, strength=2.2)

    return {
        "albedo": state["albedo"],
        "roughness": _gray(np.clip(state["roughness"], 0.0, 1.0)),
        "metallic": _gray(np.clip(state["metallic"], 0.0, 1.0)),
        "height": _gray(height),
        "ao": _gray(ao),
        "normal": normal,
    }


def _build_live_stack_material(
    preset: str,
    layers: list[dict[str, Any]],
    overlays: dict[str, float],
    seed: int,
    displacement_scale: float | None,
):
    """Build a resolution-independent multi-layer Cycles node network."""
    import blinder
    from blinder.material_graph import (
        DISPLACEMENT_SCALE,
        _in,
        _map_range,
        _mix_float,
        _mix_rgba,
        _node,
        _out,
        wire_displacement,
    )
    from blinder.material_publish import node_tree

    material = blinder.data.materials.new(f"Stack_{preset}")
    tree = node_tree(material)
    tree.nodes.clear()

    output = _node(tree, "ShaderNodeOutputMaterial", 900, 0)
    shader = _node(tree, "ShaderNodeBsdfPrincipled", 620, 0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])

    coord = _node(tree, "ShaderNodeTexCoord", -1800, 0)
    mapping = _node(tree, "ShaderNodeMapping", -1600, 0)
    off = float(seed % 97) * 0.137
    mapping.inputs["Location"].default_value = (off, off * 0.71, off * 0.43)
    tree.links.new(coord.outputs["Object"], mapping.inputs["Vector"])

    geom = _node(tree, "ShaderNodeNewGeometry", -1600, -420)
    sep_n = _node(tree, "ShaderNodeSeparateXYZ", -1380, -480)
    tree.links.new(geom.outputs["Normal"], sep_n.inputs["Vector"])
    sep_g = _node(tree, "ShaderNodeSeparateXYZ", -1380, -640)
    tree.links.new(coord.outputs["Generated"], sep_g.inputs["Vector"])

    ao = _node(tree, "ShaderNodeAmbientOcclusion", -1380, -280)
    ao.samples = 8
    ao.inputs["Distance"].default_value = 0.25

    point_mask = _map_range(tree, -1160, -380, geom.outputs["Pointiness"], 0.46, 0.56, 0.0, 1.0)
    cav_mask = _map_range(tree, -1160, -220, ao.outputs["AO"], 0.25, 0.95, 1.0, 0.0)
    up_mask = _map_range(tree, -1160, -520, sep_n.outputs["Z"], 0.1, 0.85, 0.0, 1.0)
    height_mask = sep_g.outputs["Z"]

    def _layer_sockets(spec: dict[str, Any], idx: int):
        y0 = 420 - idx * 240
        noise = _node(tree, "ShaderNodeTexNoise", -1160, y0)
        noise.noise_type = "FBM" if idx % 2 == 0 else "MULTIFRACTAL"
        noise.inputs["Scale"].default_value = float(spec["scale"])
        noise.inputs["Detail"].default_value = 8.0
        tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

        c = spec["base_color"]
        c_lo = tuple(max(v * 0.76, 0.0) for v in c)
        c_hi = tuple(min(v * 1.18 + 0.02, 1.0) for v in c)
        col = _mix_rgba(tree, -900, y0 + 60, _out(noise, "Fac"), c_lo, c_hi)

        r = spec["roughness"]
        rough = _mix_float(tree, -900, y0 - 40, _out(noise, "Fac"), max(r - 0.10, 0.02), min(r + 0.10, 0.98))
        h = _map_range(tree, -900, y0 - 140, _out(noise, "Fac"), 0.0, 1.0, max(spec["height_bias"] - 0.22, 0.0), min(spec["height_bias"] + 0.22, 1.0))
        return col, rough, spec["metallic"], h

    cur_col, cur_rough, cur_metal, cur_h = _layer_sockets(layers[0], 0)

    for idx, layer in enumerate(layers[1:], start=1):
        top_col, top_rough, top_metal, top_h = _layer_sockets(layer, idx)
        mode = layer["mask"]
        if mode in ("curvature", "convexity", "edges"):
            m_sock = point_mask
        elif mode in ("cavity", "concavity"):
            m_sock = cav_mask
        elif mode == "up":
            m_sock = up_mask
        elif mode == "height":
            m_sock = height_mask
        elif mode in ("flow", "streaks"):
            flow_n = _node(tree, "ShaderNodeTexGabor", -720, -340 - idx * 80)
            flow_n.gabor_type = "3D"
            flow_n.inputs["Scale"].default_value = 9.0
            flow_n.inputs["Anisotropy"].default_value = 0.85
            tree.links.new(mapping.outputs["Vector"], flow_n.inputs["Vector"])
            m_sock = _mix_float(tree, -540, -340 - idx * 80, None, _out(flow_n, "Value"), cav_mask, factor=0.45)
        else:
            m_n = _node(tree, "ShaderNodeTexNoise", -720, -340 - idx * 80)
            m_n.inputs["Scale"].default_value = 4.5 + idx
            m_n.inputs["Detail"].default_value = 6.0
            tree.links.new(mapping.outputs["Vector"], m_n.inputs["Vector"])
            m_sock = _out(m_n, "Fac")

        lo = max(layer["threshold"] - 0.5 / layer["contrast"], 0.0)
        hi = min(layer["threshold"] + 0.5 / layer["contrast"], 1.0)
        if hi <= lo + 1e-4:
            hi = min(lo + 0.05, 1.0)
        if layer["invert"]:
            w_sock = _map_range(tree, -360, 260 - idx * 140, m_sock, lo, hi, layer["opacity"], 0.0)
        else:
            w_sock = _map_range(tree, -360, 260 - idx * 140, m_sock, lo, hi, 0.0, layer["opacity"])

        x_mix = -120 + idx * 120
        cur_col = _mix_rgba(tree, x_mix, 280 - idx * 40, w_sock, cur_col, top_col)
        cur_rough = _mix_float(tree, x_mix, 20 - idx * 40, w_sock, cur_rough, top_rough)
        cur_metal = _mix_float(tree, x_mix, -160 - idx * 40, w_sock, cur_metal, top_metal)
        cur_h = _mix_float(tree, x_mix, -340 - idx * 40, w_sock, cur_h, top_h)

    # Wire finish overlays directly into Cycles Principled sockets.
    if "scratches" in overlays:
        sc_gabor = _node(tree, "ShaderNodeTexGabor", 120, -520)
        sc_gabor.gabor_type = "3D"
        sc_gabor.inputs["Scale"].default_value = 32.0
        sc_gabor.inputs["Anisotropy"].default_value = 0.92
        tree.links.new(mapping.outputs["Vector"], sc_gabor.inputs["Vector"])
        sc_mask = _map_range(tree, 300, -520, _out(sc_gabor, "Value"), 0.65, 0.95, 0.0, overlays["scratches"])
        cur_rough = _mix_float(tree, 440, -120, sc_mask, cur_rough, 0.14)

    if "wetness" in overlays:
        w = overlays["wetness"]
        cur_rough = _mix_float(tree, 460, -20, None, cur_rough, 0.04, factor=0.72 * w)
        _set(shader, "Coat Weight", min(0.95, 0.5 + 0.5 * w))
        _set(shader, "Coat Roughness", 0.03)
        _set(shader, "Coat IOR", 1.333)

    if "snow" in overlays:
        s = overlays["snow"]
        snow_w = _map_range(tree, 360, 260, up_mask, max(0.55 - 0.3 * s, 0.1), 0.92, 0.0, s)
        cur_col = _mix_rgba(tree, 460, 220, snow_w, cur_col, (0.90, 0.93, 0.96))
        _set(shader, "Subsurface Weight", 0.25 * s)

    if "dust" in overlays:
        d = overlays["dust"]
        dust_w = _map_range(tree, 360, 140, up_mask, 0.25, 0.9, 0.0, 0.65 * d)
        cur_col = _mix_rgba(tree, 460, 140, dust_w, cur_col, (0.68, 0.64, 0.56))
        cur_rough = _mix_float(tree, 460, -80, dust_w, cur_rough, 0.92)

    tree.links.new(cur_col, shader.inputs["Base Color"])
    tree.links.new(cur_rough, shader.inputs["Roughness"])
    if isinstance(cur_metal, (int, float)):
        shader.inputs["Metallic"].default_value = float(cur_metal)
    else:
        tree.links.new(cur_metal, shader.inputs["Metallic"])

    bump = _node(tree, "ShaderNodeBump", 420, -340)
    bump.inputs["Strength"].default_value = 0.35
    bump.inputs["Distance"].default_value = 0.015
    tree.links.new(cur_h, bump.inputs["Height"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])

    scale = DISPLACEMENT_SCALE.get("material_stack", 0.03) if displacement_scale is None else float(displacement_scale)
    wire_displacement(material, scale)
    return material


def _ensure_uv(obj) -> None:
    mesh = obj.data
    if mesh.uv_layers:
        return
    uv = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            co = mesh.vertices[mesh.loops[loop_index].vertex_index].co
            uv.data[loop_index].uv = ((co.x + 1.0) * 0.25, (co.y + 1.0) * 0.25)

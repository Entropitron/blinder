# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Melanin and dual-lobe hair and fur shader presets.

Each preset drives a Cycles Principled Hair BSDF from melanin concentration
and redness, and bakes a card material whose anisotropy, sheen, and specular
export as glTF KHR extensions.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = {
    "jet_black": {"melanin": 0.95, "redness": 0.08, "roughness": 0.42, "radial": 0.52, "coat": 0.18, "anisotropy": 0.62},
    "chestnut": {"melanin": 0.48, "redness": 0.55, "roughness": 0.34, "radial": 0.42, "coat": 0.40, "anisotropy": 0.70},
    "auburn": {"melanin": 0.36, "redness": 0.92, "roughness": 0.32, "radial": 0.40, "coat": 0.46, "anisotropy": 0.74},
    "blonde": {"melanin": 0.12, "redness": 0.68, "roughness": 0.28, "radial": 0.34, "coat": 0.55, "anisotropy": 0.80},
    "platinum": {"melanin": 0.04, "redness": 0.18, "roughness": 0.22, "radial": 0.30, "coat": 0.64, "anisotropy": 0.84},
    "silver_gray": {"melanin": 0.16, "redness": 0.04, "roughness": 0.48, "radial": 0.58, "coat": 0.22, "anisotropy": 0.52},
    "dyed_ombre": {"melanin": 0.72, "redness": 0.40, "roughness": 0.30, "radial": 0.38, "coat": 0.50, "anisotropy": 0.76},
    "double_coat_animal": {"melanin": 0.28, "redness": 0.35, "roughness": 0.16, "radial": 0.28, "coat": 0.82, "anisotropy": 0.90},
}

_UNDERCOAT = {"melanin": 0.70, "redness": 0.30, "roughness": 0.72, "radial": 0.80, "coat": 0.04}


def apply(
    output_dir: str,
    *,
    preset: str = "chestnut",
    resolution: int = 64,
    seed: int = 0,
    name: str | None = None,
) -> dict:
    """Apply ``preset`` to guide curves and a hair card, then export glTF and USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")

    spec = _PRESETS[preset]
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    albedo, roughness, melanin_map = _maps(preset, spec, resolution, seed)
    albedo_path = out / f"{preset}_albedo.png"
    rough_path = out / f"{preset}_roughness.png"
    melanin_path = out / f"{preset}_melanin.png"
    _write_png(albedo_path, albedo)
    _write_png(rough_path, roughness)
    _write_png(melanin_path, melanin_map)

    guides = _guides(name)
    hair = _hair_material(preset, spec, str(melanin_path))
    if guides.data.materials:
        guides.data.materials[0] = hair
    else:
        guides.data.materials.append(hair)

    card = _card(preset)
    realtime = _card_material(preset, spec, str(albedo_path), str(rough_path))
    card.data.materials.append(realtime)

    glb = out / f"{preset}.glb"
    usd = out / f"{preset}.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    lobes = 2 if preset == "double_coat_animal" else 1
    return {
        "ok": True,
        "preset": preset,
        "guides": guides.name,
        "card": card.name,
        "hair_material": hair.name,
        "card_material": realtime.name,
        "melanin": float(spec["melanin"]),
        "redness": float(spec["redness"]),
        "roughness": float(spec["roughness"]),
        "coat": float(spec["coat"]),
        "lobes": lobes,
        "albedo_span": float(albedo[..., :3].max() - albedo[..., :3].min()),
        "hair_nodes": sorted({node.bl_idname for node in hair.node_tree.nodes}),
        "files": {
            "albedo": str(albedo_path),
            "roughness": str(rough_path),
            "melanin": str(melanin_path),
            "glb": str(glb),
            "usd": str(usd),
        },
    }


def _maps(preset: str, spec: dict, resolution: int, seed: int):
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    fiber = 0.5 + 0.5 * np.sin((u * 28.0 + seed * 0.17) * math.tau)
    if preset == "dyed_ombre":
        melanin = spec["melanin"] * (1.0 - v) + 0.06 * v
    else:
        melanin = np.full((resolution, resolution), spec["melanin"], dtype=np.float64)
    color = _melanin_rgb(melanin, spec["redness"])
    if preset == "silver_gray":
        gray = color.mean(axis=-1, keepdims=True)
        color = color * 0.25 + gray * 0.75
    color = np.clip(color * (0.92 + 0.08 * fiber[..., None]), 0.0, 1.0)
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    albedo[..., :3] = color
    albedo[..., 3] = 1.0
    rough = np.clip(spec["roughness"] + 0.06 * (fiber - 0.5), 0.0, 1.0)
    rough_img = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rough_img[..., :3] = rough[..., None]
    rough_img[..., 3] = 1.0
    melanin_img = np.zeros((resolution, resolution, 4), dtype=np.float64)
    melanin_img[..., :3] = np.clip(melanin, 0.0, 1.0)[..., None]
    melanin_img[..., 3] = 1.0
    return albedo, rough_img, melanin_img


def _melanin_rgb(melanin: np.ndarray, redness: float) -> np.ndarray:
    eumelanin = np.array([0.419, 0.697, 1.370], dtype=np.float64)
    pheomelanin = np.array([0.187, 0.400, 1.050], dtype=np.float64)
    sigma = melanin[..., None] * ((1.0 - redness) * eumelanin + redness * pheomelanin)
    return np.exp(-sigma * 3.5)


def _hair_material(preset: str, spec: dict, melanin_path: str):
    import blinder

    material = blinder.data.materials.new(f"Hair_{preset}")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    if preset == "double_coat_animal":
        under = _hair_bsdf(tree, _UNDERCOAT, None)
        guard = _hair_bsdf(tree, spec, None)
        mix = tree.nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = 0.45
        tree.links.new(under.outputs["BSDF"], mix.inputs[1])
        tree.links.new(guard.outputs["BSDF"], mix.inputs[2])
        tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    else:
        path = melanin_path if preset == "dyed_ombre" else None
        bsdf = _hair_bsdf(tree, spec, path)
        tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return material


def _hair_bsdf(tree, spec: dict, melanin_path: str | None):
    import blinder

    bsdf = tree.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.model = "CHIANG"
    bsdf.parametrization = "MELANIN"
    bsdf.inputs["Melanin"].default_value = float(spec["melanin"])
    bsdf.inputs["Melanin Redness"].default_value = float(spec["redness"])
    bsdf.inputs["Roughness"].default_value = float(spec["roughness"])
    bsdf.inputs["Radial Roughness"].default_value = float(spec["radial"])
    bsdf.inputs["Coat"].default_value = float(spec["coat"])
    if melanin_path:
        image = tree.nodes.new("ShaderNodeTexImage")
        image.image = blinder.data.images.load(melanin_path)
        tree.links.new(image.outputs["Color"], bsdf.inputs["Melanin"])
    return bsdf


def _card_material(preset: str, spec: dict, albedo_path: str, rough_path: str):
    import blinder

    material = blinder.data.materials.new(f"HairCard_{preset}")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    albedo = tree.nodes.new("ShaderNodeTexImage")
    albedo.image = blinder.data.images.load(albedo_path)
    rough = tree.nodes.new("ShaderNodeTexImage")
    rough.image = blinder.data.images.load(rough_path)
    tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    color = _melanin_rgb(np.array(spec["melanin"]), spec["redness"])
    if preset == "silver_gray":
        color = color * 0.25 + float(color.mean()) * 0.75
    sheen = 0.55 if preset == "double_coat_animal" else 0.18 + (1.0 - spec["coat"]) * 0.25
    _set(shader, "Anisotropic", float(spec["anisotropy"]))
    _set(shader, "Anisotropic Rotation", 0.12)
    _set(shader, "Sheen Weight", float(sheen))
    _set(shader, "Sheen Roughness", 0.72 if preset == "double_coat_animal" else 0.35)
    _set(shader, "Sheen Tint", (float(color[0]), float(color[1]), float(color[2]), 1.0))
    _set(shader, "Specular IOR Level", 0.35)
    _set(shader, "Specular Tint", (float(color[0]), float(color[1]), float(color[2]), 1.0))
    return material


def _guides(name: str | None):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "CURVES" or obj.data is None:
            raise ValueError(f"groom {name!r} was not found")
        return obj
    curves = blinder.data.hair_curves.new("HairShaderGuides")
    curves.add_curves([4, 4])
    curves.set_types(type="POLY")
    curves.points.foreach_set(
        "position",
        [
            0.0, 0.0, 0.0, 0.0, 0.0, 0.08, 0.0, 0.0, 0.16, 0.0, 0.0, 0.24,
            0.04, 0.0, 0.0, 0.04, 0.0, 0.08, 0.04, 0.0, 0.16, 0.04, 0.0, 0.24,
        ],
    )
    obj = blinder.data.objects.new("HairShaderGuides", curves)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _card(preset: str):
    import blinder

    mesh = blinder.data.meshes.new(f"HairCard_{preset}")
    mesh.from_pydata(
        [(-0.2, 0.0, 0.0), (0.2, 0.0, 0.0), (0.2, 0.0, 0.4), (-0.2, 0.0, 0.4)],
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


def _set(shader, name, value) -> None:
    if name in shader.inputs:
        shader.inputs[name].default_value = value


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)

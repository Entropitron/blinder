# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Per-strand hair variation, aging, and wet fur.

Each strand gets a melanin jitter, a darker root and sun-bleached tip, an
optional salt-and-pepper gray, and root ambient occlusion. Wetness darkens
the albedo, tightens anisotropy, and raises coat gloss. The result is stored
on curve point attributes and baked into card textures.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np


def apply(
    name: str,
    output_dir: str,
    *,
    melanin: float = 0.45,
    redness: float = 0.4,
    jitter: float = 0.12,
    bleach: float = 0.35,
    gray: float = 0.15,
    wetness: float = 0.0,
    seed: int = 0,
    resolution: int = 64,
) -> dict:
    """Bake variation onto groom ``name`` and export card textures, glTF, and USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    melanin = _unit(melanin, "melanin")
    redness = _unit(redness, "redness")
    jitter = _unit(jitter, "jitter")
    bleach = _unit(bleach, "bleach")
    gray = _unit(gray, "gray")
    wetness = _unit(wetness, "wetness")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")

    groom = blinder.data.objects.get(name)
    if groom is None or groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"groom {name!r} was not found")
    strands = _strand_spans(groom)
    if not strands:
        raise ValueError(f"{name!r} has no strands")

    rng = np.random.default_rng(seed)
    albedo = np.zeros((len(groom.data.points), 4), dtype=np.float64)
    melanin_attr = np.zeros(len(groom.data.points), dtype=np.float64)
    ao_attr = np.zeros(len(groom.data.points), dtype=np.float64)
    rough_attr = np.zeros(len(groom.data.points), dtype=np.float64)
    root_melanin = []
    gray_count = 0
    base_rough = 0.38
    base_coat = 0.35
    roughness = base_rough * (1.0 - 0.55 * wetness)
    coat = base_coat + (1.0 - base_coat) * 0.7 * wetness
    anisotropy = 0.55 + 0.35 * wetness

    for start, count in strands:
        strand_melanin = float(np.clip(melanin + rng.normal(0.0, jitter), 0.0, 1.0))
        is_gray = bool(rng.random() < gray)
        gray_count += int(is_gray)
        root_melanin.append(strand_melanin)
        for offset in range(count):
            t = offset / max(count - 1, 1)
            local = strand_melanin * (1.12 - 0.12 * t) * (1.0 - bleach * t)
            local = float(np.clip(local, 0.0, 1.0))
            color = _melanin_rgb(local, redness)
            if is_gray:
                color = color * 0.15 + np.array((0.72, 0.72, 0.74)) * 0.85
                local *= 0.2
            ao = 0.32 + 0.68 * t
            color = np.clip(color * ao * (1.0 - 0.45 * wetness), 0.0, 1.0)
            index = start + offset
            albedo[index, :3] = color
            albedo[index, 3] = 1.0
            melanin_attr[index] = local
            ao_attr[index] = ao
            rough_attr[index] = roughness * (1.05 - 0.1 * t)

    _write_color(groom.data, "hair_albedo", albedo)
    _write_float(groom.data, "hair_melanin", melanin_attr)
    _write_float(groom.data, "hair_ao", ao_attr)
    _write_float(groom.data, "hair_roughness", rough_attr)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    card_albedo, card_rough, card_ao = _card_maps(
        resolution, seed, melanin, redness, jitter, bleach, gray, wetness, roughness
    )
    albedo_path = out / "hair_variation_albedo.png"
    rough_path = out / "hair_variation_roughness.png"
    ao_path = out / "hair_variation_ao.png"
    _write_png(albedo_path, card_albedo)
    _write_png(rough_path, card_rough)
    _write_png(ao_path, card_ao)

    hair = _hair_material(coat, roughness)
    if groom.data.materials:
        groom.data.materials[0] = hair
    else:
        groom.data.materials.append(hair)
    card = _card()
    card.data.materials.append(_card_material(str(albedo_path), str(rough_path), anisotropy, coat, wetness))

    glb = out / "hair_variation.glb"
    usd = out / "hair_variation.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))

    roots = [start for start, _count in strands]
    tips = [start + count - 1 for start, count in strands]
    return {
        "ok": True,
        "groom": groom.name,
        "card": card.name,
        "strands": len(strands),
        "melanin_std": float(np.std(root_melanin)),
        "gray_fraction": gray_count / len(strands),
        "root_luma": float(albedo[roots, :3].mean()),
        "tip_luma": float(albedo[tips, :3].mean()),
        "root_ao": float(ao_attr[roots].mean()),
        "tip_ao": float(ao_attr[tips].mean()),
        "roughness": float(roughness),
        "coat": float(coat),
        "anisotropy": float(anisotropy),
        "wetness": float(wetness),
        "albedo_mean": float(albedo[:, :3].mean()),
        "files": {
            "albedo": str(albedo_path),
            "roughness": str(rough_path),
            "ao": str(ao_path),
            "glb": str(glb),
            "usd": str(usd),
        },
    }


def _strand_spans(groom) -> list[tuple[int, int]]:
    spans = []
    cursor = 0
    for curve in groom.data.curves:
        count = len(curve.points)
        if count >= 2:
            spans.append((cursor, count))
        cursor += count
    return spans


def _melanin_rgb(melanin: float, redness: float) -> np.ndarray:
    eumelanin = np.array([0.419, 0.697, 1.370], dtype=np.float64)
    pheomelanin = np.array([0.187, 0.400, 1.050], dtype=np.float64)
    sigma = melanin * ((1.0 - redness) * eumelanin + redness * pheomelanin)
    return np.exp(-sigma * 3.5)


def _card_maps(resolution, seed, melanin, redness, jitter, bleach, gray, wetness, roughness):
    rng = np.random.default_rng(seed + 17)
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rough = np.zeros((resolution, resolution, 4), dtype=np.float64)
    ao_img = np.zeros((resolution, resolution, 4), dtype=np.float64)
    for x in range(resolution):
        strand_melanin = float(np.clip(melanin + rng.normal(0.0, jitter), 0.0, 1.0))
        is_gray = bool(rng.random() < gray)
        for y in range(resolution):
            t = y / max(resolution - 1, 1)
            local = float(np.clip(strand_melanin * (1.12 - 0.12 * t) * (1.0 - bleach * t), 0.0, 1.0))
            color = _melanin_rgb(local, redness)
            if is_gray:
                color = color * 0.15 + np.array((0.72, 0.72, 0.74)) * 0.85
            ao = 0.32 + 0.68 * t
            color = np.clip(color * ao * (1.0 - 0.45 * wetness), 0.0, 1.0)
            albedo[y, x, :3] = color
            albedo[y, x, 3] = 1.0
            rough[y, x, :3] = roughness
            rough[y, x, 3] = 1.0
            ao_img[y, x, :3] = ao
            ao_img[y, x, 3] = 1.0
    return albedo, rough, ao_img


def _hair_material(coat: float, roughness: float):
    import blinder

    material = blinder.data.materials.new("HairVariation")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = tree.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.model = "CHIANG"
    bsdf.parametrization = "MELANIN"
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "hair_melanin"
    tree.links.new(attr.outputs["Fac"], bsdf.inputs["Melanin"])
    bsdf.inputs["Roughness"].default_value = float(roughness)
    bsdf.inputs["Coat"].default_value = float(coat)
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return material


def _card_material(albedo_path: str, rough_path: str, anisotropy: float, coat: float, wetness: float):
    import blinder

    material = blinder.data.materials.new("HairVariationCard")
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
    if "Anisotropic" in shader.inputs:
        shader.inputs["Anisotropic"].default_value = float(anisotropy)
    if "Coat Weight" in shader.inputs:
        shader.inputs["Coat Weight"].default_value = float(coat)
    if "Coat Roughness" in shader.inputs:
        shader.inputs["Coat Roughness"].default_value = 0.08 + 0.2 * (1.0 - wetness)
    return material


def _card():
    import blinder

    mesh = blinder.data.meshes.new("HairVariationCard")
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


def _write_color(data, name: str, values: np.ndarray) -> None:
    if name in data.attributes:
        data.attributes.remove(data.attributes[name])
    attr = data.attributes.new(name, "FLOAT_COLOR", "POINT")
    for index, color in enumerate(values):
        attr.data[index].color = tuple(float(v) for v in color)


def _write_float(data, name: str, values: np.ndarray) -> None:
    if name in data.attributes:
        data.attributes.remove(data.attributes[name])
    attr = data.attributes.new(name, "FLOAT", "POINT")
    for index, value in enumerate(values):
        attr.data[index].value = float(value)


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


def _unit(value, name: str) -> float:
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{name} must be a finite number from 0 to 1")
    return number

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Real-time hair-card map pack.

Bakes a tangent flow map, specular shift noise, self-shadowing depth AO, and
a dithered alpha-to-coverage mask for hair cards used by Unity, Unreal,
RealityKit, and Three.js.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_BAYER = np.array(
    [
        [0, 8, 2, 10],
        [12, 4, 14, 6],
        [3, 11, 1, 9],
        [15, 7, 13, 5],
    ],
    dtype=np.float64,
) / 16.0


def bake(
    output_dir: str,
    *,
    resolution: int = 64,
    seed: int = 0,
    strands: int = 8,
    name: str | None = None,
) -> dict:
    """Bake the hair-card map pack and export the card to glTF and USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    if isinstance(strands, bool) or not isinstance(strands, int) or not 2 <= strands <= 32:
        raise ValueError("strands must be an integer from 2 to 32")

    maps = _maps(resolution, seed, strands)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key, image in maps.items():
        path = out / f"hair_card_{key}.png"
        _write_png(path, image)
        paths[key] = str(path)

    card = _card(name)
    material = _material(paths)
    if card.data.materials:
        card.data.materials[0] = material
    else:
        card.data.materials.append(material)

    glb = out / "hair_card_maps.glb"
    usd = out / "hair_card_maps.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    alpha = maps["alpha"][..., 0]
    return {
        "ok": True,
        "card": card.name,
        "material": material.name,
        "flow_g_mean": float(maps["flow"][..., 1].mean()),
        "flow_r_span": float(maps["flow"][..., 0].max() - maps["flow"][..., 0].min()),
        "shift_span": float(maps["shift"][..., 0].max() - maps["shift"][..., 0].min()),
        "ao_root": float(maps["ao"][: resolution // 4, :, 0].mean()),
        "ao_tip": float(maps["ao"][-resolution // 4 :, :, 0].mean()),
        "alpha_center": float(alpha[:, resolution // 4 : 3 * resolution // 4].mean()),
        "alpha_edge": float(np.concatenate([alpha[:, : resolution // 8], alpha[:, -resolution // 8 :]], axis=1).mean()),
        "alpha_binary": bool(np.all((alpha == 0.0) | (alpha == 1.0))),
        "files": {**paths, "glb": str(glb), "usd": str(usd)},
    }


def _maps(resolution: int, seed: int, strands: int) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    wave = 0.12 * np.sin((v * 3.0 + u * 1.5) * math.tau)
    tangent_x = wave
    tangent_y = np.ones_like(wave)
    length = np.sqrt(tangent_x * tangent_x + tangent_y * tangent_y)
    flow = np.zeros((resolution, resolution, 4), dtype=np.float64)
    flow[..., 0] = 0.5 + 0.5 * tangent_x / length
    flow[..., 1] = 0.5 + 0.5 * tangent_y / length
    flow[..., 2] = 1.0
    flow[..., 3] = 1.0

    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    shift_raw = (
        noise
        + np.roll(noise, 1, axis=0)
        + np.roll(noise, -1, axis=0)
        + np.roll(noise, 1, axis=1)
        + np.roll(noise, -1, axis=1)
    ) / 5.0
    shift = np.zeros((resolution, resolution, 4), dtype=np.float64)
    shift[..., :3] = shift_raw[..., None]
    shift[..., 3] = 1.0

    overlap = np.sin(u * strands * math.pi) ** 2
    ao_value = np.clip(0.22 + 0.78 * v - 0.28 * overlap * (1.0 - v), 0.0, 1.0)
    ao = np.zeros((resolution, resolution, 4), dtype=np.float64)
    ao[..., :3] = ao_value[..., None]
    ao[..., 3] = 1.0

    edge = np.minimum(u, 1.0 - u)
    coverage = np.clip((edge - 0.06) / 0.14, 0.0, 1.0)
    threshold = _BAYER[yy % 4, xx % 4]
    alpha_value = (coverage > threshold).astype(np.float64)
    alpha_value[coverage >= 1.0] = 1.0
    alpha_value[coverage <= 0.0] = 0.0
    alpha = np.zeros((resolution, resolution, 4), dtype=np.float64)
    alpha[..., :3] = alpha_value[..., None]
    alpha[..., 3] = alpha_value
    return {"flow": flow, "shift": shift, "ao": ao, "alpha": alpha}


def _card(name: str | None):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH" or obj.data is None:
            raise ValueError(f"mesh {name!r} was not found")
        if not obj.data.uv_layers:
            obj.data.uv_layers.new(name="UVMap")
        return obj
    mesh = blinder.data.meshes.new("HairCardMaps")
    mesh.from_pydata(
        [(-0.25, 0.0, 0.0), (0.25, 0.0, 0.0), (0.25, 0.0, 0.5), (-0.25, 0.0, 0.5)],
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


def _material(paths: dict):
    import blinder

    material = blinder.data.materials.new("HairCardMaps")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    ao = tree.nodes.new("ShaderNodeTexImage")
    ao.image = blinder.data.images.load(paths["ao"])
    alpha = tree.nodes.new("ShaderNodeTexImage")
    alpha.image = blinder.data.images.load(paths["alpha"])
    flow = tree.nodes.new("ShaderNodeTexImage")
    flow.image = blinder.data.images.load(paths["flow"])
    shift = tree.nodes.new("ShaderNodeTexImage")
    shift.image = blinder.data.images.load(paths["shift"])
    tree.links.new(ao.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(alpha.outputs["Alpha"], shader.inputs["Alpha"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if "Anisotropic" in shader.inputs:
        shader.inputs["Anisotropic"].default_value = 0.75
    material.blend_method = "HASHED"
    return material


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

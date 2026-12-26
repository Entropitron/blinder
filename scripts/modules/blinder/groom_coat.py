# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Anatomic fur flow, zone masks, and coat markings.

Flow runs from the muzzle toward the brow, spine, and tail, and turns down
onto the paws. Length and density stay short on the snout and paws and longer
on the mane, ears, and tail. Coat patterns color both the skin texture and
the groom.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PATTERNS = ("stripes", "spots", "piebald", "tuxedo", "badger", "gradient")
_STYLES = ("curl", "braid", "clump")


def apply(
    name: str,
    output_dir: str,
    *,
    pattern: str = "stripes",
    style: str = "clump",
    count: int = 16,
    count_cap: int | None = None,
    seed: int = 0,
    resolution: int = 64,
) -> dict:
    """Groom ``name`` with anatomic flow, zone masks, and a coat pattern."""
    import blinder
    from .groom import GROOM_COUNT_MAX, groom_on_surface

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if pattern not in _PATTERNS:
        raise ValueError(f"pattern must be one of {list(_PATTERNS)}")
    if style not in _STYLES:
        raise ValueError(f"style must be one of {list(_STYLES)}")
    effective_cap = GROOM_COUNT_MAX if count_cap is None else count_cap
    if isinstance(effective_cap, bool) or not isinstance(effective_cap, int) or not 4 <= effective_cap <= GROOM_COUNT_MAX:
        raise ValueError(f"count_cap must be an integer from 4 to {GROOM_COUNT_MAX}")
    if isinstance(count, bool) or not isinstance(count, int) or not 4 <= count <= effective_cap:
        raise ValueError(f"count must be an integer from 4 to {effective_cap}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")

    surface = blinder.data.objects.get(name)
    if surface is None or surface.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    flow, length, density, zones = _fields(surface)
    _write_attr(surface, "coat_flow", "FLOAT_VECTOR", flow)
    _write_attr(surface, "coat_length", "FLOAT", length)
    _write_attr(surface, "coat_density", "FLOAT", density)

    style_args = {
        "curl": {"curl": 0.7, "clump_strength": 0.15, "frizz": 0.05},
        "braid": {"curl": 0.45, "clump_strength": 0.85, "clump_count": 6, "frizz": 0.02},
        "clump": {"curl": 0.05, "clump_strength": 0.7, "clump_count": 8, "frizz": 0.08},
    }[style]
    groom = groom_on_surface(
        surface.name,
        count=count,
        length=0.08,
        seed=seed,
        points=5,
        groom_name=f"{surface.name}_coat",
        length_attribute="coat_length",
        density_attribute="coat_density",
        direction_attribute="coat_flow",
        **style_args,
    )

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    skin = _pattern_image(pattern, resolution, seed)
    skin_path = out / f"{pattern}_skin.png"
    _write_png(skin_path, skin)
    _paint_groom(groom["groom"], skin)
    material = _skin_material(surface.name, skin_path)
    if surface.data.materials:
        surface.data.materials[0] = material
    else:
        surface.data.materials.append(material)

    glb = out / "coat.glb"
    usd = out / "coat.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    flow_lengths = np.linalg.norm(flow, axis=1)
    return {
        "ok": True,
        "surface": surface.name,
        "groom": groom["groom"],
        "groom_name": groom["groom_name"],
        "material_name": groom["material_name"],
        "pattern": pattern,
        "style": style,
        "flow_mean_length": float(flow_lengths.mean()),
        "flow_span": float(np.linalg.norm(flow.max(axis=0) - flow.min(axis=0))),
        "length_mask": {"min": float(length.min()), "max": float(length.max())},
        "density_mask": {"min": float(density.min()), "max": float(density.max())},
        "zones": zones,
        "pattern_span": float(skin[..., :3].max() - skin[..., :3].min()),
        "files": {"skin": str(skin_path), "glb": str(glb), "usd": str(usd)},
    }


def _fields(surface):
    mesh = surface.data
    positions = []
    normals = []
    for vert in mesh.vertices:
        world = surface.matrix_world @ vert.co
        normal = surface.matrix_world.to_3x3() @ vert.normal
        positions.append((world.x, world.y, world.z))
        normals.append((normal.x, normal.y, normal.z))
    positions = np.asarray(positions, dtype=np.float64)
    normals = np.asarray(normals, dtype=np.float64)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-8)
    low = positions.min(axis=0)
    high = positions.max(axis=0)
    span = np.maximum(high - low, 1e-6)
    local = (positions - low) / span

    flow = np.zeros_like(positions)
    length = np.zeros(len(positions), dtype=np.float64)
    density = np.zeros(len(positions), dtype=np.float64)
    zones = {"snout": 0, "paws": 0, "mane": 0, "tail": 0, "body": 0}
    for index, point in enumerate(local):
        # Front of the bounds is the muzzle, back is the tail, low points are paws.
        along = np.array((0.0, 1.0, 0.15 * (point[2] - 0.5)))
        if point[1] < 0.2:
            along = np.array((0.0, 0.4, 0.6))
            zone = "snout"
            length[index] = 0.35
            density[index] = 0.7
        elif point[2] < 0.25:
            along = np.array((0.0, 0.2, -1.0))
            zone = "paws"
            length[index] = 0.3
            density[index] = 0.55
        elif point[2] > 0.75:
            along = np.array((0.0, 0.8, 0.2))
            zone = "mane"
            length[index] = 1.0
            density[index] = 1.0
        elif point[1] > 0.8:
            along = np.array((0.0, 1.0, -0.2))
            zone = "tail"
            length[index] = 0.95
            density[index] = 0.9
        else:
            zone = "body"
            length[index] = 0.6
            density[index] = 0.8
        zones[zone] += 1
        tangent = along - normals[index] * float(np.dot(along, normals[index]))
        norm = float(np.linalg.norm(tangent))
        flow[index] = tangent / norm if norm > 1e-6 else np.array((0.0, 1.0, 0.0))
    return flow, length, density, zones


def _pattern_image(pattern: str, resolution: int, seed: int) -> np.ndarray:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    image = np.zeros((resolution, resolution, 4), dtype=np.float64)
    image[..., 3] = 1.0
    dark = np.array((0.12, 0.09, 0.07))
    light = np.array((0.82, 0.74, 0.62))
    if pattern == "stripes":
        mask = (np.sin(u * math.tau * 6.0) > 0.0).astype(np.float64)
    elif pattern == "spots":
        mask = np.zeros((resolution, resolution))
        for _ in range(12):
            cx, cy = rng.random(2)
            mask = np.maximum(mask, np.exp(-((u - cx) ** 2 + (v - cy) ** 2) / 0.01))
        mask = (mask > 0.45).astype(np.float64)
    elif pattern == "piebald":
        mask = ((u - 0.5) ** 2 + (v - 0.35) ** 2 < 0.08).astype(np.float64)
        mask = np.maximum(mask, ((u - 0.2) ** 2 + (v - 0.7) ** 2 < 0.05).astype(np.float64))
    elif pattern == "tuxedo":
        mask = ((u > 0.35) & (u < 0.65) & (v < 0.7)).astype(np.float64)
    elif pattern == "badger":
        mask = (np.abs(u - 0.5) < 0.08).astype(np.float64)
    else:
        mask = v
    image[..., :3] = light * (1.0 - mask[..., None]) + dark * mask[..., None]
    return image


def _paint_groom(name: str, skin: np.ndarray) -> None:
    import blinder

    groom = blinder.data.objects.get(name)
    if groom is None or groom.data is None:
        return
    color = skin.reshape(-1, 4).mean(axis=0)
    curves = groom.data
    if "coat_color" not in curves.attributes:
        curves.attributes.new("coat_color", "FLOAT_COLOR", "CURVE")
    attr = curves.attributes["coat_color"]
    for index in range(len(attr.data)):
        attr.data[index].color = tuple(float(v) for v in color)


def _skin_material(name: str, path: Path):
    import blinder

    material = blinder.data.materials.new(f"{name}_coat")
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = blinder.data.images.load(str(path))
    links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return material


def _write_attr(obj, name: str, kind: str, values: np.ndarray) -> None:
    mesh = obj.data
    if name in mesh.attributes:
        mesh.attributes.remove(mesh.attributes[name])
    attr = mesh.attributes.new(name, kind, "POINT")
    if kind == "FLOAT_VECTOR":
        for index, value in enumerate(values):
            attr.data[index].vector = tuple(float(v) for v in value)
    else:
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

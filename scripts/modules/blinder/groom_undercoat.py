# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Project undercoat color onto the skin under a groom.

Root density and an optional part line are splatted through the skin UVs so
thin fur and parted hair tint the albedo and roughen the surface instead of
leaving bare skin.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np


def bake(
    skin: str,
    groom: str,
    output_dir: str,
    *,
    coat: list | None = None,
    skin_color: list | None = None,
    radius: float = 0.22,
    part: float = 0.08,
    resolution: int = 64,
    seed: int = 0,
) -> dict:
    """Bake undercoat bleed maps onto ``skin`` and export glTF and USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    radius = _positive(radius, "radius")
    part = _nonnegative(part, "part")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    coat_rgb = np.asarray(_color(coat, (0.28, 0.14, 0.07)), dtype=np.float64)
    skin_rgb = np.asarray(_color(skin_color, (0.76, 0.58, 0.48)), dtype=np.float64)

    skin_obj = blinder.data.objects.get(skin)
    if skin_obj is None or skin_obj.type != "MESH" or skin_obj.data is None:
        raise ValueError(f"skin {skin!r} was not found")
    groom_obj = blinder.data.objects.get(groom)
    if groom_obj is None or groom_obj.type != "CURVES" or groom_obj.data is None:
        raise ValueError(f"groom {groom!r} was not found")
    if not skin_obj.data.uv_layers:
        raise ValueError(f"skin {skin!r} needs a UV map")

    roots = _roots(groom_obj)
    if len(roots) == 0:
        raise ValueError(f"{groom!r} has no strands")
    coat_rgb = _coat_from_groom(groom_obj, coat_rgb)
    z_mid = float(np.mean([skin_obj.matrix_world @ vertex.co for vertex in skin_obj.data.vertices], axis=0)[2])
    density, albedo, roughness = _project(
        skin_obj, roots, coat_rgb, skin_rgb, radius, part, z_mid, resolution, seed
    )

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    albedo_path = out / "undercoat_albedo.png"
    rough_path = out / "undercoat_roughness.png"
    density_path = out / "undercoat_density.png"
    _write_png(albedo_path, albedo)
    _write_png(rough_path, roughness)
    _write_png(density_path, _gray(density))
    material = _material(str(albedo_path), str(rough_path))
    if skin_obj.data.materials:
        skin_obj.data.materials[0] = material
    else:
        skin_obj.data.materials.append(material)

    glb = out / "undercoat.glb"
    usd = out / "undercoat.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))

    covered = density > 0.55
    parted = density < 0.12
    if not np.any(covered) or not np.any(parted):
        raise RuntimeError("undercoat projection did not separate covered skin from the part")
    return {
        "ok": True,
        "skin": skin_obj.name,
        "groom": groom_obj.name,
        "material": material.name,
        "density_span": float(density.max() - density.min()),
        "covered_luma": float(albedo[covered, :3].mean()),
        "parted_luma": float(albedo[parted, :3].mean()),
        "covered_roughness": float(roughness[covered, 0].mean()),
        "parted_roughness": float(roughness[parted, 0].mean()),
        "files": {
            "albedo": str(albedo_path),
            "roughness": str(rough_path),
            "density": str(density_path),
            "glb": str(glb),
            "usd": str(usd),
        },
    }


def _project(skin, roots, coat, skin_color, radius, part, z_mid, resolution, seed):
    mesh = skin.data
    uv_data = mesh.uv_layers.active.data
    world = []
    for vertex in mesh.vertices:
        co = skin.matrix_world @ vertex.co
        world.append(np.array((co.x, co.y, co.z), dtype=np.float64))
    density = np.zeros((resolution, resolution), dtype=np.float64)
    filled = np.zeros((resolution, resolution), dtype=bool)
    rng = np.random.default_rng(seed)
    fiber = rng.random((resolution, resolution))
    for poly in mesh.polygons:
        loops = list(poly.loop_indices)
        ids = list(poly.vertices)
        if len(loops) < 3:
            continue
        triangles = [(0, 1, 2)]
        if len(loops) >= 4:
            triangles.append((0, 2, 3))
        for a, b, c in triangles:
            _raster(
                density,
                filled,
                uv_data[loops[a]].uv,
                uv_data[loops[b]].uv,
                uv_data[loops[c]].uv,
                world[ids[a]],
                world[ids[b]],
                world[ids[c]],
                roots,
                radius,
                part,
                z_mid,
            )
    density = np.clip(density, 0.0, 1.0)
    # Unfilled atlas texels stay bare skin.
    albedo = np.zeros((resolution, resolution, 4), dtype=np.float64)
    rough = np.zeros((resolution, resolution, 4), dtype=np.float64)
    tint = skin_color * (1.0 - density[..., None]) + coat * density[..., None]
    tint *= 0.94 + 0.06 * fiber[..., None]
    albedo[..., :3] = np.clip(tint, 0.0, 1.0)
    albedo[..., 3] = 1.0
    rough_value = np.clip(0.38 * (1.0 - density) + 0.82 * density, 0.0, 1.0)
    rough[..., :3] = rough_value[..., None]
    rough[..., 3] = 1.0
    return density, albedo, rough


def _raster(density, filled, uv_a, uv_b, uv_c, pos_a, pos_b, pos_c, roots, radius, part, z_mid):
    points = np.array(
        [
            (float(uv_a[0]), float(uv_a[1])),
            (float(uv_b[0]), float(uv_b[1])),
            (float(uv_c[0]), float(uv_c[1])),
        ],
        dtype=np.float64,
    )
    height, width = density.shape
    min_x = max(int(np.floor(points[:, 0].min() * width)), 0)
    max_x = min(int(np.ceil(points[:, 0].max() * width)), width - 1)
    min_y = max(int(np.floor(points[:, 1].min() * height)), 0)
    max_y = min(int(np.ceil(points[:, 1].max() * height)), height - 1)
    for y in range(min_y, max_y + 1):
        for x in range(min_x, max_x + 1):
            uv = np.array(((x + 0.5) / width, (y + 0.5) / height))
            weights = _barycentric(uv, points[0], points[1], points[2])
            if weights is None:
                continue
            pos = weights[0] * pos_a + weights[1] * pos_b + weights[2] * pos_c
            delta = roots - pos
            nearest = float(np.min(np.sum(delta * delta, axis=1)))
            cover = math.exp(-nearest / (radius * radius))
            if abs(float(pos[0])) < part and float(pos[2]) > z_mid:
                cover *= 0.04
            density[y, x] = max(float(density[y, x]), cover)
            filled[y, x] = True


def _barycentric(point, a, b, c):
    v0 = b - a
    v1 = c - a
    v2 = point - a
    den = float(v0[0] * v1[1] - v1[0] * v0[1])
    if abs(den) < 1e-10:
        return None
    u = float((v2[0] * v1[1] - v1[0] * v2[1]) / den)
    v = float((v0[0] * v2[1] - v2[0] * v0[1]) / den)
    w = 1.0 - u - v
    if u < -1e-4 or v < -1e-4 or w < -1e-4:
        return None
    return np.array((w, u, v), dtype=np.float64)


def _roots(groom) -> np.ndarray:
    world = groom.matrix_world
    roots = []
    for curve in groom.data.curves:
        if len(curve.points) == 0:
            continue
        co = world @ curve.points[0].position
        roots.append((co.x, co.y, co.z))
    return np.asarray(roots, dtype=np.float64)


def _coat_from_groom(groom, fallback: np.ndarray) -> np.ndarray:
    attr = groom.data.attributes.get("coat_color") if groom.data.attributes else None
    if attr is None or len(attr.data) == 0:
        return fallback
    colors = [attr.data[index].color[:3] for index in range(len(attr.data))]
    mean = np.mean(np.asarray(colors, dtype=np.float64), axis=0)
    if float(np.max(mean)) <= 1e-4:
        return fallback
    return mean


def _material(albedo_path: str, rough_path: str):
    import blinder

    material = blinder.data.materials.new("UndercoatBleed")
    tree = material.node_tree
    if tree is None:
        raise RuntimeError("Material 'UndercoatBleed' has no node tree")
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
    return material


def _gray(values: np.ndarray) -> np.ndarray:
    image = np.zeros(values.shape + (4,), dtype=np.float64)
    image[..., 0] = values
    image[..., 1] = values
    image[..., 2] = values
    image[..., 3] = 1.0
    return image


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


def _color(value, fallback):
    if value is None:
        return tuple(float(v) for v in fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("color must be three numbers")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in out):
        raise ValueError("color channels must be finite numbers from 0 to 1")
    return out


def _positive(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _nonnegative(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0")
    return number

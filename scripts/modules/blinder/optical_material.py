# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Glass, gem, subsurface, and thin-film materials.

Presets drive a Principled BSDF plus the glTF material-output sockets so
export writes transmission, volume, IOR, dispersion, and iridescence, and
USD writes a Preview Surface.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

# transmission, roughness, ior, thickness, dispersion, film_nm, film_ior, subsurface, color
_PRESETS = {
    "clear_glass": (1.0, 0.02, 1.52, 0.20, 0.0, 0.0, 1.3, 0.0, (0.95, 0.97, 0.98)),
    "frosted_glass": (0.92, 0.48, 1.52, 0.18, 0.0, 0.0, 1.3, 0.0, (0.90, 0.92, 0.93)),
    "stained_glass": (0.86, 0.08, 1.52, 0.12, 0.0, 0.0, 1.3, 0.0, (0.15, 0.35, 0.75)),
    "ice": (0.78, 0.16, 1.31, 0.35, 0.0, 0.0, 1.3, 0.15, (0.75, 0.88, 0.95)),
    "jade": (0.25, 0.22, 1.61, 0.40, 0.0, 0.0, 1.3, 0.65, (0.18, 0.55, 0.32)),
    "wax": (0.05, 0.42, 1.45, 0.30, 0.0, 0.0, 1.3, 0.80, (0.92, 0.84, 0.62)),
    "marble_sss": (0.04, 0.18, 1.50, 0.25, 0.0, 0.0, 1.3, 0.55, (0.90, 0.88, 0.84)),
    "diamond": (1.0, 0.01, 2.42, 0.15, 0.044, 0.0, 1.3, 0.0, (0.98, 0.98, 1.0)),
    "gem_ruby": (0.94, 0.04, 1.77, 0.16, 0.018, 0.0, 1.3, 0.1, (0.75, 0.05, 0.08)),
    "oil_slick": (0.15, 0.12, 1.45, 0.01, 0.0, 520.0, 1.45, 0.0, (0.08, 0.08, 0.09)),
    "soap_film": (0.35, 0.04, 1.40, 0.005, 0.0, 180.0, 1.40, 0.0, (0.92, 0.94, 0.96)),
}


def create(
    output_dir: str,
    *,
    preset: str = "clear_glass",
    resolution: int = 32,
    seed: int = 0,
    name: str | None = None,
    export: bool = False,
    create_object: bool = False,
    overwrite: bool = True,
    bake: bool = False,
) -> dict:
    """Create ``preset`` and export glTF plus USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    from blinder.material_publish import check_flags
    check_flags(export=export, create_object=create_object, overwrite=overwrite)
    from blinder.material_graph import check_bake
    check_bake(bake)

    spec = _PRESETS[preset]
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    albedo = _albedo(preset, spec[8], resolution, seed)
    paths = {}
    albedo_path = None
    if bake or export:
        albedo_path = out / f"{preset}_albedo.png"
        _write_png(albedo_path, albedo)
        paths["albedo"] = str(albedo_path)

    from blinder.material_publish import assign, resolve_target
    target = resolve_target(name, create_object, lambda: _target(None, preset))
    material = _material(preset, spec, None if albedo_path is None else str(albedo_path))
    assign(target, material)
    from blinder.material_graph import promote_procedural
    promote_procedural(material, seed, wear=False, tint=spec[8])

    baked = None
    if export and paths:
        from blinder.material_graph import baked_material
        baked = baked_material(f"{material.name}_Bake", paths, material)
        assign(target, baked)
    from blinder.material_publish import publish
    exported = publish(out, preset, target, export=export, overwrite=overwrite, usdz=False)
    if baked is not None:
        assign(target, material)
    files = {**paths, **exported}
    return {
        "ok": True,
        "preset": preset,
        "object": None if target is None else target.name,
        "material": material.name,
        "ior": spec[2],
        "transmission": spec[0],
        "dispersion": spec[4],
        "film_nm": spec[5],
        "subsurface": spec[7],
        "nodes": sorted({node.bl_idname for node in material.node_tree.nodes}),
        "files": files,
    }


def _albedo(preset: str, color, resolution: int, seed: int) -> np.ndarray:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    rng = np.random.default_rng(seed)
    noise = rng.random((resolution, resolution))
    image = np.zeros((resolution, resolution, 4), dtype=np.float64)
    base = np.asarray(color, dtype=np.float64)
    if preset == "stained_glass":
        lead = ((u * 4.0 % 1.0) < 0.08) | ((v * 4.0 % 1.0) < 0.08)
        pane = (np.floor(u * 4.0) + np.floor(v * 4.0)) % 3
        colors = np.array([(0.15, 0.35, 0.75), (0.72, 0.12, 0.14), (0.85, 0.72, 0.18)])
        rgb = colors[pane.astype(int)]
        rgb[lead] = (0.04, 0.04, 0.04)
        image[..., :3] = rgb
    elif preset == "frosted_glass":
        image[..., :3] = base * (0.85 + 0.15 * noise)[..., None]
    elif preset in {"oil_slick", "soap_film"}:
        hue = 0.5 + 0.5 * np.sin((u * 6.0 + v * 3.0) * math.tau)
        image[..., 0] = base[0] * (0.6 + 0.4 * hue)
        image[..., 1] = base[1] * (0.6 + 0.4 * np.roll(hue, resolution // 5, axis=0))
        image[..., 2] = base[2] * (0.6 + 0.4 * (1.0 - hue))
    else:
        image[..., :3] = base * (0.92 + 0.08 * noise)[..., None]
    image[..., 3] = 1.0
    return np.clip(image, 0.0, 1.0)


def _material(preset: str, spec, albedo_path: str | None):
    import blinder
    from io_scene_gltf2.blender.com.material_helpers import create_settings_group, get_gltf_node_name

    transmission, roughness, ior, thickness, dispersion, film, film_ior, subsurface, color = spec
    material = blinder.data.materials.new(f"Optical_{preset}")
    from blinder.material_publish import node_tree
    tree = node_tree(material)
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    if albedo_path:
        albedo = tree.nodes.new("ShaderNodeTexImage")
        albedo.image = blinder.data.images.load(albedo_path)
        tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    _set(shader, "Roughness", roughness)
    _set(shader, "Transmission Weight", transmission)
    _set(shader, "IOR", ior)
    _set(shader, "Thin Film Thickness", film)
    _set(shader, "Thin Film IOR", film_ior)
    if subsurface > 0.0:
        _set(shader, "Subsurface Weight", subsurface)
        _set(shader, "Subsurface Radius", (float(color[0]), float(color[1]), float(color[2])))

    group_name = get_gltf_node_name()
    node_group = blinder.data.node_groups.get(group_name)
    if node_group is None:
        node_group = create_settings_group(group_name)
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = node_group
    group.name = "glTF Material Output"
    group.label = "glTF Material Output"
    _set(group, "Thickness", thickness)
    _set(group, "Dispersion", dispersion)
    _set(group, "Iridescence Factor", 1.0 if film > 0.0 else 0.0)
    if film > 0.0:
        _set(group, "Iridescence Thickness Minimum", min(film * 0.4, 100.0))
    from blinder.material_publish import wire_volume
    wire_volume(
        tree,
        output,
        color,
        max(float(thickness), 0.01),
        scatter=preset in {"ice", "jade"},
    )
    return material


def _target(name, preset):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return obj
    mesh = blinder.data.meshes.new(f"Optical_{preset}")
    mesh.from_pydata(
        [(-0.4, -0.4, 0.0), (0.4, -0.4, 0.0), (0.4, 0.4, 0.0), (-0.4, 0.4, 0.0)],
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


def _set(node, name, value) -> None:
    if name in node.inputs:
        node.inputs[name].default_value = value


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

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Garment trims and tension wrinkles.

Topstitching, hems, cuffs, pleats, pockets, buttons, zippers, and drawstrings
are placed on the garment seams. Fold and tension wrinkles are baked to
normal and displacement maps.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

_TRIMS = ("topstitch", "hem", "cuff", "pleat", "pocket", "button", "zipper", "drawstring")


def detail(
    output_dir: str,
    *,
    garment: str | None = None,
    resolution: int = 64,
    seed: int = 0,
) -> dict:
    """Add trims to ``garment`` and bake wrinkle normal and displacement maps."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")

    target = _garment(garment)
    bounds = _bounds(target)
    created = []
    created.extend(_topstitch(bounds))
    created.append(_band("Trim_hem", bounds, z=bounds["low"][2], height=0.03, inset=0.0))
    created.append(_band("Trim_cuff_l", bounds, z=bounds["high"][2] - 0.04, height=0.025, inset=0.02, side=-1.0))
    created.append(_band("Trim_cuff_r", bounds, z=bounds["high"][2] - 0.04, height=0.025, inset=0.02, side=1.0))
    created.extend(_pleats(bounds))
    created.append(_box("Trim_pocket", _pocket_center(bounds), (0.08, 0.01, 0.09)))
    created.extend(_buttons(bounds))
    created.extend(_zipper(bounds))
    created.append(_drawstring(bounds))

    height = _wrinkles(resolution, seed)
    normal = _normal(height)
    displacement = np.zeros(height.shape + (4,), dtype=np.float64)
    displacement[..., :3] = height[..., None]
    displacement[..., 3] = 1.0
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    normal_path = out / "wrinkle_normal.png"
    displacement_path = out / "wrinkle_displacement.png"
    _write_png(normal_path, normal)
    _write_png(displacement_path, displacement)
    _shade(target, str(normal_path))

    glb = out / "garment_detail.glb"
    usd = out / "garment_detail.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    return {
        "ok": True,
        "garment": target.name,
        "trims": list(_TRIMS),
        "objects": [obj.name for obj in created],
        "normal_span": float(normal[..., :3].max() - normal[..., :3].min()),
        "displacement_span": float(height.max() - height.min()),
        "files": {
            "normal": str(normal_path),
            "displacement": str(displacement_path),
            "glb": str(glb),
            "usd": str(usd),
        },
    }


def _garment(name):
    import blinder

    if name:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"garment mesh {name!r} was not found")
        return obj
    mesh = blinder.data.meshes.new("Garment")
    mesh.from_pydata(
        [(-0.2, -0.05, 0.8), (0.2, -0.05, 0.8), (0.2, -0.05, 1.3), (-0.2, -0.05, 1.3)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _bounds(obj):
    corners = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    xs = [float(co.x) for co in corners]
    ys = [float(co.y) for co in corners]
    zs = [float(co.z) for co in corners]
    return {
        "low": (min(xs), min(ys), min(zs)),
        "high": (max(xs), max(ys), max(zs)),
    }


def _topstitch(bounds):
    low, high = bounds["low"], bounds["high"]
    objects = []
    count = 8
    for index in range(count):
        t = (index + 0.5) / count
        x = low[0] + t * (high[0] - low[0])
        objects.append(_box(f"Trim_topstitch_{index}", (x, low[1] - 0.004, low[2] + 0.012), (0.012, 0.004, 0.004)))
    return objects


def _band(name, bounds, z, height, inset, side=0.0):
    low, high = bounds["low"], bounds["high"]
    width = (high[0] - low[0]) * (0.18 if side else 0.92)
    x = 0.5 * (low[0] + high[0]) + side * (high[0] - low[0]) * 0.42
    y = low[1] - 0.006 - inset
    return _box(name, (x, y, z + height * 0.5), (width, 0.008, height))


def _pleats(bounds):
    low, high = bounds["low"], bounds["high"]
    objects = []
    for index, t in enumerate((0.3, 0.5, 0.7)):
        x = low[0] + t * (high[0] - low[0])
        z = 0.5 * (low[2] + high[2])
        objects.append(_box(f"Trim_pleat_{index}", (x, low[1] - 0.008, z), (0.012, 0.012, (high[2] - low[2]) * 0.7)))
    return objects


def _pocket_center(bounds):
    low, high = bounds["low"], bounds["high"]
    return (low[0] + 0.28 * (high[0] - low[0]), low[1] - 0.01, low[2] + 0.62 * (high[2] - low[2]))


def _buttons(bounds):
    low, high = bounds["low"], bounds["high"]
    objects = []
    x = 0.5 * (low[0] + high[0])
    for index in range(4):
        z = low[2] + (0.25 + 0.15 * index) * (high[2] - low[2])
        objects.append(_box(f"Trim_button_{index}", (x, low[1] - 0.012, z), (0.016, 0.008, 0.016)))
    return objects


def _zipper(bounds):
    low, high = bounds["low"], bounds["high"]
    x = 0.5 * (low[0] + high[0]) + 0.03
    objects = [_box("Trim_zipper", (x, low[1] - 0.008, 0.5 * (low[2] + high[2])), (0.012, 0.006, (high[2] - low[2]) * 0.8))]
    for index in range(6):
        z = low[2] + (0.15 + 0.12 * index) * (high[2] - low[2])
        objects.append(_box(f"Trim_zipper_tooth_{index}", (x, low[1] - 0.012, z), (0.018, 0.006, 0.008)))
    return objects


def _drawstring(bounds):
    low, high = bounds["low"], bounds["high"]
    return _box(
        "Trim_drawstring",
        (0.5 * (low[0] + high[0]), low[1] - 0.014, low[2] + 0.04),
        ((high[0] - low[0]) * 0.7, 0.006, 0.006),
    )


def _box(name, center, size):
    import blinder

    hx, hy, hz = (size[0] * 0.5, size[1] * 0.5, size[2] * 0.5)
    cx, cy, cz = center
    verts = [
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    ]
    faces = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    mesh = blinder.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _wrinkles(resolution, seed):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    folds = 0.5 + 0.5 * np.sin((u * 7.0 + v * 2.0) * np.pi)
    tension = 0.5 + 0.5 * np.sin(v * 18.0 + rng.random())
    noise = rng.random((resolution, resolution))
    return np.clip(0.45 * folds + 0.35 * tension + 0.20 * noise, 0.0, 1.0)


def _normal(height):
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


def _shade(obj, normal_path):
    import blinder

    material = blinder.data.materials.new(f"{obj.name}_Wrinkle")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    image = tree.nodes.new("ShaderNodeTexImage")
    image.image = blinder.data.images.load(normal_path)
    normal = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(image.outputs["Color"], normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], shader.inputs["Normal"])
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if obj.data.materials:
        obj.data.materials[0] = material
    else:
        obj.data.materials.append(material)


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.colorspace_settings.name = "Non-Color"
        image.pixels.foreach_set(np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0)).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)

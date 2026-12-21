# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural VFX flipbooks, normal maps, and flowmaps.

Each preset paints a 4x4 or 8x8 RGBA sheet. Looping cycles wrap; one-shot
bursts fade out. Optional tangent-space normals and optical-flow maps sit
beside the sheet, and a billboard card can be exported as glTF or USDZ.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_PRESETS = ("fire", "smoke", "explosion", "sparks", "shockwave", "magic_burst", "splash")
_COLORS = {
    "fire": ((1.0, 0.35, 0.05), (1.0, 0.85, 0.2)),
    "smoke": ((0.25, 0.25, 0.28), (0.7, 0.7, 0.72)),
    "explosion": ((1.0, 0.45, 0.08), (1.0, 0.95, 0.7)),
    "sparks": ((1.0, 0.7, 0.15), (1.0, 1.0, 0.85)),
    "shockwave": ((0.4, 0.7, 1.0), (0.9, 0.95, 1.0)),
    "magic_burst": ((0.45, 0.2, 1.0), (0.8, 0.9, 1.0)),
    "splash": ((0.15, 0.4, 0.85), (0.7, 0.9, 1.0)),
}


def generate(
    output_dir: str,
    *,
    preset: str = "fire",
    grid: int = 4,
    size: int = 64,
    loop: bool = True,
    seed: int = 0,
    normals: bool = True,
    flowmap: bool = True,
    billboard: bool = False,
) -> dict:
    """Write a flipbook sheet and optional maps into ``output_dir``."""
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if preset not in _PRESETS:
        raise ValueError(f"preset must be one of {list(_PRESETS)}")
    if grid not in (4, 8):
        raise ValueError("grid must be 4 or 8")
    if isinstance(size, bool) or not isinstance(size, int) or size < 8 or size > 256:
        raise ValueError("size must be an integer from 8 to 256")
    if not isinstance(loop, bool) or not isinstance(normals, bool) or not isinstance(flowmap, bool) or not isinstance(billboard, bool):
        raise TypeError("loop, normals, flowmap, and billboard must be booleans")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")

    frames = grid * grid
    cells = [_frame(preset, index, frames, size, loop, seed) for index in range(frames)]
    sheet = _sheet(cells, grid)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    sheet_path = out / f"{preset}_{grid}x{grid}.png"
    _write_png(sheet_path, sheet)
    written = {"sheet": str(sheet_path)}
    if normals:
        normal = _sheet([_normal(cell) for cell in cells], grid)
        normal_path = out / f"{preset}_{grid}x{grid}_normal.png"
        _write_png(normal_path, normal)
        written["normal"] = str(normal_path)
    if flowmap:
        flows = [_flow(cells[index], cells[(index + 1) % frames if loop else min(index + 1, frames - 1)]) for index in range(frames)]
        flow = _sheet(flows, grid)
        flow_path = out / f"{preset}_{grid}x{grid}_flow.png"
        _write_png(flow_path, flow)
        written["flowmap"] = str(flow_path)
    card = None
    if billboard:
        card = _billboard(sheet_path, out, preset)
        written["billboard"] = card

    occupied = []
    for cell in cells:
        occupied.append({
            "alpha_max": float(cell[..., 3].max()),
            "rgb_max": float(cell[..., :3].max()),
        })
    return {
        "ok": True,
        "preset": preset,
        "grid": grid,
        "frames": frames,
        "size": size,
        "loop": loop,
        "sheet_size": [int(sheet.shape[1]), int(sheet.shape[0])],
        "files": written,
        "occupied": occupied,
        "alpha_coverage": float(np.mean(sheet[..., 3] > 0.02)),
    }


def _frame(preset, index, frames, size, loop, seed) -> np.ndarray:
    rng = np.random.default_rng(seed + index * 17)
    yy, xx = np.mgrid[0:size, 0:size]
    u = (xx + 0.5) / size * 2.0 - 1.0
    v = (yy + 0.5) / size * 2.0 - 1.0
    phase = index / frames if loop else index / max(frames - 1, 1)
    if not loop:
        life = 0.25 + 0.75 * math.sin(min(phase, 1.0) * math.pi)
    else:
        life = 0.55 + 0.45 * math.sin(phase * math.tau)
    radius = np.sqrt(u * u + v * v)
    noise = rng.random((size, size))
    if preset == "fire":
        body = np.clip(1.2 - radius * 1.4 - v * 0.35, 0.0, 1.0)
        body *= 0.65 + 0.35 * noise
        alpha = body * life
    elif preset == "smoke":
        body = np.clip(1.0 - radius * 1.1, 0.0, 1.0) ** 1.4
        alpha = body * (0.35 + 0.4 * life) * (0.7 + 0.3 * noise)
    elif preset == "explosion":
        ring = np.exp(-((radius - 0.15 - 0.7 * phase) ** 2) / 0.03)
        alpha = np.clip(ring + np.clip(0.8 - radius, 0.0, 1.0) * (1.0 - phase), 0.0, 1.0) * life
    elif preset == "sparks":
        alpha = np.zeros((size, size), dtype=np.float64)
        for _ in range(18):
            cx = rng.uniform(-0.7, 0.7)
            cy = rng.uniform(-0.7, 0.7) + phase * 0.4
            alpha += np.exp(-((u - cx) ** 2 + (v - cy) ** 2) / 0.01)
        alpha = np.clip(alpha, 0.0, 1.0) * life
    elif preset == "shockwave":
        ring = np.exp(-((radius - 0.2 - 0.7 * phase) ** 2) / 0.012)
        alpha = ring * life
    elif preset == "magic_burst":
        spokes = 0.5 + 0.5 * np.cos(np.arctan2(v, u) * 6.0 + phase * math.tau)
        alpha = np.clip(1.0 - radius, 0.0, 1.0) * spokes * life
    else:
        drop = np.clip(1.0 - radius * 1.3, 0.0, 1.0)
        crown = np.exp(-((radius - 0.45 * phase) ** 2) / 0.02)
        alpha = np.clip(drop * (1.0 - phase) + crown, 0.0, 1.0) * life
    low, high = _COLORS[preset]
    mix = np.clip(alpha, 0.0, 1.0)[..., None]
    rgb = (1.0 - mix) * np.array(low) + mix * np.array(high)
    rgba = np.zeros((size, size, 4), dtype=np.float64)
    rgba[..., :3] = rgb * (alpha[..., None] > 0.01)
    rgba[..., 3] = np.clip(alpha, 0.0, 1.0)
    return rgba


def _normal(cell: np.ndarray) -> np.ndarray:
    height = cell[..., 3]
    dx = np.zeros_like(height)
    dy = np.zeros_like(height)
    dx[:, 1:-1] = height[:, 2:] - height[:, :-2]
    dy[1:-1, :] = height[2:, :] - height[:-2, :]
    normal = np.zeros_like(cell)
    normal[..., 0] = np.clip(0.5 - dx, 0.0, 1.0)
    normal[..., 1] = np.clip(0.5 - dy, 0.0, 1.0)
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return normal


def _flow(current: np.ndarray, nxt: np.ndarray) -> np.ndarray:
    a = current[..., 3]
    b = nxt[..., 3]
    dx = np.zeros_like(a)
    dy = np.zeros_like(a)
    dx[:, 1:-1] = b[:, 2:] - b[:, :-2]
    dy[1:-1, :] = b[2:, :] - b[:-2, :]
    flow = np.zeros_like(current)
    flow[..., 0] = np.clip(0.5 + dx, 0.0, 1.0)
    flow[..., 1] = np.clip(0.5 + dy, 0.0, 1.0)
    flow[..., 2] = 0.5
    flow[..., 3] = 1.0
    return flow


def _sheet(cells: list[np.ndarray], grid: int) -> np.ndarray:
    size = cells[0].shape[0]
    sheet = np.zeros((grid * size, grid * size, 4), dtype=np.float64)
    for index, cell in enumerate(cells):
        row, col = divmod(index, grid)
        sheet[row * size:(row + 1) * size, col * size:(col + 1) * size] = cell
    return sheet


def _write_png(path: Path, rgba: np.ndarray) -> None:
    import blinder

    height, width = rgba.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(rgba[::-1]).astype(np.float32).ravel())
        image.filepath_raw = str(path)
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _billboard(sheet_path: Path, out: Path, preset: str) -> dict:
    import blinder
    from .usd_package import package_usdz

    mesh = blinder.data.meshes.new(f"{preset}_card")
    mesh.from_pydata(
        [(-0.5, 0.0, 0.0), (0.5, 0.0, 0.0), (0.5, 0.0, 1.0), (-0.5, 0.0, 1.0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, coord in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        loop.uv = coord
    obj = blinder.data.objects.new(f"{preset}_card", mesh)
    blinder.context.scene.collection.objects.link(obj)
    material = blinder.data.materials.new(f"{preset}_flipbook")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    shader = nodes.new("ShaderNodeBsdfPrincipled")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = blinder.data.images.load(str(sheet_path))
    links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    links.new(tex.outputs["Alpha"], shader.inputs["Alpha"])
    links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    mesh.materials.append(material)
    glb = out / f"{preset}_card.glb"
    usda = out / f"{preset}_card.usda"
    usdz = out / f"{preset}_card.usdz"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usda))
    packed = out / f"{preset}_card_usdz"
    package_usdz(str(usda), str(packed))
    packaged = packed / "asset.usdz"
    return {
        "object": obj.name,
        "glb": str(glb),
        "usda": str(usda),
        "usdz": str(packaged) if packaged.exists() else None,
    }

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Game-ready hair cards and fur shells with atlas maps.

``to_cards`` converts a curve groom into clump ribbons and writes albedo,
alpha, normal, depth, root-to-tip, and flow atlases. ``fur_shells`` builds
concentric shell layers and a strand-dot, alpha, height, and density stack.
Existing ``groom.hair_cards`` and ``groom.fur_shells`` stay the mesh builders.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np


def to_cards(
    name: str,
    output_dir: str,
    *,
    width: float = 0.004,
    lod_levels: int = 1,
    resolution: int = 64,
) -> dict:
    """Convert groom ``name`` into hair cards and write the card atlas set."""
    import blinder
    from .groom import hair_cards
    from .usd_package import package_usdz

    out = _output_dir(output_dir)
    resolution = _resolution(resolution)
    cards = hair_cards(
        name,
        width=width,
        atlas_path=str(out / "strand_atlas.png"),
        lod_levels=lod_levels,
    )
    maps = _card_maps(resolution)
    files = {"strand_atlas": cards["atlas"]}
    for key, image in maps.items():
        path = out / f"cards_{key}.png"
        _write_png(path, image)
        files[key] = str(path)
    exported = _export(out, "cards", cards["cards"], package_usdz)
    return {
        "ok": True,
        "groom": cards["groom"],
        "cards": cards["cards"],
        "ribbons": cards["ribbons"],
        "faces": cards["faces"],
        "lods": cards["lods"],
        "files": {**files, **exported},
    }


def fur_shells(
    name: str,
    output_dir: str,
    *,
    layers: int = 4,
    thickness: float = 0.02,
    resolution: int = 64,
    seed: int = 0,
) -> dict:
    """Build concentric fur shells and write the shell texture stack."""
    from .groom import fur_shells as build_shells
    from .usd_package import package_usdz

    out = _output_dir(output_dir)
    resolution = _resolution(resolution)
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    shells = build_shells(
        name,
        layers=layers,
        thickness=thickness,
        atlas_path=str(out / "shell_mask.png"),
    )
    maps = _shell_maps(resolution, seed)
    files = {"shell_mask": shells["atlas"]}
    for key, image in maps.items():
        path = out / f"shell_{key}.png"
        _write_png(path, image)
        files[key] = str(path)
    exported = _export(out, "shells", shells["shells"], package_usdz)
    return {
        "ok": True,
        "surface": shells["surface"],
        "shells": shells["shells"],
        "layers": shells["layers"],
        "faces": shells["faces"],
        "vertices": shells["vertices"],
        "files": {**files, **exported},
    }


def _card_maps(resolution: int) -> dict:
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    u = (xx + 0.5) / resolution
    v = (yy + 0.5) / resolution
    strand = np.clip(1.0 - np.abs(u - 0.5) * 4.0, 0.0, 1.0)
    tip = np.clip(1.0 - v, 0.0, 1.0)
    alpha = strand * (0.35 + 0.65 * tip)
    albedo = np.zeros((resolution, resolution, 4))
    albedo[..., 0] = 0.18 + 0.25 * tip
    albedo[..., 1] = 0.12 + 0.16 * tip
    albedo[..., 2] = 0.08 + 0.1 * tip
    albedo[..., 3] = alpha
    depth = _gray(tip * strand)
    root = _gray(v)
    flow = np.zeros_like(albedo)
    flow[..., 0] = 0.5
    flow[..., 1] = np.clip(0.5 + 0.4 * (u - 0.5), 0.0, 1.0)
    flow[..., 2] = 1.0
    flow[..., 3] = 1.0
    normal = np.zeros_like(albedo)
    normal[..., 0] = np.clip(0.5 + (u - 0.5) * strand, 0.0, 1.0)
    normal[..., 1] = 0.5
    normal[..., 2] = 1.0
    normal[..., 3] = 1.0
    return {
        "albedo": albedo,
        "alpha": _gray(alpha),
        "normal": normal,
        "depth": depth,
        "root_to_tip": root,
        "flow": flow,
    }


def _shell_maps(resolution: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:resolution, 0:resolution]
    dots = np.zeros((resolution, resolution), dtype=np.float64)
    for _ in range(max(resolution, 8)):
        cx = int(rng.integers(0, resolution))
        cy = int(rng.integers(0, resolution))
        radius = rng.uniform(1.2, 2.8)
        dots += np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * radius * radius))
    dots = np.clip(dots, 0.0, 1.0)
    height = dots * (0.4 + 0.6 * ((yy + 0.5) / resolution))
    density = np.clip(0.35 + 0.65 * dots, 0.0, 1.0)
    return {
        "strand_dot": _gray(dots),
        "alpha": _gray(dots),
        "height": _gray(height),
        "density": _gray(density),
    }


def _export(out: Path, stem: str, object_name: str, package_usdz) -> dict:
    import blinder

    glb = out / f"{stem}.glb"
    usda = out / f"{stem}.usda"
    packed = out / f"{stem}_usdz"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usda))
    package_usdz(str(usda), str(packed))
    usdz = packed / "asset.usdz"
    return {
        "glb": str(glb),
        "usd": str(usda),
        "usdz": str(usdz) if usdz.exists() else None,
        "object": object_name,
    }


def _output_dir(output_dir: str) -> Path:
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    return out


def _resolution(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 16 <= value <= 256:
        raise ValueError("resolution must be an integer from 16 to 256")
    return value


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

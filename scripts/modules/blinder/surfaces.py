# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Deterministic layered PBR surfaces for agents.

``generate_surface`` writes a tileable, physically coherent map set from shared
procedural fields. Base color is linear albedo encoded to sRGB. Metallic,
roughness, height, and ambient occlusion are linear Non-Color maps. The normal
map is OpenGL tangent space (green is up), derived from the height map with the
same border convention as ``textures._height_to_normal``: the last row and
column repeat the first, and the unique period is ``resolution - 1``.

The PNG encoder and tangent-space convention are shared with the texture tools.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
from typing import Any

import numpy as np

from .textures import _height_to_normal, _quantize_samples, _read_png, _write_png, _write_png_quantized

PRESETS: tuple[str, ...] = (
    "chipped_enamel",
    "brushed_metal",
    "wood",
    "stone",
    "woven",
    "pebbled_leather",
    "reptile_scales",
)
PACKS: tuple[str, ...] = ("orm", "mrao")
MAPS: tuple[str, ...] = ("base_color", "metallic", "roughness", "normal", "height", "ao")

_PACK_CHANNELS = {
    "orm": {"R": "ao", "G": "roughness", "B": "metallic"},
    "mrao": {"R": "metallic", "G": "roughness", "B": "ao"},
}
_COLORSPACE = {
    "base_color": "sRGB",
    "metallic": "Non-Color",
    "roughness": "Non-Color",
    "normal": "Non-Color",
    "height": "Non-Color",
    "ao": "Non-Color",
}
_PRESET_OPTIONS = {
    "chipped_enamel": frozenset({"color", "metal", "chip"}),
    "brushed_metal": frozenset({"color", "direction"}),
    "wood": frozenset({"color", "rings"}),
    "stone": frozenset({"color", "grains"}),
    "woven": frozenset({"color", "weft_color", "weave", "threads"}),
    "pebbled_leather": frozenset({"color", "span_mm", "pebble_mm", "pore_mm", "grain"}),
    "reptile_scales": frozenset(
        {"color", "span_mm", "scale_mm", "aspect", "overlap", "direction", "osteoderms", "crevice_color", "relief_mm"}
    ),
}
_COMMON_OPTIONS = frozenset({"depth", "pack", "normal_strength", "scale", "wear"})
_NORMAL_STRENGTH = {
    "chipped_enamel": 5.0,
    "brushed_metal": 7.0,
    "wood": 4.0,
    "stone": 5.0,
    "woven": 3.0,
}
_DEFAULT_COLOR = {
    "chipped_enamel": (0.03, 0.08, 0.18),
    "brushed_metal": (0.70, 0.71, 0.73),
    "wood": (0.36, 0.20, 0.08),
    "stone": (0.42, 0.41, 0.39),
    "woven": (0.027, 0.085, 0.17),
    "pebbled_leather": (0.23, 0.09, 0.04),
    "reptile_scales": (0.11, 0.13, 0.08),
}
_LAYERS = {
    "chipped_enamel": ("metal", "enamel"),
    "brushed_metal": ("metal",),
    "wood": ("fiber", "varnish"),
    "stone": ("mineral",),
    "woven": ("warp", "weft"),
    "pebbled_leather": ("pebbles", "pores", "creases"),
    "reptile_scales": ("scales", "osteoderms", "crevices"),
}
# A height of 0.5 is the mean hide. One unit of height is this many millimetres
# of displacement, so (height - 0.5) * _LEATHER_RELIEF_MM is the offset in mm.
_LEATHER_RELIEF_MM = 1.0
_LEATHER_KEYS = ("span_mm", "pebble_mm", "pore_mm", "grain", "pebbles", "creases", "relief_mm")
_REPTILE_KEYS = (
    "span_mm",
    "scale_mm",
    "aspect",
    "overlap",
    "osteoderms",
    "crevice_color",
    "relief_mm",
    "scales_u",
    "scales_v",
)
_PHYSICAL_PRESETS = frozenset({"pebbled_leather", "reptile_scales"})


def generate_surface(
    output_dir: str,
    *,
    preset: str,
    resolution: int = 512,
    seed: int = 0,
    **options: Any,
) -> dict[str, Any]:
    """Write one tileable layered PBR surface and return a usable material spec.

    Parameters
    ----------
    output_dir:
        Directory to create. Maps are ``base_color.png``, ``metallic.png``,
        ``roughness.png``, ``normal.png``, ``height.png``, and ``ao.png``.
    preset:
        ``chipped_enamel``, ``brushed_metal``, ``wood``, ``stone``, ``woven``,
        ``pebbled_leather``, or ``reptile_scales``.
    resolution:
        Square image size, an integer from 16 to 4096. Opposite edges are the
        same sample. Default 512.
    seed:
        Non-negative integer. The same seed repeats the same pixels.
    options:
        ``depth`` 8 or 16 (default 8).
        ``pack`` ``None``, ``orm`` (R=AO, G=roughness, B=metallic), or ``mrao``
        (R=metallic, G=roughness, B=AO). The packed PNG is extra; the separate
        maps are always written.
        ``normal_strength`` non-negative finite height-to-normal scale. ``None`` uses
        the preset default. Pebbled leather sets that default from the resolved
        tile, ``(resolution - 1) * relief_mm / (2 * span_mm)``, so the two-texel
        step in ``_height_to_normal`` is a millimetre slope. An explicit value
        is kept unchanged. Occlusion radii stay 1, 2 and 4 texels.
        ``scale`` feature frequency in ``(0, 8]`` (default 1).
        ``wear`` in ``[0, 1]`` (default 0). Increases chip count, varnish loss,
        crack depth, and roughness.
        ``color`` linear RGB albedo in 0..1. Enamel coat, metal tint, wood, or
        stone, depending on the preset.
        ``metal`` linear RGB of exposed metal. ``chipped_enamel`` only.
        ``chip`` exposed-metal amount in 0..1. ``chipped_enamel`` only.
        Default 0.22.
        ``direction`` ``u`` or ``v``, the axis the brush strokes run along.
        ``brushed_metal`` only. Default ``u`` (horizontal strokes).
        ``rings`` integer growth-ring count, 1..256. ``wood`` only.
        ``grains`` integer Worley cells on a side, 1..256. ``stone`` only.
        ``weave`` plain, twill or satin; ``color`` dyes the vertical warp,
        ``weft_color`` the horizontal weft. ``threads`` is the exact count
        along each edge. Omit it to choose a count from ``scale``.
        ``span_mm`` is the physical width of one leather tile (default 40).
        ``pebble_mm`` and ``pore_mm`` are millimetres at ``scale`` 1 (defaults
        5 and 0.9). ``scale`` packs more pebbles and creases into that same
        span. ``grain`` ``u`` or ``v`` is the flex-crease direction. Height is
        centred on 0.5; one height unit is one millimetre of displacement.
        Pebbled leather puts that scale on ``pbr["height_scale"]`` in metres
        (``relief_mm / 1000``). Other presets omit it, so their height maps keep
        the stock object-space displacement scale of 0.01.

    Returns
    -------
    dict
        ``pbr`` can be passed as keyword arguments to ``create_pbr_material``.
        Image slots are absolute paths. Scalar fallbacks are means of the
        linear maps. ``files`` maps each role to its PNG. ``packed`` is ``None``
        unless ``pack`` is set. ``stats`` are means over the written image,
        with base color still linear (before sRGB encoding).
    """
    if preset not in PRESETS:
        raise ValueError(f"preset must be one of {list(PRESETS)}, got {preset!r}")
    _reject_unknown(preset, options)
    resolution = _require_int("resolution", resolution, 16, 4096)
    seed = _require_int("seed", seed, 0, None)
    depth = _require_int("depth", options.get("depth", 8), 8, 16)
    if depth not in (8, 16):
        raise ValueError(f"depth must be 8 or 16, got {depth!r}")
    pack = options.get("pack", None)
    if pack is not None and pack not in PACKS:
        raise ValueError(f"pack must be one of {list(PACKS)} or None, got {pack!r}")
    scale = _require_unit_span("scale", options.get("scale", 1.0), upper=8.0)
    wear = _require_unit("wear", options.get("wear", 0.0))
    requested_strength = options.get("normal_strength", None)
    if requested_strength is None:
        strength = None if preset in _PHYSICAL_PRESETS else _NORMAL_STRENGTH[preset]
    elif isinstance(requested_strength, bool) or not isinstance(requested_strength, (int, float)):
        raise TypeError(f"normal_strength must be a non-negative number, got {requested_strength!r}")
    else:
        strength = float(requested_strength)
        if not np.isfinite(strength) or strength < 0.0:
            raise ValueError(f"normal_strength must be a non-negative finite number, got {requested_strength!r}")
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise TypeError("output_dir must be a non-empty path")
    period = resolution - 1
    color = _rgb3("color", options.get("color"), _DEFAULT_COLOR[preset])
    built, resolved = _build_preset(
        preset,
        period,
        seed,
        scale=scale,
        wear=wear,
        color=color,
        options=options,
    )
    if strength is None:
        strength = period * resolved["relief_mm"] / (2.0 * resolved["span_mm"])
    extra_keys = ("weave", "threads", "weft_color", *_LEATHER_KEYS, *_REPTILE_KEYS)
    for field in built.values():
        np.clip(field, 0, 1, out=field)
    return _write_surface(
        output_dir, built,
        tileable=True, depth=depth, pack=pack, strength=strength, preset=preset,
        seed=seed, layers=list(_LAYERS[preset]),
        options={
            "depth": depth, "pack": pack, "normal_strength": strength, "scale": scale, "wear": wear,
            "color": list(color), "metal": list(resolved["metal"]) if resolved["metal"] is not None else None,
            "chip": resolved["chip"], "direction": resolved["direction"],
            "rings": resolved["rings"], "grains": resolved["grains"],
            **{k: resolved[k] for k in extra_keys if k in resolved},
        },
    )


def _relief_options(height_scale, span_m=None):
    options = {}
    for key, value in (("height_scale", height_scale), ("span_m", span_m)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or value < 0:
            raise ValueError(f"Expected finite, nonnegative {key} in metres")
        options[key] = float(value)
    return options


def _atlas_neighbors(mapped, radius):
    """Exact bounded Euclidean nearest texel, ties by (row, column), without wrapping."""
    if not mapped.any():
        raise ValueError("Gutter mask has no mapped texels")
    h, w = mapped.shape
    x = np.arange(w, dtype=np.int32)
    left = np.maximum.accumulate(np.where(mapped, x, -2*w), axis=1)
    right = np.minimum.accumulate(np.where(mapped, x, 3*w)[:, ::-1], axis=1)[:, ::-1]
    column = np.where(x - left <= right - x, left, right)
    # A row's closest column is independent of the vertical distance. Only
    # examine rows in range, visiting the topmost first for deterministic ties.
    horizontal = (column - x) ** 2
    horizontal[~mapped.any(axis=1)] = radius**2 + 1
    distance = np.full(mapped.shape, radius**2 + 1, dtype=np.int32)
    owner = np.full(mapped.shape, -1, dtype=np.int32)
    source = column + w * np.arange(h, dtype=np.int32)[:, None]
    limit = min(radius, h - 1)
    for dy in range(-limit, limit + 1):
        dst = slice(max(0, -dy), min(h, h - dy))
        src = slice(max(0, dy), min(h, h + dy))
        candidate = horizontal[src] + dy**2
        closer = candidate < distance[dst]
        np.copyto(owner[dst], source[src], where=closer)
        np.minimum(distance[dst], candidate, out=distance[dst])
    return owner, distance


def _pad_atlas(fields, mapped, radius, strength):
    """Extend height before taking derivatives, then copy complete material samples."""
    owner, distance = _atlas_neighbors(mapped, max(radius, 4))
    # AO reads a four-pixel disk, even when the requested gutter is narrower.
    height = fields["height"].copy()
    border = (~mapped) & (distance <= 16)
    height[border] = height.ravel()[owner[border]]
    fields["normal"], fields["ao"] = _clamped_relief(height, strength)
    gutter = (~mapped) & (distance <= radius**2)
    origins = owner[gutter]
    for field in fields.values():
        field[gutter] = field.reshape((-1, *field.shape[2:]))[origins]
    return {"radius_px": radius, "mapped_texels": int(mapped.sum()), "padded_texels": len(origins)}


def compose_surface(output_dir, *, layers, resolution=512, tileable=False, depth=8, pack=None,
                    normal_strength=None, height_scale=None, span_m=None, gutter=None):
    """Composite authored and provider maps in linear space, bottom to top.

    A layer overrides only supplied channels. Roughness is mixed in GGX
    alpha space. Derive normal and cavity maps once from the final relief
    so that the boundary of a raised overlay contributes to both maps.
    With physical relief, both the full height range and the distance
    between the first and last sample of a row are in metres.
    """
    resolution = _require_int("resolution", resolution, 16, 4096)
    if not 1 <= len(layers) <= 16 or depth not in (8, 16) or pack not in (None, *PACKS):
        raise ValueError("Expected 1–16 layers, 8/16-bit depth and optional orm or mrao packing")
    relief = _relief_options(height_scale, span_m)
    if relief:
        if height_scale is None or not span_m or normal_strength is not None:
            raise ValueError("Use height_scale and positive span_m together instead of normal_strength")
        if "height" not in layers[0]:
            raise ValueError("Physical relief requires a base layer height (0.5 is neutral)")
        # The central difference in _height_to_normal spans two sample intervals.
        normal_strength = (resolution - 1) * height_scale / (2 * span_m)
    elif normal_strength is None:
        normal_strength = 5.0
    if isinstance(normal_strength, bool) or not isinstance(normal_strength, (int, float)):
        raise TypeError(f"normal_strength must be a non-negative number, got {normal_strength!r}")
    if not np.isfinite(normal_strength) or normal_strength < 0:
        raise ValueError("normal_strength must be nonnegative and finite")
    if not output_dir.strip() or os.path.lexists(output_dir):
        raise ValueError("output_dir must be a new directory")
    n = resolution - int(tileable)

    def source(role, value):
        if not isinstance(value, str):
            if role == "base_color":
                return np.asarray(_rgb3(role, value, (0, 0, 0)))
            return _require_unit(role, value)
        image = _read_png(value)
        if image.shape[:2] != (resolution, resolution):
            raise ValueError(f"{role}: expected {resolution} x {resolution} PNG")
        if role != "base_color":
            image = image[..., 0]
        if tileable and (not np.array_equal(image[0], image[-1]) or not np.array_equal(image[:, 0], image[:, -1])):
            raise ValueError(f"{role}: tileable PNG must repeat opposite edges")
        image = image[:n, :n]
        if role == "base_color":
            return np.where(image <= .04045, image / 12.92, ((image + .055) / 1.055) ** 2.4)
        return image

    fields = {"base_color": np.zeros((n, n, 3)), "metallic": np.zeros((n, n)),
              "roughness": np.full((n, n), .5 ** 2), "height": np.zeros((n, n))}
    for index, layer in enumerate(layers):
        if not index and ("base_color" not in layer or "mask" in layer):
            raise ValueError("First layer needs base_color and must not be masked")
        if not fields.keys() & layer.keys() or layer.keys() - fields.keys() - {"mask"}:
            raise ValueError("Supply base_color, metallic, roughness or height in each layer")
        mask = source("mask", layer.get("mask", 1))
        for role, dest in fields.items():
            if role not in layer:
                continue
            value = source(role, layer[role])
            if role == "roughness":
                value = value ** 2
            factor = mask[..., None] if role == "base_color" and np.ndim(mask) else mask
            dest += (value - dest) * factor
    fields["albedo"] = fields.pop("base_color")
    np.sqrt(fields["roughness"], out=fields["roughness"])
    if gutter is not None:
        if tileable or not isinstance(gutter["mask"], str):
            raise ValueError("Gutters require a non-tileable atlas and a PNG mask")
        radius = _require_int("radius_px", gutter["radius_px"], 1, 32)
        mapped = source("gutter", gutter["mask"]) >= .5
        relief["gutter"] = _pad_atlas(fields, mapped, radius, normal_strength)
    directory = os.path.abspath(output_dir)
    os.makedirs(os.path.dirname(directory), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(directory), prefix=".surface-") as temp:
        result = _write_surface(directory, fields, staging=temp, tileable=tileable, depth=depth, pack=pack,
                                strength=normal_strength, preset="composite", seed=None, layers=layers,
                                options={"depth": depth, "pack": pack, "normal_strength": normal_strength, **relief})
        os.rename(temp, directory)
    return result


def downsample_surface(output_dir, *, files, factor=2, tileable=False, depth=8, pack=None, height_scale=None):
    """Area filter an existing six-map finish; retain chip placement across detail tiers."""
    if factor not in (2, 4, 8) or depth not in (8, 16) or pack not in (None, *PACKS):
        raise ValueError("Expected factor 2, 4 or 8; 8/16-bit depth and optional orm or mrao packing")
    relief = _relief_options(height_scale)
    if not output_dir.strip() or os.path.lexists(output_dir):
        raise ValueError("output_dir must be a new directory")
    fields = {}
    size = None
    for role in MAPS:
        image = _read_png(files[role])
        if size is None:
            size = len(image)
        if image.shape[:2] != (size, size) or size % factor or not 16*factor <= size <= 4096:
            raise ValueError(f"{role}: use matching square PNGs, <=4096 and divisible into >=16px maps")
        if tileable and (not np.array_equal(image[0], image[-1]) or not np.array_equal(image[:, 0], image[:, -1])):
            raise ValueError(f"{role}: tileable PNG must repeat opposite edges")
        if role in ("base_color", "normal") and image.shape[-1] != 3:
            raise ValueError(f"{role}: expected RGB")
        if role == "base_color":
            image = np.where(image <= .04045, image / 12.92, ((image + .055) / 1.055) ** 2.4)
        elif role == "normal":
            image = 2*image - 1
            lengths = np.linalg.norm(image, axis=-1, keepdims=True)
            if np.any(lengths < .1):
                raise ValueError("Normal map contains near-zero vectors")
            image /= lengths
        else:
            image = image[..., :1]
            if role == "roughness":
                image = image**2
        n = size // factor
        reduced = image.reshape(n, factor, n, factor, -1).mean(axis=(1, 3))
        if tileable:
            # Match opposite edge samples without discarding their contribution.
            reduced[[0, -1]] = (reduced[0] + reduced[-1]) * .5
            reduced[:, [0, -1]] = ((reduced[:, 0] + reduced[:, -1]) * .5)[:, None]
        fields[role] = reduced if reduced.shape[-1] == 3 else reduced[:, :, 0]

    fields["albedo"] = fields.pop("base_color")
    length = np.linalg.norm(fields["normal"], axis=-1)
    # A shorter averaged normal means unresolved angular variation. Use
    # its variance as a roughness approximation rather than sharpening the
    # highlight as detail disappears. Opposing normals fall back to flat.
    fields["roughness"] = np.sqrt(np.clip(fields["roughness"] + 1 - length**2, 0, 1))
    normal = fields["normal"] / np.maximum(length[..., None], 1e-8)
    normal[length < 1e-8] = (0, 0, 1)
    fields["normal"] = normal * .5 + .5
    directory = os.path.abspath(output_dir)
    os.makedirs(os.path.dirname(directory), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(directory), prefix=".surface-") as temp:
        result = _write_surface(directory, fields, staging=temp, tileable=tileable, depth=depth, pack=pack,
                                strength=None, preset="downsampled", seed=None, layers=[],
                                options={"factor": factor, "depth": depth, "pack": pack, **relief})
        os.rename(temp, directory)
    return result


def _clamped_relief(height, strength):
    # A raised edge must not cast a shadow across the map.
    padded = np.pad(height, 4, mode="edge")
    return _height_to_normal(padded, strength)[4:-4, 4:-4], _ao_from_height(padded)[4:-4, 4:-4]


def _write_surface(output_dir, fields, *, tileable, depth, pack, strength, preset, seed, layers, options, staging=None):
    if "normal" in fields:
        normal, ao = fields["normal"], fields["ao"]
    elif tileable:
        ao = _seal(_ao_from_height(fields["height"]))
        fields = {name: _seal(field) for name, field in fields.items()}
        normal = _height_to_normal(fields["height"], strength)
    else:
        normal, ao = _clamped_relief(fields["height"], strength)
    albedo, metallic, roughness, height = (fields[k] for k in ("albedo", "metallic", "roughness", "height"))
    resolution = len(height)
    directory = os.path.abspath(output_dir)
    staging = staging or directory
    os.makedirs(staging, exist_ok=True)
    files = {name: os.path.join(directory, f"{name}.png") for name in MAPS}
    scalars = {"metallic": metallic, "roughness": roughness, "height": height, "ao": ao}
    quantized: dict[str, np.ndarray] = {}

    def _write_srgb():
        _write_png(os.path.join(staging, "base_color.png"), _linear_to_srgb(albedo), depth=depth)

    def _write_normal():
        _write_png(os.path.join(staging, "normal.png"), normal, depth=depth)

    def _write_scalar(role: str, plane: np.ndarray) -> None:
        q = _quantize_samples(plane, depth=depth)
        if pack is not None and role in _PACK_CHANNELS[pack].values():
            quantized[role] = q
        _write_png_quantized(os.path.join(staging, f"{role}.png"), np.repeat(q[:, :, None], 3, axis=2), depth=depth)

    if resolution >= 1024:
        workers = min(4, os.cpu_count() or 1)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_write_srgb), pool.submit(_write_normal)]
            futs.extend(pool.submit(_write_scalar, name, plane) for name, plane in scalars.items())
            for fut in futs:
                fut.result()
    else:
        _write_srgb()
        _write_normal()
        for name, plane in scalars.items():
            _write_scalar(name, plane)

    packed = None
    if pack is not None:
        channels = _PACK_CHANNELS[pack]
        stacked = np.stack([quantized[channels[key]] for key in ("R", "G", "B")], axis=-1)
        packed_path = os.path.join(directory, f"{pack}.png")
        _write_png_quantized(os.path.join(staging, f"{pack}.png"), stacked, depth=depth)
        packed = {"preset": pack, "path": packed_path, "channels": dict(channels)}

    stats = {
        "base_color_mean": _mean_channels(albedo),
        "metallic_mean": float(np.mean(metallic)),
        "roughness_mean": float(np.mean(roughness)),
        "height_mean": float(np.mean(height)),
        "height_std": float(np.std(height)),
        "ao_mean": float(np.mean(ao)),
        "metallic_low": float(np.mean(metallic < 0.2)),
        "metallic_high": float(np.mean(metallic > 0.8)),
    }
    mean_color = stats["base_color_mean"]
    pbr = {
        "base_color": [mean_color[0], mean_color[1], mean_color[2], 1.0],
        "metallic": stats["metallic_mean"],
        "roughness": stats["roughness_mean"],
        "normal_convention": "OPENGL",
        "base_color_image": files["base_color"],
        "metallic_image": files["metallic"],
        "roughness_image": files["roughness"],
        "normal_image": files["normal"],
        "ao_image": files["ao"],
        "height_image": files["height"],
    }
    if preset in _PHYSICAL_PRESETS:
        # The full 0..1 range spans relief_mm around midlevel 0.5.
        pbr["height_scale"] = float(options["relief_mm"]) / 1000.0
    elif "height_scale" in options:
        pbr["height_scale"] = options["height_scale"]
    return {
        "surface_version": 1,
        "preset": preset,
        "resolution": resolution,
        "seed": seed,
        "tileable": tileable,
        "normal_convention": "OPENGL",
        "depth": depth,
        "period": resolution - 1 if tileable else None,
        "layers": layers,
        "colorspace": dict(_COLORSPACE),
        "files": files,
        "pbr": pbr,
        "packed": packed,
        "stats": stats,
        "options": options,
    }


def _build_preset(
    preset: str,
    period: int,
    seed: int,
    *,
    scale: float,
    wear: float,
    color: tuple[float, float, float],
    options: dict[str, Any],
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    if preset == "chipped_enamel":
        return _chipped_enamel(period, seed, scale=scale, wear=wear, color=color, options=options)
    if preset == "brushed_metal":
        return _brushed_metal(period, seed, scale=scale, wear=wear, color=color, options=options)
    if preset == "wood":
        return _wood(period, seed, scale=scale, wear=wear, color=color, options=options)
    if preset == "woven":
        return _woven(period, seed, scale=scale, wear=wear, color=color, options=options)
    if preset == "pebbled_leather":
        return _pebbled_leather(period, seed, scale=scale, wear=wear, color=color, options=options)
    if preset == "reptile_scales":
        return _reptile_scales(period, seed, scale=scale, wear=wear, color=color, options=options)
    return _stone(period, seed, scale=scale, wear=wear, color=color, options=options)


def _reptile_scales(period, seed, *, scale, wear, color, options):
    """Directional imbricated reptile scales with optional dermal osteoderms."""
    span = _require_mm("span_mm", options.get("span_mm", 80.0), high=500.0)
    scale_mm = _require_mm("scale_mm", options.get("scale_mm", 6.0), high=span)
    aspect_val = options.get("aspect", 1.35)
    if isinstance(aspect_val, bool) or not isinstance(aspect_val, (int, float)):
        raise TypeError(f"aspect must be a number in [0.5, 3.0], got {aspect_val!r}")
    aspect = float(aspect_val)
    if not np.isfinite(aspect) or not 0.5 <= aspect <= 3.0:
        raise ValueError(f"aspect must be in [0.5, 3.0], got {aspect}")
    overlap = _require_unit("overlap", options.get("overlap", 0.45))
    direction = options.get("direction", "u")
    if direction not in ("u", "v"):
        raise ValueError(f"direction must be 'u' or 'v', got {direction!r}")
    osteoderms = _require_unit("osteoderms", options.get("osteoderms", 0.15))
    relief_mm = _require_mm("relief_mm", options.get("relief_mm", 1.5), high=10.0)
    default_crevice = tuple(round(c * 0.35, 6) for c in color)
    crevice_color = _rgb3("crevice_color", options.get("crevice_color"), default_crevice)

    max_cells = max(2, period // 3)
    max_even = max(2, (max_cells // 2) * 2)
    raw_across = span * scale / scale_mm
    raw_along = span * scale / (scale_mm * aspect)
    cells_across = max(2, min(max_even, max(1, int(round(raw_across / 2.0))) * 2))
    cells_along = max(2, min(max_cells, int(round(raw_along))))
    if direction == "u":
        cells_x, cells_y = cells_along, cells_across
        stagger_axis = "x"
    else:
        cells_x, cells_y = cells_across, cells_along
        stagger_axis = "y"

    f32 = np.float32
    sc_cells = None
    if osteoderms > 0.0:
        sc_y = max(2, cells_y // 3)
        sc_x = max(2, cells_x // 3)
        sc_rolls = np.random.default_rng(seed + 59).random((sc_y, sc_x)).astype(np.float32)
        sc_active = (sc_rolls < f32(osteoderms)).astype(np.float32)
        if not np.any(sc_active):
            sc_active.ravel()[int(np.argmin(sc_rolls))] = f32(1.0)
        sc_cells = (sc_y, sc_x, sc_active)

    micro_freq = _cap_freq(period, max(4, int(round(span * scale / 1.2))))
    macro_freq = _cap_freq(period, max(2, int(round(span * scale / 24.0))))

    rng = np.random.default_rng(seed + 43)
    cell_h = (rng.random((cells_y, cells_x)).astype(np.float32) - f32(0.5)) * f32(0.08)
    cell_tint = f32(0.88) + f32(0.24) * rng.random((cells_y, cells_x)).astype(np.float32)

    albedo = np.empty((period, period, 3), dtype=np.float32)
    metallic = np.zeros((period, period), dtype=np.float32)
    roughness = np.empty((period, period), dtype=np.float32)
    height = np.empty((period, period), dtype=np.float32)

    col_arr = np.array(color, dtype=np.float32)
    crev_arr = np.array(crevice_color, dtype=np.float32)
    w_f = f32(wear)
    ost_gain = f32(0.18 + 0.24 * osteoderms)
    inv_a = f32(1.0 / 0.58)
    inv_b = f32(1.0 / 0.55)
    shift_ov = f32(0.24 * overlap)
    k_dome = f32(1.0 - 0.35 * overlap)
    k_shingle = f32(0.48 * overlap)
    is_u = direction == "u"

    # Evaluate Worley, noise, and shading strip-by-strip so intermediates stay L3-resident at 4K.
    chunk = 256
    strips = [(r0, min(period, r0 + chunk)) for r0 in range(0, period, chunk)]

    def _eval_strip(rs: tuple[int, int]) -> None:
        r0, r1 = rs
        f1_s, f2_s, cy_s, cx_s, wdy_s, wdx_s = _worley_aniso(
            period, cells_y, cells_x, seed + 11, stagger_axis=stagger_axis, jitter_amp=0.20, row_slice=rs
        )
        mi_s = _value_noise(period, micro_freq, micro_freq, seed + 31, row_slice=rs)
        ma_s = _value_noise(period, macro_freq, macro_freq, seed + 37, row_slice=rs)

        d_along = -wdx_s if is_u else wdy_s
        d_across = -wdy_s if is_u else -wdx_s

        crevice = _smoothstep(0.17, 0.025, f2_s - f1_s)
        d_shifted = d_along - shift_ov
        r2 = np.square(d_shifted * inv_a)
        r2 += np.square(d_across * inv_b)
        dome = np.clip(f32(1.0) - r2, f32(0.0), f32(1.0))
        dome = f32(0.7) * np.sqrt(dome) + f32(0.3) * dome
        shingle = np.clip(f32(0.5) + f32(1.15) * d_along, f32(0.0), f32(1.0))
        scale_body = (dome * k_dome + k_shingle * shingle * (f32(0.35) + f32(0.65) * dome)) * (
            f32(1.0) - f32(0.90) * crevice
        )

        if sc_cells is not None:
            sc_y, sc_x, sc_active = sc_cells
            _sf1, _sf2, scy_s, scx_s, sdy_s, sdx_s = _worley_aniso(
                period, sc_y, sc_x, seed + 53, jitter_amp=0.30, compute_second=False, row_slice=rs
            )
            active_grid = sc_active[scy_s, scx_s]
            sc_along = -sdx_s if is_u else sdy_s
            sc_across = -sdy_s if is_u else -sdx_s
            sc_r2 = np.square(sc_along * f32(1.0 / 0.42))
            sc_r2 += np.square(sc_across * f32(1.0 / 0.36))
            sc_base = np.clip(f32(1.0) - sc_r2, f32(0.0), f32(1.0))
            sc_dome = f32(0.5) * np.sqrt(sc_base) + f32(0.5) * sc_base
            sc_keel = (f32(1.0) / (f32(1.0) + np.square(sc_across * f32(1.0 / 0.11)))) * sc_dome
            scute_mask = active_grid * sc_dome
            scute_boost = ost_gain * active_grid * (f32(0.75) * sc_dome + f32(0.25) * sc_keel)
        else:
            scute_mask = f32(0.0)
            scute_boost = f32(0.0)

        h_strip = (
            f32(0.16)
            + f32(0.56) * scale_body
            + cell_h[cy_s, cx_s] * (f32(1.0) - crevice)
            + scute_boost
            + f32(0.04) * (mi_s - f32(0.5))
            + f32(0.03) * (ma_s - f32(0.5))
        )
        np.clip(h_strip, f32(0.02), f32(0.98), out=height[r0:r1])

        crevice_mix = np.clip(crevice * (f32(1.0) - f32(0.7) * scute_mask), f32(0.0), f32(1.0))
        crown = np.clip(scale_body + scute_mask, f32(0.0), f32(1.0)) * (f32(1.0) - crevice_mix)
        burnish = crown * w_f

        scale_shade = cell_tint[cy_s, cx_s] * (f32(0.92) + f32(0.14) * ma_s + f32(0.06) * (mi_s - f32(0.5)))
        crev_shade = f32(0.90) + f32(0.18) * mi_s
        inv_crev = f32(1.0) - crevice_mix
        gain = f32(1.0) + f32(0.10) * scute_mask - f32(0.08) * burnish
        w_scale = scale_shade * inv_crev * gain
        w_crev = crev_shade * crevice_mix * gain
        alb_s = albedo[r0:r1]
        for ch in range(3):
            alb_s[..., ch] = w_scale * col_arr[ch] + w_crev * crev_arr[ch]
        np.clip(alb_s, f32(0.0), f32(1.0), out=alb_s)

        r_strip = (
            f32(0.48)
            + f32(0.34) * crevice_mix
            - f32(0.08) * scute_mask
            - f32(0.20) * burnish
            + f32(0.05) * w_f * crevice_mix
            + f32(0.04) * (mi_s - f32(0.5))
        )
        np.clip(r_strip, f32(0.15), f32(0.96), out=roughness[r0:r1])

    if period >= 1024 and len(strips) > 1:
        workers = min(4, os.cpu_count() or 1)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for fut in [pool.submit(_eval_strip, rs) for rs in strips]:
                fut.result()
    else:
        for rs in strips:
            _eval_strip(rs)

    surface = {
        "albedo": albedo,
        "metallic": metallic,
        "roughness": roughness,
        "height": height,
    }
    return surface, {
        "metal": None,
        "chip": None,
        "direction": direction,
        "rings": None,
        "grains": None,
        "span_mm": span,
        "scale_mm": scale_mm,
        "aspect": aspect,
        "overlap": overlap,
        "osteoderms": osteoderms,
        "crevice_color": list(crevice_color),
        "relief_mm": relief_mm,
        "scales_u": cells_x,
        "scales_v": cells_y,
    }


def _pebbled_leather(period, seed, *, scale, wear, color, options):
    """One follicle dimple per pebble, flex creases, and burnish on the crowns.

    Features are sized in millimetres on ``span_mm``. ``scale`` changes how
    many of them fit, not the tile width. ``grain`` ``u`` runs creases along
    X; ``v`` runs them along Y. Wear polishes high crowns and leaves the hide
    in place.
    """
    span = _require_mm("span_mm", options.get("span_mm", 40.0), high=500.0)
    pebble = _require_mm("pebble_mm", options.get("pebble_mm", 5.0), high=span)
    cells = int(round(span * scale / pebble))
    if cells < 2:
        raise ValueError(
            f"pebble_mm {pebble:g} is too coarse for a {span:g} mm tile at scale {scale:g}"
        )
    spacing = span / cells
    pore = _require_mm("pore_mm", options.get("pore_mm", 0.9), high=spacing * 0.45)
    grain = options.get("grain", "u")
    if grain not in ("u", "v"):
        raise ValueError(f"grain must be 'u' or 'v', got {grain!r}")
    creases = max(1, int(round(span * scale / 13.0)))
    _require_feature_texels(period, cells, "pebbles")
    _require_feature_texels(period, creases, "creases")

    f1, f2, _cy, _cx = _worley(period, cells, seed + 11)
    boundary = _smoothstep(0.18, 0.035, f2 - f1)
    crown = _smoothstep(0.58, 0.06, f1) * (1.0 - 0.75 * boundary)
    pore_mask = _smoothstep(pore, pore * 0.28, f1 * spacing)
    micro = _value_noise(period, _mm_frequency(span, 0.8), _mm_frequency(span, 0.8), seed + 17)
    along = _mm_frequency(span, 28.0)
    across = _mm_frequency(span, 11.0)
    if grain == "u":
        warp = _value_noise(period, across, along, seed + 5) - 0.5
        phase = creases * _period_coord(period)[:, None] + 0.42 * warp
    else:
        warp = _value_noise(period, along, across, seed + 5) - 0.5
        phase = creases * _period_coord(period)[None, :] + 0.42 * warp
    crease = _smoothstep(0.62, 0.92, 0.5 + 0.5 * np.cos(2.0 * np.pi * phase))
    patches = _mm_frequency(span, 18.0)
    wear_field = _value_noise(period, patches, patches, seed + 41)
    exposed = crown * (1.0 - 0.85 * crease) * (1.0 - pore_mask)
    burnish = _smoothstep(0.62 - 0.38 * wear, 0.88 - 0.25 * wear, exposed * (0.55 + 0.45 * wear_field)) * wear

    disp_mm = (
        0.26 * crown
        - 0.18 * pore_mask
        - 0.16 * crease
        - 0.06 * boundary
        + 0.025 * (micro - 0.5)
    )
    height = 0.5 + disp_mm / _LEATHER_RELIEF_MM
    shade = 0.96 + 0.08 * (micro - 0.5)
    shade = shade * (1.0 - 0.30 * pore_mask) * (1.0 - 0.14 * crease) * (1.0 - 0.05 * boundary)
    albedo = np.array(color, dtype=np.float64) * shade[..., None] * (1.0 - 0.14 * burnish[..., None])
    roughness = np.clip(
        0.58 + 0.16 * pore_mask + 0.12 * crease + 0.06 * boundary - 0.32 * burnish + 0.03 * (micro - 0.5),
        0.12,
        0.92,
    )
    surface = {
        "albedo": albedo,
        "metallic": np.zeros((period, period), dtype=np.float64),
        "roughness": roughness,
        "height": height,
    }
    return surface, {
        "metal": None, "chip": None, "direction": None, "rings": None, "grains": None,
        "span_mm": span, "pebble_mm": pebble, "pore_mm": pore, "grain": grain,
        "pebbles": cells, "creases": creases, "relief_mm": _LEATHER_RELIEF_MM,
    }


def _mm_frequency(span_mm: float, wavelength_mm: float) -> int:
    return max(1, int(round(span_mm / wavelength_mm)))


def _period_coord(period: int) -> np.ndarray:
    return np.arange(period, dtype=np.float64) / np.float64(period)


def _require_feature_texels(period: int, count: int, kind: str) -> None:
    if count > period / 3.0:
        need = count * 3 + 1
        raise ValueError(
            f"resolution {period + 1} is too coarse for {count} {kind}; use at least {need} px"
        )


def _require_mm(name: str, value: Any, *, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number of millimetres, got {value!r}")
    number = float(value)
    if not 0.0 < number <= high:
        raise ValueError(f"{name} must be in (0, {high:g}] millimetres, got {number}")
    return number


def _woven(period, seed, *, scale, wear, color, options):
    """Intersect two yarn systems with smoothly changing over/under heights."""
    weave = options.get("weave", "plain")
    # Repeat, warp float length and offset between successive picks.
    drafts = {"plain": (2, 1, 1), "twill": (4, 2, 1), "satin": (5, 4, 2)}
    if weave not in drafts:
        raise ValueError("weave must be plain, twill or satin")
    repeat, length, step = drafts[weave]
    if "threads" in options:
        if "scale" in options:
            raise ValueError("Use threads or scale, not both")
        count = _require_int("threads", options["threads"], repeat, period // 3)
        if count % repeat:
            raise ValueError(f"{weave} threads must be a multiple of {repeat} for seamless tiling")
    else:
        count = repeat * max(1, min(round(32 * scale / repeat), period // (6 * repeat)))
    weft = _rgb3("weft_color", options.get("weft_color"), (.58, .49, .32))
    axis = np.arange(period) * (count / period)
    cell = np.floor(axis).astype(int)
    blend = _fade(axis - cell)
    nearest = np.floor(axis + .5).astype(int)
    crown = np.sqrt(np.maximum(0, 1 - (2 * (axis - nearest))**2))

    def above(i, j):
        return ((i - step * j) % repeat < length).astype(float)

    def lift(i, j):
        return above(i, j) * (1 - blend) + above(i, j + 1) * blend

    warp_z = .32 * crown + .22 * lift(nearest[:, None], cell).T
    cross_z = .32 * crown[:, None] + .22 * (1 - (
        above(cell, nearest[:, None]) * (1 - blend) + above(cell + 1, nearest[:, None]) * blend))
    warp = _smoothstep(-.045, .045, warp_z - cross_z)
    grain = _aniso_fbm(period, count, count*5, seed, 3, .5) * warp
    grain += _aniso_fbm(period, count*5, count, seed+7, 3, .5) * (1 - warp)
    dye = np.array(weft) + (np.array(color) - weft) * warp[..., None]
    relief = np.maximum(warp_z, cross_z)
    faded = wear * _smoothstep(.28, .54, relief)
    surface = {
        "height": .16 + relief + .06 * (grain - .5) - .08 * faded,
        "albedo": dye * (.84 + .26 * grain[..., None]) + .09 * faded[..., None],
        "metallic": np.zeros_like(warp),
        "roughness": .84 - .25 * relief + .13 * (grain - .5) + .13 * faded,
    }
    return surface, {"weave": weave, "threads": count, "weft_color": list(weft),
                     "metal": None, "chip": None, "direction": None, "rings": None, "grains": None}


def _chipped_enamel(
    period: int,
    seed: int,
    *,
    scale: float,
    wear: float,
    color: tuple[float, float, float],
    options: dict[str, Any],
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Enamel coat over recessed metal. Chips are damage-field islands inside Worley flakes."""
    chip = _require_unit("chip", options.get("chip", 0.22))
    metal = _rgb3("metal", options.get("metal"), (0.54, 0.55, 0.57))
    cells = _feature_count(period, int(round(7 * scale)), minimum=3, divisor=3)
    _, _, cy, cx = _worley(period, cells, seed + 11)
    rolls = np.random.default_rng(seed + 23).random((cells, cells))
    damage = _fbm(period, _feature_count(period, int(round(3 * scale)), minimum=2, divisor=2), seed + 5, 4, 0.55)
    exposure = 0.05 + chip * 0.72 + wear * 0.16
    local = exposure * (0.25 + 0.75 * damage)
    metal_mask = _smoothstep(-0.015, 0.04, local - rolls[cy, cx])
    soft = _box_blur(metal_mask, 1)
    enamel = 1.0 - metal_mask

    scratch = _aniso_fbm(period, 3, _feature_count(period, int(round(18 * scale)), minimum=4, divisor=2), seed + 31, 3, 0.5)
    grain = _fbm(period, _feature_count(period, int(round(10 * scale)), minimum=3, divisor=2), seed + 37, 3, 0.55)
    metal_height = np.clip(0.28 + 0.06 * scratch, 0.0, 1.0)
    enamel_height = np.clip(metal_height + 0.26 + 0.035 * (grain - 0.5), 0.0, 1.0)
    metal_rough = np.clip(0.15 + 0.16 * (1.0 - scratch) + 0.05 * wear, 0.0, 1.0)
    enamel_rough = np.clip(0.38 + 0.10 * grain + 0.06 * wear, 0.0, 1.0)

    metal_albedo = np.array(metal, dtype=np.float64) * (0.90 + 0.10 * scratch)[..., None]
    enamel_albedo = np.array(color, dtype=np.float64) * (0.94 + 0.06 * grain)[..., None]
    bottom = {
        "albedo": metal_albedo,
        "metallic": np.ones((period, period), dtype=np.float64),
        "roughness": metal_rough,
        "height": metal_height,
    }
    top = {
        "albedo": enamel_albedo,
        "metallic": np.zeros((period, period), dtype=np.float64),
        "roughness": enamel_rough,
        "height": enamel_height,
    }
    composed = _over(bottom, top, enamel)
    composed["height"] = metal_height * soft + enamel_height * (1.0 - soft)
    edge = 4.0 * soft * (1.0 - soft)
    composed["roughness"] = np.clip(composed["roughness"] + 0.16 * edge, 0.0, 1.0)
    return composed, {"metal": metal, "chip": chip, "direction": None, "rings": None, "grains": None}


def _brushed_metal(
    period: int,
    seed: int,
    *,
    scale: float,
    wear: float,
    color: tuple[float, float, float],
    options: dict[str, Any],
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Anisotropic grooves. ``u`` strokes run horizontally; ``v`` strokes run vertically."""
    direction = options.get("direction", "u")
    if direction not in ("u", "v"):
        raise ValueError(f"direction must be 'u' or 'v', got {direction!r}")
    lines = _feature_count(period, int(round(48 * scale)), minimum=4, divisor=4)
    axis = np.linspace(0.0, float(lines), period, endpoint=False)
    warp_seed = seed + 19
    along_freq = _feature_count(period, 4, minimum=2, divisor=2)
    micro_freq = _feature_count(period, lines * 2, minimum=4, divisor=2)
    if direction == "u":
        across = axis[:, None]
        warp = _aniso_fbm(period, 2, along_freq, warp_seed, 3, 0.55) - 0.5
        micro = _aniso_fbm(period, 2, micro_freq, seed + 29, 2, 0.5)
    else:
        across = axis[None, :]
        warp = _aniso_fbm(period, along_freq, 2, warp_seed, 3, 0.55) - 0.5
        micro = _aniso_fbm(period, micro_freq, 2, seed + 29, 2, 0.5)
    groove = np.sin(2.0 * np.pi * (across + warp * 0.45))
    height = np.clip(0.50 + 0.12 * groove + 0.03 * (micro - 0.5), 0.0, 1.0)
    shade = 0.94 + 0.06 * (0.5 + 0.5 * groove)
    albedo = np.array(color, dtype=np.float64) * shade[..., None]
    roughness = np.clip(0.30 + 0.12 * (0.5 - 0.5 * groove) + 0.14 * wear + 0.04 * np.abs(micro - 0.5), 0.12, 0.9)
    surface = {
        "albedo": albedo,
        "metallic": np.ones((period, period), dtype=np.float64),
        "roughness": roughness,
        "height": height,
    }
    return surface, {"metal": None, "chip": None, "direction": direction, "rings": None, "grains": None}


def _wood(
    period: int,
    seed: int,
    *,
    scale: float,
    wear: float,
    color: tuple[float, float, float],
    options: dict[str, Any],
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Growth rings plus pores, under a varnish coat that wear scuffs away."""
    rings = options.get("rings", None)
    if rings is None:
        rings = _feature_count(period, int(round(12 * scale)), minimum=3, divisor=3)
    else:
        rings = _require_int("rings", rings, 1, 256)
    warp = _fbm(period, _feature_count(period, int(round(3 * scale)), minimum=2, divisor=2), seed + 3, 4, 0.5) - 0.5
    warp2 = _fbm(period, _feature_count(period, int(round(6 * scale)), minimum=2, divisor=2), seed + 7, 3, 0.5) - 0.5
    v = np.linspace(0.0, float(rings), period, endpoint=False)[:, None]
    phase = v + warp * (0.55 * float(rings) / 8.0) + warp2 * 0.40
    ring = 0.5 + 0.5 * np.sin(2.0 * np.pi * phase)
    late = np.power(ring, 2.2)
    pore_cells = _feature_count(period, int(round(16 * scale)), minimum=4, divisor=2)
    pore_f1, _, _, _ = _worley(period, pore_cells, seed + 13)
    pores = _smoothstep(0.16, 0.04, pore_f1)
    base = np.array(color, dtype=np.float64)
    early = np.clip(base * 1.08, 0.0, 1.0)
    late_col = np.clip(base * np.array([0.52, 0.46, 0.38], dtype=np.float64), 0.0, 1.0)
    albedo = early * (1.0 - late)[..., None] + late_col * late[..., None]
    albedo = albedo * (1.0 - 0.30 * pores)[..., None]
    fiber_height = np.clip(0.46 + 0.16 * late + 0.05 * warp - 0.18 * pores, 0.0, 1.0)
    fiber_rough = np.clip(0.52 + 0.20 * pores + 0.08 * late + 0.10 * wear, 0.0, 1.0)
    fiber = {
        "albedo": albedo,
        "metallic": np.zeros((period, period), dtype=np.float64),
        "roughness": fiber_rough,
        "height": fiber_height,
    }
    keep_field = 0.65 * _fbm(period, _feature_count(period, 4, minimum=2, divisor=2), seed + 17, 3, 0.5) + 0.35 * fiber_height
    keep = _smoothstep(0.30 + 0.45 * wear, 0.62 + 0.45 * wear, keep_field)
    varnish = {
        "albedo": np.clip(albedo * np.array([0.95, 0.93, 0.88], dtype=np.float64), 0.0, 1.0),
        "metallic": np.zeros((period, period), dtype=np.float64),
        "roughness": np.full((period, period), 0.16 + 0.08 * wear, dtype=np.float64),
        "height": np.clip(fiber_height + 0.045, 0.0, 1.0),
    }
    return _over(fiber, varnish, keep), {"metal": None, "chip": None, "direction": None, "rings": int(rings), "grains": None}


def _stone(
    period: int,
    seed: int,
    *,
    scale: float,
    wear: float,
    color: tuple[float, float, float],
    options: dict[str, Any],
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Mineral grains with recessed cracks. Dielectric throughout."""
    grains = options.get("grains", None)
    if grains is None:
        grains = _feature_count(period, int(round(10 * scale)), minimum=4, divisor=4)
    else:
        grains = _require_int("grains", grains, 1, 256)
    f1, f2, cy, cx = _worley(period, grains, seed + 11)
    cracks = _smoothstep(0.09, 0.012, f2 - f1)
    pits = _smoothstep(0.11, 0.03, f1)
    macro = _fbm(period, _feature_count(period, int(round(3 * scale)), minimum=2, divisor=2), seed + 6, 4, 0.55)
    rng = np.random.default_rng(seed + 41)
    base = np.array(color, dtype=np.float64)
    shade = 0.62 + 0.42 * rng.random((grains, grains))
    warm = rng.random((grains, grains)) * 0.08 - 0.04
    palette = np.clip(base * shade[..., None] + warm[..., None] * np.array([1.0, 0.35, -0.25]), 0.02, 0.85)
    grain_h = rng.random((grains, grains))
    detail = _fbm(period, _feature_count(period, int(round(grains * 1.5)), minimum=4, divisor=2), seed + 9, 3, 0.5)
    albedo = palette[cy, cx] * (0.84 + 0.16 * detail)[..., None]
    albedo = albedo * (1.0 - (0.55 + 0.15 * wear) * cracks)[..., None]
    height = np.clip(
        0.52 + 0.20 * (grain_h[cy, cx] - 0.5) + 0.06 * (macro - 0.5) - (0.26 + 0.10 * wear) * cracks - 0.07 * pits,
        0.0,
        1.0,
    )
    roughness = np.clip(0.68 + 0.16 * cracks + 0.10 * wear + 0.06 * pits - 0.05 * grain_h[cy, cx], 0.4, 1.0)
    surface = {
        "albedo": albedo,
        "metallic": np.zeros((period, period), dtype=np.float64),
        "roughness": roughness,
        "height": height,
    }
    return surface, {"metal": None, "chip": None, "direction": None, "rings": None, "grains": int(grains)}


def _over(bottom: dict[str, np.ndarray], top: dict[str, np.ndarray], mask: np.ndarray) -> dict[str, np.ndarray]:
    """Composite ``top`` over ``bottom``. ``mask`` is top coverage, 1 where the coat is intact."""
    coverage = mask[..., None]
    return {
        "albedo": bottom["albedo"] * (1.0 - coverage) + top["albedo"] * coverage,
        "metallic": bottom["metallic"] * (1.0 - mask) + top["metallic"] * mask,
        "roughness": bottom["roughness"] * (1.0 - mask) + top["roughness"] * mask,
        "height": bottom["height"] * (1.0 - mask) + top["height"] * mask,
    }


def _feature_count(period: int, requested: int, *, minimum: int, divisor: int) -> int:
    cap = max(period // divisor, minimum)
    return max(minimum, min(int(requested), cap))


def _cap_freq(period: int, freq: int) -> int:
    return max(1, min(int(freq), max(period // 2, 1)))


def _fade(t: np.ndarray) -> np.ndarray:
    return t * t * (3.0 - 2.0 * t)


def _smoothstep(edge0: float, edge1: float, values: np.ndarray) -> np.ndarray:
    dtype = np.float32 if values.dtype == np.float32 else np.float64
    width = edge1 - edge0
    if abs(width) < 1e-12:
        return (values >= edge1).astype(dtype)
    t = np.subtract(values, dtype(edge0))
    t *= dtype(1.0 / width)
    np.clip(t, dtype(0.0), dtype(1.0), out=t)
    out = np.multiply(t, dtype(-2.0))
    out += dtype(3.0)
    out *= t
    out *= t
    return out


def _value_noise(
    period: int,
    freq_y: int,
    freq_x: int,
    seed: int,
    *,
    row_slice: tuple[int, int] | None = None,
) -> np.ndarray:
    """Tileable value noise. Frequencies are lattice cells across the period."""
    freq_y = max(int(freq_y), 1)
    freq_x = max(int(freq_x), 1)
    lattice = np.random.default_rng(seed).random((freq_y, freq_x)).astype(np.float32)
    r0, r1 = (0, period) if row_slice is None else row_slice
    y = np.arange(r0, r1, dtype=np.float64) * (float(freq_y) / float(period))
    x = np.linspace(0.0, float(freq_x), period, endpoint=False, dtype=np.float64)
    y_floor = np.floor(y)
    x_floor = np.floor(x)
    y0 = y_floor.astype(np.int32) % freq_y
    x0 = x_floor.astype(np.int32) % freq_x
    y1 = (y0 + 1) % freq_y
    x1 = (x0 + 1) % freq_x
    fy = _fade((y - y_floor).astype(np.float32))
    fx = _fade((x - x_floor).astype(np.float32))
    row_interp = lattice[:, x0] * (np.float32(1.0) - fx) + lattice[:, x1] * fx
    out = row_interp[y0] * (np.float32(1.0) - fy)[:, None]
    out += row_interp[y1] * fy[:, None]
    return out


def _fbm(period: int, freq: int, seed: int, octaves: int, persistence: float) -> np.ndarray:
    total = np.zeros((period, period), dtype=np.float32)
    weight = 0.0
    amplitude = 1.0
    frequency = _cap_freq(period, freq)
    for octave in range(octaves):
        total += np.float32(amplitude) * _value_noise(period, frequency, frequency, seed + octave * 101)
        weight += amplitude
        amplitude *= persistence
        frequency = _cap_freq(period, frequency * 2)
    total /= np.float32(weight)
    return total


def _aniso_fbm(
    period: int,
    freq_y: int,
    freq_x: int,
    seed: int,
    octaves: int,
    persistence: float,
) -> np.ndarray:
    total = np.zeros((period, period), dtype=np.float32)
    weight = 0.0
    amplitude = 1.0
    fy = max(int(freq_y), 1)
    fx = max(int(freq_x), 1)
    for octave in range(octaves):
        total += np.float32(amplitude) * _value_noise(
            period, _cap_freq(period, fy), _cap_freq(period, fx), seed + octave * 101
        )
        weight += amplitude
        amplitude *= persistence
        fy = _cap_freq(period, fy * 2)
        fx = _cap_freq(period, fx * 2)
    total /= np.float32(weight)
    return total


def _worley(period: int, cells: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Periodic Worley distances and the winning cell. ``cells`` is the grid on a side."""
    cells = max(int(cells), 1)
    jitter = np.random.default_rng(seed).random((cells, cells, 2)).astype(np.float32)
    jy_grid = np.ascontiguousarray(jitter[:, :, 0])
    jx_grid = np.ascontiguousarray(jitter[:, :, 1])
    y_f64 = np.linspace(0.0, float(cells), period, endpoint=False, dtype=np.float64)
    x_f64 = np.linspace(0.0, float(cells), period, endpoint=False, dtype=np.float64)
    y0 = np.floor(y_f64).astype(np.int32)
    x0 = np.floor(x_f64).astype(np.int32)
    y = y_f64.astype(np.float32)
    x = x_f64.astype(np.float32)
    nearest = np.empty((period, period), dtype=np.float32)
    second = np.empty((period, period), dtype=np.float32)
    cell_y = np.empty((period, period), dtype=np.int32)
    cell_x = np.empty((period, period), dtype=np.int32)
    cx_list = [(x0 + ox) % cells for ox in (-1, 0, 1)]
    bx_list = [(x0 + ox).astype(np.float32) - x for ox in (-1, 0, 1)]
    chunk = 128
    dy_buf = np.empty((min(chunk, period), period), dtype=np.float32)
    dx_buf = np.empty((min(chunk, period), period), dtype=np.float32)
    dist2 = np.empty((min(chunk, period), period), dtype=np.float32)
    closer = np.empty((min(chunk, period), period), dtype=bool)
    for row0 in range(0, period, chunk):
        row1 = min(period, row0 + chunk)
        h = row1 - row0
        n_c = nearest[row0:row1]
        s_c = second[row0:row1]
        cy_c = cell_y[row0:row1]
        cx_c = cell_x[row0:row1]
        n_c.fill(np.float32(np.inf))
        s_c.fill(np.float32(np.inf))
        dy_b = dy_buf[:h]
        dx_b = dx_buf[:h]
        d2 = dist2[:h]
        cl = closer[:h]
        y0_c = y0[row0:row1]
        y_c = y[row0:row1]
        for offset_y in (-1, 0, 1):
            cy_1d = (y0_c + offset_y) % cells
            base_y = (y0_c + offset_y).astype(np.float32) - y_c
            jy_rows = jy_grid[cy_1d]
            jx_rows = jx_grid[cy_1d]
            for cx_1d, base_x in zip(cx_list, bx_list):
                np.take(jy_rows, cx_1d, axis=1, out=dy_b)
                dy_b += base_y[:, None]
                np.square(dy_b, out=d2)
                np.take(jx_rows, cx_1d, axis=1, out=dx_b)
                dx_b += base_x[None, :]
                np.square(dx_b, out=dx_b)
                d2 += dx_b
                np.less(d2, n_c, out=cl)
                np.minimum(s_c, d2, out=s_c)
                np.copyto(s_c, n_c, where=cl)
                np.copyto(n_c, d2, where=cl)
                np.copyto(cy_c, cy_1d[:, None], where=cl)
                np.copyto(cx_c, cx_1d[None, :], where=cl)
        np.sqrt(n_c, out=n_c)
        np.sqrt(s_c, out=s_c)
    return nearest, second, cell_y, cell_x


def _worley_aniso(
    period: int,
    cells_y: int,
    cells_x: int,
    seed: int,
    *,
    stagger_axis: str | None = None,
    jitter_amp: float = 0.25,
    compute_second: bool = True,
    row_slice: tuple[int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray | None, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Anisotropic periodic Worley returning distances, winning cell, and signed offset."""
    cells_y = max(int(cells_y), 1)
    cells_x = max(int(cells_x), 1)
    raw = np.random.default_rng(seed).random((cells_y, cells_x, 2)).astype(np.float32)
    amp = np.float32(2.0 * jitter_amp)
    jy_grid = np.float32(0.5) + (raw[:, :, 0] - np.float32(0.5)) * amp
    jx_grid = np.float32(0.5) + (raw[:, :, 1] - np.float32(0.5)) * amp
    if stagger_axis == "x":
        row_shift = (np.arange(cells_y, dtype=np.int32) & 1).astype(np.float32) * np.float32(0.5)
        jx_grid = np.float32(0.25) + row_shift[:, None] + (raw[:, :, 1] - np.float32(0.5)) * amp
    elif stagger_axis == "y":
        col_shift = (np.arange(cells_x, dtype=np.int32) & 1).astype(np.float32) * np.float32(0.5)
        jy_grid = np.float32(0.25) + col_shift[None, :] + (raw[:, :, 0] - np.float32(0.5)) * amp
    jy_grid = np.ascontiguousarray(np.clip(jy_grid, np.float32(0.02), np.float32(0.98)))
    jx_grid = np.ascontiguousarray(np.clip(jx_grid, np.float32(0.02), np.float32(0.98)))

    r0, r1 = (0, period) if row_slice is None else row_slice
    n_rows = r1 - r0
    y_f64 = np.arange(r0, r1, dtype=np.float64) * (float(cells_y) / float(period))
    x_f64 = np.linspace(0.0, float(cells_x), period, endpoint=False, dtype=np.float64)
    y0 = np.floor(y_f64).astype(np.int32)
    x0 = np.floor(x_f64).astype(np.int32)
    y = y_f64.astype(np.float32)
    x = x_f64.astype(np.float32)

    nearest = np.empty((n_rows, period), dtype=np.float32)
    second = np.empty((n_rows, period), dtype=np.float32) if compute_second else None
    cell_y = np.empty((n_rows, period), dtype=np.int32)
    cell_x = np.empty((n_rows, period), dtype=np.int32)
    win_dy = np.empty((n_rows, period), dtype=np.float32)
    win_dx = np.empty((n_rows, period), dtype=np.float32)

    cx_list = [(x0 + ox) % cells_x for ox in (-1, 0, 1)]
    bx_list = [(x0 + ox).astype(np.float32) - x for ox in (-1, 0, 1)]
    chunk = 128
    dy_buf = np.empty((min(chunk, n_rows), period), dtype=np.float32)
    dx_buf = np.empty((min(chunk, n_rows), period), dtype=np.float32)
    dist2 = np.empty((min(chunk, n_rows), period), dtype=np.float32)
    tmp = np.empty((min(chunk, n_rows), period), dtype=np.float32)
    closer = np.empty((min(chunk, n_rows), period), dtype=bool)

    for row0 in range(0, n_rows, chunk):
        row1 = min(n_rows, row0 + chunk)
        h = row1 - row0
        n_c = nearest[row0:row1]
        s_c = second[row0:row1] if compute_second else None
        cy_c = cell_y[row0:row1]
        cx_c = cell_x[row0:row1]
        wdy_c = win_dy[row0:row1]
        wdx_c = win_dx[row0:row1]
        n_c.fill(np.float32(np.inf))
        if s_c is not None:
            s_c.fill(np.float32(np.inf))
        dy_b = dy_buf[:h]
        dx_b = dx_buf[:h]
        d2 = dist2[:h]
        t_b = tmp[:h]
        cl = closer[:h]
        y0_c = y0[row0:row1]
        y_c = y[row0:row1]
        for offset_y in (-1, 0, 1):
            cy_1d = (y0_c + offset_y) % cells_y
            base_y = (y0_c + offset_y).astype(np.float32) - y_c
            jy_rows = jy_grid[cy_1d]
            jx_rows = jx_grid[cy_1d]
            for cx_1d, base_x in zip(cx_list, bx_list):
                np.take(jy_rows, cx_1d, axis=1, out=dy_b)
                dy_b += base_y[:, None]
                np.square(dy_b, out=d2)
                np.take(jx_rows, cx_1d, axis=1, out=dx_b)
                dx_b += base_x[None, :]
                np.square(dx_b, out=t_b)
                d2 += t_b
                np.less(d2, n_c, out=cl)
                if s_c is not None:
                    np.minimum(s_c, d2, out=s_c)
                    np.copyto(s_c, n_c, where=cl)
                np.copyto(n_c, d2, where=cl)
                np.copyto(cy_c, cy_1d[:, None], where=cl)
                np.copyto(cx_c, cx_1d[None, :], where=cl)
                np.copyto(wdy_c, dy_b, where=cl)
                np.copyto(wdx_c, dx_b, where=cl)
        np.sqrt(n_c, out=n_c)
        if s_c is not None:
            np.sqrt(s_c, out=s_c)
    return nearest, second, cell_y, cell_x, win_dy, win_dx


def _box_blur(field: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return np.asarray(field, dtype=np.float32).copy()
    arr = np.asarray(field, dtype=np.float32)
    h, w = arr.shape[:2]
    pad_spec = ((radius, radius), (radius, radius)) + ((0, 0),) * (arr.ndim - 2)
    p = np.pad(arr, pad_spec, mode="wrap")
    horiz = np.zeros((h + 2 * radius, w, *arr.shape[2:]), dtype=np.float32)
    for dx in range(2 * radius + 1):
        horiz += p[:, dx : dx + w]
    out = np.zeros(arr.shape, dtype=np.float32)
    for dy in range(2 * radius + 1):
        out += horiz[dy : dy + h]
    out /= np.float32((2 * radius + 1) ** 2)
    return out


def _ao_from_height(height: np.ndarray) -> np.ndarray:
    """Cavity occlusion from periodic neighborhood maxima. Peaks stay near 1."""
    h, w = height.shape
    h32 = np.asarray(height, dtype=np.float32)
    p = np.pad(h32, 4, mode="wrap")
    h1 = p[:, 4 : 4 + w]
    h3 = np.maximum(p[:, 3 : 3 + w], h1)
    np.maximum(h3, p[:, 5 : 5 + w], out=h3)
    h5 = np.maximum(p[:, 2 : 2 + w], p[:, 6 : 6 + w])
    np.maximum(h5, h3, out=h5)
    h7 = np.maximum(p[:, 1 : 1 + w], p[:, 7 : 7 + w])
    np.maximum(h7, h5, out=h7)
    h9 = np.maximum(p[:, 0:w], p[:, 8 : 8 + w])
    np.maximum(h9, h7, out=h9)

    occlusion = np.zeros((h, w), dtype=np.float32)
    local = np.empty((h, w), dtype=np.float32)
    diff = np.empty((h, w), dtype=np.float32)

    np.copyto(local, h3[4 : 4 + h])
    np.maximum(local, h1[3 : 3 + h], out=local)
    np.maximum(local, h1[5 : 5 + h], out=local)
    np.subtract(local, h32, out=diff)
    np.clip(diff, np.float32(0.0), np.float32(1.0), out=diff)
    occlusion += diff

    np.maximum(local, h5[4 : 4 + h], out=local)
    np.maximum(local, h3[3 : 3 + h], out=local)
    np.maximum(local, h3[5 : 5 + h], out=local)
    np.maximum(local, h1[2 : 2 + h], out=local)
    np.maximum(local, h1[6 : 6 + h], out=local)
    np.subtract(local, h32, out=diff)
    np.clip(diff, np.float32(0.0), np.float32(1.0), out=diff)
    diff *= np.float32(0.65)
    occlusion += diff

    np.maximum(local, h9[4 : 4 + h], out=local)
    np.maximum(local, h7[3 : 3 + h], out=local)
    np.maximum(local, h7[5 : 5 + h], out=local)
    np.maximum(local, h7[2 : 2 + h], out=local)
    np.maximum(local, h7[6 : 6 + h], out=local)
    np.maximum(local, h5[1 : 1 + h], out=local)
    np.maximum(local, h5[7 : 7 + h], out=local)
    np.maximum(local, h1[0:h], out=local)
    np.maximum(local, h1[8 : 8 + h], out=local)
    np.subtract(local, h32, out=diff)
    np.clip(diff, np.float32(0.0), np.float32(1.0), out=diff)
    diff *= np.float32(0.35)
    occlusion += diff

    occlusion *= np.float32(-1.2)
    occlusion += np.float32(1.0)
    np.clip(occlusion, np.float32(0.30), np.float32(1.0), out=occlusion)
    return occlusion


def _seal(field: np.ndarray) -> np.ndarray:
    """Repeat the first row and column onto a new outer edge."""
    dtype = field.dtype if np.issubdtype(field.dtype, np.floating) else np.float32
    if field.ndim == 2:
        out = np.empty((field.shape[0] + 1, field.shape[1] + 1), dtype=dtype)
        out[:-1, :-1] = field
        out[-1, :-1] = field[0, :]
        out[:-1, -1] = field[:, 0]
        out[-1, -1] = field[0, 0]
        return out
    out = np.empty((field.shape[0] + 1, field.shape[1] + 1, field.shape[2]), dtype=dtype)
    out[:-1, :-1] = field
    out[-1, :-1] = field[0, :]
    out[:-1, -1] = field[:, 0]
    out[-1, -1] = field[0, 0]
    return out


def _gray_rgb(field: np.ndarray) -> np.ndarray:
    return np.repeat(field[:, :, None], 3, axis=2)


def _linear_to_srgb(linear: np.ndarray) -> np.ndarray:
    dtype = np.float32 if linear.dtype == np.float32 else np.float64
    out = np.empty_like(linear, dtype=dtype)
    h = linear.shape[0]
    chunk = 256
    for r0 in range(0, h, chunk):
        r1 = min(h, r0 + chunk)
        c = np.clip(linear[r0:r1], dtype(0.0), dtype(1.0))
        out[r0:r1] = np.where(
            c <= dtype(0.0031308),
            c * dtype(12.92),
            dtype(1.055) * np.power(c, dtype(1.0 / 2.4)) - dtype(0.055),
        )
    return out


def _mean_channels(color: np.ndarray) -> list[float]:
    return [float(np.mean(color[..., channel])) for channel in range(color.shape[-1])]


def _reject_unknown(preset: str, options: dict[str, Any]) -> None:
    allowed = _COMMON_OPTIONS | _PRESET_OPTIONS[preset]
    unknown = sorted(set(options) - allowed)
    if unknown:
        raise TypeError(f"unknown options for {preset}: {unknown}")


def _require_int(name: str, value: Any, low: int, high: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {value!r}")
    if value < low or (high is not None and value > high):
        upper = "" if high is None else f"..{high}"
        raise ValueError(f"{name} must be an integer in [{low}{upper}], got {value!r}")
    return value


def _require_unit(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {number}")
    return number


def _require_unit_span(name: str, value: Any, *, upper: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not 0.0 < number <= upper:
        raise ValueError(f"{name} must be in (0, {upper}], got {number}")
    return number


def _rgb3(name: str, value: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if value is None:
        return default
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        raise TypeError(f"{name} must be three numbers in 0..1, got {value!r}")
    channels: list[float] = []
    for component in value:
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise TypeError(f"{name} must be three numbers in 0..1, got {value!r}")
        number = float(component)
        if not 0.0 <= number <= 1.0:
            raise ValueError(f"{name} components must be between 0 and 1, got {number}")
        channels.append(number)
    return (channels[0], channels[1], channels[2])


def project_surface_to_atlas(
    target: Any,
    output_dir: str,
    *,
    surface_dir: str | None = None,
    files: dict[str, str] | None = None,
    resolution: int = 1024,
    uv_layer: str | None = None,
    projection: str = "triplanar",
    world_scale_m: float = 0.25,
    material_slot: int | str | None = None,
    gutter_px: int = 8,
    normal_strength: float | None = None,
    height_scale: float | None = None,
    depth: int = 8,
    pack: str | None = None,
) -> dict[str, Any]:
    """Project a tileable PBR surface onto a mesh's UV atlas without seam artifacts."""
    from .surface_atlas import project_surface_to_atlas as _project

    return _project(
        target,
        output_dir,
        surface_dir=surface_dir,
        files=files,
        resolution=resolution,
        uv_layer=uv_layer,
        projection=projection,
        world_scale_m=world_scale_m,
        material_slot=material_slot,
        gutter_px=gutter_px,
        normal_strength=normal_strength,
        height_scale=height_scale,
        depth=depth,
        pack=pack,
    )

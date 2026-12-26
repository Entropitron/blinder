# SPDX-FileCopyrightText: 2011-2023 Blender Foundation
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Write a mesh UV layout to PNG or SVG.

This is the headless equivalent of ``uv.export_layout``. The SVG polygon
layout follows Blender's ``io_mesh_uv_layout`` exporter. The PNG is rasterized
in Python and saved through an image datablock, so it does not need a GPU
offscreen buffer.
"""

from __future__ import annotations

import os
from typing import Any
from xml.sax.saxutils import escape

from . import api

_FILL = (0.23, 0.47, 0.78)


def export_uv_layout(
    target: api.ObjectRef,
    filepath: str,
    *,
    mode: str = "PNG",
    size: int = 256,
    opacity: float = 0.25,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Export ``target``'s UV layout.

    ``mode`` is ``PNG`` or ``SVG``. ``size`` is the width and height in pixels,
    from 16 to 2048. ``opacity`` is the island fill, from 0 to 1. Outlines are
    black. UVs are drawn in the 0-1 tile.
    """
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty path")
    kind = str(mode).upper().strip()
    if kind not in {"PNG", "SVG"}:
        raise ValueError(f"UV layout mode must be PNG or SVG, got {mode!r}")
    extent = int(size)
    if extent < 16 or extent > 2048:
        raise ValueError(f"UV layout size must be from 16 to 2048, got {extent}")
    alpha = float(opacity)
    if alpha < 0.0 or alpha > 1.0:
        raise ValueError(f"UV layout opacity must be from 0 to 1, got {opacity!r}")

    obj = api.get_object(target)
    mesh = obj.data
    if getattr(obj, "type", None) != "MESH" or mesh is None:
        raise TypeError(f"{obj.name!r} is not a mesh")
    layer = mesh.uv_layers.get(uv_layer) if uv_layer else mesh.uv_layers.active
    if layer is None:
        raise ValueError(f"{obj.name!r} has no UV layer")
    faces = _uv_faces(mesh, layer)
    if not faces:
        raise ValueError(f"{obj.name!r} has no UV faces")
    faces, tiles, columns, rows = _fit_udim_faces(faces)

    dest = os.path.abspath(filepath)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if kind == "SVG":
        _write_svg(dest, faces, extent, alpha, obj.name)
    else:
        _write_png(dest, faces, extent, alpha)
    return {
        "filepath": dest,
        "mode": kind,
        "object": obj.name,
        "uv_layer": layer.name,
        "faces": len(faces),
        "width": extent,
        "height": extent,
        "bytes": os.path.getsize(dest),
        "udim_tiles": tiles,
        "udim_columns": columns,
        "udim_rows": rows,
    }


def _fit_udim_faces(faces: list[list[tuple[float, float]]]):
    """Keep a 0-1 layout unchanged. UDIM layouts are scaled into the occupied tile grid."""
    import math

    us = [u for face in faces for u, _v in face]
    vs = [v for face in faces for _u, v in face]
    min_u, max_u = min(us), max(us)
    min_v, max_v = min(vs), max(vs)
    if min_u >= -1e-4 and min_v >= -1e-4 and max_u <= 1.0 + 1e-4 and max_v <= 1.0 + 1e-4:
        return faces, [1001], 1, 1
    u0 = math.floor(min_u + 1e-6)
    v0 = math.floor(min_v + 1e-6)
    columns = max(1, int(math.ceil(max_u - 1e-6) - u0))
    rows = max(1, int(math.ceil(max_v - 1e-6) - v0))
    fitted = [
        [((u - u0) / float(columns), (v - v0) / float(rows)) for u, v in face]
        for face in faces
    ]
    tiles = []
    for row in range(rows):
        for column in range(columns):
            tiles.append(1001 + int(u0 + column) + 10 * int(v0 + row))
    return fitted, tiles, columns, rows


def _uv_faces(mesh: Any, layer: Any) -> list[list[tuple[float, float]]]:
    faces: list[list[tuple[float, float]]] = []
    data = layer.data
    for poly in mesh.polygons:
        if len(poly.loop_indices) < 3:
            continue
        faces.append([(float(data[loop].uv[0]), float(data[loop].uv[1])) for loop in poly.loop_indices])
    return faces


def _write_svg(filepath: str, faces: list[list[tuple[float, float]]], size: int, opacity: float, name: str) -> None:
    fill = "rgb({}, {}, {})".format(*(round(channel * 255) for channel in _FILL))
    parts = [
        '<?xml version="1.0" standalone="no"?>\n',
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" \n',
        '  "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n',
        f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}"\n',
        '     xmlns="http://www.w3.org/2000/svg" version="1.1">\n',
        f"<desc>{escape(name)} UV layout</desc>\n",
    ]
    for uvs in faces:
        points = []
        for u, v in uvs:
            points.append(f"{u * size:.3f},{(1.0 - v) * size:.3f}")
        parts.append(
            f'<polygon stroke="black" stroke-width="1" fill="{fill}" '
            f'fill-opacity="{opacity:.2g}" points="{" ".join(points)}" />\n'
        )
    parts.append("</svg>\n")
    with open(filepath, "w", encoding="utf-8") as handle:
        handle.write("".join(parts))


def _write_png(filepath: str, faces: list[list[tuple[float, float]]], size: int, opacity: float) -> None:
    import blinder

    pixels = bytearray(size * size * 4)
    fill = tuple(int(round(channel * opacity * 255)) for channel in _FILL) + (int(round(opacity * 255)),)
    for face in faces:
        _fill_polygon(pixels, size, face, fill)
        for index, start in enumerate(face):
            _draw_line(pixels, size, start, face[(index + 1) % len(face)])
    image = blinder.data.images.new("BlinderUVLayout", size, size, alpha=True)
    try:
        try:
            image.colorspace_settings.name = "Non-Color"
        except (TypeError, KeyError, RuntimeError):
            pass
        image.pixels.foreach_set([value / 255.0 for value in pixels])
        image.filepath_raw = filepath
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _fill_polygon(pixels: bytearray, size: int, face: list[tuple[float, float]], color: tuple[int, int, int, int]) -> None:
    xs = [point[0] for point in face]
    ys = [point[1] for point in face]
    min_x = max(0, int(min(xs) * size))
    max_x = min(size - 1, int(max(xs) * size))
    min_y = max(0, int(min(ys) * size))
    max_y = min(size - 1, int(max(ys) * size))
    for py in range(min_y, max_y + 1):
        y = (py + 0.5) / size
        for px in range(min_x, max_x + 1):
            if _contains(face, (px + 0.5) / size, y):
                _put(pixels, size, px, py, color)


def _contains(face: list[tuple[float, float]], x: float, y: float) -> bool:
    inside = False
    previous = face[-1]
    for current in face:
        x0, y0 = previous
        x1, y1 = current
        if (y0 > y) != (y1 > y):
            cross = (x1 - x0) * (y - y0) / (y1 - y0) + x0
            if x < cross:
                inside = not inside
        previous = current
    return inside


def _draw_line(pixels: bytearray, size: int, start: tuple[float, float], end: tuple[float, float]) -> None:
    x0 = int(round(start[0] * (size - 1)))
    y0 = int(round(start[1] * (size - 1)))
    x1 = int(round(end[0] * (size - 1)))
    y1 = int(round(end[1] * (size - 1)))
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        if 0 <= x0 < size and 0 <= y0 < size:
            _put(pixels, size, x0, y0, (0, 0, 0, 255))
        if x0 == x1 and y0 == y1:
            break
        doubled = 2 * err
        if doubled >= dy:
            err += dy
            x0 += sx
        if doubled <= dx:
            err += dx
            y0 += sy


def _put(pixels: bytearray, size: int, x: int, y: int, color: tuple[int, int, int, int]) -> None:
    # Image pixels are stored bottom-up, and UV v grows upward.
    offset = (y * size + x) * 4
    pixels[offset:offset + 4] = bytes(color)

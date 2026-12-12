# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import an SVG logo as one 2D curve, or as a filled mesh.

The reader covers the geometry logos actually use: ``rect``, ``circle``,
``ellipse``, ``polygon``, ``polyline``, ``path``, and ``g`` transforms
(``translate``, ``scale``, ``matrix``). Path commands are ``M L H V C Q S T A Z``
in absolute or relative form. ``defs``, ``symbol``, and clip containers are
skipped. Coordinates are scaled and Y is flipped into Blender space.
"""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET
from typing import Any

from . import api

_NUMBER = r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?"
_TOKEN = re.compile(rf"[MmLlHhVvCcQqSsTtAaZz]|{_NUMBER}")
_TRANSFORM = re.compile(
    rf"(translate|scale|matrix)\s*\(\s*({_NUMBER}(?:\s*,\s*|\s+{_NUMBER})*)\s*\)",
    re.IGNORECASE,
)
_SKIP = {"defs", "symbol", "clippath", "mask", "pattern", "marker", "style", "title", "desc"}
Identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def import_svg(
    filepath: str,
    *,
    as_mesh: bool = False,
    scale: float = 0.01,
    name: str | None = None,
) -> list[Any]:
    """Import ``filepath`` as a curve, or as a filled mesh when ``as_mesh`` is set."""
    import blinder

    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"SVG file not found: {abs_path!r}")
    factor = float(scale)
    if factor == 0.0 or factor != factor:
        raise ValueError(f"scale must be a non-zero finite number, got {scale!r}")
    shapes = parse_svg(open(abs_path, encoding="utf-8").read())
    if not shapes:
        raise ValueError(f"SVG {abs_path!r} has no supported geometry")
    label = name or os.path.splitext(os.path.basename(abs_path))[0] or "Logo"
    splines: list[tuple[list[tuple[float, float]], bool]] = []
    for points, closed in shapes:
        converted = [(x * factor, -y * factor) for x, y in points]
        if len(converted) >= (3 if closed else 2):
            splines.append((converted, closed))
    if not splines:
        raise ValueError(f"SVG {abs_path!r} has no drawable contours")
    curve_obj = _curve_object(label, splines)
    if not as_mesh:
        api.sync()
        return [curve_obj]
    mesh_obj = _filled_mesh(label, curve_obj, splines)
    api.sync()
    return [mesh_obj]


def parse_svg(text: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """Return contours as ``(points, closed)`` in SVG user space."""
    root = ET.fromstring(text)
    shapes: list[tuple[list[tuple[float, float]], bool]] = []
    _walk(root, Identity, shapes)
    return shapes


def _walk(element: ET.Element, parent, shapes: list) -> None:
    tag = _local(element.tag).lower()
    if tag in _SKIP:
        return
    matrix = _mul(parent, _transform(element.attrib.get("transform", "")))
    if tag == "rect":
        shapes.extend(_rect(element, matrix))
    elif tag == "circle":
        shapes.extend(_ellipse(element, matrix, circle=True))
    elif tag == "ellipse":
        shapes.extend(_ellipse(element, matrix, circle=False))
    elif tag in {"polygon", "polyline"}:
        shapes.extend(_poly(element, matrix, closed=tag == "polygon"))
    elif tag == "path":
        shapes.extend(_path(element.attrib.get("d", ""), matrix))
    for child in list(element):
        _walk(child, matrix, shapes)


def _rect(element: ET.Element, matrix) -> list:
    width = _attr(element, "width")
    height = _attr(element, "height")
    if width <= 0.0 or height <= 0.0:
        return []
    x = _attr(element, "x")
    y = _attr(element, "y")
    corners = [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]
    return [([_apply(matrix, px, py) for px, py in corners], True)]


def _ellipse(element: ET.Element, matrix, *, circle: bool) -> list:
    cx = _attr(element, "cx")
    cy = _attr(element, "cy")
    if circle:
        rx = ry = _attr(element, "r")
    else:
        rx = _attr(element, "rx")
        ry = _attr(element, "ry")
    if rx <= 0.0 or ry <= 0.0:
        return []
    points = []
    steps = 24
    for step in range(steps):
        theta = 2.0 * math.pi * step / steps
        points.append(_apply(matrix, cx + rx * math.cos(theta), cy + ry * math.sin(theta)))
    return [(points, True)]


def _poly(element: ET.Element, matrix, *, closed: bool) -> list:
    raw = element.attrib.get("points", "")
    nums = [float(token) for token in re.findall(_NUMBER, raw)]
    if len(nums) < 4 or len(nums) % 2:
        return []
    points = [_apply(matrix, nums[i], nums[i + 1]) for i in range(0, len(nums), 2)]
    return [(points, closed)]


def _path(data: str, matrix) -> list:
    tokens = _TOKEN.findall(data)
    if not tokens:
        return []
    index = 0
    command = ""
    current = (0.0, 0.0)
    start = (0.0, 0.0)
    last_cubic: tuple[float, float] | None = None
    last_quad: tuple[float, float] | None = None
    contours: list[tuple[list[tuple[float, float]], bool]] = []
    points: list[tuple[float, float]] = []

    def take(count: int) -> list[float]:
        nonlocal index
        values = []
        for _ in range(count):
            if index >= len(tokens) or not _is_number(tokens[index]):
                raise ValueError(f"SVG path ended inside '{command}'")
            values.append(float(tokens[index]))
            index += 1
        return values

    def line_to(point: tuple[float, float]) -> None:
        nonlocal current
        points.append(point)
        current = point

    while index < len(tokens):
        token = tokens[index]
        if not _is_number(token):
            command = token
            index += 1
        elif command in {"M", "m"}:
            command = "L" if command == "M" else "l"
        if not command:
            raise ValueError("SVG path is missing its first command")
        relative = command.islower()
        kind = command.upper()
        if kind == "Z":
            if len(points) >= 3:
                contours.append((points, True))
            points = []
            current = start
            last_cubic = None
            last_quad = None
            continue
        if kind == "M":
            if len(points) >= 2:
                contours.append((points, False))
            x, y = take(2)
            current = _offset(current, x, y) if relative else (x, y)
            start = current
            points = [current]
            last_cubic = None
            last_quad = None
            continue
        if kind == "L":
            x, y = take(2)
            line_to(_offset(current, x, y) if relative else (x, y))
        elif kind == "H":
            x = take(1)[0]
            line_to((current[0] + x if relative else x, current[1]))
        elif kind == "V":
            y = take(1)[0]
            line_to((current[0], current[1] + y if relative else y))
        elif kind == "C":
            x1, y1, x2, y2, x, y = take(6)
            c1 = _offset(current, x1, y1) if relative else (x1, y1)
            c2 = _offset(current, x2, y2) if relative else (x2, y2)
            end = _offset(current, x, y) if relative else (x, y)
            points.extend(_sample_cubic(current, c1, c2, end))
            current = end
            last_cubic = c2
            last_quad = None
        elif kind == "S":
            x2, y2, x, y = take(4)
            c1 = _reflect(current, last_cubic)
            c2 = _offset(current, x2, y2) if relative else (x2, y2)
            end = _offset(current, x, y) if relative else (x, y)
            points.extend(_sample_cubic(current, c1, c2, end))
            current = end
            last_cubic = c2
            last_quad = None
        elif kind == "Q":
            x1, y1, x, y = take(4)
            control = _offset(current, x1, y1) if relative else (x1, y1)
            end = _offset(current, x, y) if relative else (x, y)
            points.extend(_sample_quadratic(current, control, end))
            current = end
            last_quad = control
            last_cubic = None
        elif kind == "T":
            x, y = take(2)
            control = _reflect(current, last_quad)
            end = _offset(current, x, y) if relative else (x, y)
            points.extend(_sample_quadratic(current, control, end))
            current = end
            last_quad = control
            last_cubic = None
        elif kind == "A":
            rx, ry, phi, large, sweep, x, y = take(7)
            end = _offset(current, x, y) if relative else (x, y)
            points.extend(_sample_arc(current, rx, ry, phi, large, sweep, end))
            current = end
            last_cubic = None
            last_quad = None
        else:
            raise ValueError(f"Unsupported SVG path command {command!r}")
        if kind not in {"C", "S"}:
            last_cubic = None
        if kind not in {"Q", "T"}:
            last_quad = None
    if len(points) >= 2:
        contours.append((points, False))
    return [([_apply(matrix, x, y) for x, y in contour], closed) for contour, closed in contours]


def _curve_object(name: str, splines: list[tuple[list[tuple[float, float]], bool]]):
    import blinder

    curve = blinder.data.curves.new(f"{name}_Curve", "CURVE")
    curve.dimensions = "2D"
    curve.fill_mode = "BOTH"
    curve.resolution_u = 8
    for points, closed in splines:
        spline = curve.splines.new("POLY")
        spline.points.add(len(points) - 1)
        for index, (x, y) in enumerate(points):
            spline.points[index].co = (x, y, 0.0, 1.0)
        spline.use_cyclic_u = bool(closed)
    obj = blinder.data.objects.new(name, curve)
    blinder.context.collection.objects.link(obj)
    return obj


def _filled_mesh(name: str, curve_obj, splines):
    import blinder

    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = curve_obj.evaluated_get(depsgraph)
    temporary = evaluated.to_mesh()
    vertices = [vertex.co[:] for vertex in temporary.vertices]
    faces = [tuple(poly.vertices) for poly in temporary.polygons]
    evaluated.to_mesh_clear()
    curve = curve_obj.data
    blinder.data.objects.remove(curve_obj, do_unlink=True)
    if curve.users == 0:
        blinder.data.curves.remove(curve)
    if not faces:
        vertices, faces = _fallback_fill(splines)
    if not faces:
        raise RuntimeError(f"SVG {name!r} produced no filled faces")
    return api.create_mesh(name, vertices, faces)


def _fallback_fill(splines) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for points, closed in splines:
        if not closed or len(points) < 3:
            continue
        base = len(vertices)
        vertices.extend((x, y, 0.0) for x, y in points)
        for a, b, c in _ear_clip(points):
            faces.append((base + a, base + b, base + c))
    return vertices, faces


def _ear_clip(points: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    count = len(points)
    if count < 3:
        return []
    order = list(range(count))
    if _signed_area(points) < 0.0:
        order.reverse()
    faces: list[tuple[int, int, int]] = []
    guard = 0
    while len(order) > 3 and guard < count * count:
        guard += 1
        clipped = False
        size = len(order)
        for step in range(size):
            i0, i1, i2 = order[(step - 1) % size], order[step], order[(step + 1) % size]
            if _cross(points[i0], points[i1], points[i2]) <= 1e-12:
                continue
            if any(
                order[other] not in (i0, i1, i2)
                and _inside(points[order[other]], points[i0], points[i1], points[i2])
                for other in range(size)
            ):
                continue
            faces.append((i0, i1, i2))
            del order[step]
            clipped = True
            break
        if not clipped:
            break
    if len(order) == 3:
        faces.append((order[0], order[1], order[2]))
    return faces


def _sample_cubic(p0, p1, p2, p3, steps: int = 8) -> list[tuple[float, float]]:
    samples = []
    for step in range(1, steps + 1):
        t = step / steps
        u = 1.0 - t
        samples.append((
            u ** 3 * p0[0] + 3 * u ** 2 * t * p1[0] + 3 * u * t ** 2 * p2[0] + t ** 3 * p3[0],
            u ** 3 * p0[1] + 3 * u ** 2 * t * p1[1] + 3 * u * t ** 2 * p2[1] + t ** 3 * p3[1],
        ))
    return samples


def _sample_quadratic(p0, p1, p2, steps: int = 8) -> list[tuple[float, float]]:
    samples = []
    for step in range(1, steps + 1):
        t = step / steps
        u = 1.0 - t
        samples.append((
            u ** 2 * p0[0] + 2 * u * t * p1[0] + t ** 2 * p2[0],
            u ** 2 * p0[1] + 2 * u * t * p1[1] + t ** 2 * p2[1],
        ))
    return samples


def _sample_arc(start, rx, ry, phi_deg, large, sweep, end, steps: int = 12) -> list[tuple[float, float]]:
    x1, y1 = start
    x2, y2 = end
    if math.hypot(x2 - x1, y2 - y1) < 1e-9 or rx == 0.0 or ry == 0.0:
        return [end]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg)
    cos_phi, sin_phi = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cos_phi * dx + sin_phi * dy
    y1p = -sin_phi * dx + cos_phi * dy
    radii = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if radii > 1.0:
        scale = math.sqrt(radii)
        rx *= scale
        ry *= scale
    sign = -1.0 if bool(large) == bool(sweep) else 1.0
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    root = math.sqrt(max(0.0, num / den)) if den else 0.0
    cxp = sign * root * rx * y1p / ry
    cyp = sign * root * -ry * x1p / rx
    cx = cos_phi * cxp - sin_phi * cyp + (x1 + x2) / 2.0
    cy = sin_phi * cxp + cos_phi * cyp + (y1 + y2) / 2.0
    theta1 = math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx)
    delta = math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx) - theta1
    if not sweep and delta > 0.0:
        delta -= 2.0 * math.pi
    elif sweep and delta < 0.0:
        delta += 2.0 * math.pi
    samples = []
    for step in range(1, steps + 1):
        theta = theta1 + delta * step / steps
        ux = rx * math.cos(theta)
        uy = ry * math.sin(theta)
        samples.append((cos_phi * ux - sin_phi * uy + cx, sin_phi * ux + cos_phi * uy + cy))
    return samples


def _transform(text: str):
    matrix = Identity
    for kind, args in _TRANSFORM.findall(text):
        values = [float(item) for item in re.findall(_NUMBER, args)]
        op = kind.lower()
        if op == "translate":
            tx = values[0] if values else 0.0
            ty = values[1] if len(values) > 1 else 0.0
            local = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif op == "scale":
            sx = values[0] if values else 1.0
            sy = values[1] if len(values) > 1 else sx
            local = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif op == "matrix" and len(values) >= 6:
            local = tuple(values[:6])
        else:
            continue
        matrix = _mul(matrix, local)
    return matrix


def _mul(left, right):
    a1, b1, c1, d1, e1, f1 = left
    a2, b2, c2, d2, e2, f2 = right
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _apply(matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return (a * x + c * y + e, b * x + d * y + f)


def _offset(origin, x: float, y: float) -> tuple[float, float]:
    return (origin[0] + x, origin[1] + y)


def _reflect(origin, other) -> tuple[float, float]:
    if other is None:
        return origin
    return (2.0 * origin[0] - other[0], 2.0 * origin[1] - other[1])


def _attr(element: ET.Element, key: str, default: float = 0.0) -> float:
    raw = element.attrib.get(key)
    if raw is None or raw.endswith("%"):
        return default
    return float(re.match(_NUMBER, raw.strip()).group(0))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _is_number(token: str) -> bool:
    return token[:1] not in "MmLlHhVvCcQqSsTtAaZz"


def _signed_area(points) -> float:
    total = 0.0
    count = len(points)
    for index, (x, y) in enumerate(points):
        nx, ny = points[(index + 1) % count]
        total += x * ny - nx * y
    return total * 0.5


def _cross(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _inside(point, a, b, c) -> bool:
    c1 = _cross(a, b, point)
    c2 = _cross(b, c, point)
    c3 = _cross(c, a, point)
    return (c1 >= -1e-9 and c2 >= -1e-9 and c3 >= -1e-9) or (c1 <= 1e-9 and c2 <= 1e-9 and c3 <= 1e-9)

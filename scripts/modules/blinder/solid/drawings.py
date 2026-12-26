# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Orthographic and isometric drawings, BOM, and exploded views.

Drawings use OCCT HLR (``HLRBRep_Algo``) which is bound in NanoCCT. Visible
edges are solid strokes and hidden edges are dashed. BOM rows come from the
solid store. Exploded views offset parts along mate axes when a mate exists,
otherwise along the vector from the assembly bounding-box center to each
part center.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
from typing import Any

from . import build, store

_VIEWS = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "right": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "iso": ((-1.0, -1.0, -1.0), (0.0, 0.0, 1.0)),
}


def drawing(
    filepath: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
    views: list[str] | None = None,
    hidden_lines: bool = True,
) -> dict[str, Any]:
    path = _svg_path(filepath)
    selected = _selected(name, names)
    chosen = ["front", "top", "right", "iso"] if views is None else list(views)
    if not chosen:
        raise ValueError("views must be a non-empty list")
    for view in chosen:
        if view not in _VIEWS:
            raise ValueError("views must be front, top, right, or iso")
    if not isinstance(hidden_lines, bool):
        raise ValueError("hidden_lines must be a boolean")
    shapes = [store.get(item).shape for item in selected]
    compound = shapes[0] if len(shapes) == 1 else build.compound(shapes)
    panels = []
    width = 0.0
    height = 0.0
    gap = 12.0
    cursor_x = 8.0
    max_h = 0.0
    for view in chosen:
        visible, hidden = _hlr_edges(compound, view)
        vis_poly = [_project_polyline(edge, view) for edge in visible]
        hid_poly = [_project_polyline(edge, view) for edge in hidden] if hidden_lines else []
        bbox = _poly_bbox(vis_poly + hid_poly)
        panels.append((view, vis_poly, hid_poly, bbox))
        span_x = max(1.0, bbox[2] - bbox[0])
        span_y = max(1.0, bbox[3] - bbox[1])
        width = cursor_x + span_x + 8.0
        cursor_x += span_x + gap
        max_h = max(max_h, span_y)
    height = max_h + 28.0
    svg = _render_svg(panels, width, height)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(svg)
    return {
        "filepath": path,
        "names": selected,
        "views": chosen,
        "hidden_lines": hidden_lines,
        "hlr": True,
        "file_size_bytes": os.path.getsize(path),
        "edge_counts": {
            view: {"visible": len(vis), "hidden": len(hid)}
            for view, vis, hid, _bbox in panels
        },
    }


def bom(
    *,
    names: list[str] | None = None,
    filepath: str | None = None,
    format: str | None = None,
) -> dict[str, Any]:
    selected = store.names() if names is None else [build.name(item) for item in names]
    if not selected:
        raise ValueError("no solids are stored for a BOM")
    rows = []
    for item in selected:
        record = store.get(item)
        info = store.inspect_record(record)
        material = None
        tags = [tag for tag in record.face_tags.values() if tag]
        if tags:
            material = tags[0]
        rows.append({
            "name": record.name,
            "kind": record.kind,
            "quantity": 1,
            "volume_mm3": info["volume_mm3"],
            "area_mm2": info["area_mm2"],
            "bbox_mm": info["bbox_mm"],
            "material": material,
            "color": record.color,
            "layer": record.layer,
        })
    payload = {"units": "mm", "count": len(rows), "items": rows}
    written = None
    kind = format
    if filepath is not None:
        if not isinstance(filepath, str) or not filepath.strip():
            raise ValueError("filepath must be a non-empty path")
        path = os.path.abspath(filepath)
        lowered = path.lower()
        if kind is None:
            kind = "csv" if lowered.endswith(".csv") else "json"
        if kind not in {"json", "csv"}:
            raise ValueError("format must be json or csv")
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if kind == "json":
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.write("\n")
        else:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["name", "kind", "quantity", "volume_mm3", "area_mm2", "material", "layer"],
                )
                writer.writeheader()
                for row in rows:
                    writer.writerow({
                        "name": row["name"],
                        "kind": row["kind"],
                        "quantity": row["quantity"],
                        "volume_mm3": f"{row['volume_mm3']:.6f}",
                        "area_mm2": f"{row['area_mm2']:.6f}",
                        "material": row["material"] or "",
                        "layer": row["layer"] or "",
                    })
        written = path
        payload["filepath"] = path
        payload["format"] = kind
        payload["file_size_bytes"] = os.path.getsize(path)
    elif kind is not None and kind not in {"json", "csv"}:
        raise ValueError("format must be json or csv")
    if kind == "csv" and written is None:
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer,
            fieldnames=["name", "kind", "quantity", "volume_mm3", "area_mm2", "material", "layer"],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "name": row["name"],
                "kind": row["kind"],
                "quantity": row["quantity"],
                "volume_mm3": f"{row['volume_mm3']:.6f}",
                "area_mm2": f"{row['area_mm2']:.6f}",
                "material": row["material"] or "",
                "layer": row["layer"] or "",
            })
        payload["csv"] = buffer.getvalue()
        payload["format"] = "csv"
    else:
        payload.setdefault("format", kind or "json")
    return payload


def explode(
    *,
    names: list[str] | None = None,
    distance_mm: float | None = None,
    factor: float | None = None,
    output_prefix: str | None = None,
    filepath: str | None = None,
    keep_originals: bool = True,
) -> dict[str, Any]:
    selected = store.names() if names is None else [build.name(item) for item in names]
    if len(selected) < 1:
        raise ValueError("explode needs at least one stored solid")
    if not isinstance(keep_originals, bool):
        raise ValueError("keep_originals must be a boolean")
    gap = 10.0 if distance_mm is None else build.finite(distance_mm, "distance_mm")
    scale = 1.0 if factor is None else build.finite(factor, "factor")
    if gap < 0.0:
        raise ValueError("distance_mm must be >= 0")
    prefix = "exploded" if output_prefix is None else build.name(output_prefix)
    boxes = {item: store._bbox(store.get(item).shape) for item in selected}
    assembly = None
    for box in boxes.values():
        assembly = box if assembly is None else [
            min(assembly[0], box[0]), min(assembly[1], box[1]), min(assembly[2], box[2]),
            max(assembly[3], box[3]), max(assembly[4], box[4]), max(assembly[5], box[5]),
        ]
    center = (
        0.5 * (assembly[0] + assembly[3]),
        0.5 * (assembly[1] + assembly[4]),
        0.5 * (assembly[2] + assembly[5]),
    )
    mate_axis = _mate_axes()
    placed = []
    for index, item in enumerate(selected):
        record = store.get(item)
        box = boxes[item]
        part_center = (
            0.5 * (box[0] + box[3]),
            0.5 * (box[1] + box[4]),
            0.5 * (box[2] + box[5]),
        )
        direction = mate_axis.get(item)
        if direction is None:
            delta = (
                part_center[0] - center[0],
                part_center[1] - center[1],
                part_center[2] - center[2],
            )
            length = math.sqrt(sum(coord * coord for coord in delta))
            if length <= 1e-9:
                direction = (0.0, 0.0, 1.0) if index else (0.0, 0.0, 0.0)
            else:
                direction = (delta[0] / length, delta[1] / length, delta[2] / length)
        offset = tuple(coord * gap * scale for coord in direction)
        moved = record.shape if all(abs(coord) <= 1e-12 for coord in offset) else build.translate(record.shape, offset)
        out_name = item if not keep_originals else f"{prefix}_{item}"
        stored = store.SolidRecord(
            name=out_name,
            shape=moved,
            kind=record.kind,
            recipe={**record.recipe, "exploded_from": item, "offset_mm": list(offset)},
            face_tags=dict(record.face_tags),
            datums={key: dict(value) for key, value in record.datums.items()},
            color=None if record.color is None else list(record.color),
            layer=record.layer,
        )
        store.put(stored)
        placed.append({
            "name": out_name,
            "source": item,
            "offset_mm": list(offset),
            "direction": list(direction),
        })
    result = {
        "names": [item["name"] for item in placed],
        "parts": placed,
        "distance_mm": gap,
        "factor": scale,
        "keep_originals": keep_originals,
    }
    if filepath is not None:
        from .step_io import export_step

        exported = export_step(filepath, names=result["names"])
        result["step"] = exported
    return result


def _mate_axes() -> dict[str, tuple[float, float, float]]:
    axes: dict[str, tuple[float, float, float]] = {}
    for mate in store.mates():
        moving = mate.get("name")
        target = mate.get("target")
        if not isinstance(moving, str):
            continue
        record = store._SOLIDS.get(moving)
        host = store._SOLIDS.get(target) if isinstance(target, str) else None
        datum = None
        if record is not None:
            datum = record.datums.get(mate.get("moving_datum") or "") or record.datums.get("axis")
        if datum is None and host is not None:
            datum = host.datums.get(mate.get("target_datum") or "") or host.datums.get("axis")
        if not datum:
            continue
        direction = datum.get("direction") or datum.get("normal")
        if not direction:
            continue
        length = math.sqrt(sum(float(coord) * float(coord) for coord in direction))
        if length <= 1e-12:
            continue
        axes[moving] = tuple(float(coord) / length for coord in direction)
    return axes


def _hlr_edges(shape: Any, view: str) -> tuple[list[Any], list[Any]]:
    from nanocct.HLRAlgo import HLRAlgo_Projector
    from nanocct.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    from nanocct.gp import gp_Ax2, gp_Dir, gp_Pnt

    direction, up = _VIEWS[view]
    projector = HLRAlgo_Projector(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(*direction), gp_Dir(*_x_dir(direction, up))))
    algo = HLRBRep_Algo()
    algo.Add(shape)
    algo.Projector(projector)
    algo.Update()
    algo.Hide()
    hlr = HLRBRep_HLRToShape(algo)
    visible = _compound_edges(hlr.VCompound())
    hidden = _compound_edges(hlr.HCompound())
    return visible, hidden


def _x_dir(direction, up):
    dx, dy, dz = direction
    ux, uy, uz = up
    # X = up × direction, then re-orthogonalize if needed.
    xx = uy * dz - uz * dy
    xy = uz * dx - ux * dz
    xz = ux * dy - uy * dx
    length = math.sqrt(xx * xx + xy * xy + xz * xz)
    if length <= 1e-12:
        helper = (1.0, 0.0, 0.0) if abs(dx) < 0.9 else (0.0, 1.0, 0.0)
        xx = helper[1] * dz - helper[2] * dy
        xy = helper[2] * dx - helper[0] * dz
        xz = helper[0] * dy - helper[1] * dx
        length = math.sqrt(xx * xx + xy * xy + xz * xz)
    return xx / length, xy / length, xz / length


def _compound_edges(shape: Any) -> list[Any]:
    if shape is None or shape.IsNull():
        return []
    return store.indexed_shapes(shape, "edge")


def _project_polyline(edge: Any, view: str) -> list[tuple[float, float]]:
    from nanocct.BRepAdaptor import BRepAdaptor_Curve

    curve = BRepAdaptor_Curve(edge)
    first = float(curve.FirstParameter())
    last = float(curve.LastParameter())
    samples = 24 if abs(last - first) > 0.2 else 8
    direction, up = _VIEWS[view]
    x_dir = _x_dir(direction, up)
    y_dir = (
        direction[1] * x_dir[2] - direction[2] * x_dir[1],
        direction[2] * x_dir[0] - direction[0] * x_dir[2],
        direction[0] * x_dir[1] - direction[1] * x_dir[0],
    )
    points = []
    for index in range(samples + 1):
        point = curve.Value(first + (last - first) * index / samples)
        xyz = (float(point.X()), float(point.Y()), float(point.Z()))
        u = xyz[0] * x_dir[0] + xyz[1] * x_dir[1] + xyz[2] * x_dir[2]
        v = xyz[0] * y_dir[0] + xyz[1] * y_dir[1] + xyz[2] * y_dir[2]
        points.append((u, -v))
    return points


def _poly_bbox(polylines: list[list[tuple[float, float]]]) -> tuple[float, float, float, float]:
    xs = [x for line in polylines for x, _y in line]
    ys = [y for line in polylines for _x, y in line]
    if not xs:
        return (0.0, 0.0, 1.0, 1.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _render_svg(panels, width: float, height: float) -> str:
    gap = 12.0
    cursor_x = 8.0
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" height="{height:.2f}" '
        f'viewBox="0 0 {width:.2f} {height:.2f}">',
        '<rect width="100%" height="100%" fill="white"/>',
    ]
    for view, visible, hidden, bbox in panels:
        span_x = max(1.0, bbox[2] - bbox[0])
        span_y = max(1.0, bbox[3] - bbox[1])
        ox = cursor_x - bbox[0]
        oy = 20.0 - bbox[1]
        parts.append(f'<g id="{view}" transform="translate({ox:.3f},{oy:.3f})">')
        parts.append(f'<text x="{bbox[0]:.3f}" y="{bbox[1] - 4.0:.3f}" font-size="4">{view}</text>')
        for line in hidden:
            parts.append(_polyline(line, stroke="#888", dash=True))
        for line in visible:
            parts.append(_polyline(line, stroke="#111", dash=False))
        parts.append("</g>")
        cursor_x += span_x + gap
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _polyline(points: list[tuple[float, float]], *, stroke: str, dash: bool) -> str:
    if len(points) < 2:
        return ""
    coords = " ".join(f"{x:.3f},{y:.3f}" for x, y in points)
    dash_attr = ' stroke-dasharray="2 1.5"' if dash else ""
    return f'<polyline fill="none" stroke="{stroke}" stroke-width="0.3"{dash_attr} points="{coords}"/>'


def _selected(name: str | None, names: list[str] | None) -> list[str]:
    if name is not None and names is not None:
        raise ValueError("drawing accepts name or names, not both")
    if name is not None:
        return [build.name(name)]
    if names is not None:
        if not isinstance(names, list) or not names:
            raise ValueError("names must be a non-empty list of solid names")
        return [build.name(item) for item in names]
    selected = store.names()
    if not selected:
        raise ValueError("no solids are stored to draw")
    return selected


def _svg_path(filepath: Any) -> str:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty path")
    path = os.path.abspath(filepath)
    if not path.lower().endswith(".svg"):
        raise ValueError("filepath must end with .svg")
    return path

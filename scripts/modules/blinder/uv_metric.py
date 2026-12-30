# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fast world-space metric UVs and cross-object texel-density normalize.

Texel density is `texture_size * sqrt(uv_area / world_area)`, in texels per
world metre when the texture is square. World area uses `matrix_world`, so
object scale is included. The unwrap writes one planar island per face and
does not call `smart_project` or `unwrap`.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

_EPS = 1e-12


def _require_positive(name: str, value: float) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return number


def _mesh_arrays(mesh) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    vert_count = len(mesh.vertices)
    loop_count = len(mesh.loops)
    face_count = len(mesh.polygons)
    coords = np.empty(vert_count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", coords)
    loop_verts = np.empty(loop_count, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_verts)
    loop_start = np.empty(face_count, dtype=np.int32)
    loop_total = np.empty(face_count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", loop_start)
    mesh.polygons.foreach_get("loop_total", loop_total)
    return coords.reshape(vert_count, 3), loop_verts, loop_start, loop_total


def _world_vertices(obj, local: np.ndarray) -> np.ndarray:
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    homo = np.ones((local.shape[0], 4), dtype=np.float64)
    homo[:, :3] = local
    return (matrix @ homo.T).T[:, :3]


def _ensure_uv_layer(mesh, uv_layer: str | None):
    if uv_layer:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
        return layer
    if not mesh.uv_layers:
        return mesh.uv_layers.new(name="UVMap")
    return mesh.uv_layers.active


def _face_frame(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    origin = points[0]
    normal = np.zeros(3, dtype=np.float64)
    for index in range(len(points)):
        current = points[index]
        nxt = points[(index + 1) % len(points)]
        normal[0] += (current[1] - nxt[1]) * (current[2] + nxt[2])
        normal[1] += (current[2] - nxt[2]) * (current[0] + nxt[0])
        normal[2] += (current[0] - nxt[0]) * (current[1] + nxt[1])
    length = float(np.linalg.norm(normal))
    if length <= _EPS:
        tangent = np.array((1.0, 0.0, 0.0))
        bitangent = np.array((0.0, 1.0, 0.0))
        return origin, tangent, bitangent
    normal /= length
    axis = np.array((1.0, 0.0, 0.0)) if abs(normal[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
    tangent = np.cross(normal, axis)
    tangent /= max(float(np.linalg.norm(tangent)), _EPS)
    bitangent = np.cross(normal, tangent)
    return origin, tangent, bitangent


def _project(points: np.ndarray) -> np.ndarray:
    origin, tangent, bitangent = _face_frame(points)
    relative = points - origin
    uv = np.empty((len(points), 2), dtype=np.float64)
    uv[:, 0] = relative @ tangent
    uv[:, 1] = relative @ bitangent
    return uv


def _polygon_area(uv: np.ndarray) -> float:
    if len(uv) < 3:
        return 0.0
    x = uv[:, 0]
    y = uv[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _uniform_loop_count(loop_total: np.ndarray) -> int | None:
    if loop_total.size == 0:
        return None
    count = int(loop_total[0])
    if count < 3 or not bool(np.all(loop_total == count)):
        return None
    return count


def _project_uniform(points: np.ndarray) -> np.ndarray:
    """Project `(faces, corners, 3)` world points onto each face plane."""
    origin = points[:, :1, :]
    nxt = np.roll(points, -1, axis=1)
    normal = np.empty(points.shape[0:1] + (3,), dtype=np.float64)
    normal[:, 0] = np.sum((points[:, :, 1] - nxt[:, :, 1]) * (points[:, :, 2] + nxt[:, :, 2]), axis=1)
    normal[:, 1] = np.sum((points[:, :, 2] - nxt[:, :, 2]) * (points[:, :, 0] + nxt[:, :, 0]), axis=1)
    normal[:, 2] = np.sum((points[:, :, 0] - nxt[:, :, 0]) * (points[:, :, 1] + nxt[:, :, 1]), axis=1)
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    safe = length[:, 0] > _EPS
    normal[safe] /= length[safe]
    normal[~safe] = (0.0, 0.0, 1.0)
    axis = np.zeros_like(normal)
    use_x = np.abs(normal[:, 0]) < 0.9
    axis[use_x] = (1.0, 0.0, 0.0)
    axis[~use_x] = (0.0, 1.0, 0.0)
    tangent = np.cross(normal, axis)
    tangent_len = np.linalg.norm(tangent, axis=1, keepdims=True)
    tangent /= np.maximum(tangent_len, _EPS)
    bitangent = np.cross(normal, tangent)
    relative = points - origin
    uv = np.empty(points.shape[0:2] + (2,), dtype=np.float64)
    uv[:, :, 0] = np.sum(relative * tangent[:, None, :], axis=2)
    uv[:, :, 1] = np.sum(relative * bitangent[:, None, :], axis=2)
    return uv


def _areas_uniform(uv: np.ndarray) -> np.ndarray:
    x = uv[:, :, 0]
    y = uv[:, :, 1]
    return 0.5 * np.abs(np.sum(x * np.roll(y, -1, axis=1) - y * np.roll(x, -1, axis=1), axis=1))


def unwrap_metric_object(
    obj,
    density: float,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Write one metric island per face at `density` texels per world metre."""
    target = _require_positive("density", density)
    size = _require_positive("texture_size", texture_size)
    mesh = obj.data
    layer = _ensure_uv_layer(mesh, uv_layer)
    local, loop_verts, loop_start, loop_total = _mesh_arrays(mesh)
    world = _world_vertices(obj, local)
    scale = target / size
    uvs = np.zeros((len(mesh.loops), 2), dtype=np.float64)
    uniform = _uniform_loop_count(loop_total)
    written = 0
    skipped = 0
    if uniform is not None:
        corners = uniform
        index = loop_start[:, None] + np.arange(corners, dtype=np.int32)
        projected = _project_uniform(world[loop_verts[index]])
        areas = _areas_uniform(projected)
        valid = areas > _EPS
        projected *= scale
        projected -= projected.min(axis=1, keepdims=True)
        widths = projected[:, :, 0].max(axis=1)
        heights = projected[:, :, 1].max(axis=1)
        widths = np.where(valid, widths, 0.0)
        heights = np.where(valid, heights, 0.0)
        row_limit = max(math.sqrt(max(float(widths.sum()), _EPS)), _EPS)
        cursor_u = 0.0
        cursor_v = 0.0
        row_height = 0.0
        offsets = np.zeros((len(loop_start), 2), dtype=np.float64)
        for face_index in range(len(loop_start)):
            if not valid[face_index]:
                skipped += 1
                continue
            width = float(widths[face_index])
            height = float(heights[face_index])
            if cursor_u > 0.0 and cursor_u + width > row_limit:
                cursor_u = 0.0
                cursor_v += row_height
                row_height = 0.0
            offsets[face_index] = (cursor_u, cursor_v)
            cursor_u += width
            row_height = max(row_height, height)
            written += 1
        projected += offsets[:, None, :]
        flat_index = index.reshape(-1)
        uvs[flat_index] = projected.reshape(-1, 2)
    else:
        placed: list[tuple[slice, np.ndarray, float, float]] = []
        total_width = 0.0
        for face_index, start in enumerate(loop_start):
            count = int(loop_total[face_index])
            if count < 3:
                skipped += 1
                continue
            loops = slice(int(start), int(start) + count)
            projected = _project(world[loop_verts[loops]])
            area = abs(_polygon_area(projected))
            if area <= _EPS:
                skipped += 1
                continue
            projected *= scale
            projected -= projected.min(axis=0)
            width = float(projected[:, 0].max())
            height = float(projected[:, 1].max())
            placed.append((loops, projected, width, height))
            total_width += width
            written += 1
        row_limit = max(math.sqrt(max(total_width, _EPS)), _EPS)
        cursor_u = 0.0
        cursor_v = 0.0
        row_height = 0.0
        for loops, projected, width, height in placed:
            if cursor_u > 0.0 and cursor_u + width > row_limit:
                cursor_u = 0.0
                cursor_v += row_height
                row_height = 0.0
            projected = projected.copy()
            projected[:, 0] += cursor_u
            projected[:, 1] += cursor_v
            uvs[loops] = projected
            cursor_u += width
            row_height = max(row_height, height)
    layer.uv.foreach_set("vector", uvs.astype(np.float32).reshape(-1))
    mesh.update()
    measured = measure_metric_density(obj, texture_size=size, uv_layer=layer.name)
    return {
        "object": obj.name,
        "faces_unwrapped": written,
        "faces_skipped": skipped,
        "uv_layer": layer.name,
        "density": measured,
    }


def _uv_array(layer, loop_count: int) -> np.ndarray:
    flat = np.empty(loop_count * 2, dtype=np.float32)
    layer.uv.foreach_get("vector", flat)
    return flat.reshape(loop_count, 2).astype(np.float64)


def _world_face_area(points: np.ndarray) -> float:
    return abs(_polygon_area(_project(points)))


def _density_values(
    world: np.ndarray,
    uvs: np.ndarray,
    loop_verts: np.ndarray,
    loop_start: np.ndarray,
    loop_total: np.ndarray,
    size: float,
) -> np.ndarray:
    """Texel density for each face with positive world and UV area.

    Faces are grouped by corner count so a mixed mesh stays vectorized.
    The projection matches the scalar face frame.
    """
    chunks: list[np.ndarray] = []
    if loop_total.size == 0:
        return np.zeros(0, dtype=np.float64)
    for count in np.unique(loop_total):
        corners = int(count)
        if corners < 3:
            continue
        pick = loop_total == corners
        starts = loop_start[pick]
        index = starts[:, None] + np.arange(corners, dtype=np.int32)
        world_area = _areas_uniform(_project_uniform(world[loop_verts[index]]))
        uv_area = _areas_uniform(uvs[index])
        valid = (world_area > _EPS) & (uv_area > _EPS)
        if np.any(valid):
            chunks.append(size * np.sqrt(uv_area[valid] / world_area[valid]))
    if not chunks:
        return np.zeros(0, dtype=np.float64)
    return np.concatenate(chunks)


def measure_metric_density(
    obj,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    faces: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Return min, median, and max world-space texel density for one mesh.

    ``faces`` limits the measurement to those face indices. Omitted, every face
    is measured, and the result matches the previous whole-mesh report.
    """
    size = _require_positive("texture_size", texture_size)
    mesh = obj.data
    layer = mesh.uv_layers.get(uv_layer) if uv_layer else mesh.uv_layers.active
    if layer is None:
        raise ValueError(f"Mesh {obj.name!r} has no UV layer")
    local, loop_verts, loop_start, loop_total = _mesh_arrays(mesh)
    world = _world_vertices(obj, local)
    uvs = _uv_array(layer, len(mesh.loops))
    if faces is not None:
        chosen = []
        seen = set()
        face_count = len(loop_start)
        for item in faces:
            index = int(item)
            if index < 0 or index >= face_count:
                raise ValueError(f"face index {index} is outside the mesh")
            if index not in seen:
                seen.add(index)
                chosen.append(index)
        if not chosen:
            raise ValueError("faces must name at least one face")
        selected = np.asarray(chosen, dtype=np.int32)
        loop_start = loop_start[selected]
        loop_total = loop_total[selected]
    values = _density_values(world, uvs, loop_verts, loop_start, loop_total, size)
    if values.size == 0:
        return {"min": 0.0, "median": 0.0, "max": 0.0, "faces": 0}
    return {
        "min": float(values.min()),
        "median": float(np.median(values)),
        "max": float(values.max()),
        "faces": int(values.size),
    }


def _island_ids(mesh, layer, loop_start: np.ndarray, loop_total: np.ndarray, loop_verts: np.ndarray) -> np.ndarray:
    face_count = len(loop_start)
    parent = np.arange(face_count, dtype=np.int32)

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = int(parent[index])
        return index

    uvs = _uv_array(layer, len(mesh.loops))
    edges: dict[tuple[int, int, int, int, int, int], int] = {}
    for face_index, start in enumerate(loop_start):
        count = int(loop_total[face_index])
        base = int(start)
        for offset in range(count):
            loop_a = base + offset
            loop_b = base + ((offset + 1) % count)
            vert_a = int(loop_verts[loop_a])
            vert_b = int(loop_verts[loop_b])
            uv_a = uvs[loop_a]
            uv_b = uvs[loop_b]
            key_forward = (
                vert_a,
                vert_b,
                int(round(uv_a[0] * 1e6)),
                int(round(uv_a[1] * 1e6)),
                int(round(uv_b[0] * 1e6)),
                int(round(uv_b[1] * 1e6)),
            )
            key_reverse = (
                vert_b,
                vert_a,
                int(round(uv_b[0] * 1e6)),
                int(round(uv_b[1] * 1e6)),
                int(round(uv_a[0] * 1e6)),
                int(round(uv_a[1] * 1e6)),
            )
            other = edges.get(key_reverse)
            if other is None:
                edges[key_forward] = face_index
                continue
            root_a = find(face_index)
            root_b = find(other)
            if root_a != root_b:
                parent[root_b] = root_a
    labels = np.empty(face_count, dtype=np.int32)
    for face_index in range(face_count):
        labels[face_index] = find(face_index)
    return labels


def normalize_metric_object(
    obj,
    density: float,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Scale each existing UV island so its world-space density matches `density`."""
    target = _require_positive("density", density)
    size = _require_positive("texture_size", texture_size)
    mesh = obj.data
    layer = mesh.uv_layers.get(uv_layer) if uv_layer else mesh.uv_layers.active
    if layer is None:
        raise ValueError(f"Mesh {obj.name!r} has no UV layer")
    local, loop_verts, loop_start, loop_total = _mesh_arrays(mesh)
    world = _world_vertices(obj, local)
    labels = _island_ids(mesh, layer, loop_start, loop_total, loop_verts)
    uvs = _uv_array(layer, len(mesh.loops))
    islands: dict[int, list[int]] = {}
    for face_index, label in enumerate(labels):
        islands.setdefault(int(label), []).append(face_index)
    scaled = 0
    uniform = _uniform_loop_count(loop_total)
    face_world_area = None
    face_uv_area = None
    face_index_loops = None
    if uniform is not None:
        corners = uniform
        face_index_loops = loop_start[:, None] + np.arange(corners, dtype=np.int32)
        face_world_area = _areas_uniform(_project_uniform(world[loop_verts[face_index_loops]]))
        face_uv_area = _areas_uniform(uvs[face_index_loops])
    for faces in islands.values():
        if uniform is not None:
            face_ids = np.asarray(faces, dtype=np.int32)
            uv_area = float(face_uv_area[face_ids].sum())
            world_area = float(face_world_area[face_ids].sum())
            loop_ids = face_index_loops[face_ids].reshape(-1)
        else:
            uv_area = 0.0
            world_area = 0.0
            loop_ids = []
            for face_index in faces:
                count = int(loop_total[face_index])
                start = int(loop_start[face_index])
                loops = list(range(start, start + count))
                if count < 3:
                    continue
                uv_area += abs(_polygon_area(uvs[loops]))
                world_area += _world_face_area(world[loop_verts[loops]])
                loop_ids.extend(loops)
        if uv_area <= _EPS or world_area <= _EPS or len(loop_ids) == 0:
            continue
        current = size * math.sqrt(uv_area / world_area)
        factor = target / current
        coords = uvs[loop_ids]
        center = coords.mean(axis=0)
        uvs[loop_ids] = center + (coords - center) * factor
        scaled += 1
    layer.uv.foreach_set("vector", uvs.astype(np.float32).reshape(-1))
    mesh.update()
    return {
        "object": obj.name,
        "islands_scaled": scaled,
        "uv_layer": layer.name,
        "density": measure_metric_density(obj, texture_size=size, uv_layer=layer.name),
    }


def uv_metric(
    objects: Iterable[str],
    *,
    action: str = "unwrap",
    density: float = 512.0,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """MCP entry: unwrap or normalize metric density across named mesh objects."""
    import blinder

    names = [str(name) for name in objects]
    if not names:
        raise ValueError("objects must name at least one mesh")
    if action not in {"unwrap", "normalize"}:
        raise ValueError(f"action must be 'unwrap' or 'normalize', got {action!r}")
    reports = []
    for name in names:
        obj = blinder.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        if action == "unwrap":
            reports.append(
                unwrap_metric_object(obj, density, texture_size=texture_size, uv_layer=uv_layer)
            )
        else:
            reports.append(
                normalize_metric_object(obj, density, texture_size=texture_size, uv_layer=uv_layer)
            )
    medians = [item["density"]["median"] for item in reports if item["density"]["faces"]]
    spread = 0.0 if not medians else float(max(medians) - min(medians))
    result = {
        "ok": True,
        "action": action,
        "density": float(density),
        "texture_size": float(texture_size),
        "objects": reports,
        "median_spread": spread,
    }
    if request_id is not None:
        result["request_id"] = request_id
    return result


DESCRIPTION = (
    "Unwrap or normalize world-space texel density across mesh objects. "
    "unwrap writes one planar island per face at density texels per metre. "
    "normalize scales existing UV islands to that density. "
    "Density is texture_size * sqrt(uv_area / world_area)."
)

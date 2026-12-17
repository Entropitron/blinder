# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""High-to-low maps for ``blinder_sculpt_transfer``.

This wraps the existing bakers. It does not implement a second one.
``normal`` and ambient occlusion go through ``bake_pbr`` with a cage from
``generate_bake_cage``. Curvature is ``bake_geometry`` on the evaluated
sculpt, then ``bake_pbr`` emit onto the low-poly UVs. Displacement is the
signed distance in metres along the low-poly normal, rasterized by
``bake_pbr``'s height pass (Non-Color). The image value is

    metres = (pixel - midlevel) * scale_m

with midlevel 0.5 and ``scale_m`` reported on the map. ``scale_m`` is twice
the peak of samples whose ray hit the high surface, or whose nearest point
lies along the low normal. A ray that travels more than four times farther
than the nearest surface crossed the volume and does not set the scale.
A few far hits above eight times the 99.5th percentile do not either.
"""

from __future__ import annotations

import os
from typing import Any

import numpy as np

from .regions import InputError

_PBR_MAPS = ("normal", "ao")
_DISP_ATTR = "__sculpt_disp"


def _fail(message: str, path: str, details: dict | None = None) -> None:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _drop_object(obj) -> None:
    import blinder

    if obj is None:
        return
    mesh = obj.data
    try:
        blinder.data.objects.remove(obj, do_unlink=True)
    except Exception:
        return
    if mesh is not None and getattr(mesh, "users", 1) == 0:
        try:
            blinder.data.meshes.remove(mesh)
        except Exception:
            return


def _materials(mesh) -> list:
    return list(mesh.materials)


def _set_materials(mesh, materials) -> None:
    mesh.materials.clear()
    for mat in materials:
        mesh.materials.append(mat)


def _drop_material(mat) -> None:
    import blinder

    if mat is not None and getattr(mat, "users", 1) == 0:
        try:
            blinder.data.materials.remove(mat)
        except Exception:
            return


def _link_copy(source):
    """A mesh copy in the same collection, so a baker can select it."""
    import blinder

    dup = source.copy()
    dup.data = source.data.copy()
    dup.matrix_world = source.matrix_world.copy()
    collections = list(source.users_collection)
    collection = collections[0] if collections else blinder.context.scene.collection
    collection.objects.link(dup)
    return dup


def _apply_points(matrix, points: np.ndarray) -> np.ndarray:
    if len(points) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    linear = np.array(matrix, dtype=np.float64)
    hom = np.ones((len(points), 4), dtype=np.float64)
    hom[:, :3] = points
    return (hom @ linear.T)[:, :3]


def _apply_normals(matrix, normals: np.ndarray) -> np.ndarray:
    if len(normals) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    linear = np.array(matrix.to_3x3(), dtype=np.float64)
    try:
        mapped = np.linalg.inv(linear).T
    except np.linalg.LinAlgError:
        mapped = linear
    out = normals @ mapped.T
    lengths = np.linalg.norm(out, axis=1)
    mask = lengths > 1e-12
    out[mask] /= lengths[mask, None]
    out[~mask] = 0.0
    return out


def _world_surface(obj):
    """Object-data triangles in world space. Live coordinates are the evaluated sculpt."""
    from mathutils.bvhtree import BVHTree

    from .mesh import from_object

    arrays = from_object(obj)
    world = _apply_points(obj.matrix_world, arrays.positions)
    triangles = arrays.triangles
    tree = None
    if len(triangles):
        tree = BVHTree.FromPolygons(
            world.tolist(),
            [tuple(int(vertex) for vertex in row) for row in triangles],
            all_triangles=True,
        )
    return world, tree


def _nearest_along(point: np.ndarray, direction: np.ndarray, tree):
    """Signed metres, whether it lies on ``direction``, and the Euclidean span."""
    found = tree.find_nearest(tuple(float(point[axis]) for axis in range(3)))
    if found is None or found[0] is None:
        return None, False, None
    delta = np.array(found[0], dtype=np.float64) - point
    span = float(np.linalg.norm(delta))
    signed = float(np.dot(delta, direction))
    if span < 1e-12:
        return 0.0, True, 0.0
    return signed, abs(signed) / span >= 0.9, span


def _signed_distance(point: np.ndarray, normal: np.ndarray, tree) -> tuple[float, bool]:
    """Metres along ``normal``, and whether that sample may set the map scale.

    A ray hit is trusted when it is the local surface. A ray more than four
    times farther than the nearest point crossed the volume, which is how a
    0.7 m torso hit was setting ``scale_m`` near 1.37. The nearest point is
    then used only when it lies along the normal.
    """
    length = float(np.linalg.norm(normal))
    if tree is None or length < 1e-12:
        return 0.0, False
    direction = normal / length
    best: float | None = None
    eps = 1e-6
    for sign in (1.0, -1.0):
        origin = tuple(float(point[axis] + direction[axis] * sign * eps) for axis in range(3))
        direct = tuple(float(direction[axis] * sign) for axis in range(3))
        hit = tree.ray_cast(origin, direct)
        if hit is None or hit[0] is None or hit[3] is None:
            continue
        dist = sign * (float(hit[3]) + eps)
        if best is None or abs(dist) < abs(best):
            best = dist
    nearest, aligned, span = _nearest_along(point, direction, tree)
    if best is not None and span is not None and span + 1e-9 < abs(best) * 0.25:
        best = None
    if best is not None:
        return float(best), True
    if nearest is None or not aligned:
        return 0.0, False
    return float(nearest), True


def _displacement_peak(distances: np.ndarray, trusted: np.ndarray) -> tuple[float, int]:
    """Peak metres for the displacement scale, and how many samples were dropped.

    Trusted samples set the peak. When the maximum is more than eight times
    the 99.5th percentile, that maximum is a far hit and the percentile is
    the peak instead.
    """
    rejected = int(distances.shape[0] - int(np.count_nonzero(trusted)))
    if not np.any(trusted):
        return 0.0, rejected
    samples = np.abs(distances[trusted])
    samples = samples[np.isfinite(samples)]
    if samples.size == 0:
        return 0.0, rejected
    order = np.sort(samples)
    index = min(order.size - 1, max(0, int(np.ceil(0.995 * order.size)) - 1))
    high = float(order[index])
    peak = float(order[-1])
    if peak > max(high * 8.0, 1e-6):
        peak = high
    return peak, rejected


def _store_colors(mesh, name: str, values: np.ndarray) -> None:
    existing = mesh.color_attributes.get(name)
    if existing is not None:
        mesh.color_attributes.remove(existing)
    layer = mesh.color_attributes.new(name, "FLOAT_COLOR", "POINT")
    for index, value in enumerate(np.asarray(values, dtype=np.float64).tolist()):
        sample = float(value)
        layer.data[index].color = (sample, sample, sample, 1.0)


def _remove_attribute(mesh, name: str) -> None:
    existing = mesh.color_attributes.get(name)
    if existing is not None:
        mesh.color_attributes.remove(existing)


def _displacement_material(attribute: str):
    """A Displacement Height socket fed by one color attribute, for the height bake."""
    import blinder

    mat = blinder.data.materials.new("__sculpt_disp_mat")
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    tree.nodes.new("ShaderNodeOutputMaterial")
    disp = tree.nodes.new("ShaderNodeDisplacement")
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = attribute
    attr.attribute_type = "GEOMETRY"
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(attr.outputs["Color"], separate.inputs["Color"])
    tree.links.new(separate.outputs["Red"], disp.inputs["Height"])
    return mat


def _curvature_material(attribute: str):
    import blinder

    mat = blinder.data.materials.new("__sculpt_curv_mat")
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 1.0
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = attribute
    attr.attribute_type = "GEOMETRY"
    tree.links.new(attr.outputs["Color"], emit.inputs["Color"])
    tree.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    return mat


def _rename_map(path: str, dest_name: str) -> str:
    if not isinstance(path, str) or not path:
        _fail("The bake did not write a file.", "maps", {})
    dest = os.path.join(os.path.dirname(path), dest_name)
    if os.path.abspath(path) != os.path.abspath(dest):
        os.replace(path, dest)
    return dest


def _map_record(path: str, width: int, height: int, extra: dict | None = None) -> dict:
    record = {
        "filepath": os.path.abspath(path),
        "width": int(width),
        "height": int(height),
        "bytes": os.path.getsize(path),
    }
    if extra:
        record.update(extra)
    return record


def _bake_pbr(low, high, output_dir: str, maps: list[str], values: dict, cage_name: str | None, prefix: str):
    from ..bake import bake_pbr

    kwargs: dict[str, Any] = {
        "maps": maps,
        "width": values["width"],
        "height": values["height"],
        "samples": values["samples"],
        "margin": values["margin"],
        "prefix": prefix,
        "normal_convention": values["normal_convention"],
        "cage_extrusion": values["cage_extrusion"] if values["cage_extrusion"] is not None else 0.05,
        "max_ray_distance": values["max_ray_distance"],
    }
    if values["uv_layer"] is not None:
        kwargs["uv_layer"] = values["uv_layer"]
    if high is not None:
        kwargs["source_objects"] = [high]
    if cage_name is not None:
        kwargs["cage_object"] = cage_name
    return bake_pbr(low, output_dir, **kwargs)


def bake_transfer_maps(low, high, maps: list[str], output_dir: str, values: dict) -> dict:
    """Bake ``maps`` from ``high`` onto ``low``. Geometry positions are restored on failure."""
    import blinder

    from ..bake import bake_geometry
    from ..bake_cage import generate_bake_cage

    if low == high:
        _fail("source must be a different mesh from object.", "source", {})
    mesh = low.data
    if not mesh.uv_layers:
        _fail(
            f"{low.name!r} has no UV layer. Unwrap it before baking.",
            "uv_layer",
            {},
        )
    os.makedirs(output_dir, exist_ok=True)
    cage_obj = None
    cage_name = ""
    cage_report: dict[str, Any] = {}
    copy = None
    disp_mat = None
    curv_mat = None
    saved_low = _materials(mesh)
    saved_high = None
    try:
        cage_report = generate_bake_cage(
            low,
            extrusion=values["cage_extrusion"],
            smooth_normals=True,
            clamp_self_intersections=True,
            name=f"__sculpt_cage_{low.name}",
        )
        cage_name = str(cage_report["cage_object"])
        cage_obj = blinder.data.objects.get(cage_name)
        written: dict[str, Any] = {}
        pbr_maps = [name for name in maps if name in _PBR_MAPS]
        if pbr_maps:
            baked = _bake_pbr(low, high, output_dir, pbr_maps, values, cage_name, low.name)
            for name in pbr_maps:
                info = baked["maps"][name]
                written[name] = _map_record(info["filepath"], info["width"], info["height"])
        if "curvature" in maps:
            copy = _link_copy(high)
            if len(copy.data.polygons):
                copy.data.shade_smooth()
            bake_geometry(copy, maps=["curvature"], destination="vertex_color")
            curv_mat = _curvature_material("curvature")
            saved_high = _materials(copy.data)
            _set_materials(copy.data, [curv_mat])
            baked = _bake_pbr(low, copy, output_dir, ["emit"], values, cage_name, f"{low.name}__curv")
            path = _rename_map(baked["maps"]["emit"]["filepath"], f"{low.name}_curvature.png")
            written["curvature"] = _map_record(path, values["width"], values["height"])
        if "displacement" in maps:
            from .ops import vertex_normals

            from .mesh import from_object

            low_arrays = from_object(low)
            low_world = _apply_points(low.matrix_world, low_arrays.positions)
            low_normals = _apply_normals(low.matrix_world, vertex_normals(low_arrays.positions, low_arrays.triangles))
            _high_world, tree = _world_surface(high)
            distances = np.zeros(len(low_world), dtype=np.float64)
            trusted = np.zeros(len(low_world), dtype=bool)
            for index in range(len(low_world)):
                signed, ok = _signed_distance(low_world[index], low_normals[index], tree)
                distances[index] = signed if ok else 0.0
                trusted[index] = ok
            peak, rejected = _displacement_peak(distances, trusted)
            scale_m = peak * 2.0 if peak >= 1e-12 else 1.0
            encoded = np.clip(distances / scale_m + 0.5, 0.0, 1.0)
            _store_colors(mesh, _DISP_ATTR, encoded.astype(np.float32))
            disp_mat = _displacement_material(_DISP_ATTR)
            _set_materials(mesh, [disp_mat])
            baked = _bake_pbr(low, None, output_dir, ["height"], values, None, f"{low.name}__disp")
            path = _rename_map(baked["maps"]["height"]["filepath"], f"{low.name}_displacement.png")
            written["displacement"] = _map_record(
                path,
                values["width"],
                values["height"],
                {
                    "midlevel": 0.5,
                    "scale_m": scale_m,
                    "untrusted_samples": rejected,
                    "encoding": "(pixel - midlevel) * scale_m is metres along the normal",
                },
            )
        return {
            "maps": written,
            "cage": {
                "extrusion_min": cage_report["extrusion_min"],
                "extrusion_max": cage_report["extrusion_max"],
                "extrusion_median": cage_report["extrusion_median"],
            },
        }
    finally:
        _set_materials(mesh, saved_low)
        _remove_attribute(mesh, _DISP_ATTR)
        if copy is not None:
            if saved_high is not None:
                _set_materials(copy.data, saved_high)
            _drop_object(copy)
        _drop_object(cage_obj if cage_obj is not None else blinder.data.objects.get(cage_name))
        _drop_material(disp_mat)
        _drop_material(curv_mat)

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stateless, ID/name-addressed Python API for headless AI-agent 3D workflows.

Design principles:
- Every mutating and inspection function addresses targets explicitly by object name (`str`)
  or `bpy.types.Object` handle — never relying on ambient selection or active-object state.
- Functions use direct `bpy.data` / `bmesh` fast paths wherever possible (avoiding O(N^2)
  `bpy_op_view_layer_update` overhead). When a C operator is invoked under the hood
  (`join`, `apply_modifier`, `apply_transform`, `uv_*`, `export_*`), selection, active object,
  and object mode are scoped and restored on exit.
- `blinder.batch()` defers per-operator depsgraph evaluation via `_bpy._blinder_defer_view_layer_update_set`
  and performs a single view-layer sync on exit.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
from typing import Any, Iterable, Iterator, Sequence

import _bpy
import bmesh
import bpy
import mathutils
from mathutils import Euler, Matrix, Vector

ObjectRef = str | bpy.types.Object
MaterialRef = str | bpy.types.Material
CollectionRef = str | bpy.types.Collection
Vec3 = Sequence[float]

_batch_depth = 0
_batch_prev_deferred = False


# ---------------------------------------------------------------------------
# Batching & Depsgraph Sync
# ---------------------------------------------------------------------------


def sync(
    scene: bpy.types.Scene | None = None,
    view_layer: bpy.types.ViewLayer | None = None,
) -> None:
    """Explicitly flush pending view-layer and depsgraph updates."""
    vl = view_layer
    if vl is None:
        if scene is not None and len(scene.view_layers) > 0:
            vl = scene.view_layers[0]
        else:
            vl = bpy.context.view_layer
    if vl is not None:
        vl.update()


def is_batch_deferred() -> bool:
    """Return True if deferred view-layer depsgraph updates are currently active."""
    fn = getattr(_bpy, "_blinder_defer_view_layer_update_get", None)
    return bool(fn()) if fn is not None else False


def _reset_batch_state(*, flush_if_dirty: bool = True) -> None:
    """Reset module-level batch nesting state and C++ deferral flag (used on worker request exit)."""
    global _batch_depth, _batch_prev_deferred
    set_fn = getattr(_bpy, "_blinder_defer_view_layer_update_set", None)
    was_deferred = _batch_depth > 0 or is_batch_deferred()
    _batch_depth = 0
    _batch_prev_deferred = False
    if set_fn is not None:
        set_fn(False)
    if flush_if_dirty and was_deferred:
        sync()


@contextlib.contextmanager
def batch(*, flush_on_exit: bool = True) -> Iterator[None]:
    """Defer per-`bpy.ops` depsgraph evaluation across a block and sync once on exit.

    Safe to nest. View-layer base/collection lists remain synchronized for every operator,
    while expensive `BKE_scene_graph_update_tagged` rebuilds are collapsed into a single
    update when leaving the outermost `with blinder.batch():` block.
    """
    global _batch_depth, _batch_prev_deferred
    set_fn = getattr(_bpy, "_blinder_defer_view_layer_update_set", None)
    entered = False
    try:
        if _batch_depth == 0 and set_fn is not None:
            _batch_prev_deferred = bool(set_fn(True))
        _batch_depth += 1
        entered = True
        yield
    finally:
        if entered:
            _batch_depth = max(_batch_depth - 1, 0)
            if _batch_depth == 0:
                if set_fn is not None:
                    set_fn(_batch_prev_deferred)
                if flush_on_exit and not _batch_prev_deferred:
                    sync()


# ---------------------------------------------------------------------------
# Reference Resolution & Scoped Context Helpers
# ---------------------------------------------------------------------------


def get_object(target: ObjectRef) -> bpy.types.Object:
    """Resolve an object by name (`str`) or `bpy.types.Object`."""
    if isinstance(target, bpy.types.Object):
        try:
            _ = target.name
        except ReferenceError as exc:
            raise KeyError("Object reference is no longer valid (freed)") from exc
        if target.name not in bpy.data.objects:
            raise KeyError(f"Object {target.name!r} is no longer in bpy.data.objects")
        return target
    if isinstance(target, str):
        obj = bpy.data.objects.get(target)
        if obj is None:
            raise KeyError(f"Object not found: {target!r}")
        return obj
    raise TypeError(f"Expected object name (str) or bpy.types.Object, got {type(target).__name__}")


def _resolve_objects(targets: ObjectRef | Iterable[ObjectRef]) -> list[bpy.types.Object]:
    if isinstance(targets, (str, bpy.types.Object)):
        return [get_object(targets)]
    resolved: list[bpy.types.Object] = []
    seen: set[int] = set()
    for item in targets:
        obj = get_object(item)
        ptr = obj.as_pointer()
        if ptr not in seen:
            seen.add(ptr)
            resolved.append(obj)
    return resolved


def _resolve_collection(collection: CollectionRef | None) -> bpy.types.Collection:
    if collection is None:
        scene = bpy.context.scene
        if scene is None:
            raise RuntimeError("No active scene available")
        return scene.collection
    if isinstance(collection, bpy.types.Collection):
        return collection
    if isinstance(collection, str):
        col = bpy.data.collections.get(collection)
        if col is None:
            col = bpy.data.collections.new(collection)
            bpy.context.scene.collection.children.link(col)
        return col
    raise TypeError(f"Expected collection name or bpy.types.Collection, got {type(collection).__name__}")


def _require_mesh(obj: bpy.types.Object) -> bpy.types.Mesh:
    if obj.type != "MESH" or not isinstance(obj.data, bpy.types.Mesh):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'MESH'")
    return obj.data


def _object_alive_in_view_layer(obj: bpy.types.Object | None, view_layer: bpy.types.ViewLayer) -> bool:
    if obj is None:
        return False
    try:
        name = obj.name
    except ReferenceError:
        return False
    return name in bpy.data.objects and name in view_layer.objects


@contextlib.contextmanager
def _scoped_selection(
    targets: Sequence[bpy.types.Object],
    *,
    active: bpy.types.Object | None = None,
    mode: str = "OBJECT",
) -> Iterator[bpy.types.ViewLayer]:
    """Isolate selection, active object, and mode for an internal `bpy.ops` call and restore on exit."""
    view_layer = bpy.context.view_layer
    if view_layer is None:
        raise RuntimeError("No active view layer available")

    prev_active = view_layer.objects.active
    prev_mode = prev_active.mode if _object_alive_in_view_layer(prev_active, view_layer) else "OBJECT"
    prev_selected = [o for o in view_layer.objects if o.select_get()]

    for obj in targets:
        if obj.name not in view_layer.objects:
            raise ValueError(f"Object {obj.name!r} is not linked to active view layer {view_layer.name!r}")

    target_active = active if active is not None else (targets[0] if targets else None)
    if target_active is not None and target_active.name not in view_layer.objects:
        raise ValueError(
            f"Active target {target_active.name!r} is not linked to active view layer {view_layer.name!r}"
        )

    try:
        if prev_mode != "OBJECT" and _object_alive_in_view_layer(prev_active, view_layer):
            bpy.ops.object.mode_set(mode="OBJECT")

        for obj in view_layer.objects:
            if obj.select_get():
                obj.select_set(False)
        for obj in targets:
            obj.select_set(True)
            if not obj.select_get():
                raise ValueError(
                    f"Object {obj.name!r} could not be selected "
                    "(check hide_viewport, hide_select, or collection visibility)"
                )
        view_layer.objects.active = target_active

        if mode != "OBJECT" and target_active is not None:
            bpy.ops.object.mode_set(mode=mode)

        yield view_layer
    finally:
        cur_active = view_layer.objects.active
        if _object_alive_in_view_layer(cur_active, view_layer) and cur_active.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                pass

        for obj in list(view_layer.objects):
            try:
                if obj.select_get():
                    obj.select_set(False)
            except ReferenceError:
                pass

        for obj in prev_selected:
            if _object_alive_in_view_layer(obj, view_layer):
                obj.select_set(True)

        if _object_alive_in_view_layer(prev_active, view_layer):
            view_layer.objects.active = prev_active
            if prev_mode != "OBJECT":
                try:
                    bpy.ops.object.mode_set(mode=prev_mode)
                except Exception:
                    pass
        else:
            view_layer.objects.active = None


# ---------------------------------------------------------------------------
# Scene & Object Lifecycle
# ---------------------------------------------------------------------------


def list_objects(
    *,
    object_type: str | None = None,
    collection: CollectionRef | None = None,
) -> list[bpy.types.Object]:
    """Return objects deterministically sorted by name, optionally filtered by type or collection."""
    if collection is not None:
        col = _resolve_collection(collection)
        pool = list(col.all_objects)
    else:
        pool = list(bpy.data.objects)
    if object_type is not None:
        pool = [o for o in pool if o.type == object_type]
    pool.sort(key=lambda o: o.name)
    return pool


def delete(
    targets: ObjectRef | Iterable[ObjectRef],
    *,
    purge_data: bool = True,
) -> list[str]:
    """Delete one or more objects directly via `bpy.data` without touching global selection."""
    objs = _resolve_objects(targets)
    deleted_names: list[str] = []
    candidate_data: list[tuple[str, Any]] = []

    for obj in objs:
        deleted_names.append(obj.name)
        if purge_data and obj.data is not None:
            candidate_data.append((obj.type, obj.data))
        bpy.data.objects.remove(obj, do_unlink=True)

    if purge_data:
        _type_collections = {
            "MESH": bpy.data.meshes,
            "CAMERA": bpy.data.cameras,
            "LIGHT": bpy.data.lights,
            "CURVE": bpy.data.curves,
            "CURVES": getattr(bpy.data, "hair_curves", None),
            "ARMATURE": bpy.data.armatures,
            "FONT": bpy.data.curves,
            "SURFACE": bpy.data.curves,
            "META": bpy.data.metaballs,
            "LATTICE": bpy.data.lattices,
            "POINTCLOUD": getattr(bpy.data, "pointclouds", None),
            "VOLUME": getattr(bpy.data, "volumes", None),
            "GREASEPENCIL": getattr(bpy.data, "grease_pencils", None),
        }
        for obj_type, datablock in candidate_data:
            try:
                if datablock.users == 0:
                    coll = _type_collections.get(obj_type)
                    if coll is not None:
                        coll.remove(datablock)
            except ReferenceError:
                pass

    return deleted_names


def duplicate(
    target: ObjectRef,
    *,
    name: str | None = None,
    linked: bool = False,
    location: Vec3 | None = None,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    """Duplicate an object directly via `bpy.data` without altering global selection."""
    src = get_object(target)
    dup = src.copy()
    if not linked and src.data is not None:
        dup.data = src.data.copy()
    if name is not None:
        dup.name = name
    if location is not None:
        dup.location = Vector(location)

    if collection is not None:
        col = _resolve_collection(collection)
        col.objects.link(dup)
    elif src.users_collection:
        for col in src.users_collection:
            col.objects.link(dup)
    else:
        bpy.context.scene.collection.objects.link(dup)

    return dup


def clear_scene(*, purge_orphans: bool = True) -> None:
    """Remove all objects from the current scene and optionally purge orphan data-blocks."""
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    if purge_orphans:
        bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)


# ---------------------------------------------------------------------------
# Procedural Primitives (Pure bmesh / bpy.data — zero bpy.ops overhead)
# ---------------------------------------------------------------------------


def _apply_initial_transform(
    obj: bpy.types.Object,
    location: Vec3,
    rotation: Vec3,
    scale: Vec3,
) -> None:
    obj.location = Vector(location)
    obj.rotation_euler = Euler(rotation, "XYZ")
    obj.scale = Vector(scale)


def _create_bmesh_object(
    name: str,
    builder,
    *,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    collection: CollectionRef | None = None,
    calc_uvs: bool = False,
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    try:
        # bmesh primitive ops only write UVs into a layer that already exists.
        if calc_uvs:
            bm.loops.layers.uv.new("UVMap")
        builder(bm)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    _apply_initial_transform(obj, location, rotation, scale)
    _resolve_collection(collection).objects.link(obj)
    return obj


def create_cube(
    name: str = "Cube",
    *,
    size: float = 2.0,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_cube(bm, size=float(size), calc_uvs=bool(calc_uvs)),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_uv_sphere(
    name: str = "Sphere",
    *,
    radius: float = 1.0,
    segments: int = 32,
    rings: int = 16,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_uvsphere(
            bm,
            u_segments=int(segments),
            v_segments=int(rings),
            radius=float(radius),
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_icosphere(
    name: str = "Icosphere",
    *,
    radius: float = 1.0,
    subdivisions: int = 2,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_icosphere(
            bm,
            subdivisions=int(subdivisions),
            radius=float(radius),
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_cylinder(
    name: str = "Cylinder",
    *,
    radius: float = 1.0,
    depth: float = 2.0,
    segments: int = 32,
    cap_ends: bool = True,
    cap_tris: bool = False,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    r = float(radius)
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_cone(
            bm,
            cap_ends=bool(cap_ends),
            cap_tris=bool(cap_tris),
            segments=int(segments),
            radius1=r,
            radius2=r,
            depth=float(depth),
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_cone(
    name: str = "Cone",
    *,
    radius1: float = 1.0,
    radius2: float = 0.0,
    depth: float = 2.0,
    segments: int = 32,
    cap_ends: bool = True,
    cap_tris: bool = False,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_cone(
            bm,
            cap_ends=bool(cap_ends),
            cap_tris=bool(cap_tris),
            segments=int(segments),
            radius1=float(radius1),
            radius2=float(radius2),
            depth=float(depth),
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_plane(
    name: str = "Plane",
    *,
    size: float = 2.0,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    # `bmesh.ops.create_grid` interprets `size` as half-extent, so divide by 2 for full width.
    half_size = float(size) * 0.5
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_grid(
            bm,
            x_segments=1,
            y_segments=1,
            size=half_size,
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_grid(
    name: str = "Grid",
    *,
    x_segments: int = 10,
    y_segments: int = 10,
    size: float = 2.0,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    calc_uvs: bool = True,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    half_size = float(size) * 0.5
    return _create_bmesh_object(
        name,
        lambda bm: bmesh.ops.create_grid(
            bm,
            x_segments=int(x_segments),
            y_segments=int(y_segments),
            size=half_size,
            calc_uvs=bool(calc_uvs),
        ),
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection,
        calc_uvs=calc_uvs,
    )


def create_mesh(
    name: str,
    vertices: Sequence[Sequence[float]],
    faces: Sequence[Sequence[int]] = (),
    *,
    edges: Sequence[Sequence[int]] = (),
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    """Create a mesh object directly from vertex/edge/face sequences."""
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(vertices, edges, faces)
    mesh.validate(verbose=False)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    _apply_initial_transform(obj, location, rotation, scale)
    _resolve_collection(collection).objects.link(obj)
    return obj


def create_empty(
    name: str = "Empty",
    *,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    display_type: str = "PLAIN_AXES",
    display_size: float = 1.0,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = display_type
    obj.empty_display_size = float(display_size)
    _apply_initial_transform(obj, location, rotation, scale)
    _resolve_collection(collection).objects.link(obj)
    return obj


def look_at(
    target: ObjectRef,
    point: Vec3,
    *,
    track_axis: str = "-Z",
    up_axis: str = "Y",
) -> bpy.types.Object:
    """Orient an object's `rotation_euler` so `track_axis` points at `point`."""
    obj = get_object(target)
    direction = Vector(point) - obj.location
    if direction.length < 1e-9:
        raise ValueError("Cannot orient object toward its own location")
    quat = direction.to_track_quat(track_axis, up_axis)
    obj.rotation_euler = quat.to_euler(obj.rotation_mode if len(obj.rotation_mode) == 3 else "XYZ")
    return obj


def create_camera(
    name: str = "Camera",
    *,
    location: Vec3 = (0.0, -5.0, 2.0),
    rotation: Vec3 | None = None,
    look_at_point: Vec3 | None = (0.0, 0.0, 0.0),
    lens: float = 50.0,
    clip_start: float = 0.1,
    clip_end: float = 1000.0,
    set_active: bool = False,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new(f"{name}_Data")
    cam_data.lens = float(lens)
    cam_data.clip_start = float(clip_start)
    cam_data.clip_end = float(clip_end)
    obj = bpy.data.objects.new(name, cam_data)
    obj.location = Vector(location)
    if rotation is not None:
        obj.rotation_euler = Euler(rotation, "XYZ")
    elif look_at_point is not None:
        _resolve_collection(collection).objects.link(obj)
        look_at(obj, look_at_point)
        if set_active and bpy.context.scene is not None:
            bpy.context.scene.camera = obj
        return obj
    _resolve_collection(collection).objects.link(obj)
    if set_active and bpy.context.scene is not None:
        bpy.context.scene.camera = obj
    return obj


def create_light(
    name: str = "Light",
    *,
    light_type: str = "AREA",
    energy: float = 100.0,
    color: Vec3 = (1.0, 1.0, 1.0),
    location: Vec3 = (0.0, 0.0, 5.0),
    rotation: Vec3 | None = None,
    look_at_point: Vec3 | None = None,
    size: float | None = None,
    collection: CollectionRef | None = None,
) -> bpy.types.Object:
    light_data = bpy.data.lights.new(f"{name}_Data", type=light_type)
    light_data.energy = float(energy)
    light_data.color = tuple(float(c) for c in color[:3])
    if size is not None and hasattr(light_data, "size"):
        light_data.size = float(size)
    obj = bpy.data.objects.new(name, light_data)
    obj.location = Vector(location)
    _resolve_collection(collection).objects.link(obj)
    if rotation is not None:
        obj.rotation_euler = Euler(rotation, "XYZ")
    elif look_at_point is not None:
        look_at(obj, look_at_point)
    return obj


# ---------------------------------------------------------------------------
# Stateless Transforms & Hierarchy
# ---------------------------------------------------------------------------


def set_transform(
    target: ObjectRef,
    *,
    location: Vec3 | None = None,
    rotation: Vec3 | None = None,
    scale: Vec3 | None = None,
) -> bpy.types.Object:
    obj = get_object(target)
    if location is not None:
        obj.location = Vector(location)
    if rotation is not None:
        obj.rotation_euler = Euler(rotation, "XYZ")
    if scale is not None:
        obj.scale = Vector(scale)
    return obj


def apply_transform(
    targets: ObjectRef | Iterable[ObjectRef],
    *,
    location: bool = False,
    rotation: bool = True,
    scale: bool = True,
) -> list[bpy.types.Object]:
    """Bake object transforms into geometry/data without mutating caller selection."""
    objs = _resolve_objects(targets)
    if not objs:
        return []
    with _scoped_selection(objs):
        res = bpy.ops.object.transform_apply(
            location=bool(location),
            rotation=bool(rotation),
            scale=bool(scale),
        )
        if "FINISHED" not in res:
            raise RuntimeError(f"transform_apply failed: {sorted(res)}")
    if is_batch_deferred():
        sync()
    return objs


def set_origin(
    targets: ObjectRef | Iterable[ObjectRef],
    origin: str | Vec3 = "CENTER_OF_MASS",
) -> list[bpy.types.Object]:
    """Set object origin to `'CENTER_OF_MASS'`, `'BOUNDS'`, `'GEOMETRY'`, `'CURSOR'`, or `(x, y, z)`."""
    objs = _resolve_objects(targets)
    if not objs:
        return []

    scene = bpy.context.scene
    prev_cursor = scene.cursor.location.copy() if scene is not None else None
    center_mode = "MEDIAN"

    if isinstance(origin, str):
        key = origin.upper()
        if key == "CENTER_OF_MASS":
            origin_type = "ORIGIN_CENTER_OF_MASS"
        elif key == "BOUNDS":
            origin_type = "ORIGIN_GEOMETRY"
            center_mode = "BOUNDS"
        elif key == "GEOMETRY":
            origin_type = "ORIGIN_GEOMETRY"
        elif key == "CURSOR":
            origin_type = "ORIGIN_CURSOR"
        else:
            origin_type = origin
    else:
        if scene is None:
            raise RuntimeError("No active scene for cursor-based origin placement")
        scene.cursor.location = Vector(origin)
        origin_type = "ORIGIN_CURSOR"

    try:
        with _scoped_selection(objs):
            res = bpy.ops.object.origin_set(type=origin_type, center=center_mode)
            if "FINISHED" not in res:
                raise RuntimeError(f"origin_set({origin_type!r}) failed: {sorted(res)}")
    finally:
        if prev_cursor is not None and not isinstance(origin, str) and scene is not None:
            scene.cursor.location = prev_cursor
    if is_batch_deferred():
        sync()
    return objs


def set_parent(
    child: ObjectRef,
    parent: ObjectRef,
    *,
    keep_transform: bool = True,
) -> bpy.types.Object:
    """Parent `child` to `parent` using pure `bpy.data` matrix math (zero `bpy.ops`)."""
    child_obj = get_object(child)
    parent_obj = get_object(parent)
    if child_obj == parent_obj:
        raise ValueError(f"Cannot parent {child_obj.name!r} to itself")

    if keep_transform:
        sync()
        child_world = child_obj.matrix_world.copy()
        child_obj.parent = parent_obj
        child_obj.matrix_parent_inverse = parent_obj.matrix_world.inverted()
        child_obj.matrix_world = child_world
    else:
        child_obj.parent = parent_obj
        child_obj.matrix_parent_inverse = Matrix.Identity(4)
    return child_obj


def clear_parent(
    child: ObjectRef,
    *,
    keep_transform: bool = True,
) -> bpy.types.Object:
    """Clear `child`'s parent using pure `bpy.data` matrix math (zero `bpy.ops`)."""
    child_obj = get_object(child)
    if child_obj.parent is None:
        return child_obj
    if keep_transform:
        sync()
        child_world = child_obj.matrix_world.copy()
        child_obj.parent = None
        child_obj.matrix_parent_inverse = Matrix.Identity(4)
        child_obj.matrix_world = child_world
    else:
        child_obj.parent = None
        child_obj.matrix_parent_inverse = Matrix.Identity(4)
    return child_obj


# ---------------------------------------------------------------------------
# Stateless Modifiers, Mesh Operations, Shading, & UVs
# ---------------------------------------------------------------------------


def add_modifier(
    target: ObjectRef,
    mod_type: str,
    *,
    name: str | None = None,
    **props: Any,
) -> bpy.types.Modifier:
    """Add a modifier to `target` and set keyword properties cleanly."""
    obj = get_object(target)
    mod_name = name if name is not None else mod_type.title()
    mod = obj.modifiers.new(name=mod_name, type=mod_type)
    if mod is None:
        raise RuntimeError(f"Failed to add modifier type {mod_type!r} to {obj.name!r}")
    for key, val in props.items():
        if not hasattr(mod, key):
            raise AttributeError(f"Modifier {mod.type!r} has no attribute {key!r}")
        setattr(mod, key, val)
    return mod


def apply_modifier(target: ObjectRef, modifier_name: str) -> bpy.types.Object:
    """Apply a named modifier on `target` without mutating caller selection or mode."""
    obj = get_object(target)
    if modifier_name not in obj.modifiers:
        raise KeyError(f"Modifier {modifier_name!r} not found on {obj.name!r}")
    with _scoped_selection([obj], active=obj):
        res = bpy.ops.object.modifier_apply(modifier=modifier_name)
        if "FINISHED" not in res:
            raise RuntimeError(f"modifier_apply({modifier_name!r}) failed: {sorted(res)}")
    if is_batch_deferred():
        sync()
    return obj


def apply_all_modifiers(target: ObjectRef) -> bpy.types.Object:
    """Apply all modifiers on `target` in stack order without mutating caller selection."""
    obj = get_object(target)
    mod_names = [m.name for m in obj.modifiers]
    if not mod_names:
        return obj
    with _scoped_selection([obj], active=obj):
        for mod_name in mod_names:
            res = bpy.ops.object.modifier_apply(modifier=mod_name)
            if "FINISHED" not in res:
                raise RuntimeError(f"modifier_apply({mod_name!r}) failed: {sorted(res)}")
    if is_batch_deferred():
        sync()
    return obj


def join(
    targets: Sequence[ObjectRef],
    *,
    name: str | None = None,
) -> bpy.types.Object:
    """Join multiple objects into the first target without touching global selection."""
    objs = _resolve_objects(targets)
    if len(objs) < 2:
        raise ValueError("join() requires at least 2 distinct objects")
    primary = objs[0]
    with _scoped_selection(objs, active=primary):
        res = bpy.ops.object.join()
        if "FINISHED" not in res:
            raise RuntimeError(f"object.join failed: {sorted(res)}")
    if name is not None:
        primary.name = name
    if is_batch_deferred():
        sync()
    return primary


def shade_smooth(
    targets: ObjectRef | Iterable[ObjectRef],
    *,
    smooth: bool = True,
) -> list[bpy.types.Object]:
    """Set polygon smooth/flat shading directly on mesh data (zero `bpy.ops`, zero LFS dependency)."""
    objs = _resolve_objects(targets)
    flag = bool(smooth)
    for obj in objs:
        mesh = _require_mesh(obj)
        if len(mesh.polygons) > 0:
            if flag:
                mesh.shade_smooth()
            else:
                mesh.shade_flat()
            mesh.update()
    return objs


def recalc_normals(target: ObjectRef, *, inside: bool = False) -> bpy.types.Object:
    """Recalculate consistent face normals via pure `bmesh` (zero mode-switch or selection side effects)."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        if inside:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return obj


def merge_by_distance(target: ObjectRef, *, distance: float = 1e-4) -> bpy.types.Object:
    """Weld vertices within `distance` via pure `bmesh`."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=float(distance))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return obj


def triangulate(
    target: ObjectRef,
    *,
    quad_method: str = "BEAUTY",
    ngon_method: str = "BEAUTY",
) -> bpy.types.Object:
    """Triangulate a mesh via pure `bmesh`."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(
            bm,
            faces=bm.faces,
            quad_method=quad_method,
            ngon_method=ngon_method,
        )
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return obj


def uv_smart_project(
    target: ObjectRef,
    *,
    angle_limit_deg: float = 66.0,
    island_margin: float = 0.02,
    area_weight: float = 0.0,
    correct_aspect: bool = True,
    scale_to_bounds: bool = False,
    uv_layer: str | None = None,
) -> bpy.types.Object:
    """Run Smart UV Project on `target` in an isolated Edit-mode scope."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if uv_layer is not None:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
    elif not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")

    with _scoped_selection([obj], active=obj, mode="EDIT"):
        bpy.ops.mesh.select_all(action="SELECT")
        res = bpy.ops.uv.smart_project(
            angle_limit=math.radians(float(angle_limit_deg)),
            island_margin=float(island_margin),
            area_weight=float(area_weight),
            correct_aspect=bool(correct_aspect),
            scale_to_bounds=bool(scale_to_bounds),
        )
        if "FINISHED" not in res:
            raise RuntimeError(f"uv.smart_project failed: {sorted(res)}")
    return obj


def uv_unwrap(
    target: ObjectRef,
    *,
    method: str = "ANGLE_BASED",
    margin: float = 0.001,
    correct_aspect: bool = True,
    uv_layer: str | None = None,
) -> bpy.types.Object:
    """Run conformal/angle-based UV unwrap on `target` in an isolated Edit-mode scope."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if uv_layer is not None:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
    elif not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")

    with _scoped_selection([obj], active=obj, mode="EDIT"):
        bpy.ops.mesh.select_all(action="SELECT")
        res = bpy.ops.uv.unwrap(
            method=method,
            margin=float(margin),
            correct_aspect=bool(correct_aspect),
        )
        if "FINISHED" not in res:
            raise RuntimeError(f"uv.unwrap failed: {sorted(res)}")
    return obj


def uv_pack_islands(
    target: ObjectRef,
    *,
    margin: float = 0.01,
    rotate: bool = True,
    scale: bool = True,
) -> bpy.types.Object:
    """Pack UV islands for `target` in an isolated Edit-mode scope."""
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if not mesh.uv_layers:
        raise ValueError(f"Mesh {obj.name!r} has no UV layer to pack")
    with _scoped_selection([obj], active=obj, mode="EDIT"):
        bpy.ops.mesh.select_all(action="SELECT")
        res = bpy.ops.uv.pack_islands(
            rotate=bool(rotate),
            scale=bool(scale),
            margin=float(margin),
        )
        if "FINISHED" not in res:
            raise RuntimeError(f"uv.pack_islands failed: {sorted(res)}")
    return obj


# ---------------------------------------------------------------------------
# Stateless PBR Materials
# ---------------------------------------------------------------------------


def _rgba(color: Sequence[float]) -> tuple[float, float, float, float]:
    vals = [float(c) for c in color]
    if len(vals) == 3:
        return (vals[0], vals[1], vals[2], 1.0)
    if len(vals) == 4:
        return (vals[0], vals[1], vals[2], vals[3])
    raise ValueError(f"Expected 3- or 4-component color, got {len(vals)} components")


def create_pbr_material(
    name: str,
    *,
    base_color: Sequence[float] = (0.8, 0.8, 0.8, 1.0),
    metallic: float = 0.0,
    roughness: float = 0.5,
    ior: float = 1.5,
    alpha: float = 1.0,
    emission: Sequence[float] | None = None,
    emission_strength: float = 0.0,
    replace: bool = False,
) -> bpy.types.Material:
    """Create (or update when `replace=True`) a Principled BSDF PBR material."""
    mat = bpy.data.materials.get(name) if replace else None
    if mat is None:
        mat = bpy.data.materials.new(name=name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nt.nodes.clear()
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bsdf.inputs["Base Color"].default_value = _rgba(base_color)
    bsdf.inputs["Metallic"].default_value = float(metallic)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = float(ior)
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = float(alpha)
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = _rgba(emission)
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = float(emission_strength)
    return mat


def assign_material(
    targets: ObjectRef | Iterable[ObjectRef],
    material: MaterialRef,
    *,
    slot: int | None = None,
) -> list[bpy.types.Object]:
    """Assign a material (by name or `bpy.types.Material`) to one or more objects."""
    if isinstance(material, str):
        mat = bpy.data.materials.get(material)
        if mat is None:
            raise KeyError(f"Material not found: {material!r}")
    elif isinstance(material, bpy.types.Material):
        mat = material
    else:
        raise TypeError(f"Expected material name or bpy.types.Material, got {type(material).__name__}")

    objs = _resolve_objects(targets)
    for obj in objs:
        data = obj.data
        if data is None or not hasattr(data, "materials"):
            raise TypeError(f"Object {obj.name!r} (type {obj.type!r}) does not support materials")
        if slot is None:
            if len(data.materials) == 0:
                data.materials.append(mat)
            else:
                data.materials[0] = mat
        else:
            if slot < 0:
                raise IndexError(f"Material slot index must be non-negative, got {slot}")
            while len(data.materials) <= slot:
                data.materials.append(None)
            data.materials[slot] = mat
    return objs


# ---------------------------------------------------------------------------
# Stateless Geometry & Scene Inspection
# ---------------------------------------------------------------------------


def bounds(
    target: ObjectRef,
    *,
    world_space: bool = True,
    evaluated: bool = True,
    _depsgraph: bpy.types.Depsgraph | None = None,
) -> dict[str, list[float]]:
    """Compute axis-aligned bounding box `{min, max, center, dimensions}` for `target`."""
    obj = get_object(target)
    if _depsgraph is None and (world_space or evaluated):
        sync()
    if evaluated:
        depsgraph = _depsgraph if _depsgraph is not None else bpy.context.evaluated_depsgraph_get()
        src = obj.evaluated_get(depsgraph)
    else:
        src = obj

    corners = [Vector(c) for c in src.bound_box]
    if world_space:
        mat = src.matrix_world
        corners = [mat @ c for c in corners]

    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    bmin = [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6)]
    bmax = [round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)]
    center = [round((bmin[i] + bmax[i]) * 0.5, 6) for i in range(3)]
    dims = [round(bmax[i] - bmin[i], 6) for i in range(3)]
    return {"min": bmin, "max": bmax, "center": center, "dimensions": dims}


def inspect_object(
    target: ObjectRef,
    *,
    evaluated: bool = True,
    _depsgraph: bpy.types.Depsgraph | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable structural report for one object."""
    obj = get_object(target)
    if _depsgraph is None:
        sync()
    if evaluated:
        depsgraph = _depsgraph if _depsgraph is not None else bpy.context.evaluated_depsgraph_get()
        obj_eval = obj.evaluated_get(depsgraph)
    else:
        depsgraph = _depsgraph
        obj_eval = obj

    info: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "parent": obj.parent.name if obj.parent is not None else None,
        "children": sorted(c.name for c in obj.children),
        "collections": sorted(c.name for c in obj.users_collection),
        "location": [round(float(v), 6) for v in obj.location],
        "rotation_euler": [round(float(v), 6) for v in obj.rotation_euler],
        "scale": [round(float(v), 6) for v in obj.scale],
        "world_location": [round(float(v), 6) for v in obj_eval.matrix_world.translation],
        "bounds_world": bounds(obj, world_space=True, evaluated=evaluated, _depsgraph=depsgraph),
        "modifiers": [{"name": m.name, "type": m.type} for m in obj.modifiers],
        "materials": [m.name if m is not None else None for m in getattr(obj.data, "materials", ())],
    }

    if obj.type == "MESH" and obj.data is not None:
        mesh = obj.data
        tri_count = sum(max(len(p.vertices) - 2, 0) for p in mesh.polygons)
        info["mesh"] = {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
            "triangles": tri_count,
            "uv_layers": [uv.name for uv in mesh.uv_layers],
            "active_uv_layer": mesh.uv_layers.active.name if mesh.uv_layers.active else None,
            "color_attributes": [a.name for a in mesh.color_attributes],
        }
        if evaluated and obj.modifiers:
            eval_mesh = obj_eval.to_mesh()
            try:
                eval_tris = sum(max(len(p.vertices) - 2, 0) for p in eval_mesh.polygons)
                info["evaluated_mesh"] = {
                    "vertices": len(eval_mesh.vertices),
                    "edges": len(eval_mesh.edges),
                    "polygons": len(eval_mesh.polygons),
                    "triangles": eval_tris,
                }
            finally:
                obj_eval.to_mesh_clear()

    return info


# ---------------------------------------------------------------------------
# Stateless Asset Exports
# ---------------------------------------------------------------------------


def _run_scoped_export(
    op_fn,
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None,
    selection_kwarg: str,
    kwargs: dict[str, Any],
) -> str:
    params = dict(kwargs)
    params["filepath"] = str(filepath)
    if targets is not None:
        objs = _resolve_objects(targets)
        if not objs:
            raise ValueError("targets must not be empty; pass targets=None to export the entire scene")
        params[selection_kwarg] = True
        with _scoped_selection(objs):
            res = op_fn(**params)
    else:
        res = op_fn(**params)
    if "FINISHED" not in res:
        raise RuntimeError(f"Export to {filepath!r} did not finish: {sorted(res)}")
    return str(filepath)


def export_gltf(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    export_format: str = "GLB",
    **kwargs: Any,
) -> str:
    params = dict(kwargs)
    params.setdefault("export_format", export_format)
    return _run_scoped_export(
        bpy.ops.export_scene.gltf,
        filepath,
        targets=targets,
        selection_kwarg="use_selection",
        kwargs=params,
    )


def export_obj(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    **kwargs: Any,
) -> str:
    return _run_scoped_export(
        bpy.ops.wm.obj_export,
        filepath,
        targets=targets,
        selection_kwarg="export_selected_objects",
        kwargs=kwargs,
    )


def export_stl(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    **kwargs: Any,
) -> str:
    return _run_scoped_export(
        bpy.ops.wm.stl_export,
        filepath,
        targets=targets,
        selection_kwarg="export_selected_objects",
        kwargs=kwargs,
    )


def export_ply(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    **kwargs: Any,
) -> str:
    return _run_scoped_export(
        bpy.ops.wm.ply_export,
        filepath,
        targets=targets,
        selection_kwarg="export_selected_objects",
        kwargs=kwargs,
    )


def export_fbx(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    **kwargs: Any,
) -> str:
    return _run_scoped_export(
        bpy.ops.export_scene.fbx,
        filepath,
        targets=targets,
        selection_kwarg="use_selection",
        kwargs=kwargs,
    )


def _usd_operator_registered(py_id: str) -> bool:
    """True when this build compiled in the named USD operator.

    C operators are not exposed as bpy.types classes. ``bpy.ops`` still
    synthesizes a callable for an unknown id, so registration has to be
    confirmed with ``get_rna_type()`` (KeyError when WITH_USD is off).
    """
    if not bool(getattr(bpy.app.build_options, "usd", False)):
        return False
    cat_name, op_name = py_id.split(".", 1)
    cat = getattr(bpy.ops, cat_name, None)
    op_fn = getattr(cat, op_name, None) if cat is not None else None
    if op_fn is None:
        return False
    try:
        op_fn.get_rna_type()
    except (AttributeError, KeyError, RuntimeError):
        return False
    return True


def export_usd(
    filepath: str,
    *,
    targets: ObjectRef | Iterable[ObjectRef] | None = None,
    **kwargs: Any,
) -> str:
    if not _usd_operator_registered("wm.usd_export"):
        raise RuntimeError(
            "USD export is not available in this Blinder build (WITH_USD=OFF). "
            "Rebuild with -DWITH_USD=ON to enable USD/USDZ export."
        )
    return _run_scoped_export(
        bpy.ops.wm.usd_export,
        filepath,
        targets=targets,
        selection_kwarg="selected_objects_only",
        kwargs=kwargs,
    )


_IMPORT_EXT_MAP: dict[str, str] = {
    ".glb": "GLTF",
    ".gltf": "GLTF",
    ".obj": "OBJ",
    ".stl": "STL",
    ".ply": "PLY",
    ".fbx": "FBX",
    ".usd": "USD",
    ".usda": "USD",
    ".usdc": "USD",
    ".usdz": "USD",
}


def import_asset(
    filepath: str,
    *,
    format: str = "AUTO",
    collection: str | bpy.types.Collection | None = None,
    options: dict[str, Any] | None = None,
) -> list[bpy.types.Object]:
    """Import an external 3D asset (glTF/GLB, OBJ, STL, PLY, FBX, USD) without mutating selection state.

    Returns the list of newly imported objects sorted by name.
    """
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Asset file not found: {abs_path!r}")

    fmt = str(format).upper().strip()
    if fmt == "AUTO":
        ext = os.path.splitext(abs_path)[1].lower()
        fmt = _IMPORT_EXT_MAP.get(ext, "")
        if not fmt:
            raise ValueError(
                f"Cannot infer import format from extension {ext!r}; "
                f"supported extensions: {sorted(_IMPORT_EXT_MAP)}"
            )

    if fmt == "USD":
        if not _usd_operator_registered("wm.usd_import"):
            raise RuntimeError(
                "USD import is not available in this Blinder build (WITH_USD=OFF). "
                "Rebuild with -DWITH_USD=ON to enable USD/USDZ import."
            )
        op = bpy.ops.wm.usd_import
    elif fmt == "GLTF":
        op = bpy.ops.import_scene.gltf
    elif fmt == "OBJ":
        op = bpy.ops.wm.obj_import
    elif fmt == "STL":
        op = bpy.ops.wm.stl_import
    elif fmt == "PLY":
        op = bpy.ops.wm.ply_import
    elif fmt == "FBX":
        op = bpy.ops.import_scene.fbx
    else:
        raise ValueError(f"Unsupported import format {format!r}; expected AUTO, GLTF, OBJ, STL, PLY, FBX, or USD")

    params: dict[str, Any] = dict(options or {})
    params["filepath"] = abs_path

    before_ptrs = {o.as_pointer() for o in bpy.data.objects}
    with _scoped_selection([]):
        res = op(**params)
        if "FINISHED" not in res:
            raise RuntimeError(f"Import ({fmt}) of {abs_path!r} failed: {sorted(res)}")

    imported = [o for o in bpy.data.objects if o.as_pointer() not in before_ptrs]
    imported.sort(key=lambda o: o.name)

    if collection is not None and imported:
        target_col = _resolve_collection(collection)
        for obj in imported:
            for col in list(obj.users_collection):
                col.objects.unlink(obj)
            target_col.objects.link(obj)

    sync()
    return imported


def open_blend(filepath: str) -> dict[str, Any]:
    """Open an existing `.blend` file into the current headless Blinder session."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f".blend file not found: {abs_path!r}")

    res = bpy.ops.wm.open_mainfile(filepath=abs_path, load_ui=False)
    if "FINISHED" not in res:
        raise RuntimeError(f"open_mainfile({abs_path!r}) failed: {sorted(res)}")

    sync()
    scene = bpy.context.scene
    objs = sorted(scene.objects, key=lambda o: o.name) if scene is not None else []
    return {
        "filepath": abs_path,
        "scene_name": scene.name if scene is not None else None,
        "object_count": len(objs),
        "mesh_count": sum(1 for o in objs if o.type == "MESH"),
        "material_count": len(bpy.data.materials),
        "objects": [{"name": o.name, "type": o.type} for o in objs],
    }


def save_blend(
    filepath: str,
    *,
    compress: bool = True,
    pack_resources: bool = False,
    copy: bool = False,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Save the current Blinder session to a `.blend` file and return file metadata + SHA-256."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if create_dirs:
        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    if pack_resources:
        bpy.ops.file.pack_all()

    res = bpy.ops.wm.save_as_mainfile(
        filepath=abs_path,
        compress=bool(compress),
        copy=bool(copy),
    )
    if "FINISHED" not in res:
        raise RuntimeError(f"save_as_mainfile({abs_path!r}) failed: {sorted(res)}")

    h = hashlib.sha256()
    with open(abs_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)

    return {
        "filepath": abs_path,
        "bytes": os.path.getsize(abs_path),
        "sha256": h.hexdigest(),
        "compressed": bool(compress),
        "packed_resources": bool(pack_resources),
        "copy": bool(copy),
    }


__all__ = [
    "add_modifier",
    "apply_all_modifiers",
    "apply_modifier",
    "apply_transform",
    "assign_material",
    "batch",
    "bounds",
    "clear_parent",
    "clear_scene",
    "create_camera",
    "create_cone",
    "create_cube",
    "create_cylinder",
    "create_empty",
    "create_grid",
    "create_icosphere",
    "create_light",
    "create_mesh",
    "create_pbr_material",
    "create_plane",
    "create_uv_sphere",
    "delete",
    "duplicate",
    "export_fbx",
    "export_gltf",
    "export_obj",
    "export_ply",
    "export_stl",
    "export_usd",
    "get_object",
    "import_asset",
    "inspect_object",
    "is_batch_deferred",
    "join",
    "list_objects",
    "look_at",
    "merge_by_distance",
    "open_blend",
    "recalc_normals",
    "save_blend",
    "set_origin",
    "set_parent",
    "set_transform",
    "shade_smooth",
    "sync",
    "triangulate",
    "uv_pack_islands",
    "uv_smart_project",
    "uv_unwrap",
]

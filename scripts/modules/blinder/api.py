# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stateless, ID/name-addressed Python API for headless AI-agent 3D workflows.

Design principles:
- Every mutating and inspection function addresses targets explicitly by object name (`str`)
  or `blinder.types.Object` handle — never relying on ambient selection or active-object state.
- Functions use direct `blinder.data` / `bmesh` fast paths wherever possible (avoiding O(N^2)
  `bpy_op_view_layer_update` overhead). When a C operator is invoked under the hood
  (`join`, `apply_modifier`, `apply_transform`, `uv_*`, `export_*`), selection, active object,
  and object mode are scoped and restored on exit.
- `blinder.batch()` defers per-operator depsgraph evaluation via `_bpy._blinder_defer_view_layer_update_set`
  and performs a single view-layer sync on exit.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
from typing import Any, Iterable, Iterator, Sequence

import _bpy
import bmesh
import blinder
import blinder
import mathutils
from mathutils import Euler, Matrix, Vector

ObjectRef = str | blinder.types.Object
MaterialRef = str | blinder.types.Material
CollectionRef = str | blinder.types.Collection
Vec3 = Sequence[float]

_batch_depth = 0
_batch_prev_deferred = False


# ---------------------------------------------------------------------------
# Batching & Depsgraph Sync
# ---------------------------------------------------------------------------


def sync(
    scene: blinder.types.Scene | None = None,
    view_layer: blinder.types.ViewLayer | None = None,
) -> None:
    """Explicitly flush pending view-layer and depsgraph updates."""
    vl = view_layer
    if vl is None:
        if scene is not None and len(scene.view_layers) > 0:
            vl = scene.view_layers[0]
        else:
            vl = blinder.context.view_layer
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
    """Defer per-`blinder.ops` depsgraph evaluation across a block and sync once on exit.

    Safe to nest. View-layer base/collection lists remain synchronized for every operator,
    while expensive `BLK_scene_graph_update_tagged` rebuilds are collapsed into a single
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


def get_object(target: ObjectRef) -> blinder.types.Object:
    """Resolve an object by name (`str`) or `blinder.types.Object`."""
    import blinder
    if isinstance(target, blinder.types.Object):
        try:
            _ = target.name
        except ReferenceError as exc:
            raise KeyError("Object reference is no longer valid (freed)") from exc
        if target.name not in blinder.data.objects:
            raise KeyError(f"Object {target.name!r} is no longer in blinder.data.objects")
        return target
    if isinstance(target, str):
        obj = blinder.data.objects.get(target)
        if obj is None:
            raise KeyError(f"Object not found: {target!r}")
        return obj
    raise TypeError(f"Expected object name (str) or blinder.types.Object, got {type(target).__name__}")


def _resolve_objects(targets: ObjectRef | Iterable[ObjectRef]) -> list[blinder.types.Object]:
    import blinder
    if isinstance(targets, (str, blinder.types.Object)):
        return [get_object(targets)]
    resolved: list[blinder.types.Object] = []
    seen: set[int] = set()
    for item in targets:
        obj = get_object(item)
        ptr = obj.as_pointer()
        if ptr not in seen:
            seen.add(ptr)
            resolved.append(obj)
    return resolved


def _resolve_collection(collection: CollectionRef | None) -> blinder.types.Collection:
    import blinder
    if collection is None:
        scene = blinder.context.scene
        if scene is None:
            raise RuntimeError("No active scene available")
        return scene.collection
    if isinstance(collection, blinder.types.Collection):
        return collection
    if isinstance(collection, str):
        col = blinder.data.collections.get(collection)
        if col is None:
            col = blinder.data.collections.new(collection)
            blinder.context.scene.collection.children.link(col)
        return col
    raise TypeError(f"Expected collection name or blinder.types.Collection, got {type(collection).__name__}")


def _require_mesh(obj: blinder.types.Object) -> blinder.types.Mesh:
    import blinder
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        raise TypeError(f"Object {obj.name!r} is type {obj.type!r}, expected 'MESH'")
    return obj.data


def _object_alive_in_view_layer(obj: blinder.types.Object | None, view_layer: blinder.types.ViewLayer) -> bool:
    if obj is None:
        return False
    try:
        name = obj.name
    except ReferenceError:
        return False
    return name in blinder.data.objects and name in view_layer.objects


@contextlib.contextmanager
def _scoped_selection(
    targets: Sequence[blinder.types.Object],
    *,
    active: blinder.types.Object | None = None,
    mode: str = "OBJECT",
) -> Iterator[blinder.types.ViewLayer]:
    """Isolate selection, active object, and mode for an internal `blinder.ops` call and restore on exit."""
    import blinder
    view_layer = blinder.context.view_layer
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
            blinder.ops.object.mode_set(mode="OBJECT")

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
            blinder.ops.object.mode_set(mode=mode)

        yield view_layer
    finally:
        cur_active = view_layer.objects.active
        if _object_alive_in_view_layer(cur_active, view_layer) and cur_active.mode != "OBJECT":
            try:
                blinder.ops.object.mode_set(mode="OBJECT")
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
                    blinder.ops.object.mode_set(mode=prev_mode)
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
) -> list[blinder.types.Object]:
    """Return objects deterministically sorted by name, optionally filtered by type or collection."""
    if collection is not None:
        col = _resolve_collection(collection)
        pool = list(col.all_objects)
    else:
        pool = list(blinder.data.objects)
    if object_type is not None:
        pool = [o for o in pool if o.type == object_type]
    pool.sort(key=lambda o: o.name)
    return pool


def delete(
    targets: ObjectRef | Iterable[ObjectRef],
    *,
    purge_data: bool = True,
) -> list[str]:
    """Delete one or more objects directly via `blinder.data` without touching global selection."""
    objs = _resolve_objects(targets)
    deleted_names: list[str] = []
    candidate_data: list[tuple[str, Any]] = []

    for obj in objs:
        deleted_names.append(obj.name)
        if purge_data and obj.data is not None:
            candidate_data.append((obj.type, obj.data))
        blinder.data.objects.remove(obj, do_unlink=True)

    if purge_data:
        _type_collections = {
            "MESH": blinder.data.meshes,
            "CAMERA": blinder.data.cameras,
            "LIGHT": blinder.data.lights,
            "CURVE": blinder.data.curves,
            "CURVES": getattr(blinder.data, "hair_curves", None),
            "ARMATURE": blinder.data.armatures,
            "FONT": blinder.data.curves,
            "SURFACE": blinder.data.curves,
            "META": blinder.data.metaballs,
            "LATTICE": blinder.data.lattices,
            "POINTCLOUD": getattr(blinder.data, "pointclouds", None),
            "VOLUME": getattr(blinder.data, "volumes", None),
            "GREASEPENCIL": getattr(blinder.data, "grease_pencils", None),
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


def _unshare_groom_node_group(obj: blinder.types.Object) -> None:
    """Give a copied groom its own hair node group.

    Object copy keeps the modifier's node group pointer. Both grooms then run
    one tree. The copy must own the group before either object is evaluated
    again or the original is removed.
    """
    if obj.type != "CURVES":
        return
    for modifier in obj.modifiers:
        group = getattr(modifier, "node_group", None)
        if group is None:
            continue
        if not any(
            str(getattr(node, "bl_idname", "")).startswith("GeometryNodeBlinderHair")
            for node in group.nodes
        ):
            continue
        modifier.node_group = group.copy()


def duplicate(
    target: ObjectRef,
    *,
    name: str | None = None,
    linked: bool = False,
    location: Vec3 | None = None,
    collection: CollectionRef | None = None,
    animation: str = "keep",
) -> blinder.types.Object:
    """Duplicate an object directly via `blinder.data` without altering global selection.

    `animation` defaults to `keep`, which matches `Object.copy()`: the duplicate
    shares the source action. A later assignment such as `dup.hide_render = True`
    is overwritten when the frame changes and that property is keyed. Pass
    `animation="clear"` to drop the duplicate's animation data so those
    assignments stay in effect. The source action is left unchanged.
    """
    if animation not in {"keep", "clear"}:
        raise ValueError(f"animation must be 'keep' or 'clear', got {animation!r}")
    src = get_object(target)
    dup = src.copy()
    if not linked and src.data is not None:
        dup.data = src.data.copy()
    if animation == "clear" and dup.animation_data is not None:
        dup.animation_data_clear()
    _unshare_groom_node_group(dup)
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
        blinder.context.scene.collection.objects.link(dup)

    return dup


def clear_scene(*, purge_orphans: bool = True) -> None:
    """Remove all objects from the current scene and optionally purge orphan data-blocks."""
    for obj in list(blinder.data.objects):
        blinder.data.objects.remove(obj, do_unlink=True)
    if blinder.context.scene is not None and "blinder_scene_ir" in blinder.context.scene:
        del blinder.context.scene["blinder_scene_ir"]
    from .solid import clear as clear_solids

    clear_solids()
    if purge_orphans:
        blinder.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)


# ---------------------------------------------------------------------------
# Procedural Primitives (Pure bmesh / blinder.data — zero blinder.ops overhead)
# ---------------------------------------------------------------------------


def _apply_initial_transform(
    obj: blinder.types.Object,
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
) -> blinder.types.Object:
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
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
    obj = blinder.data.objects.new(name, mesh)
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
    """Create a mesh object directly from vertex/edge/face sequences."""
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(vertices, edges, faces)
    mesh.validate(verbose=False)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    _apply_initial_transform(obj, location, rotation, scale)
    _resolve_collection(collection).objects.link(obj)
    return obj


def create_metaball(
    name: str = "Metaball",
    *,
    elements: Sequence[dict[str, Any]] | None = None,
    threshold: float = 0.6,
    resolution: float = 0.4,
    render_resolution: float | None = None,
    kernel: str = "DEFAULT",
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    collection: CollectionRef | None = None,
) -> blinder.types.Object:
    """Create a metaball whose elements use the historical cubic kernel by default."""
    from .metaball import create

    return create(
        name,
        elements=None if elements is None else list(elements),
        threshold=threshold,
        resolution=resolution,
        render_resolution=render_resolution,
        kernel=kernel,
        location=location,
        rotation=rotation,
        scale=scale,
        collection=collection if collection is None or isinstance(collection, str) else collection.name,
    )


def create_empty(
    name: str = "Empty",
    *,
    location: Vec3 = (0.0, 0.0, 0.0),
    rotation: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
    display_type: str = "PLAIN_AXES",
    display_size: float = 1.0,
    collection: CollectionRef | None = None,
) -> blinder.types.Object:
    obj = blinder.data.objects.new(name, None)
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
) -> blinder.types.Object:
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
) -> blinder.types.Object:
    cam_data = blinder.data.cameras.new(f"{name}_Data")
    cam_data.lens = float(lens)
    cam_data.clip_start = float(clip_start)
    cam_data.clip_end = float(clip_end)
    obj = blinder.data.objects.new(name, cam_data)
    obj.location = Vector(location)
    if rotation is not None:
        obj.rotation_euler = Euler(rotation, "XYZ")
    elif look_at_point is not None:
        _resolve_collection(collection).objects.link(obj)
        look_at(obj, look_at_point)
        if set_active and blinder.context.scene is not None:
            blinder.context.scene.camera = obj
        return obj
    _resolve_collection(collection).objects.link(obj)
    if set_active and blinder.context.scene is not None:
        blinder.context.scene.camera = obj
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
) -> blinder.types.Object:
    light_data = blinder.data.lights.new(f"{name}_Data", type=light_type)
    light_data.energy = float(energy)
    light_data.color = tuple(float(c) for c in color[:3])
    if size is not None and hasattr(light_data, "size"):
        light_data.size = float(size)
    obj = blinder.data.objects.new(name, light_data)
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
) -> blinder.types.Object:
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
) -> list[blinder.types.Object]:
    """Bake object transforms into geometry/data without mutating caller selection."""
    import blinder
    objs = _resolve_objects(targets)
    if not objs:
        return []
    with _scoped_selection(objs):
        res = blinder.ops.object.transform_apply(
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
) -> list[blinder.types.Object]:
    """Set object origin to `'CENTER_OF_MASS'`, `'BOUNDS'`, `'GEOMETRY'`, `'CURSOR'`, or `(x, y, z)`."""
    import blinder
    objs = _resolve_objects(targets)
    if not objs:
        return []

    scene = blinder.context.scene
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
            res = blinder.ops.object.origin_set(type=origin_type, center=center_mode)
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
) -> blinder.types.Object:
    """Parent `child` to `parent` using pure `blinder.data` matrix math (zero `blinder.ops`)."""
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
) -> blinder.types.Object:
    """Clear `child`'s parent using pure `blinder.data` matrix math (zero `blinder.ops`)."""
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
) -> blinder.types.Modifier:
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


def apply_modifier(target: ObjectRef, modifier_name: str) -> blinder.types.Object:
    """Apply a named modifier on `target` without mutating caller selection or mode."""
    import blinder
    obj = get_object(target)
    if modifier_name not in obj.modifiers:
        raise KeyError(f"Modifier {modifier_name!r} not found on {obj.name!r}")
    with _scoped_selection([obj], active=obj):
        res = blinder.ops.object.modifier_apply(modifier=modifier_name)
        if "FINISHED" not in res:
            raise RuntimeError(f"modifier_apply({modifier_name!r}) failed: {sorted(res)}")
    if is_batch_deferred():
        sync()
    return obj


def apply_all_modifiers(target: ObjectRef) -> blinder.types.Object:
    """Apply all modifiers on `target` in stack order without mutating caller selection."""
    import blinder
    obj = get_object(target)
    mod_names = [m.name for m in obj.modifiers]
    if not mod_names:
        return obj
    with _scoped_selection([obj], active=obj):
        for mod_name in mod_names:
            res = blinder.ops.object.modifier_apply(modifier=mod_name)
            if "FINISHED" not in res:
                raise RuntimeError(f"modifier_apply({mod_name!r}) failed: {sorted(res)}")
    if is_batch_deferred():
        sync()
    return obj


def join(
    targets: Sequence[ObjectRef],
    *,
    name: str | None = None,
) -> blinder.types.Object:
    """Join multiple objects into the first target without touching global selection."""
    import blinder
    objs = _resolve_objects(targets)
    if len(objs) < 2:
        raise ValueError("join() requires at least 2 distinct objects")
    primary = objs[0]
    with _scoped_selection(objs, active=primary):
        res = blinder.ops.object.join()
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
) -> list[blinder.types.Object]:
    """Set polygon smooth/flat shading directly on mesh data (zero `blinder.ops`, zero LFS dependency)."""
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


EVALUATED_UV_MODIFIER = "BlinderUVProject"
EVALUATED_NORMALS_MODIFIER = "BlinderNormals"
UV_PROJECTOR_NAME = "BlinderUVProjector"
INTERNAL_PROP = "blinder_internal"


def evaluated_mesh_counts(target: ObjectRef) -> dict[str, int]:
    """Vertex, polygon, sharp-edge, and UV-layer counts on the evaluated mesh."""
    obj = get_object(target)
    _require_mesh(obj)
    depsgraph = blinder.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        return {
            "vertices": len(mesh.vertices),
            "polygons": len(mesh.polygons),
            "sharp_edges": sum(1 for edge in mesh.edges if edge.use_edge_sharp),
            "uv_layers": len(mesh.uv_layers),
        }
    finally:
        eval_obj.to_mesh_clear()


def has_live_geometry_nodes(obj: blinder.types.Object) -> bool:
    return any(mod.type == "NODES" and mod.node_group is not None for mod in obj.modifiers)


def project_uvs_after_geometry_nodes(target: ObjectRef) -> blinder.types.Object:
    """Append a UV Project modifier so generated geometry, not the base mesh, receives UVs.

    Smart Project and Unwrap edit the base mesh in Edit mode. A live Geometry
    Nodes modifier replaces that mesh, so those operators never show up in QA.
    """
    obj = get_object(target)
    _require_mesh(obj)
    projector = blinder.data.objects.get(UV_PROJECTOR_NAME)
    if projector is None:
        projector = create_empty(UV_PROJECTOR_NAME, location=(0.0, 0.0, 0.0))
        projector.empty_display_size = 0.01
        projector.hide_render = True
        projector.hide_viewport = True
        projector[INTERNAL_PROP] = True
    existing = obj.modifiers.get(EVALUATED_UV_MODIFIER)
    if existing is not None:
        obj.modifiers.remove(existing)
    mod = obj.modifiers.new(name=EVALUATED_UV_MODIFIER, type="UV_PROJECT")
    mod.uv_layer = "UVMap"
    mod.projector_count = 1
    mod.projectors[0].object = projector
    return obj


def _normals_node_spec(mode: str, angle_deg: float | None) -> dict[str, Any]:
    interface = {
        "inputs": [{"name": "Geometry", "type": "GEOMETRY"}],
        "outputs": [{"name": "Geometry", "type": "GEOMETRY"}],
    }
    if mode == "angle":
        assert angle_deg is not None
        return {
            "interface": interface,
            "nodes": [
                {"id": "in", "type": "NodeGroupInput"},
                {
                    "id": "faces",
                    "type": "GeometryNodeSetShadeSmooth",
                    "properties": {"domain": "FACE"},
                    "inputs": {"Shade Smooth": True},
                },
                {"id": "angle", "type": "GeometryNodeInputMeshEdgeAngle"},
                {
                    "id": "cmp",
                    "type": "FunctionNodeCompare",
                    "properties": {"data_type": "FLOAT", "operation": "GREATER_THAN"},
                    "inputs": {"B": math.radians(float(angle_deg))},
                },
                {
                    "id": "keep",
                    "type": "FunctionNodeBooleanMath",
                    "properties": {"operation": "NOT"},
                },
                {
                    "id": "edges",
                    "type": "GeometryNodeSetShadeSmooth",
                    "properties": {"domain": "EDGE"},
                },
                {"id": "out", "type": "NodeGroupOutput"},
            ],
            "links": [
                ["in.Geometry", "faces.Geometry"],
                ["faces.Geometry", "edges.Geometry"],
                ["angle.Unsigned Angle", "cmp.A"],
                ["cmp.Result", "keep.Boolean"],
                ["keep.Boolean", "edges.Shade Smooth"],
                ["edges.Geometry", "out.Geometry"],
            ],
        }
    smooth = mode == "smooth"
    return {
        "interface": interface,
        "nodes": [
            {"id": "in", "type": "NodeGroupInput"},
            {
                "id": "faces",
                "type": "GeometryNodeSetShadeSmooth",
                "properties": {"domain": "FACE"},
                "inputs": {"Shade Smooth": smooth},
            },
            {"id": "out", "type": "NodeGroupOutput"},
        ],
        "links": [
            ["in.Geometry", "faces.Geometry"],
            ["faces.Geometry", "out.Geometry"],
        ],
    }


def _append_evaluated_normals(obj: blinder.types.Object, mode: str, angle_deg: float | None) -> None:
    from . import nodes

    existing = obj.modifiers.get(EVALUATED_NORMALS_MODIFIER)
    if existing is not None:
        obj.modifiers.remove(existing)
    nodes.build_geometry_nodes(
        f"BlinderNormals_{obj.name}",
        _normals_node_spec(mode, angle_deg),
        target=obj,
        modifier_name=EVALUATED_NORMALS_MODIFIER,
        replace=True,
    )


def set_normals(
    target: ObjectRef,
    *,
    mode: str,
    angle_deg: float | None = None,
) -> dict[str, Any]:
    """Set smooth, flat, or by-angle shading on one mesh.

    ``mode='angle'`` shades the mesh smooth, then marks edges whose neighboring
    faces differ by more than ``angle_deg`` via ``Mesh.set_sharp_from_angle``.
    ``angle_deg`` is degrees in ``[0, 180]``. Smooth shading clears sharp edges
    so a later glTF export can share corner vertices.

    A live Geometry Nodes modifier replaces the base mesh, so shading is appended
    as a node group at the end of the modifier stack and the counts come from
    the evaluated mesh.
    """
    if mode not in ("smooth", "flat", "angle"):
        raise ValueError(f"mode must be 'smooth', 'flat', or 'angle', got {mode!r}")
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if has_live_geometry_nodes(obj):
        if mode == "angle":
            if isinstance(angle_deg, bool) or not isinstance(angle_deg, (int, float)):
                raise TypeError("mode 'angle' requires angle_deg as a number of degrees")
            degrees = float(angle_deg)
            if not 0.0 <= degrees <= 180.0:
                raise ValueError(f"angle_deg must be between 0 and 180, got {degrees}")
        elif angle_deg is not None:
            raise ValueError("angle_deg is only used when mode is 'angle'")
        _append_evaluated_normals(obj, mode, float(angle_deg) if angle_deg is not None else None)
        counts = evaluated_mesh_counts(obj)
        return {
            "name": obj.name,
            "mode": mode,
            "angle_deg": float(angle_deg) if mode == "angle" else None,
            "vertices": counts["vertices"],
            "polygons": counts["polygons"],
            "sharp_edges": counts["sharp_edges"],
            "evaluated": True,
        }
    applied: float | None = None
    if mode == "angle":
        if isinstance(angle_deg, bool) or not isinstance(angle_deg, (int, float)):
            raise TypeError("mode 'angle' requires angle_deg as a number of degrees")
        degrees = float(angle_deg)
        if not 0.0 <= degrees <= 180.0:
            raise ValueError(f"angle_deg must be between 0 and 180, got {degrees}")
        # Shade smooth first so faces are not flagged sharp_face, which would
        # flatten every corner regardless of the angle.
        if len(mesh.polygons) > 0:
            mesh.shade_smooth()
        mesh.set_sharp_from_angle(angle=math.radians(degrees))
        applied = degrees
    else:
        if angle_deg is not None:
            raise ValueError("angle_deg is only used when mode is 'angle'")
        if len(mesh.polygons) > 0:
            if mode == "smooth":
                mesh.shade_smooth()
            else:
                mesh.shade_flat()
        if mode == "smooth":
            for edge in mesh.edges:
                edge.use_edge_sharp = False
    mesh.update()
    return {
        "name": obj.name,
        "mode": mode,
        "angle_deg": applied,
        "vertices": len(mesh.vertices),
        "polygons": len(mesh.polygons),
        "sharp_edges": sum(1 for edge in mesh.edges if edge.use_edge_sharp),
    }


def recalc_normals(target: ObjectRef, *, inside: bool = False) -> blinder.types.Object:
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


def merge_by_distance(target: ObjectRef, *, distance: float = 1e-4) -> blinder.types.Object:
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
) -> blinder.types.Object:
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


def _index_set(values: Any, label: str) -> set[int]:
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise TypeError(f"{label} must be a list of indices")
    out: set[int] = set()
    for item in values:
        if isinstance(item, bool) or not isinstance(item, int):
            raise TypeError(f"{label} entries must be integers, got {item!r}")
        if item < 0:
            raise ValueError(f"{label} entry {item} is negative")
        out.add(item)
    return out


def _material_index_set(mesh: blinder.types.Mesh, slots: Any) -> set[int]:
    if isinstance(slots, (str, bytes)) or not isinstance(slots, (list, tuple)) or not slots:
        raise TypeError("material_slots must be a non-empty list of material indices or names")
    names = [mat.name if mat is not None else None for mat in mesh.materials]
    out: set[int] = set()
    for item in slots:
        if isinstance(item, bool):
            raise TypeError(f"material_slots entries must be indices or names, got {item!r}")
        if isinstance(item, int):
            if item < 0 or (names and item >= len(names)) or (not names and item != 0):
                limit = max(len(names) - 1, 0)
                raise ValueError(f"material slot {item} is outside 0..{limit}")
            out.add(item)
        elif isinstance(item, str) and item.strip():
            hits = [index for index, name in enumerate(names) if name == item]
            if not hits:
                raise ValueError(f"material {item!r} is not on this mesh")
            out.update(hits)
        else:
            raise TypeError(f"material_slots entries must be indices or names, got {item!r}")
    return out


def _resolve_uv_scope(
    mesh: blinder.types.Mesh,
    *,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> set[int] | None:
    """Return face indices to operate on, or None for the whole mesh."""
    if material_slots is None and face_indices is None and island_ids is None:
        return None
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        chosen = {face.index for face in bm.faces}
        if material_slots is not None:
            mats = _material_index_set(mesh, material_slots)
            chosen &= {face.index for face in bm.faces if int(face.material_index) in mats}
        if face_indices is not None:
            chosen &= _index_set(face_indices, "face_indices")
        if island_ids is not None:
            layer = bm.loops.layers.uv.active
            if layer is None:
                raise ValueError("island_ids requires a UV layer")
            from .uv_islands import uv_islands

            islands = uv_islands(bm, layer)
            wanted = _index_set(island_ids, "island_ids")
            for island_id in wanted:
                if island_id >= len(islands):
                    raise ValueError(f"island_ids entry {island_id} is outside 0..{len(islands) - 1}")
            island_faces: set[int] = set()
            for island_id in wanted:
                island_faces.update(face.index for face in islands[island_id])
            chosen &= island_faces
        if not chosen:
            raise ValueError("UV scope matched no faces")
        return chosen
    finally:
        bm.free()


def _select_uv_scope(mesh: blinder.types.Mesh, face_indices: set[int] | None) -> None:
    """Select every face, or only `face_indices`, while an Edit-mode UV operator runs."""
    import blinder

    if face_indices is None:
        blinder.ops.mesh.select_all(action="SELECT")
        return
    tool = blinder.context.scene.tool_settings
    if hasattr(tool, "use_uv_select_sync"):
        tool.use_uv_select_sync = True
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.select_mode = {"FACE"}
    for vert in bm.verts:
        vert.select = False
    for edge in bm.edges:
        edge.select = False
    for face in bm.faces:
        face.select = face.index in face_indices
    for face in bm.faces:
        if not face.select:
            continue
        for vert in face.verts:
            vert.select = True
        for edge in face.edges:
            edge.select = True
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is not None:
        for face in bm.faces:
            selected = face.select
            for loop in face.loops:
                loop_uv = loop[uv_layer]
                if hasattr(loop_uv, "select"):
                    loop_uv.select = selected
                if hasattr(loop_uv, "select_edge"):
                    loop_uv.select_edge = selected
    bmesh.update_edit_mesh(mesh)


def _snapshot_protected_uvs(mesh: blinder.types.Mesh, layer_name: str, repair_faces: set[int]) -> list[tuple[str, int, float, float]]:
    saved: list[tuple[str, int, float, float]] = []
    for uv in mesh.uv_layers:
        for poly in mesh.polygons:
            if uv.name == layer_name and poly.index in repair_faces:
                continue
            for loop_index in poly.loop_indices:
                uv_loop = uv.data[loop_index].uv
                saved.append((uv.name, int(loop_index), float(uv_loop.x), float(uv_loop.y)))
    return saved


def _restore_uv_snapshot(mesh: blinder.types.Mesh, saved: list[tuple[str, int, float, float]]) -> None:
    for layer_name, loop_index, u, v in saved:
        layer = mesh.uv_layers.get(layer_name)
        if layer is None or loop_index >= len(layer.data):
            continue
        layer.data[loop_index].uv = (u, v)


_LAST_UV_MARGIN_REPORT: dict[str, Any] | None = None


def last_uv_margin_report() -> dict[str, Any] | None:
    """Margin applied by the most recent smart project or island pack."""
    if _LAST_UV_MARGIN_REPORT is None:
        return None
    return dict(_LAST_UV_MARGIN_REPORT)


def _publish_margin_report(report: dict[str, Any]) -> None:
    global _LAST_UV_MARGIN_REPORT
    _LAST_UV_MARGIN_REPORT = dict(report)


def _margin_budget_value(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"margin_budget must be a number in (0, 1), got {value!r}")
    budget = float(value)
    if not math.isfinite(budget) or budget <= 0.0 or budget >= 1.0:
        raise ValueError(f"margin_budget must be in (0, 1), got {value!r}")
    return budget


def _count_mesh_islands(mesh: blinder.types.Mesh, face_indices: set[int] | None = None) -> int:
    from .uv_islands import uv_islands

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        layer = bm.loops.layers.uv.active
        if layer is None:
            return 0
        return len(uv_islands(bm, layer, face_indices=face_indices))
    finally:
        bm.free()


def _pack_active_uv(obj: blinder.types.Object, *, margin: float, rotate: bool = True, scale: bool = True) -> None:
    """Pack every UV island on the active layer with Blender's SCALED margin."""
    tool = blinder.context.scene.tool_settings
    prev_sync = getattr(tool, "use_uv_select_sync", None)
    try:
        if prev_sync is not None and hasattr(tool, "use_uv_select_sync"):
            tool.use_uv_select_sync = True
        with _scoped_selection([obj], active=obj, mode="EDIT"):
            blinder.ops.mesh.select_all(action="SELECT")
            bm = bmesh.from_edit_mesh(obj.data)
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is not None:
                for face in bm.faces:
                    for loop in face.loops:
                        loop_uv = loop[uv_layer]
                        if hasattr(loop_uv, "select"):
                            loop_uv.select = True
                        if hasattr(loop_uv, "select_edge"):
                            loop_uv.select_edge = True
                bmesh.update_edit_mesh(obj.data)
            res = blinder.ops.uv.pack_islands(rotate=bool(rotate), scale=bool(scale), margin=float(margin))
    finally:
        if prev_sync is not None and hasattr(tool, "use_uv_select_sync"):
            tool.use_uv_select_sync = prev_sync
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.pack_islands failed: {sorted(res)}")


def uv_smart_project(
    target: ObjectRef,
    *,
    angle_limit_deg: float = 66.0,
    island_margin: float = 0.02,
    area_weight: float = 0.0,
    correct_aspect: bool = True,
    scale_to_bounds: bool = False,
    uv_layer: str | None = None,
    adaptive_margin: bool = True,
    margin_budget: float = 0.25,
) -> blinder.types.Object:
    """Run Smart UV Project on `target` in an isolated Edit-mode scope.

    When `adaptive_margin` is set and the island count would make the SCALED
    margin eat the chart, the islands are packed again with a capped margin.
    Meshes whose island count already fits the request keep the single operator
    result. `last_uv_margin_report` records the margin that was applied.
    """
    if not isinstance(adaptive_margin, bool):
        raise TypeError("adaptive_margin must be a boolean")
    budget = _margin_budget_value(margin_budget)
    requested = float(island_margin)
    if not math.isfinite(requested) or requested < 0.0 or requested > 1.0:
        raise ValueError(f"island_margin must be in [0, 1], got {island_margin!r}")
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if uv_layer is not None:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
    elif not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")

    with _scoped_selection([obj], active=obj, mode="EDIT"):
        blinder.ops.mesh.select_all(action="SELECT")
        res = blinder.ops.uv.smart_project(
            angle_limit=math.radians(float(angle_limit_deg)),
            island_margin=requested,
            area_weight=float(area_weight),
            correct_aspect=bool(correct_aspect),
            scale_to_bounds=bool(scale_to_bounds),
        )
        if "FINISHED" not in res:
            raise RuntimeError(f"uv.smart_project failed: {sorted(res)}")
    from .uv_islands import capped_scaled_margin

    island_count = None
    effective = requested
    capped = False
    if adaptive_margin and requested > 0.0 and len(mesh.polygons) > 16:
        island_count = _count_mesh_islands(mesh)
        effective = capped_scaled_margin(requested, island_count, budget)
        if effective + 1e-12 < requested:
            _pack_active_uv(obj, margin=effective, rotate=True, scale=True)
            capped = True
    _publish_margin_report(
        {
            "requested_margin": requested,
            "effective_margin": effective,
            "margin_method": "SCALED",
            "island_count": island_count,
            "adaptive_margin": adaptive_margin,
            "capped": capped,
            "margin_budget": budget,
        }
    )
    return obj


def uv_unwrap(
    target: ObjectRef,
    *,
    method: str = "ANGLE_BASED",
    margin: float = 0.001,
    correct_aspect: bool = True,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> blinder.types.Object:
    """Run conformal/angle-based UV unwrap on `target` in an isolated Edit-mode scope."""
    import blinder
    obj = get_object(target)
    mesh = _require_mesh(obj)
    if uv_layer is not None:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
    elif not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    tool = blinder.context.scene.tool_settings
    prev_sync = getattr(tool, "use_uv_select_sync", None)
    try:
        with _scoped_selection([obj], active=obj, mode="EDIT"):
            _select_uv_scope(mesh, scope)
            res = blinder.ops.uv.unwrap(
                method=method,
                margin=float(margin),
                correct_aspect=bool(correct_aspect),
            )
            if "FINISHED" not in res:
                raise RuntimeError(f"uv.unwrap failed: {sorted(res)}")
    finally:
        if prev_sync is not None and hasattr(tool, "use_uv_select_sync"):
            tool.use_uv_select_sync = prev_sync
    return obj


def _valid_uv_name(name: str) -> bool:
    """Reject truncated names and internal attributes skipped by interchange writers."""
    return (isinstance(name, str) and bool(name.strip()) and "\0" not in name and len(name.encode()) <= 63
            and not name.startswith((".", "skel:", "blinder_group_"))
            and name not in {"position", "material_index", "velocity", "crease_vert", "custom_normal",
                             "sharp_face", "sharp_edge"})


def uv_lightmap(
    targets: Sequence[ObjectRef],
    *,
    layer: str = "Lightmap",
    margin: float = 0.02,
    density: float | None = None,
    texture_size: float = 1024.0,
    angle_limit_deg: float = 66.0,
) -> dict[str, Any]:
    """Unwrap charts into a second UV layer and pack those meshes into one atlas.

    Preserve the editing and render selections. Charts are smart-projected
    into ``layer`` (default ``Lightmap``), optionally scaled to ``density``, then
    packed with ``uv.pack_islands`` (``scale`` off so the density holds, margin
    added in UV units). This does not vendor xatlas.
    """
    import blinder

    if not _valid_uv_name(layer) or layer == "UVMap":
        raise ValueError("layer must be a valid UV name other than 'UVMap'")
    gap = float(margin)
    if gap < 0.0 or gap > 1.0:
        raise ValueError(f"margin must be in [0, 1], got {margin!r}")
    if density is not None and (isinstance(density, bool) or float(density) <= 0.0):
        raise ValueError(f"density must be > 0, got {density!r}")
    if isinstance(texture_size, bool) or float(texture_size) <= 0.0:
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    objs = [get_object(target) for target in targets]
    if not objs:
        raise ValueError("lightmap requires at least one mesh")
    seen: set[str] = set()
    selections = {}
    for obj in objs:
        if obj.name in seen:
            raise ValueError(f"Duplicate lightmap mesh {obj.name!r}")
        seen.add(obj.name)
        mesh = _require_mesh(obj)
        if layer in mesh.attributes and layer not in mesh.uv_layers:
            raise ValueError(f"Mesh {obj.name!r}: attribute {layer!r} already exists")
        if mesh.uv_layers:
            render = next((uv for uv in mesh.uv_layers if uv.active_render), mesh.uv_layers.active)
            if render.name == layer:
                raise ValueError(f"Mesh {obj.name!r}: lightmap would overwrite render UV layer {layer!r}")
            if layer not in mesh.uv_layers and len(mesh.uv_layers) >= 8:
                raise ValueError(f"Mesh {obj.name!r}: cannot add a ninth UV layer")
            selections[obj.name] = (mesh.uv_layers.active.name, render.name)
        else:
            selections[obj.name] = ("UVMap", "UVMap")

    try:
        for obj in objs:
            mesh = obj.data
            if not mesh.uv_layers:
                mesh.uv_layers.new(name="UVMap")
            uv_smart_project(
                obj,
                angle_limit_deg=float(angle_limit_deg),
                island_margin=0.0,
                scale_to_bounds=False,
                uv_layer=layer,
            )
            if density is not None:
                uv_set_texel_density(obj, float(density), texture_size=float(texture_size), uv_layer=layer)
            mesh.uv_layers.active = mesh.uv_layers[layer]
        with _scoped_selection(objs, active=objs[0], mode="EDIT"):
            blinder.ops.mesh.select_all(action="SELECT")
            res = blinder.ops.uv.pack_islands(rotate=True, scale=False, margin=gap, margin_method="ADD")
            if "FINISHED" not in res:
                raise RuntimeError(f"uv.pack_islands failed: {sorted(res)}")
    finally:
        for obj in objs:
            active, render = selections[obj.name]
            if active in obj.data.uv_layers:
                obj.data.uv_layers.active = obj.data.uv_layers[active]
                obj.data.uv_layers[render].active_render = True
    return {
        "objects": [obj.name for obj in objs],
        "layer": layer,
        "active": [obj.data.uv_layers.active.name for obj in objs],
        "margin": gap,
        "density": None if density is None else float(density),
        "texture_size": float(texture_size),
    }


def uv_pack_islands(
    target: ObjectRef,
    *,
    margin: float = 0.01,
    rotate: bool = True,
    scale: bool = True,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
    adaptive_margin: bool = True,
    margin_budget: float = 0.25,
) -> blinder.types.Object:
    """Pack UV islands for `target` in an isolated Edit-mode scope.

    `adaptive_margin` lowers a SCALED margin that would otherwise collapse a
    dense island set. The call still scales into the unit square when `scale`
    is true. `last_uv_margin_report` records the margin that was applied.
    """
    if not isinstance(adaptive_margin, bool):
        raise TypeError("adaptive_margin must be a boolean")
    budget = _margin_budget_value(margin_budget)
    requested = float(margin)
    if not math.isfinite(requested) or requested < 0.0 or requested > 1.0:
        raise ValueError(f"margin must be in [0, 1], got {margin!r}")
    obj = get_object(target)
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, uv_layer)
    if not mesh.uv_layers:
        raise ValueError(f"Mesh {obj.name!r} has no UV layer to pack")
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    from .uv_islands import capped_scaled_margin

    island_count = None
    effective = requested
    capped = False
    if adaptive_margin and scale and requested > 0.0 and len(mesh.polygons) > 16:
        island_count = _count_mesh_islands(mesh, scope)
        effective = capped_scaled_margin(requested, island_count, budget)
        capped = effective + 1e-12 < requested
    tool = blinder.context.scene.tool_settings
    prev_sync = getattr(tool, "use_uv_select_sync", None)
    try:
        with _scoped_selection([obj], active=obj, mode="EDIT"):
            _select_uv_scope(mesh, scope)
            res = blinder.ops.uv.pack_islands(
                rotate=bool(rotate),
                scale=bool(scale),
                margin=effective,
            )
            if "FINISHED" not in res:
                raise RuntimeError(f"uv.pack_islands failed: {sorted(res)}")
    finally:
        if prev_sync is not None and hasattr(tool, "use_uv_select_sync"):
            tool.use_uv_select_sync = prev_sync
    _publish_margin_report(
        {
            "requested_margin": requested,
            "effective_margin": effective,
            "margin_method": "SCALED",
            "island_count": island_count,
            "adaptive_margin": adaptive_margin,
            "capped": capped,
            "margin_budget": budget,
        }
    )
    return obj


def _ensure_uv_layer(mesh: blinder.types.Mesh, uv_layer: str | None) -> None:
    if uv_layer is not None:
        layer = mesh.uv_layers.get(uv_layer) or mesh.uv_layers.new(name=uv_layer)
        mesh.uv_layers.active = layer
    elif not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")


def _run_uv_operator(
    obj: blinder.types.Object,
    op_name: str,
    *,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
    **kwargs,
) -> set:
    import blinder
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, kwargs.pop("uv_layer", None))
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    tool = blinder.context.scene.tool_settings
    prev_sync = getattr(tool, "use_uv_select_sync", None)
    try:
        with _scoped_selection([obj], active=obj, mode="EDIT"):
            _select_uv_scope(mesh, scope)
            res = getattr(blinder.ops.uv, op_name)(**kwargs)
    finally:
        if prev_sync is not None and hasattr(tool, "use_uv_select_sync"):
            tool.use_uv_select_sync = prev_sync
    return set(res)


def uv_cube_project(
    target: ObjectRef,
    *,
    cube_size: float | None = None,
    uv_layer: str | None = None,
) -> blinder.types.Object:
    """Project UVs from the six faces of a cube. `cube_size` defaults to the mesh bounds."""
    obj = get_object(target)
    kwargs: dict[str, Any] = {"uv_layer": uv_layer}
    if cube_size is not None:
        size = float(cube_size)
        if size <= 0.0:
            raise ValueError(f"cube_size must be > 0, got {cube_size!r}")
        kwargs["cube_size"] = size
    res = _run_uv_operator(obj, "cube_project", **kwargs)
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.cube_project failed: {sorted(res)}")
    return obj


def uv_cylinder_project(target: ObjectRef, *, uv_layer: str | None = None) -> blinder.types.Object:
    """Project UVs onto a cylinder aligned with the mesh."""
    obj = get_object(target)
    res = _run_uv_operator(obj, "cylinder_project", uv_layer=uv_layer)
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.cylinder_project failed: {sorted(res)}")
    return obj


def uv_sphere_project(target: ObjectRef, *, uv_layer: str | None = None) -> blinder.types.Object:
    """Project UVs onto a sphere centered on the mesh."""
    obj = get_object(target)
    res = _run_uv_operator(obj, "sphere_project", uv_layer=uv_layer)
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.sphere_project failed: {sorted(res)}")
    return obj


def uv_seams_from_islands(
    target: ObjectRef,
    *,
    mark_seams: bool = True,
    mark_sharp: bool = False,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> dict[str, Any]:
    """Mark mesh seams where UV islands already split. CANCELLED means nothing changed."""
    obj = get_object(target)
    res = _run_uv_operator(
        obj,
        "seams_from_islands",
        mark_seams=bool(mark_seams),
        mark_sharp=bool(mark_sharp),
        uv_layer=uv_layer,
        material_slots=material_slots,
        face_indices=face_indices,
        island_ids=island_ids,
    )
    if "FINISHED" not in res and "CANCELLED" not in res:
        raise RuntimeError(f"uv.seams_from_islands failed: {sorted(res)}")
    mesh = _require_mesh(obj)
    seams = sum(1 for edge in mesh.edges if edge.use_seam)
    return {"object": obj, "changed": "FINISHED" in res, "seam_edges": seams}


def uv_minimize_stretch(
    target: ObjectRef,
    *,
    iterations: int = 16,
    blend: float = 0.0,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> blinder.types.Object:
    """Relax UV angles. `iterations` is finite so the headless call returns."""
    steps = int(iterations)
    if steps < 1:
        raise ValueError(f"iterations must be >= 1, got {iterations!r}")
    mix = float(blend)
    if mix < 0.0 or mix > 1.0:
        raise ValueError(f"blend must be in [0, 1], got {blend!r}")
    obj = get_object(target)
    res = _run_uv_operator(
        obj,
        "minimize_stretch",
        iterations=steps,
        blend=mix,
        fill_holes=True,
        uv_layer=uv_layer,
        material_slots=material_slots,
        face_indices=face_indices,
        island_ids=island_ids,
    )
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.minimize_stretch failed: {sorted(res)}")
    return obj


def uv_average_islands_scale(
    target: ObjectRef,
    *,
    scale_uv: bool = False,
    shear: bool = False,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> blinder.types.Object:
    """Give UV islands the same texel scale relative to their 3D area."""
    obj = get_object(target)
    res = _run_uv_operator(
        obj,
        "average_islands_scale",
        scale_uv=bool(scale_uv),
        shear=bool(shear),
        uv_layer=uv_layer,
        material_slots=material_slots,
        face_indices=face_indices,
        island_ids=island_ids,
    )
    if "FINISHED" not in res:
        raise RuntimeError(f"uv.average_islands_scale failed: {sorted(res)}")
    return obj


def uv_metric_unwrap(
    target: ObjectRef,
    density: float,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Write one world-space metric island per face at `density` texels per metre."""
    from .uv_metric import unwrap_metric_object

    obj = get_object(target)
    _require_mesh(obj)
    return unwrap_metric_object(obj, density, texture_size=texture_size, uv_layer=uv_layer)


def uv_normalize_metric_density(
    targets: Sequence[ObjectRef] | ObjectRef,
    density: float,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
) -> dict[str, Any]:
    """Scale existing UV islands so every listed mesh matches `density`."""
    from .uv_metric import normalize_metric_object

    if isinstance(targets, (str, blinder.types.Object)):
        objects = [get_object(targets)]
    else:
        objects = [get_object(item) for item in targets]
    reports = []
    for obj in objects:
        _require_mesh(obj)
        reports.append(
            normalize_metric_object(obj, density, texture_size=texture_size, uv_layer=uv_layer)
        )
    medians = [item["density"]["median"] for item in reports if item["density"]["faces"]]
    spread = 0.0 if not medians else float(max(medians) - min(medians))
    return {"objects": reports, "median_spread": spread, "density": float(density)}


def uv_set_texel_density(
    target: ObjectRef,
    density: float,
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> dict[str, Any]:
    """Scale UV islands so `texture_size * sqrt(uv_area / world_area)` matches `density`."""
    from .uv_islands import scale_islands_to_density

    obj = get_object(target)
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, uv_layer)
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        layer = bm.loops.layers.uv.active
        if layer is None:
            raise ValueError(f"Mesh {obj.name!r} has no UV layer")
        report = scale_islands_to_density(bm, layer, density, texture_size=texture_size, face_indices=scope)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    report["object"] = obj
    return report


def _active_uv_bmesh(mesh: blinder.types.Mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    layer = bm.loops.layers.uv.active
    if layer is None:
        bm.free()
        raise ValueError(f"Mesh {mesh.name!r} has no UV layer")
    return bm, layer


def _material_labels(mesh: blinder.types.Mesh, indices: set[int]) -> list[str | int]:
    names = [mat.name if mat is not None else None for mat in mesh.materials]
    labels: list[str | int] = []
    for index in sorted(indices):
        if 0 <= index < len(names) and names[index]:
            labels.append(names[index])
        else:
            labels.append(index)
    return labels


def uv_repack_local(
    target: ObjectRef,
    *,
    margin: float = 0.01,
    uv_layer: str | None = None,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
    keep_stacks: bool = False,
    stack_tolerance: float = 1e-4,
    adaptive_margin: bool = True,
    margin_budget: float = 0.25,
) -> dict[str, Any]:
    """Repack one material, island, or face selection into `[0, 1]`.

    Loops outside the scope and every other UV layer stay where they are.
    """
    from .uv_islands import repack_faces, uv_quality

    if not isinstance(keep_stacks, bool):
        raise TypeError("keep_stacks must be a boolean")
    if not isinstance(adaptive_margin, bool):
        raise TypeError("adaptive_margin must be a boolean")
    budget = _margin_budget_value(margin_budget)
    obj = get_object(target)
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, uv_layer)
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    bm, layer = _active_uv_bmesh(mesh)
    try:
        before = uv_quality(bm, layer, texture_size=1.0)
        moved = repack_faces(
            bm,
            layer,
            scope,
            margin=margin,
            keep_stacks=keep_stacks,
            stack_tolerance=stack_tolerance,
            adaptive_margin=adaptive_margin,
            margin_budget=budget,
        )
        after = uv_quality(bm, layer, texture_size=1.0)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return {
        "object": obj.name,
        "action": "repack_local",
        "uv_layer": mesh.uv_layers.active.name if mesh.uv_layers.active else uv_layer,
        "before_overlaps": int(before["overlapping_uv_faces"]),
        "after_overlaps": int(after["overlapping_uv_faces"]),
        **moved,
    }


def uv_repair_overlaps(
    target: ObjectRef,
    *,
    uv_layer: str | None = None,
    allow_exact_uv_stacks: bool = True,
    cross_material: bool = False,
    stacked_materials: Any = None,
    stack_tolerance: float = 1e-4,
    margin: float = 0.01,
    split_seams: bool = True,
    unwrap: bool = True,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
    adaptive_margin: bool = True,
    margin_budget: float = 0.25,
    max_unwrap_faces: int = 4096,
) -> dict[str, Any]:
    """Separate unintentional UV overlaps per material and repack those atlases.

    Exact stacks stay stacked when `allow_exact_uv_stacks` is true. Other
    materials and other UV layers are restored if an operator touches them.
    Self-overlapping islands are split, then every island of an affected
    material is packed with an adaptive gutter. Passes repeat until the
    unintentional overlap count is zero or four passes have run. Unwrap is
    skipped once the offending set is larger than `max_unwrap_faces`.
    """
    from .uv_islands import mesh_uv_policy, overlap_conflicts, repack_overlap_groups, uv_quality

    if not isinstance(allow_exact_uv_stacks, bool):
        raise TypeError("allow_exact_uv_stacks must be a boolean")
    if not isinstance(cross_material, bool):
        raise TypeError("cross_material must be a boolean")
    if not isinstance(split_seams, bool) or not isinstance(unwrap, bool):
        raise TypeError("split_seams and unwrap must be booleans")
    if not isinstance(adaptive_margin, bool):
        raise TypeError("adaptive_margin must be a boolean")
    if isinstance(max_unwrap_faces, bool) or not isinstance(max_unwrap_faces, int) or max_unwrap_faces < 0:
        raise ValueError("max_unwrap_faces must be a non-negative integer")
    budget = _margin_budget_value(margin_budget)
    requested_margin = float(margin)
    if not math.isfinite(requested_margin) or requested_margin < 0.0 or requested_margin > 1.0:
        raise ValueError(f"margin must be in [0, 1], got {margin!r}")
    obj = get_object(target)
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, uv_layer)
    policy = mesh_uv_policy(mesh)
    merged_stacked = list(stacked_materials or [])
    merged_stacked.extend(policy["stacked_materials"])
    scope = None
    if material_slots is not None or face_indices is not None or island_ids is not None:
        scope = _resolve_uv_scope(
            mesh,
            material_slots=material_slots,
            face_indices=face_indices,
            island_ids=island_ids,
        )
    slot_names = [mat.name if mat is not None else None for mat in mesh.materials]
    bm, layer = _active_uv_bmesh(mesh)
    try:
        before = uv_quality(
            bm,
            layer,
            texture_size=1.0,
            cross_material=cross_material,
            allow_exact_uv_stacks=allow_exact_uv_stacks,
            stacked_materials=merged_stacked,
            stack_tolerance=stack_tolerance,
            material_names=slot_names,
            offending_limit=None,
            uv_layer=mesh.uv_layers.active.name if mesh.uv_layers.active else None,
        )
        repair_faces: set[int] = set()
        repair_materials: set[int] = set()
        for entry in before["by_material"].values():
            if int(entry["overlapping_uv_faces"]) <= 0:
                continue
            faces = [int(index) for index in entry["offending_faces"]]
            if scope is not None:
                faces = [index for index in faces if index in scope]
            if not faces:
                continue
            repair_materials.add(int(entry["material_index"]))
            repair_faces.update(faces)
        if split_seams and repair_faces:
            for edge in bm.edges:
                linked = [int(face.index) for face in edge.link_faces]
                inside = [index for index in linked if index in repair_faces]
                outside = [index for index in linked if index not in repair_faces]
                if inside and (outside or len(linked) == 1):
                    edge.seam = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    layer_name = mesh.uv_layers.active.name
    movable: set[int] = set()
    if repair_faces:
        for poly in mesh.polygons:
            if int(poly.material_index) in repair_materials and (scope is None or poly.index in scope):
                movable.add(int(poly.index))
        if not movable:
            movable = set(repair_faces)
    if repair_faces and unwrap and len(repair_faces) <= max_unwrap_faces:
        saved = _snapshot_protected_uvs(mesh, layer_name, repair_faces)
        try:
            uv_unwrap(obj, margin=0.0, uv_layer=layer_name, face_indices=sorted(repair_faces))
        except (RuntimeError, ValueError):
            pass
        _restore_uv_snapshot(mesh, saved)

    def _measure() -> dict[str, Any]:
        measured_bm, measured_layer = _active_uv_bmesh(mesh)
        try:
            return uv_quality(
                measured_bm,
                measured_layer,
                texture_size=1.0,
                cross_material=cross_material,
                allow_exact_uv_stacks=allow_exact_uv_stacks,
                stacked_materials=merged_stacked,
                stack_tolerance=stack_tolerance,
                material_names=slot_names,
                offending_limit=None,
                uv_layer=layer_name,
            )
        finally:
            measured_bm.free()

    passes = 0
    effective_margin = requested_margin
    after: dict[str, Any] | None = None
    if repair_faces:
        for _pass in range(4):
            passes += 1
            saved = _snapshot_protected_uvs(mesh, layer_name, movable)
            bm, layer = _active_uv_bmesh(mesh)
            try:
                conflicts, exclusive = overlap_conflicts(
                    bm,
                    layer,
                    movable,
                    stack_tolerance=stack_tolerance,
                    allow_exact_uv_stacks=allow_exact_uv_stacks,
                    stacked_materials=merged_stacked,
                    material_names=slot_names,
                    cross_material=cross_material,
                )
                used_margins: list[float] = []
                if cross_material:
                    stats = repack_overlap_groups(
                        bm,
                        layer,
                        movable,
                        conflicts,
                        exclusive,
                        margin=requested_margin,
                        keep_stacks=allow_exact_uv_stacks,
                        stack_tolerance=stack_tolerance,
                        adaptive_margin=adaptive_margin,
                        margin_budget=budget,
                        split_seams=split_seams,
                    )
                    used_margins.append(float(stats["effective_margin"]))
                else:
                    for mat in sorted(repair_materials):
                        faces = {
                            face.index
                            for face in bm.faces
                            if int(face.material_index) == mat and face.index in movable
                        }
                        if not faces:
                            continue
                        stats = repack_overlap_groups(
                            bm,
                            layer,
                            faces,
                            conflicts,
                            exclusive,
                            margin=requested_margin,
                            keep_stacks=allow_exact_uv_stacks,
                            stack_tolerance=stack_tolerance,
                            adaptive_margin=adaptive_margin,
                            margin_budget=budget,
                            split_seams=split_seams,
                        )
                        used_margins.append(float(stats["effective_margin"]))
                if used_margins:
                    effective_margin = min(used_margins)
                bm.to_mesh(mesh)
            finally:
                bm.free()
            mesh.update()
            _restore_uv_snapshot(mesh, saved)
            after = _measure()
            if int(after["overlapping_uv_faces"]) == 0:
                break
    if after is None:
        after = _measure()
    return {
        "object": obj.name,
        "action": "repair_overlaps",
        "uv_layer": layer_name,
        "before_overlaps": int(before["overlapping_uv_faces"]),
        "after_overlaps": int(after["overlapping_uv_faces"]),
        "repaired_materials": _material_labels(mesh, repair_materials),
        "repaired_faces": sorted(repair_faces),
        "requested_margin": requested_margin,
        "effective_margin": effective_margin,
        "repair_passes": passes,
        "adaptive_margin": adaptive_margin,
        "before": before,
        "after": after,
    }


def _density_targets(mesh: blinder.types.Mesh, material_densities: Any, *, relative: bool, base_density: float) -> list[tuple[int, str, float]]:
    if not isinstance(material_densities, dict) or not material_densities:
        raise TypeError("material_densities must be a non-empty mapping of material name or index to a density")
    names = [mat.name if mat is not None else None for mat in mesh.materials]
    resolved: list[tuple[int, str, float]] = []
    seen: set[int] = set()
    for key, raw in material_densities.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)) or float(raw) <= 0.0:
            raise ValueError(f"density for {key!r} must be a finite number > 0")
        weight = float(raw)
        target = weight * base_density if relative else weight
        indices: list[int] = []
        label = str(key)
        if isinstance(key, bool):
            raise TypeError(f"material density key {key!r} is not a name or index")
        if isinstance(key, int):
            indices = [key]
        else:
            text = str(key)
            hits = [index for index, name in enumerate(names) if name == text]
            if hits:
                indices = hits
                label = text
            elif text.isdigit():
                indices = [int(text)]
            else:
                raise ValueError(f"material {text!r} is not on this mesh")
        for index in indices:
            if names and (index < 0 or index >= len(names)):
                raise ValueError(f"material slot {index} is outside 0..{len(names) - 1}")
            if index in seen:
                continue
            seen.add(index)
            name = names[index] if 0 <= index < len(names) and names[index] else label
            resolved.append((index, str(name), target))
    if not resolved:
        raise ValueError("material_densities did not match any material slot")
    return resolved


def uv_set_material_density(
    target: ObjectRef,
    material_densities: dict[Any, float],
    *,
    texture_size: float = 1024.0,
    uv_layer: str | None = None,
    relative: bool = False,
    base_density: float | None = None,
    repack: bool = False,
    margin: float = 0.01,
    material_slots: Any = None,
    face_indices: Any = None,
    island_ids: Any = None,
) -> dict[str, Any]:
    """Set a texel density, or a relative weight, on each named material slot."""
    from .uv_islands import repack_faces, scale_islands_to_density, uv_quality

    if not isinstance(relative, bool) or not isinstance(repack, bool):
        raise TypeError("relative and repack must be booleans")
    size = float(texture_size)
    if isinstance(texture_size, bool) or size <= 0.0 or not math.isfinite(size):
        raise ValueError(f"texture_size must be > 0, got {texture_size!r}")
    if base_density is None:
        base = size
    else:
        base = float(base_density)
        if isinstance(base_density, bool) or base <= 0.0 or not math.isfinite(base):
            raise ValueError(f"base_density must be > 0, got {base_density!r}")
    obj = get_object(target)
    mesh = _require_mesh(obj)
    _ensure_uv_layer(mesh, uv_layer)
    scope = _resolve_uv_scope(mesh, material_slots=material_slots, face_indices=face_indices, island_ids=island_ids)
    targets = _density_targets(mesh, material_densities, relative=relative, base_density=base)
    slot_names = [mat.name if mat is not None else None for mat in mesh.materials]
    bm, layer = _active_uv_bmesh(mesh)
    try:
        before = uv_quality(bm, layer, texture_size=size, material_names=slot_names)
        scaled: dict[str, int] = {}
        for index, name, density in targets:
            faces = {face.index for face in bm.faces if int(face.material_index) == index}
            if scope is not None:
                faces &= scope
            if not faces:
                raise ValueError(f"material {name!r} has no faces in the UV scope")
            report = scale_islands_to_density(
                bm,
                layer,
                density,
                texture_size=size,
                face_indices=faces,
                report_quality=False,
            )
            scaled[name] = int(scaled.get(name, 0)) + int(report["islands_scaled"])
            if repack:
                repack_faces(bm, layer, faces, margin=margin, keep_stacks=True)
        after = uv_quality(bm, layer, texture_size=size, material_names=slot_names)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    materials_out = {}
    for _index, name, density in targets:
        before_entry = before["by_material"].get(name, {})
        after_entry = after["by_material"].get(name, {})
        materials_out[name] = {
            "density": density,
            "islands_scaled": scaled.get(name, 0),
            "before": before_entry.get("texel_density"),
            "after": after_entry.get("texel_density"),
        }
    return {
        "object": obj.name,
        "action": "set_material_density",
        "uv_layer": mesh.uv_layers.active.name if mesh.uv_layers.active else uv_layer,
        "texture_size": size,
        "relative": relative,
        "base_density": base if relative else None,
        "repack": repack,
        "materials": materials_out,
    }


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


_PBR_IMAGE_FIELDS = (
    ("base_color_image", "sRGB", "Base Color", "Base Color", "color", (-640, 560)),
    ("metallic_image", "Non-Color", "Metallic", "Metallic", "scalar", (-640, 320)),
    ("roughness_image", "Non-Color", "Roughness", "Roughness", "scalar", (-640, 80)),
    ("normal_image", "Non-Color", "Normal", "Normal", "normal", (-640, -160)),
    ("opacity_image", "Non-Color", "Opacity", "Alpha", "scalar", (-640, -400)),
    ("ao_image", "Non-Color", "AO", "Occlusion", "occlusion", (-640, -640)),
    ("emission_image", "sRGB", "Emission", "Emission Color", "color", (-640, -880)),
    ("clearcoat_image", "Non-Color", "Clearcoat", "Coat Weight", "scalar", (-980, 320)),
    ("sheen_image", "sRGB", "Sheen", "Sheen Tint", "color", (-980, 80)),
    ("transmission_image", "Non-Color", "Transmission", "Transmission Weight", "scalar", (-980, -160)),
    ("specular_image", "Non-Color", "Specular", "Specular IOR Level", "scalar", (-980, -400)),
    ("height_image", "Non-Color", "Height", "Height", "height", (-980, -640)),
)


def _socket(node: blinder.types.Node, collection: str, *names: str) -> blinder.types.NodeSocket:
    sockets = getattr(node, collection)
    for name in names:
        if name in sockets:
            return sockets[name]
    raise KeyError(f"{node.name}.{collection} has none of {names}")


def _udim_numbers(tiles: Any, *, label: str) -> list[int]:
    if isinstance(tiles, (str, bytes)) or not isinstance(tiles, (list, tuple)) or not tiles:
        raise TypeError(f"{label} must be a non-empty list of tile numbers")
    numbers: list[int] = []
    for tile in tiles:
        if isinstance(tile, bool) or not isinstance(tile, int) or tile < 1001 or tile > 1100:
            raise ValueError(f"{label} tile must be an integer from 1001 to 1100, got {tile!r}")
        if tile not in numbers:
            numbers.append(tile)
    return numbers


def _coerce_pbr_image(value: Any, shared_udim: list[int] | None, *, label: str) -> str | dict[str, Any] | None:
    """Accept a file path, or a UDIM slot ``{"path", "udim"}``.

    A path containing ``<UDIM>`` uses ``shared_udim`` when the slot itself has no list.
    """
    if value is None:
        return None
    if isinstance(value, str):
        if "<UDIM>" in value:
            if not shared_udim:
                raise ValueError(f"{label} contains <UDIM> and needs a udim tile list")
            return {"path": value, "udim": list(shared_udim)}
        return value
    if isinstance(value, dict):
        path = value.get("path", value.get("filepath"))
        if not isinstance(path, str) or not path.strip():
            raise TypeError(f"{label} object needs a path string")
        if "<UDIM>" not in path:
            raise ValueError(f"{label} UDIM path must contain <UDIM>")
        tiles = value["udim"] if "udim" in value else shared_udim
        return {"path": path, "udim": _udim_numbers(tiles, label=label)}
    raise TypeError(f"{label} must be a file path or a {{path, udim}} object")


def _load_udim_image(
    path: str,
    tiles: list[int],
    *,
    colorspace: str,
    datablock_name: str,
) -> blinder.types.Image:
    abs_token = os.path.abspath(path)
    if "<UDIM>" not in os.path.basename(abs_token):
        raise ValueError(f"UDIM path must contain <UDIM> in the filename, got {abs_token}")
    for number in tiles:
        tile_path = abs_token.replace("<UDIM>", str(number))
        if not os.path.isfile(tile_path):
            raise FileNotFoundError(f"UDIM tile {number} does not exist: {tile_path}")
    first = abs_token.replace("<UDIM>", str(tiles[0]))
    image = blinder.data.images.load(first, check_existing=False)
    image.filepath = abs_token
    image.filepath_raw = abs_token
    image.source = "TILED"
    wanted = set(tiles)
    have = {int(tile.number) for tile in image.tiles}
    for number in tiles:
        if number not in have:
            image.tiles.new(tile_number=number)
            have.add(number)
    for tile in image.tiles:
        if int(tile.number) in wanted:
            image.tiles.active = tile
            break
    for tile in list(image.tiles):
        if int(tile.number) not in wanted:
            image.tiles.remove(tile)
    image.colorspace_settings.name = colorspace
    image.name = datablock_name
    # Packed UDIM images are refused by the glTF exporter. Leave the tiles on disk.
    return image


def _load_pbr_image(filepath: str | dict[str, Any], *, colorspace: str, datablock_name: str) -> blinder.types.Image:
    if isinstance(filepath, dict):
        return _load_udim_image(
            filepath["path"],
            filepath["udim"],
            colorspace=colorspace,
            datablock_name=datablock_name,
        )
    if not isinstance(filepath, str) or not filepath.strip():
        raise TypeError("PBR texture path must be a non-empty string")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"PBR texture does not exist: {abs_path}")
    image = blinder.data.images.load(abs_path, check_existing=True)
    # Transfer functions live on image datablocks, not texture nodes. Never
    # change how an already accepted material interprets its pixels when a
    # second material uses that same path as data instead of color (or vice versa).
    if image.users:
        if image.colorspace_settings.name == colorspace and image.packed_file is not None:
            return image
        image = blinder.data.images.load(abs_path, check_existing=False)
    image.colorspace_settings.name = colorspace
    image.name = datablock_name
    if image.packed_file is None:
        image.pack()
    return image


def _finite_unit(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if number < 0.0 or number > 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {number}")
    return number


def _finite_metres(name: str, value: Any, *, unit: str = "metres") -> float:
    """A non-negative finite length. ``None`` is not accepted here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a finite number of {unit}, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number of {unit}, got {value!r}")
    return number


def _vec2(name: str, value: Any) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise TypeError(f"{name} must be a 2-component vector")
    return (float(value[0]), float(value[1]))


def _directx_normal_copy(filepath: str) -> str:
    """Return a sibling PNG with the green channel flipped (DirectX tangent space)."""
    from .textures import _read_png, _write_png

    image = _read_png(filepath)
    if image.ndim == 2:
        flipped = image
    else:
        flipped = image.copy()
        flipped[..., 1] = 1.0 - flipped[..., 1]
    root, ext = os.path.splitext(filepath)
    dest = f"{root}_directx{ext or '.png'}"
    _write_png(dest, flipped, depth=8)
    return dest


def _validate_uv_bindings(bindings, images):
    if bindings is None:
        return
    if not isinstance(bindings, dict):
        raise TypeError("uv_bindings must map image fields to UV layer names")
    fields = {field[0] for field in _PBR_IMAGE_FIELDS}
    for key, layer in bindings.items():
        if key not in fields or not images.get(key):
            raise ValueError(f"uv_bindings.{key} requires a corresponding image")
        if not _valid_uv_name(layer):
            raise ValueError(f"uv_bindings.{key} has an invalid UV layer name")
    # Each pair shares a single textureInfo (and therefore a single texCoord) in glTF.
    for first, second in (("base_color_image", "opacity_image"), ("metallic_image", "roughness_image")):
        if images.get(first) and images.get(second) and bindings.get(first) != bindings.get(second):
            raise ValueError(f"uv_bindings: {first} and {second} must use the same UV layer")


def _parse_uv_transform(spec: dict[str, Any], label: str = "uv_transform") -> tuple[tuple[float, float], float, tuple[float, float]]:
    if not isinstance(spec, dict):
        raise TypeError(f"{label} must be an object with location, rotation, and scale")
    location = _vec2(f"{label}.location", spec.get("location", (0.0, 0.0)))
    scale = _vec2(f"{label}.scale", spec.get("scale", (1.0, 1.0)))
    rotation = spec.get("rotation", 0.0)
    if isinstance(rotation, bool) or not isinstance(rotation, (int, float)):
        raise TypeError(f"{label}.rotation must be a number of radians")
    return location, float(rotation), scale


def _resolve_slot_uv_transform(
    key: str,
    layer: str,
    uv_transform: dict[str, Any] | None,
    uv_transforms: dict[str, dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if uv_transforms is not None:
        if key in uv_transforms:
            return uv_transforms[key]
        if layer and layer in uv_transforms:
            return uv_transforms[layer]
    return uv_transform


def _validate_uv_transforms(transforms, bindings, images, default_transform=None):
    if transforms is None:
        return
    if not isinstance(transforms, dict):
        raise TypeError("uv_transforms must map UV layer or image slot names to transform objects")
    for key, spec in transforms.items():
        if not isinstance(key, str) or not key:
            raise ValueError("uv_transforms keys must be non-empty UV layer or image slot names")
        _parse_uv_transform(spec, label=f"uv_transforms.{key}")
    for first, second in (("base_color_image", "opacity_image"), ("metallic_image", "roughness_image")):
        if images.get(first) and images.get(second):
            t1 = _resolve_slot_uv_transform(first, (bindings or {}).get(first, ""), default_transform, transforms)
            t2 = _resolve_slot_uv_transform(second, (bindings or {}).get(second, ""), default_transform, transforms)
            k1 = _parse_uv_transform(t1) if t1 else None
            k2 = _parse_uv_transform(t2) if t2 else None
            if k1 != k2:
                raise ValueError(f"uv_transforms: {first} and {second} must use the same UV transform")


def _ensure_uv_mapping(
    nt: blinder.types.NodeTree,
    uv_transform: dict[str, Any] | None,
    layer: str = "",
) -> blinder.types.NodeSocket | None:
    if not uv_transform and not layer:
        return None
    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = layer
    uv.location = (-1200, 560)
    vector = _socket(uv, "outputs", "UV")
    if not uv_transform:
        return vector
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.label = "UV Transform"
    mapping.name = "UV Transform"
    mapping.location = (-980, 560)
    if hasattr(mapping, "vector_type"):
        mapping.vector_type = "POINT"
    location, rotation, scale = _parse_uv_transform(uv_transform)
    mapping.inputs["Location"].default_value = (location[0], location[1], 0.0)
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, rotation)
    mapping.inputs["Scale"].default_value = (scale[0], scale[1], 1.0)
    nt.links.new(vector, _socket(mapping, "inputs", "Vector"))
    return _socket(mapping, "outputs", "Vector")


def _new_image_node(
    nt: blinder.types.NodeTree,
    image: blinder.types.Image,
    *,
    label: str,
    location: tuple[float, float],
    vector: blinder.types.NodeSocket | None,
) -> blinder.types.Node:
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = location
    tex.label = label
    tex.name = label
    if hasattr(tex, "interpolation"):
        tex.interpolation = "Smart"
    if vector is not None:
        nt.links.new(vector, _socket(tex, "inputs", "Vector"))
    return tex


def _link_alpha_mode(
    nt: blinder.types.NodeTree,
    bsdf: blinder.types.Node,
    *,
    mode: str,
    cutoff: float,
    source: blinder.types.NodeSocket | None,
    alpha: float,
) -> None:
    dest = _socket(bsdf, "inputs", "Alpha")
    if mode == "OPAQUE":
        dest.default_value = 1.0
        return
    if mode == "BLEND":
        if source is None:
            dest.default_value = alpha
        else:
            nt.links.new(source, dest)
        return
    less = nt.nodes.new("ShaderNodeMath")
    less.operation = "LESS_THAN"
    less.location = (80, -400)
    less.inputs[1].default_value = cutoff
    if source is None:
        less.inputs[0].default_value = alpha
    else:
        nt.links.new(source, less.inputs[0])
    invert = nt.nodes.new("ShaderNodeMath")
    invert.operation = "SUBTRACT"
    invert.location = (260, -400)
    invert.inputs[0].default_value = 1.0
    nt.links.new(less.outputs[0], invert.inputs[1])
    nt.links.new(invert.outputs[0], dest)


def create_pbr_material(
    name: str,
    *,
    base_color: Sequence[float] = (0.8, 0.8, 0.8, 1.0),
    metallic: float = 0.0,
    roughness: float = 0.5,
    ior: float = 1.5,
    alpha: float = 1.0,
    alpha_mode: str = "OPAQUE",
    alpha_cutoff: float = 0.5,
    double_sided: bool = True,
    emission: Sequence[float] | None = None,
    emission_color: Sequence[float] | None = None,
    emission_strength: float = 0.0,
    specular: float = 0.5,
    coat: float = 0.0,
    coat_roughness: float = 0.03,
    sheen: float = 0.0,
    sheen_roughness: float = 0.5,
    sheen_tint: Sequence[float] = (1.0, 1.0, 1.0, 1.0),
    transmission: float = 0.0,
    anisotropic: float = 0.0,
    anisotropic_rotation: float = 0.0,
    subsurface: float = 0.0,
    subsurface_scale: float = 0.05,
    thin_film_thickness: float = 0.0,
    thin_film_ior: float = 1.33,
    normal_convention: str = "OPENGL",
    uv_transform: dict[str, Any] | None = None,
    uv_bindings: dict[str, str] | None = None,
    uv_transforms: dict[str, dict[str, Any]] | None = None,
    udim: Sequence[int] | None = None,
    base_color_image: str | dict[str, Any] | None = None,
    metallic_image: str | dict[str, Any] | None = None,
    roughness_image: str | dict[str, Any] | None = None,
    normal_image: str | dict[str, Any] | None = None,
    opacity_image: str | dict[str, Any] | None = None,
    ao_image: str | dict[str, Any] | None = None,
    emission_image: str | dict[str, Any] | None = None,
    clearcoat_image: str | dict[str, Any] | None = None,
    sheen_image: str | dict[str, Any] | None = None,
    transmission_image: str | dict[str, Any] | None = None,
    specular_image: str | dict[str, Any] | None = None,
    height_image: str | dict[str, Any] | None = None,
    height_scale: float | None = None,
    stochastic_tiling: bool = False,
    replace: bool = False,
) -> blinder.types.Material:
    """Create (or update when `replace=True`) a Principled BSDF PBR material.

    Image paths wire Image Texture nodes. Base color, emission, and sheen tint are
    sRGB. The other maps are Non-Color. `alpha_mode` is ``OPAQUE``, ``MASK``, or
    ``BLEND``. ``DIRECTX`` normal maps are stored with the green channel flipped.
    Ambient occlusion is wired to the glTF Material Output group. Height feeds a
    Displacement node. ``height_scale`` is metres per height-map unit above the
    stock midlevel of 0.5, written to that node's Scale socket in world space, so
    a nonuniform object scale does not change the displacement distance. Omit it
    to keep object space and the stock scale of 0.01. The material
    displacement method is left untouched, so this does not enable true
    displacement, and glTF still has no height slot.

    A UDIM set is a path containing ``<UDIM>`` plus tile numbers from 1001 to 1100.
    Pass that list as ``udim`` for every such path, or as ``{"path", "udim"}`` on
    one image slot. USD writes one ``<UDIM>`` asset path. glTF has no UDIM, so
    export splits each tile into its own material.
    """
    mode = str(alpha_mode).upper()
    if mode not in ("OPAQUE", "MASK", "BLEND"):
        raise ValueError(f"alpha_mode must be OPAQUE, MASK, or BLEND, got {alpha_mode!r}")
    convention = str(normal_convention).upper()
    if convention not in ("OPENGL", "DIRECTX"):
        raise ValueError(f"normal_convention must be OPENGL or DIRECTX, got {normal_convention!r}")
    if not isinstance(double_sided, bool):
        raise TypeError("double_sided must be a boolean")
    if uv_transform is not None and not isinstance(uv_transform, dict):
        raise TypeError("uv_transform must be an object with location, rotation, and scale")
    scale_metres = None if height_scale is None else _finite_metres("height_scale", height_scale)
    if scale_metres and not height_image:
        raise ValueError("A displacement scale requires a height map")
    alpha_value = _finite_unit("alpha", alpha)
    cutoff = _finite_unit("alpha_cutoff", alpha_cutoff)
    if emission is None and emission_color is not None:
        emission = emission_color

    shared_udim = _udim_numbers(udim, label="udim") if udim is not None else None
    raw_images = {
        "base_color_image": base_color_image,
        "metallic_image": metallic_image,
        "roughness_image": roughness_image,
        "normal_image": normal_image,
        "opacity_image": opacity_image,
        "ao_image": ao_image,
        "emission_image": emission_image,
        "clearcoat_image": clearcoat_image,
        "sheen_image": sheen_image,
        "transmission_image": transmission_image,
        "specular_image": specular_image,
        "height_image": height_image,
    }
    image_args = {
        key: _coerce_pbr_image(value, shared_udim, label=key)
        for key, value in raw_images.items()
    }
    _validate_uv_bindings(uv_bindings, image_args)
    _validate_uv_transforms(uv_transforms, uv_bindings, image_args, uv_transform)
    if convention == "DIRECTX" and isinstance(image_args["normal_image"], str) and os.path.isfile(image_args["normal_image"]):
        image_args["normal_image"] = _directx_normal_copy(image_args["normal_image"])

    mat = blinder.data.materials.get(name) if replace else None
    if mat is None:
        mat = blinder.data.materials.new(name=name)
    nt = mat.node_tree
    textured = any(path is not None for path in image_args.values())
    bsdf = None if textured or uv_transform or uv_transforms or mode == "MASK" else next(
        (node for node in nt.nodes if node.type == "BSDF_PRINCIPLED"), None
    )
    output = None
    if bsdf is None:
        nt.nodes.clear()
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        output = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    else:
        output = next((node for node in nt.nodes if node.type == "OUTPUT_MATERIAL"), None)

    bsdf.inputs["Base Color"].default_value = _rgba(base_color)
    bsdf.inputs["Metallic"].default_value = _finite_unit("metallic", metallic)
    bsdf.inputs["Roughness"].default_value = _finite_unit("roughness", roughness)
    if "IOR" in bsdf.inputs:
        if isinstance(ior, bool) or not isinstance(ior, (int, float)) or float(ior) <= 0.0:
            raise ValueError(f"ior must be a positive number, got {ior!r}")
        bsdf.inputs["IOR"].default_value = float(ior)
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = _finite_unit("specular", specular)
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = _finite_unit("coat", coat)
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = _finite_unit("coat_roughness", coat_roughness)
    sheen_weight = _finite_unit("sheen", sheen)
    if sheen_image is not None and sheen_weight == 0.0:
        sheen_weight = 1.0
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen_weight
    if "Sheen Roughness" in bsdf.inputs:
        bsdf.inputs["Sheen Roughness"].default_value = _finite_unit("sheen_roughness", sheen_roughness)
    if "Sheen Tint" in bsdf.inputs:
        bsdf.inputs["Sheen Tint"].default_value = _rgba(sheen_tint)
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = _finite_unit("transmission", transmission)
    if "Anisotropic" in bsdf.inputs:
        bsdf.inputs["Anisotropic"].default_value = _finite_unit("anisotropic", anisotropic)
    if "Anisotropic Rotation" in bsdf.inputs:
        bsdf.inputs["Anisotropic Rotation"].default_value = _finite_unit("anisotropic_rotation", anisotropic_rotation)
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = _finite_unit("subsurface", subsurface)
    if "Subsurface Scale" in bsdf.inputs and subsurface > 0.0:
        bsdf.inputs["Subsurface Scale"].default_value = max(float(subsurface_scale), 0.0)
    if "Thin Film Thickness" in bsdf.inputs and thin_film_thickness > 0.0:
        bsdf.inputs["Thin Film Thickness"].default_value = max(float(thin_film_thickness), 0.0)
    if "Thin Film IOR" in bsdf.inputs and thin_film_thickness > 0.0:
        bsdf.inputs["Thin Film IOR"].default_value = max(float(thin_film_ior), 1.0)
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = _rgba(emission)
    if "Emission Strength" in bsdf.inputs:
        if isinstance(emission_strength, bool) or not isinstance(emission_strength, (int, float)):
            raise TypeError("emission_strength must be a number")
        bsdf.inputs["Emission Strength"].default_value = float(emission_strength)

    vectors = {}
    opacity_source: blinder.types.NodeSocket | None = None
    for key, colorspace, label, socket_name, kind, location in _PBR_IMAGE_FIELDS:
        path = image_args[key]
        if path is None:
            continue
        layer = (uv_bindings or {}).get(key, "")
        slot_transform = _resolve_slot_uv_transform(key, layer, uv_transform, uv_transforms)
        cache_key = (layer, _parse_uv_transform(slot_transform) if slot_transform else None)
        if cache_key not in vectors:
            vectors[cache_key] = _ensure_uv_mapping(nt, slot_transform, layer)
        image = _load_pbr_image(path, colorspace=colorspace, datablock_name=f"{mat.name}_{label.replace(' ', '')}")
        tex = _new_image_node(nt, image, label=label, location=location, vector=vectors[cache_key])
        tex["blinder_expected_colorspace"] = colorspace
        if kind == "color":
            nt.links.new(_socket(tex, "outputs", "Color"), _socket(bsdf, "inputs", socket_name))
        elif kind == "scalar":
            dest = _socket(bsdf, "inputs", socket_name)
            separate = nt.nodes.new("ShaderNodeSeparateColor")
            separate.location = (location[0] + 280, location[1])
            nt.links.new(_socket(tex, "outputs", "Color"), _socket(separate, "inputs", "Color"))
            red = _socket(separate, "outputs", "Red", "R")
            if socket_name == "Alpha":
                opacity_source = red
            else:
                nt.links.new(red, dest)
        elif kind == "normal":
            normal_map = nt.nodes.new("ShaderNodeNormalMap")
            normal_map.location = (location[0] + 280, location[1])
            normal_map.space = "TANGENT"
            normal_map.uv_map = layer
            nt.links.new(_socket(tex, "outputs", "Color"), _socket(normal_map, "inputs", "Color"))
            nt.links.new(_socket(normal_map, "outputs", "Normal"), _socket(bsdf, "inputs", "Normal"))
        elif kind == "occlusion":
            from .textures import _gltf_material_output_group

            separate = nt.nodes.new("ShaderNodeSeparateColor")
            separate.location = (location[0] + 280, location[1])
            nt.links.new(_socket(tex, "outputs", "Color"), _socket(separate, "inputs", "Color"))
            group = nt.nodes.new("ShaderNodeGroup")
            group.node_tree = _gltf_material_output_group()
            group.location = (location[0] + 520, location[1])
            group.label = "glTF Material Output"
            group.name = "glTF Material Output"
            nt.links.new(_socket(separate, "outputs", "Red", "R"), _socket(group, "inputs", "Occlusion"))
        elif kind == "height":
            if output is None:
                output = next(node for node in nt.nodes if node.type == "OUTPUT_MATERIAL")
            displace = nt.nodes.new("ShaderNodeDisplacement")
            displace.location = (location[0] + 280, location[1])
            if hasattr(displace, "space"):
                # An explicit metre scale is a world distance. Omitting it keeps
                # the historical object-space node and its stock scale.
                displace.space = "WORLD" if scale_metres is not None else "OBJECT"
            separate = nt.nodes.new("ShaderNodeSeparateColor")
            separate.location = (location[0] + 280, location[1] - 160)
            nt.links.new(_socket(tex, "outputs", "Color"), _socket(separate, "inputs", "Color"))
            nt.links.new(_socket(separate, "outputs", "Red", "R"), _socket(displace, "inputs", "Height"))
            if scale_metres is not None:
                _socket(displace, "inputs", "Scale").default_value = scale_metres
            nt.links.new(_socket(displace, "outputs", "Displacement"), _socket(output, "inputs", "Displacement"))
    _link_alpha_mode(nt, bsdf, mode=mode, cutoff=cutoff, source=opacity_source, alpha=alpha_value)
    if stochastic_tiling:
        from blinder.stochastic_tiling import apply_stochastic_tiling
        apply_stochastic_tiling(mat)
    mat.use_backface_culling = not double_sided
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if mode == "BLEND" else "DITHERED"
    return mat


def assign_material(
    targets: ObjectRef | Iterable[ObjectRef],
    material: MaterialRef,
    *,
    slot: int | None = None,
) -> list[blinder.types.Object]:
    """Assign a material (by name or `blinder.types.Material`) to one or more objects."""
    import blinder
    if isinstance(material, str):
        mat = blinder.data.materials.get(material)
        if mat is None:
            raise KeyError(f"Material not found: {material!r}")
    elif isinstance(material, blinder.types.Material):
        mat = material
    else:
        raise TypeError(f"Expected material name or blinder.types.Material, got {type(material).__name__}")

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
    _depsgraph: blinder.types.Depsgraph | None = None,
) -> dict[str, list[float]]:
    """Compute axis-aligned bounding box `{min, max, center, dimensions}` for `target`."""
    obj = get_object(target)
    if _depsgraph is None and (world_space or evaluated):
        sync()
    if evaluated:
        depsgraph = _depsgraph if _depsgraph is not None else blinder.context.evaluated_depsgraph_get()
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
    _depsgraph: blinder.types.Depsgraph | None = None,
) -> dict[str, Any]:
    """Return a JSON-serializable structural report for one object."""
    obj = get_object(target)
    if _depsgraph is None:
        sync()
    if evaluated:
        depsgraph = _depsgraph if _depsgraph is not None else blinder.context.evaluated_depsgraph_get()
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
    import blinder
    params = dict(kwargs)
    params.setdefault("export_format", export_format)
    return _run_scoped_export(
        blinder.ops.export_scene.gltf,
        filepath,
        targets=targets,
        selection_kwarg="use_selection",
        kwargs=params,
    )


def _usd_operator_registered(py_id: str) -> bool:
    """True when this build compiled in the named USD operator.

    C operators are not exposed as blinder.types classes. ``blinder.ops`` still
    synthesizes a callable for an unknown id, so registration has to be
    confirmed with ``get_rna_type()`` (KeyError when WITH_USD is off).
    """
    import blinder
    if not bool(getattr(blinder.app.build_options, "usd", False)):
        return False
    cat_name, op_name = py_id.split(".", 1)
    cat = getattr(blinder.ops, cat_name, None)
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
    import blinder
    if not _usd_operator_registered("wm.usd_export"):
        raise RuntimeError(
            "USD export is not available in this Blinder build (WITH_USD=OFF). "
            "Rebuild with -DWITH_USD=ON to enable USD/USDZ export."
        )
    return _run_scoped_export(
        blinder.ops.wm.usd_export,
        filepath,
        targets=targets,
        selection_kwarg="selected_objects_only",
        kwargs=kwargs,
    )


_IMPORT_STAGE_METRICS: dict[str, Any] | None = None


def take_import_stage_metrics() -> dict[str, Any] | None:
    """Return and clear stage metrics recorded by the last ``import_asset`` call."""
    global _IMPORT_STAGE_METRICS
    metrics = _IMPORT_STAGE_METRICS
    _IMPORT_STAGE_METRICS = None
    return metrics


def _direct3d_stage(objects: list[blinder.types.Object]) -> dict[str, Any]:
    from .optimize import mesh_stage_counts

    rows = []
    for obj in objects:
        if getattr(obj, "type", None) != "MESH" or obj.data is None:
            continue
        rows.append(mesh_stage_counts(obj))
    return {
        "vertices": sum(int(row["vertices"]) for row in rows),
        "triangles": sum(int(row["triangles"]) for row in rows),
        "objects": rows,
    }


_IMPORT_EXT_MAP: dict[str, str] = {
    ".glb": "GLTF",
    ".gltf": "GLTF",
    ".obj": "OBJ",
    ".ply": "PLY",
    ".usd": "USD",
    ".usda": "USD",
    ".usdc": "USD",
    ".usdz": "USD",
    ".svg": "SVG",
}


def _mesh_triangle_count(obj: blinder.types.Object) -> int:
    mesh = obj.data
    mesh.update()
    mesh.calc_loop_triangles()
    return len(mesh.loop_triangles)


def _triangle_budgets(counts: list[int], cap: int) -> list[int]:
    """Split ``cap`` across meshes in proportion to their current triangle counts."""
    total = sum(counts)
    if total <= cap:
        return list(counts)
    if total <= 0:
        return list(counts)
    shares = [cap * (count / float(total)) for count in counts]
    budgets = [int(share) if count > 0 else 0 for share, count in zip(shares, counts)]
    remainder = cap - sum(budgets)
    order = sorted(
        range(len(counts)),
        key=lambda index: (shares[index] - budgets[index], counts[index]),
        reverse=True,
    )
    for index in order:
        if remainder <= 0 or counts[index] <= 0:
            continue
        budgets[index] += 1
        remainder -= 1
    budgets = [min(count, budget) for count, budget in zip(counts, budgets)]
    while sum(budgets) > cap:
        index = max(range(len(budgets)), key=lambda item: budgets[item])
        if budgets[index] <= 1:
            break
        budgets[index] -= 1
    return budgets


def _decimate_to_budget(obj: blinder.types.Object, budget: int) -> int:
    from .optimize import decimate_mesh

    current = _mesh_triangle_count(obj)
    for _attempt in range(6):
        if current <= budget:
            return current
        target = budget if budget >= 1 else 1
        report = decimate_mesh(obj, target_triangles=target)
        updated = int(report["after_triangles"])
        if updated >= current:
            break
        current = updated
    return _mesh_triangle_count(obj)


def _enforce_triangle_cap(imported: list[blinder.types.Object], max_triangles: int) -> None:
    """Decimate when any mesh, or the imported total, exceeds ``max_triangles``.

    Triangle counts are stored on each mesh. The import return type stays a
    list of objects. Direct3D cleanup, when requested, runs after this so
    normals and smooth shading are applied to the decimated surface.
    """
    meshes = [obj for obj in imported if getattr(obj, "type", None) == "MESH" and obj.data is not None]
    counts = [_mesh_triangle_count(obj) for obj in meshes]
    over_budget = sum(counts) > max_triangles or any(count > max_triangles for count in counts)
    budgets = _triangle_budgets(counts, max_triangles) if over_budget else list(counts)
    finals: list[int] = []
    flags: list[bool] = []
    for obj, raw, budget in zip(meshes, counts, budgets):
        if raw > budget:
            final = _decimate_to_budget(obj, budget)
            flags.append(True)
        else:
            final = raw
            flags.append(False)
        finals.append(final)
        obj["blinder_raw_triangles"] = int(raw)
        obj["blinder_final_triangles"] = int(final)
        obj["blinder_decimated"] = bool(flags[-1])
    if sum(finals) > max_triangles or any(final > max_triangles for final in finals):
        raise RuntimeError(
            f"Triangle cap {max_triangles} was not met "
            f"(raw {sum(counts)}, final {sum(finals)})"
        )


def import_asset(
    filepath: str,
    *,
    format: str = "AUTO",
    collection: str | blinder.types.Collection | None = None,
    options: dict[str, Any] | None = None,
    generator: str | None = None,
    max_triangles: int | None = None,
    preserve_normals: bool = False,
    retain_metrics: bool = False,
) -> list[blinder.types.Object]:
    """Import an external 3D asset without mutating selection state.

    Formats are glTF/GLB, OBJ, PLY, USD, and SVG. SVG imports one logo curve.
    ``options={"as_mesh": True}`` fills that logo into a mesh, and ``options={"scale": 0.01}``
    is the SVG-unit scale (Y is flipped). ``generator="direct3d"`` marks the
    mesh as Direct3D-V3 output: outward normals, smooth shading, a clay material
    when the file has none, and a sibling ``.mp4`` recorded when that file
    exists. A missing preview does not fail the import.
    ``generator="trellis2"`` imports a TRELLIS.2 GLB through the glTF importer
    and keeps PBR textures and opacity. Direct3D clay cleanup is not applied.

    ``preserve_normals`` keeps incoming custom/split normals on a Direct3D
    import: cleanup does not recalculate face normals, and ``shade_smooth`` is
    skipped on meshes that already have a custom normal layer.

    ``max_triangles`` decimates when any imported mesh, or the imported total,
    exceeds that positive integer. Each mesh records ``blinder_raw_triangles``,
    ``blinder_final_triangles``, and ``blinder_decimated``. Direct3D cleanup
    still runs after decimation.

    Direct3D imports record ``stage_metrics`` (raw counts and topology, the
    post-decimation snapshot when ``max_triangles`` is set, the post-cleanup
    snapshot, and ``normals_preserved``). ``take_import_stage_metrics`` returns
    that dict. ``retain_metrics`` also stores it as the ``blinder_stage_metrics``
    JSON custom property on each imported mesh.

    Returns the list of newly imported objects sorted by name.
    """
    import blinder
    global _IMPORT_STAGE_METRICS
    _IMPORT_STAGE_METRICS = None
    if not isinstance(preserve_normals, bool):
        raise TypeError(f"preserve_normals must be a boolean, got {preserve_normals!r}")
    if not isinstance(retain_metrics, bool):
        raise TypeError(f"retain_metrics must be a boolean, got {retain_metrics!r}")
    if max_triangles is not None and (
        isinstance(max_triangles, bool) or not isinstance(max_triangles, int) or max_triangles < 1
    ):
        raise ValueError("'max_triangles' must be a positive integer")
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

    from .generator_import import (
        apply_direct3d_cleanup,
        apply_trellis2_mark,
        load_mesh_file,
        normalize_generator,
    )

    generator_id = normalize_generator(generator) if generator else None
    if generator_id == "direct3d-v3" and fmt not in {"GLTF", "OBJ", "PLY"}:
        raise ValueError(
            "Direct3D-V3 import accepts .glb, .gltf, .obj, or .ply. "
            f"Got format {fmt!r}."
        )
    if generator_id == "trellis2" and fmt != "GLTF":
        raise ValueError(
            "TRELLIS.2 import accepts .glb or .gltf. "
            f"Got format {fmt!r}."
        )

    if fmt == "SVG":
        from .svg_import import import_svg

        opts = dict(options or {})
        unknown = set(opts) - {"as_mesh", "scale"}
        if unknown:
            raise ValueError(f"Unsupported SVG import options: {sorted(unknown)}")
        imported = import_svg(
            abs_path,
            as_mesh=bool(opts.get("as_mesh", False)),
            scale=float(opts.get("scale", 0.01)),
        )
        imported.sort(key=lambda o: o.name)
    elif fmt in {"OBJ", "PLY"}:
        imported = load_mesh_file(abs_path, fmt, collection=collection if isinstance(collection, str) else None)
        imported.sort(key=lambda o: o.name)
    else:
        if fmt == "USD":
            if not _usd_operator_registered("wm.usd_import"):
                raise RuntimeError(
                    "USD import is not available in this Blinder build (WITH_USD=OFF). "
                    "Rebuild with -DWITH_USD=ON to enable USD/USDZ import."
                )
            op = blinder.ops.wm.usd_import
        elif fmt == "GLTF":
            op = blinder.ops.import_scene.gltf
        else:
            raise ValueError(
                f"Unsupported import format {format!r}; expected AUTO, GLTF, OBJ, PLY, USD, or SVG"
            )

        params: dict[str, Any] = dict(options or {})
        params["filepath"] = abs_path

        before_ptrs = {o.as_pointer() for o in blinder.data.objects}
        with _scoped_selection([]):
            res = op(**params)
            if "FINISHED" not in res:
                raise RuntimeError(f"Import ({fmt}) of {abs_path!r} failed: {sorted(res)}")

        imported = [o for o in blinder.data.objects if o.as_pointer() not in before_ptrs]
        imported.sort(key=lambda o: o.name)

    raw_stage = _direct3d_stage(imported) if generator_id == "direct3d-v3" else None

    if max_triangles is not None:
        _enforce_triangle_cap(imported, max_triangles)

    decimated_stage = None
    if generator_id == "direct3d-v3" and max_triangles is not None:
        decimated_stage = _direct3d_stage(imported)
        mesh_rows = decimated_stage["objects"]
        meshes = [obj for obj in imported if getattr(obj, "type", None) == "MESH" and obj.data is not None]
        flags = []
        for row, obj in zip(mesh_rows, meshes):
            flag = bool(obj.get("blinder_decimated"))
            row["decimated"] = flag
            flags.append(flag)
        decimated_stage["max_triangles"] = int(max_triangles)
        decimated_stage["decimated"] = any(flags)

    if generator_id == "direct3d-v3":
        apply_direct3d_cleanup(imported, abs_path, preserve_normals=preserve_normals)
        stage_metrics = {
            "raw": raw_stage,
            "decimated": decimated_stage,
            "cleanup": _direct3d_stage(imported),
            "normals_preserved": bool(preserve_normals),
        }
        _IMPORT_STAGE_METRICS = stage_metrics
        if retain_metrics:
            encoded = json.dumps(stage_metrics)
            for obj in imported:
                if getattr(obj, "type", None) == "MESH" and obj.data is not None:
                    obj["blinder_stage_metrics"] = encoded
    elif generator_id == "trellis2":
        apply_trellis2_mark(imported, abs_path)

    if collection is not None and imported:
        target_col = _resolve_collection(collection)
        for obj in imported:
            for col in list(obj.users_collection):
                col.objects.unlink(obj)
            target_col.objects.link(obj)

    sync()
    return imported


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
    "create_metaball",
    "create_pbr_material",
    "create_plane",
    "create_uv_sphere",
    "delete",
    "duplicate",
    "export_gltf",
    "export_usd",
    "get_object",
    "import_asset",
    "inspect_object",
    "is_batch_deferred",
    "join",
    "list_objects",
    "look_at",
    "merge_by_distance",
    "recalc_normals",
    "set_origin",
    "set_parent",
    "set_transform",
    "shade_smooth",
    "sync",
    "triangulate",
    "uv_pack_islands",
    "uv_repair_overlaps",
    "uv_repack_local",
    "uv_metric_unwrap",
    "uv_normalize_metric_density",
    "uv_set_material_density",
    "uv_smart_project",
    "uv_unwrap",
]

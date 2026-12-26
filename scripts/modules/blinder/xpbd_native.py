# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometry-nodes XPBD bridge.

The 1.6.2 binary ships ``GeometryNodeXPBDSolver``. This module builds a world
bundle, stores the cloth mesh, optional stretch and pin constraints, and an
optional mesh collider, then steps the solver. When the node is missing the
helpers report that and callers keep the NumPy path.

C++ collider-path list storage and the rod stretch/shear residual split stay
unchanged: this environment cannot rebuild native code. Self-collision is not
in the C++ solver; cloth self-collision lives on the NumPy path.
"""

from __future__ import annotations

from typing import Any

import numpy as np

_TREE_NAME = "BlinderXPBDBridge"
_MOD_NAME = "BlinderXPBD"


def available() -> bool:
    """True when this binary can create the XPBD Solver node."""
    import blinder

    try:
        tree = blinder.data.node_groups.new("_blinder_xpbd_probe", "GeometryNodeTree")
        try:
            tree.nodes.new("GeometryNodeXPBDSolver")
            return True
        finally:
            blinder.data.node_groups.remove(tree)
    except (RuntimeError, TypeError, AttributeError):
        return False


def simulate_mesh(
    cloth: Any,
    *,
    frames: int,
    pin_mask: np.ndarray | None = None,
    collider: Any | None = None,
    gravity: tuple[float, float, float] = (0.0, 0.0, -9.81),
    wind: tuple[float, float, float] = (0.0, 0.0, 0.0),
    mass: float = 0.14,
    stretch_compliance: float = 6.0e-7,
    substeps: int = 6,
    constraint_iters: int = 8,
    offset: float = 0.004,
    friction: float = 0.28,
    dt: float = 1.0 / 24.0,
) -> list[np.ndarray]:
    """Step the native XPBD solver and return world-space samples.

    ``frames`` includes the rest pose. Raises ``RuntimeError`` when the node
    is missing or the evaluated mesh cannot be read.
    """
    import blinder

    if not available():
        raise RuntimeError("GeometryNodeXPBDSolver is not in this build")
    if frames < 2:
        raise ValueError("frames must be at least 2")

    mesh = cloth.data
    rest_world = _world_positions(cloth)
    pins = np.zeros(len(rest_world), dtype=bool) if pin_mask is None else np.asarray(pin_mask, dtype=bool)
    _write_sim_attributes(
        mesh,
        rest_world,
        pins,
        gravity=gravity,
        wind=wind,
        mass=mass,
        stretch_compliance=stretch_compliance,
        cloth=cloth,
    )

    tree = _ensure_tree(
        collider_name=None if collider is None else collider.name,
        substeps=substeps,
        constraint_iters=constraint_iters,
        offset=offset,
        friction=friction,
        dt=dt,
        with_pins=bool(np.any(pins)),
    )
    modifier = cloth.modifiers.get(_MOD_NAME) or cloth.modifiers.new(_MOD_NAME, "NODES")
    modifier.node_group = tree
    samples = [rest_world.copy()]
    try:
        for _ in range(frames - 1):
            blinder.context.view_layer.update()
            evaluated = cloth.evaluated_get(blinder.context.evaluated_depsgraph_get())
            world = _world_positions(evaluated)
            if world.shape != rest_world.shape or not np.isfinite(world).all():
                raise RuntimeError("native XPBD produced an unreadable mesh")
            _write_local_positions(cloth, world)
            samples.append(world.copy())
    finally:
        if cloth.modifiers.get(_MOD_NAME) is not None:
            cloth.modifiers.remove(cloth.modifiers[_MOD_NAME])
        _clear_sim_attributes(mesh)
        _write_local_positions(cloth, rest_world)
    return samples


def _ensure_tree(
    *,
    collider_name: str | None,
    substeps: int,
    constraint_iters: int,
    offset: float,
    friction: float,
    dt: float,
    with_pins: bool,
) -> Any:
    import blinder

    existing = blinder.data.node_groups.get(_TREE_NAME)
    if existing is not None:
        blinder.data.node_groups.remove(existing)
    tree = blinder.data.node_groups.new(_TREE_NAME, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes = tree.nodes
    links = tree.links
    group_in = nodes.new("NodeGroupInput")
    group_out = nodes.new("NodeGroupOutput")
    world = nodes.new("NodeCombineBundle")
    store_geo = nodes.new("NodeStoreBundleItem")
    store_geo.socket_type = "GEOMETRY"
    store_geo.inputs["Path"].default_value = "cloth"
    links.new(world.outputs["Bundle"], store_geo.inputs["Bundle"])
    links.new(group_in.outputs[0], store_geo.inputs["Item"])
    cursor = store_geo.outputs["Bundle"]

    stretch = _store_typed_bundle(tree, "stretch", "Blinder.Constraint.EdgeLength")
    links.new(cursor, stretch.inputs["Bundle"])
    cursor = stretch.outputs["Bundle"]
    if with_pins:
        pin = _store_typed_bundle(tree, "pin", "Blinder.Constraint.PinPosition")
        links.new(cursor, pin.inputs["Bundle"])
        cursor = pin.outputs["Bundle"]
    if collider_name:
        collider_store = _store_collider(tree, collider_name, offset, friction)
        links.new(cursor, collider_store.inputs["Bundle"])
        cursor = collider_store.outputs["Bundle"]

    solver = nodes.new("GeometryNodeXPBDSolver")
    solver.inputs["Delta Time"].default_value = float(dt)
    solver.inputs["Substeps"].default_value = int(substeps)
    solver.inputs["Constraint Iterations"].default_value = int(constraint_iters)
    links.new(cursor, solver.inputs["World"])
    getter = nodes.new("NodeGetBundleItem")
    getter.socket_type = "GEOMETRY"
    getter.inputs["Path"].default_value = "cloth"
    links.new(solver.outputs["World"], getter.inputs["Bundle"])
    links.new(getter.outputs["Item"], group_out.inputs[0])
    return tree


def _store_typed_bundle(tree: Any, path: str, type_name: str) -> Any:
    combine = tree.nodes.new("NodeCombineBundle")
    typed = tree.nodes.new("NodeStoreBundleItem")
    typed.socket_type = "STRING"
    typed.inputs["Path"].default_value = "Type"
    typed.inputs["Item"].default_value = type_name
    tree.links.new(combine.outputs["Bundle"], typed.inputs["Bundle"])
    store = tree.nodes.new("NodeStoreBundleItem")
    store.socket_type = "BUNDLE"
    store.inputs["Path"].default_value = path
    tree.links.new(typed.outputs["Bundle"], store.inputs["Item"])
    return store


def _store_collider(tree: Any, collider_name: str, offset: float, friction: float) -> Any:
    import blinder

    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = blinder.data.objects[collider_name]
    if hasattr(info, "transform_space"):
        try:
            info.transform_space = "RELATIVE"
        except (TypeError, ValueError):
            info.transform_space = "ORIGINAL"
    combine = tree.nodes.new("NodeCombineBundle")
    typed = tree.nodes.new("NodeStoreBundleItem")
    typed.socket_type = "STRING"
    typed.inputs["Path"].default_value = "Type"
    typed.inputs["Item"].default_value = "Blinder.Collider.Mesh"
    tree.links.new(combine.outputs["Bundle"], typed.inputs["Bundle"])
    geom = tree.nodes.new("NodeStoreBundleItem")
    geom.socket_type = "GEOMETRY"
    geom.inputs["Path"].default_value = "geometry"
    tree.links.new(typed.outputs["Bundle"], geom.inputs["Bundle"])
    tree.links.new(info.outputs["Geometry"], geom.inputs["Item"])
    margin = tree.nodes.new("NodeStoreBundleItem")
    margin.socket_type = "FLOAT"
    margin.inputs["Path"].default_value = "margin"
    margin.inputs["Item"].default_value = float(offset)
    tree.links.new(geom.outputs["Bundle"], margin.inputs["Bundle"])
    fric = tree.nodes.new("NodeStoreBundleItem")
    fric.socket_type = "FLOAT"
    fric.inputs["Path"].default_value = "friction"
    fric.inputs["Item"].default_value = float(friction)
    tree.links.new(margin.outputs["Bundle"], fric.inputs["Bundle"])
    store = tree.nodes.new("NodeStoreBundleItem")
    store.socket_type = "BUNDLE"
    store.inputs["Path"].default_value = "collider"
    tree.links.new(fric.outputs["Bundle"], store.inputs["Item"])
    return store


def _write_sim_attributes(
    mesh: Any,
    rest_world: np.ndarray,
    pins: np.ndarray,
    *,
    gravity: tuple[float, float, float],
    wind: tuple[float, float, float],
    mass: float,
    stretch_compliance: float,
    cloth: Any,
) -> None:
    _clear_sim_attributes(mesh)
    mass_attr = mesh.attributes.new("mass", "FLOAT", "POINT")
    force_attr = mesh.attributes.new("external_force", "FLOAT_VECTOR", "POINT")
    rest_attr = mesh.attributes.new("sim:prop:stretch:rest_length", "FLOAT", "EDGE")
    compliance_attr = mesh.attributes.new("sim:prop:stretch:compliance", "FLOAT", "EDGE")
    pin_sel = mesh.attributes.new("sim:prop:pin:selection", "BOOLEAN", "POINT")
    pin_pos = mesh.attributes.new("sim:prop:pin:position", "FLOAT_VECTOR", "POINT")
    force = (
        float(gravity[0]) + float(wind[0]),
        float(gravity[1]) + float(wind[1]),
        float(gravity[2]) + float(wind[2]),
    )
    inv_world = cloth.matrix_world.inverted()
    for index in range(len(mesh.vertices)):
        mass_attr.data[index].value = 0.0 if pins[index] else float(mass)
        force_attr.data[index].vector = force
        pin_sel.data[index].value = bool(pins[index])
        local = inv_world @ _vector(rest_world[index])
        pin_pos.data[index].vector = (float(local.x), float(local.y), float(local.z))
    for edge in mesh.edges:
        a = rest_world[edge.vertices[0]]
        b = rest_world[edge.vertices[1]]
        rest_attr.data[edge.index].value = float(np.linalg.norm(b - a))
        compliance_attr.data[edge.index].value = float(stretch_compliance)


def _clear_sim_attributes(mesh: Any) -> None:
    names = (
        "mass",
        "external_force",
        "sim:prop:stretch:rest_length",
        "sim:prop:stretch:compliance",
        "sim:prop:pin:selection",
        "sim:prop:pin:position",
        "velocity",
    )
    for name in names:
        attr = mesh.attributes.get(name)
        if attr is not None:
            mesh.attributes.remove(attr)


def _world_positions(obj: Any) -> np.ndarray:
    matrix = obj.matrix_world
    coords = np.empty((len(obj.data.vertices), 3), dtype=np.float64)
    for index, vert in enumerate(obj.data.vertices):
        world = matrix @ vert.co
        coords[index] = (world.x, world.y, world.z)
    return coords


def _write_local_positions(obj: Any, world: np.ndarray) -> None:
    inverse = obj.matrix_world.inverted()
    for index, point in enumerate(world):
        obj.data.vertices[index].co = inverse @ _vector(point)
    obj.data.update()


def _vector(values: np.ndarray):
    from mathutils import Vector

    return Vector((float(values[0]), float(values[1]), float(values[2])))

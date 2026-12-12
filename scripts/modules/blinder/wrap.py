# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shrinkwrap text or a decal mesh onto a curved surface.

``NEAREST_SURFACEPOINT`` pulls each vertex to the closest point on the target.
``PROJECT`` casts along Z, which is the right choice for a flat decal sitting
above a surface. The modifier is applied, so the result is a plain mesh.
"""

from __future__ import annotations

from typing import Any

from mathutils import Vector

from . import api

METHODS = ("NEAREST_SURFACEPOINT", "PROJECT", "NEAREST_VERTEX", "TARGET_PROJECT")


def wrap_on_surface(
    target: api.ObjectRef,
    *,
    text: str | None = None,
    source: api.ObjectRef | None = None,
    name: str | None = None,
    method: str = "NEAREST_SURFACEPOINT",
    offset: float = 0.0,
    text_size: float = 0.35,
) -> dict[str, Any]:
    """Project ``text`` or an existing ``source`` mesh onto ``target``."""
    import blinder

    target_obj = api.get_object(target)
    if target_obj.type != "MESH":
        raise TypeError(f"wrap target {target_obj.name!r} is {target_obj.type}, expected MESH")
    wrap_method = str(method).upper().strip()
    if wrap_method not in METHODS:
        raise ValueError(f"method must be one of {list(METHODS)}, got {method!r}")
    gap = float(offset)
    if gap != gap:
        raise ValueError(f"offset must be finite, got {offset!r}")
    has_text = text is not None
    has_source = source is not None
    if has_text == has_source:
        raise ValueError("set exactly one of text or source")

    bounds = api.bounds(target_obj)
    if has_text:
        body = str(text)
        if not body.strip():
            raise ValueError("text must be a non-empty string")
        size = float(text_size)
        if size <= 0.0:
            raise ValueError(f"text_size must be positive, got {text_size!r}")
        label = name or f"{target_obj.name}_Text"
        center = bounds["center"]
        location = (center[0], center[1], bounds["max"][2] + size)
        obj = _text_object(label, body, size, location)
    else:
        obj = api.get_object(source)
        if obj.type != "MESH":
            raise TypeError(f"wrap source {obj.name!r} is {obj.type}, expected MESH")
        if obj.name == target_obj.name:
            raise ValueError("source and target must be different objects")

    modifier = obj.modifiers.new(name="BlinderWrap", type="SHRINKWRAP")
    try:
        modifier.target = target_obj
        modifier.wrap_method = wrap_method
        modifier.wrap_mode = "ON_SURFACE"
        modifier.offset = gap
        if wrap_method == "PROJECT":
            modifier.use_project_z = True
            modifier.use_negative_direction = True
            modifier.use_positive_direction = True
        api.apply_modifier(obj, modifier.name)
    except Exception:
        if modifier.name in obj.modifiers:
            obj.modifiers.remove(modifier)
        raise
    api.sync()
    coords = [Vector(vertex.co) for vertex in obj.data.vertices]
    if not coords:
        raise RuntimeError(f"{obj.name!r} has no vertices after shrinkwrap")
    return {
        "object": obj.name,
        "target": target_obj.name,
        "method": wrap_method,
        "text": str(text) if has_text else None,
        "offset": gap,
        "vertices": len(coords),
        "faces": len(obj.data.polygons),
        "location": [round(float(v), 6) for v in obj.location],
    }


def _text_object(name: str, body: str, size: float, location: tuple[float, float, float]):
    import blinder

    curve = blinder.data.curves.new(f"{name}_Curve", "FONT")
    curve.body = body
    curve.size = float(size)
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    obj = blinder.data.objects.new(f"{name}_Font", curve)
    blinder.context.collection.objects.link(obj)
    obj.location = Vector(location)
    api.sync()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    temporary = evaluated.to_mesh()
    vertices = [vertex.co[:] for vertex in temporary.vertices]
    faces = [tuple(poly.vertices) for poly in temporary.polygons]
    evaluated.to_mesh_clear()
    if len(faces) == 0:
        blinder.data.objects.remove(obj, do_unlink=True)
        if curve.users == 0:
            blinder.data.curves.remove(curve)
        raise RuntimeError(f"Text {body!r} produced no faces")
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.validate()
    mesh.update()
    # A font object can only hold curve data, so the baked glyphs live on a new mesh object.
    blinder.data.objects.remove(obj, do_unlink=True)
    if curve.users == 0:
        blinder.data.curves.remove(curve)
    mesh_obj = blinder.data.objects.new(name, mesh)
    mesh_obj.location = Vector(location)
    blinder.context.collection.objects.link(mesh_obj)
    return mesh_obj

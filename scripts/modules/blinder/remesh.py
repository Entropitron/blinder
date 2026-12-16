# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""QuadriFlow remesh.

Replaces a mesh with a quad-dominant surface through the existing
``object.quadriflow_remesh`` operator. The operator calls
``BLK_mesh_remesh_quadriflow``, which is a no-op unless the build was
configured with ``WITH_QUADRIFLOW``. The full agent preset turns that on.
The lite preset leaves it off and this function raises.

The remesh replaces the mesh datablock. Materials stay on the object.
UVs, vertex colors, and shape keys on the old mesh do not carry over.

``density`` names a vertex group or a POINT float attribute. 1 keeps the
default quad size. 2 packs about twice as many quads per area, so edges
there are about ``1/sqrt(2)`` as long. Missing vertex-group weights are 1.
Values outside 0.25 to 4 are clamped. The attribute is read before the
remesh, because QuadriFlow drops attributes.

``preserve_boundary`` and ``use_mesh_symmetry`` default to false. That is
the same operator call as before those arguments existed. Symmetry bisects
the mesh, so ``use_mesh_symmetry`` together with ``density`` is rejected
instead of dropping the field. ``use_mesh_curvature`` is forwarded only
when true and only when the operator RNA actually has that property.
``USE_MESH_CURVATURE`` is off in this tree, so the property is absent and
a true value raises rather than calling the operator with an unknown
argument.
"""

from __future__ import annotations

from typing import Any

import blinder

from . import api
from .api import ObjectRef

REMESH_KEYS = frozenset({"target_faces", "preserve_sharp", "seed"})

# Relative face density. 1 is the default quad size. Edge length scales as 1/sqrt(density).
DENSITY_MIN = 0.25
DENSITY_MAX = 4.0
_DENSITY_ATTR = "_blinder_quadriflow_density"


def validate_remesh_spec(spec: Any, *, object_name: str = "object") -> dict[str, Any]:
    """Validate a Scene IR ``remesh`` block without touching the scene."""
    if not isinstance(spec, dict):
        raise TypeError(f"Object {object_name!r} remesh spec must be a dict")
    unknown = set(spec.keys()) - REMESH_KEYS
    if unknown:
        raise ValueError(
            f"Object {object_name!r} remesh has unknown keys {sorted(unknown)}; "
            f"expected any of {sorted(REMESH_KEYS)}"
        )
    if "target_faces" in spec:
        faces = spec["target_faces"]
        if isinstance(faces, bool) or not isinstance(faces, int) or faces < 1:
            raise ValueError(
                f"Object {object_name!r} remesh.target_faces must be an integer >= 1, got {faces!r}"
            )
    if "preserve_sharp" in spec and not isinstance(spec["preserve_sharp"], bool):
        raise TypeError(f"Object {object_name!r} remesh.preserve_sharp must be a boolean")
    if "seed" in spec:
        seed = spec["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError(f"Object {object_name!r} remesh.seed must be an integer >= 0, got {seed!r}")
    return spec


def _read_density_values(obj: Any, name: str):
    """Return one float per vertex from a vertex group or a POINT float attribute.

    A vertex group wins when both exist. Vertices missing from the group are 1.
    """
    import numpy as np

    if not isinstance(name, str) or not name:
        raise ValueError(
            f"Object {obj.name!r} density must name a vertex group or a POINT float attribute"
        )
    mesh = obj.data
    count = len(mesh.vertices)
    group = obj.vertex_groups.get(name)
    if group is not None:
        values = np.ones(count, dtype=np.float64)
        index = group.index
        for vertex in mesh.vertices:
            for element in vertex.groups:
                if element.group == index:
                    values[vertex.index] = float(element.weight)
                    break
        return values
    attr = mesh.attributes.get(name)
    if attr is not None and attr.domain == "POINT" and attr.data_type == "FLOAT":
        values = np.empty(count, dtype=np.float32)
        attr.data.foreach_get("value", values)
        return values.astype(np.float64, copy=False)
    groups = sorted(item.name for item in obj.vertex_groups)
    attributes = sorted(item.name for item in mesh.attributes)
    raise ValueError(
        f"Object {obj.name!r} has no vertex group or POINT float attribute named {name!r}. "
        f"Vertex groups: {groups}. Attributes: {attributes}."
    )


def _clamp_density(values):
    """Clamp to ``[DENSITY_MIN, DENSITY_MAX]``. Non-finite values become 1."""
    import numpy as np

    values = np.array(values, dtype=np.float64, copy=True)
    non_finite = ~np.isfinite(values)
    values[non_finite] = 1.0
    out_of_range = (values < DENSITY_MIN) | (values > DENSITY_MAX)
    clamped = int(np.count_nonzero(non_finite | out_of_range))
    return np.clip(values, DENSITY_MIN, DENSITY_MAX).astype(np.float32), clamped


def _write_density_attribute(mesh: Any, values) -> None:
    import numpy as np

    existing = mesh.attributes.get(_DENSITY_ATTR)
    if existing is not None:
        mesh.attributes.remove(existing)
    attr = mesh.attributes.new(name=_DENSITY_ATTR, type="FLOAT", domain="POINT")
    attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32))


def quadriflow_has_property(name: str) -> bool:
    """True when ``object.quadriflow_remesh`` RNA exposes ``name``.

    ``use_mesh_curvature`` is compiled out when ``USE_MESH_CURVATURE`` is off,
    so this is how a caller tells a missing property from a real one without
    passing an unknown operator argument.
    """
    op = getattr(getattr(blinder.ops, "object", None), "quadriflow_remesh", None)
    if op is None:
        return False
    rna = None
    getter = getattr(op, "get_rna_type", None)
    if callable(getter):
        try:
            rna = getter()
        except (AttributeError, RuntimeError, TypeError):
            rna = None
    if rna is None:
        rna_type = getattr(getattr(blinder, "types", None), "OBJECT_OT_quadriflow_remesh", None)
        rna = getattr(rna_type, "bl_rna", None)
    props = getattr(rna, "properties", None)
    if props is None:
        return False
    try:
        return name in props.keys()
    except (AttributeError, TypeError):
        return False


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a boolean")
    return value


def remesh_quadriflow(
    target: ObjectRef,
    *,
    target_faces: int = 400,
    preserve_sharp: bool = False,
    seed: int = 0,
    density: str | None = None,
    preserve_boundary: bool = False,
    use_mesh_symmetry: bool = False,
    use_mesh_curvature: bool = False,
) -> dict[str, Any]:
    """Replace ``target`` with a QuadriFlow quad mesh and report the new counts.

    ``density`` is an optional vertex group or POINT float attribute. 1 keeps
    the default quad size. 2 packs about twice as many quads per area (edges
    near ``1/sqrt(2)``). Missing vertex-group weights are 1. Values outside
    0.25 to 4 are clamped and reported.

    ``preserve_boundary`` and ``use_mesh_symmetry`` default to false, the same
    operator arguments as before. ``use_mesh_symmetry`` cannot be combined with
    ``density``. ``use_mesh_curvature`` is sent only when true and only when
    the operator exposes it.
    """
    preserve_boundary = _require_bool(preserve_boundary, "preserve_boundary")
    use_mesh_symmetry = _require_bool(use_mesh_symmetry, "use_mesh_symmetry")
    use_mesh_curvature = _require_bool(use_mesh_curvature, "use_mesh_curvature")
    spec = validate_remesh_spec(
        {"target_faces": target_faces, "preserve_sharp": preserve_sharp, "seed": seed},
        object_name=getattr(target, "name", None) or "object",
    )
    obj = api.get_object(target)
    if obj.type != "MESH" or obj.data is None:
        raise TypeError(f"Object {obj.name!r} is not a mesh")
    if len(obj.data.polygons) < 1:
        raise ValueError(f"Object {obj.name!r} has no faces to remesh")
    before_faces = len(obj.data.polygons)
    before_verts = len(obj.data.vertices)
    if not hasattr(blinder.ops.object, "quadriflow_remesh"):
        raise RuntimeError(
            "QuadriFlow is not available in this Blinder build (WITH_QUADRIFLOW=OFF). "
            "Rebuild the full agent preset to enable blinder_remesh."
        )
    if density is not None and use_mesh_symmetry:
        raise RuntimeError(
            "QuadriFlow cannot apply a per-vertex density when use_mesh_symmetry is on. "
            "Symmetry bisects the mesh and would drop the density. "
            "Pass use_mesh_symmetry=False, or omit density."
        )
    if use_mesh_curvature and not quadriflow_has_property("use_mesh_curvature"):
        raise RuntimeError(
            "QuadriFlow curvature adaptivity is unsupported in this build "
            "(USE_MESH_CURVATURE is off; object.quadriflow_remesh has no use_mesh_curvature). "
            "The value was not applied."
        )
    density_clamped = 0
    created_density_attr = False
    mesh_ptr = obj.data.as_pointer()
    if density is not None:
        density_values, density_clamped = _clamp_density(_read_density_values(obj, density))
        _write_density_attribute(obj.data, density_values)
        created_density_attr = True
    operator_kwargs: dict[str, Any] = {
        "mode": "FACES",
        "target_faces": int(spec["target_faces"]),
        "use_preserve_sharp": bool(spec["preserve_sharp"]),
        "use_preserve_boundary": preserve_boundary,
        "use_mesh_symmetry": use_mesh_symmetry,
        "seed": int(spec["seed"]),
        "preserve_attributes": False,
        "smooth_normals": False,
    }
    if use_mesh_curvature:
        operator_kwargs["use_mesh_curvature"] = True
    if created_density_attr:
        operator_kwargs["density_attribute"] = _DENSITY_ATTR
    try:
        try:
            with api._scoped_selection([obj], active=obj, mode="OBJECT"):
                result = blinder.ops.object.quadriflow_remesh(**operator_kwargs)
        except RuntimeError as exc:
            raise RuntimeError(f"QuadriFlow remesh of {obj.name!r} failed: {exc}") from exc
    finally:
        current = obj.data
        if (
            created_density_attr
            and current is not None
            and current.as_pointer() == mesh_ptr
            and current.attributes.get(_DENSITY_ATTR) is not None
        ):
            current.attributes.remove(current.attributes.get(_DENSITY_ATTR))
    if result == {"CANCELLED"}:
        # Do not mention WITH_QUADRIFLOW. Callers treat that phrase as a lite build.
        # CANCELLED means the operator ran and rejected the mesh.
        raise RuntimeError(
            f"QuadriFlow remesh of {obj.name!r} was cancelled ({result}). "
            "The mesh needs to be manifold and have face normals that point in a consistent "
            "direction. Edges shorter than 0.0001 m, wire edges, and flipped faces are rejected."
        )
    if result != {"FINISHED"}:
        raise RuntimeError(
            f"QuadriFlow remesh of {obj.name!r} did not finish ({result}). "
            "A full agent build is configured with WITH_QUADRIFLOW."
        )
    mesh = obj.data
    faces = len(mesh.polygons)
    quads = sum(1 for poly in mesh.polygons if len(poly.vertices) == 4)
    stats = {
        "name": obj.name,
        "target_faces": int(spec["target_faces"]),
        "preserve_sharp": bool(spec["preserve_sharp"]),
        "preserve_boundary": preserve_boundary,
        "use_mesh_symmetry": use_mesh_symmetry,
        "seed": int(spec["seed"]),
        "faces_before": before_faces,
        "verts_before": before_verts,
        "faces": faces,
        "verts": len(mesh.vertices),
        "quads": quads,
    }
    if use_mesh_curvature:
        stats["use_mesh_curvature"] = True
    if density is not None:
        stats["density"] = density
        stats["density_clamped"] = density_clamped
        stats["density_min"] = DENSITY_MIN
        stats["density_max"] = DENSITY_MAX
        if density_clamped:
            stats["density_warning"] = (
                f"Clamped {density_clamped} density values to [{DENSITY_MIN}, {DENSITY_MAX}]."
            )
    return stats

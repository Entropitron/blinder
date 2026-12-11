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
"""

from __future__ import annotations

from typing import Any

import blinder

from . import api
from .api import ObjectRef

REMESH_KEYS = frozenset({"target_faces", "preserve_sharp", "seed"})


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


def remesh_quadriflow(
    target: ObjectRef,
    *,
    target_faces: int = 400,
    preserve_sharp: bool = False,
    seed: int = 0,
) -> dict[str, Any]:
    """Replace ``target`` with a QuadriFlow quad mesh and report the new counts."""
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
    try:
        with api._scoped_selection([obj], active=obj, mode="OBJECT"):
            result = blinder.ops.object.quadriflow_remesh(
                mode="FACES",
                target_faces=int(spec["target_faces"]),
                use_preserve_sharp=bool(spec["preserve_sharp"]),
                use_preserve_boundary=False,
                use_mesh_symmetry=False,
                seed=int(spec["seed"]),
                preserve_attributes=False,
                smooth_normals=False,
            )
    except RuntimeError as exc:
        raise RuntimeError(f"QuadriFlow remesh of {obj.name!r} failed: {exc}") from exc
    if result != {"FINISHED"}:
        raise RuntimeError(
            f"QuadriFlow remesh of {obj.name!r} did not finish ({result}). "
            "The mesh must be manifold with consistent face normals, and this build must "
            "be configured with WITH_QUADRIFLOW."
        )
    mesh = obj.data
    faces = len(mesh.polygons)
    quads = sum(1 for poly in mesh.polygons if len(poly.vertices) == 4)
    return {
        "name": obj.name,
        "target_faces": int(spec["target_faces"]),
        "preserve_sharp": bool(spec["preserve_sharp"]),
        "seed": int(spec["seed"]),
        "faces_before": before_faces,
        "verts_before": before_verts,
        "faces": faces,
        "verts": len(mesh.vertices),
        "quads": quads,
    }

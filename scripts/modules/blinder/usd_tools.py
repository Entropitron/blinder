# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""OpenUSD stage inspection and non-destructive `.usda` layer composition helpers."""

from __future__ import annotations

import hashlib
import os
from typing import Any, Sequence


def is_usd_python_available() -> bool:
    """Return True when native `pxr.Usd` Python bindings are available in this build."""
    try:
        from pxr import Usd  # type: ignore[import-not-found]  # noqa: F401
        return True
    except Exception:
        return False


def inspect_usd_stage(filepath: str, *, max_prims: int = 500) -> dict[str, Any]:
    """Inspect a `.usd`/`.usda`/`.usdc`/`.usdz` stage directly via `pxr.Usd` without modifying the active scene."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"USD file not found: {abs_path}")

    if not is_usd_python_available():
        raise RuntimeError("Native OpenUSD Python bindings (pxr.Usd) are unavailable in this Blinder build (WITH_USD=OFF)")

    from pxr import Usd, UsdGeom, UsdShade  # type: ignore[import-not-found]

    stage = Usd.Stage.Open(abs_path)
    if stage is None:
        raise RuntimeError(f"pxr.Usd.Stage.Open failed for {abs_path!r}")

    root_layer = stage.GetRootLayer()
    up_axis = str(UsdGeom.GetStageUpAxis(stage))
    meters_per_unit = float(UsdGeom.GetStageMetersPerUnit(stage))
    default_prim = stage.GetDefaultPrim()
    default_prim_name = default_prim.GetName() if default_prim and default_prim.IsValid() else None
    sublayers = [str(p) for p in root_layer.subLayerPaths]

    prims_out: list[dict[str, Any]] = []
    materials_out: list[str] = []
    mesh_count = 0
    total_prims = 0

    for prim in stage.Traverse():
        total_prims += 1
        ptype = str(prim.GetTypeName())
        ppath = str(prim.GetPath())
        if ptype == "Material":
            materials_out.append(ppath)
        if ptype == "Mesh":
            mesh_count += 1
        if len(prims_out) < max_prims:
            rec: dict[str, Any] = {
                "path": ppath,
                "name": prim.GetName(),
                "type": ptype,
                "active": bool(prim.IsActive()),
            }
            if ptype == "Mesh":
                mesh = UsdGeom.Mesh(prim)
                pts = mesh.GetPointsAttr().Get()
                fvc = mesh.GetFaceVertexCountsAttr().Get()
                rec["vertices"] = len(pts) if pts is not None else 0
                rec["faces"] = len(fvc) if fvc is not None else 0
            binding_api = UsdShade.MaterialBindingAPI(prim)
            bound_mat, _ = binding_api.ComputeBoundMaterial()
            if bound_mat and bound_mat.GetPrim().IsValid():
                rec["material"] = str(bound_mat.GetPath())
            prims_out.append(rec)

    bounds_dict: dict[str, Any] | None = None
    try:
        bbox_cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        world_box = bbox_cache.ComputeWorldBound(stage.GetPseudoRoot())
        rng = world_box.ComputeAlignedRange()
        if not rng.IsEmpty():
            mn = rng.GetMin()
            mx = rng.GetMax()
            bounds_dict = {
                "min": [round(float(mn[i]), 6) for i in range(3)],
                "max": [round(float(mx[i]), 6) for i in range(3)],
                "dimensions": [round(float(mx[i] - mn[i]), 6) for i in range(3)],
            }
    except Exception:
        bounds_dict = None

    return {
        "filepath": abs_path,
        "bytes": os.path.getsize(abs_path),
        "up_axis": up_axis,
        "meters_per_unit": meters_per_unit,
        "default_prim": default_prim_name,
        "sublayers": sublayers,
        "prim_count": total_prims,
        "mesh_count": mesh_count,
        "materials": materials_out,
        "bounds": bounds_dict,
        "truncated": total_prims > max_prims,
        "prims": prims_out,
    }


def compose_usd_layers(
    output_usda: str,
    sublayers: Sequence[str],
    *,
    up_axis: str = "Y",
    meters_per_unit: float = 1.0,
    default_prim: str | None = None,
    relative_paths: bool = True,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a non-destructive plain-text `.usda` composition layer referencing `sublayers` (strongest first)."""
    if not isinstance(output_usda, str) or not output_usda.strip():
        raise ValueError("'output_usda' must be a non-empty file path")
    if not output_usda.lower().endswith((".usda", ".usd")):
        raise ValueError(f"'output_usda' must end with '.usda' or '.usd', got {output_usda!r}")
    if not isinstance(sublayers, (list, tuple)) or not sublayers:
        raise ValueError("'sublayers' must be a non-empty list of USD layer paths")

    axis_key = str(up_axis).upper()
    if axis_key not in ("Y", "Z"):
        raise ValueError(f"up_axis must be 'Y' or 'Z', got {up_axis!r}")

    abs_out = os.path.abspath(output_usda)
    out_dir = os.path.dirname(abs_out)
    if create_dirs and out_dir:
        os.makedirs(out_dir, exist_ok=True)

    resolved_refs: list[str] = []
    for layer in sublayers:
        if not isinstance(layer, str) or not layer.strip():
            raise ValueError(f"Invalid sublayer path: {layer!r}")
        if relative_paths and out_dir:
            if os.path.isabs(layer):
                rel = os.path.relpath(layer, out_dir).replace(os.sep, "/")
            else:
                rel = layer.replace(os.sep, "/")
            if not rel.startswith((".", "/")):
                rel = "./" + rel
            resolved_refs.append(rel)
        else:
            full = layer if os.path.isabs(layer) else os.path.join(out_dir, layer)
            resolved_refs.append(os.path.abspath(full).replace(os.sep, "/"))

    lines = ["#usda 1.0", "("]
    if default_prim:
        lines.append(f'    defaultPrim = "{default_prim}"')
    lines.append(f"    metersPerUnit = {float(meters_per_unit):g}")
    lines.append("    subLayers = [")
    for idx, ref in enumerate(resolved_refs):
        comma = "," if idx < len(resolved_refs) - 1 else ""
        lines.append(f"        @{ref}@{comma}")
    lines.append("    ]")
    lines.append(f'    upAxis = "{axis_key}"')
    lines.append(")")
    lines.append("")

    raw = "\n".join(lines).encode("utf-8")
    with open(abs_out, "wb") as fh:
        fh.write(raw)

    validated_prims: int | None = None
    if is_usd_python_available():
        from pxr import Usd  # type: ignore[import-not-found]
        stage = Usd.Stage.Open(abs_out)
        if stage is None:
            raise RuntimeError(f"Composed USD stage failed to open via pxr.Usd: {abs_out}")
        validated_prims = sum(1 for _ in stage.Traverse())

    return {
        "filepath": abs_out,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "up_axis": axis_key,
        "meters_per_unit": float(meters_per_unit),
        "default_prim": default_prim,
        "sublayers": resolved_refs,
        "pxr_validated": validated_prims is not None,
        "prim_count": validated_prims,
    }


__all__ = [
    "compose_usd_layers",
    "inspect_usd_stage",
    "is_usd_python_available",
]

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""IGES and native OCCT BREP import and export, in millimeters.

IGES uses CAF when the bindings succeed, so part names, colors, and layers
can round-trip. Native ``.brep`` stores the OCCT B-Rep only: names, colors,
and layers are not in that format. 3MF is not bound in this NanoCCT build.
"""

from __future__ import annotations

import os
from typing import Any

from . import build, store
from .step_io import caf_once, export_names, ingest_parts, prefix_name


def export_iges(
    filepath: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
) -> dict[str, Any]:
    path = _path(filepath, (".iges", ".igs"), must_exist=False)
    selected = export_names(name, names)
    records = [store.get(item) for item in selected]
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    caf_once(lambda: _write_iges_caf(path, records), "IGES CAF export")
    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise ValueError(f"IGES export wrote no file at {path}")
    return {
        "filepath": path,
        "exported_names": selected,
        "solid_count": len(selected),
        "file_size_bytes": os.path.getsize(path),
        "units": "MM",
        "format": "iges",
        "reader": "caf",
    }


def import_iges(
    filepath: str,
    *,
    name: str | None = None,
    split_solids: bool = True,
    auto_tessellate: bool = True,
    linear_deflection_mm: float | None = None,
    angular_deflection_deg: float | None = None,
) -> dict[str, Any]:
    path = _path(filepath, (".iges", ".igs"), must_exist=True)
    if not isinstance(split_solids, bool):
        raise ValueError("split_solids must be a boolean")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    linear = 0.1 if linear_deflection_mm is None else build.positive(linear_deflection_mm, "linear_deflection_mm")
    angular = 20.0 if angular_deflection_deg is None else build.positive(angular_deflection_deg, "angular_deflection_deg")
    prefix = prefix_name(name, path)

    def _once():
        parts, units = _read_iges_caf(path)
        if not parts:
            raise ValueError(f"IGES file {path} contains no transferable shape")
        return parts, units

    parts, units = caf_once(_once, f"IGES CAF import of {path}")
    parts = [{**part, "shape": _ensure_solids(part["shape"])} for part in parts]
    return ingest_parts(
        path,
        parts,
        units,
        prefix=prefix,
        split_solids=split_solids,
        auto_tessellate=auto_tessellate,
        linear=linear,
        angular=angular,
        kind="iges",
    )


def export_brep(
    filepath: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
) -> dict[str, Any]:
    path = _path(filepath, (".brep",), must_exist=False)
    selected = export_names(name, names)
    records = [store.get(item) for item in selected]
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    from nanocct.BRepTools import BRepTools

    shape = records[0].shape if len(records) == 1 else build.compound([record.shape for record in records])
    if not BRepTools.Write_s(shape, path):
        raise ValueError(f"BREP write failed for {path}")
    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise ValueError(f"BREP export wrote no file at {path}")
    return {
        "filepath": path,
        "exported_names": selected,
        "solid_count": len(selected),
        "file_size_bytes": os.path.getsize(path),
        "units": "MM",
        "format": "brep",
        "names_preserved": False,
        "note": "Native BREP stores geometry only; part names, colors, and layers are not in the file.",
    }


def import_brep(
    filepath: str,
    *,
    name: str | None = None,
    split_solids: bool = True,
    auto_tessellate: bool = True,
    linear_deflection_mm: float | None = None,
    angular_deflection_deg: float | None = None,
) -> dict[str, Any]:
    path = _path(filepath, (".brep",), must_exist=True)
    if not isinstance(split_solids, bool):
        raise ValueError("split_solids must be a boolean")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    linear = 0.1 if linear_deflection_mm is None else build.positive(linear_deflection_mm, "linear_deflection_mm")
    angular = 20.0 if angular_deflection_deg is None else build.positive(angular_deflection_deg, "angular_deflection_deg")
    prefix = prefix_name(name, path)
    from nanocct.BRep import BRep_Builder
    from nanocct.BRepTools import BRepTools
    from nanocct.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    builder = BRep_Builder()
    if not BRepTools.Read_s(shape, path, builder):
        raise ValueError(f"BREP file {path} could not be read")
    if shape is None or shape.IsNull():
        raise ValueError(f"BREP file {path} contains no shape")
    parts = [{"name": prefix, "shape": shape, "color": None, "layer": None}]
    units = {"length": ["MM"], "system_mm": 1.0, "converted_to": "mm", "reader": "brep"}
    result = ingest_parts(
        path,
        parts,
        units,
        prefix=prefix,
        split_solids=split_solids,
        auto_tessellate=auto_tessellate,
        linear=linear,
        angular=angular,
        kind="brep",
    )
    result["names_preserved"] = False
    return result


def _write_iges_caf(path: str, records: list[store.SolidRecord]) -> None:
    from nanocct.IGESCAFControl import IGESCAFControl_Writer
    from nanocct.Quantity import Quantity_Color, Quantity_TOC_RGB
    from nanocct.TCollection import TCollection_ExtendedString
    from nanocct.TDataStd import TDataStd_Name
    from nanocct.XCAFApp import XCAFApp_Application
    from nanocct.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

    app = XCAFApp_Application.GetApplication_s()
    doc = app.NewDocument(TCollection_ExtendedString("BinXCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    layer_tool = XCAFDoc_DocumentTool.LayerTool_s(doc.Main())
    for record in records:
        label = shape_tool.AddShape(record.shape, False)
        if label.IsNull():
            raise ValueError(f"IGES export could not add solid {record.name!r}")
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(record.name))
        if record.color is not None:
            rgb = record.color
            color_tool.SetColor(
                label,
                Quantity_Color(float(rgb[0]), float(rgb[1]), float(rgb[2]), Quantity_TOC_RGB),
                XCAFDoc_ColorType.XCAFDoc_ColorSurf,
            )
        if record.layer:
            layer_tool.SetLayer(label, TCollection_ExtendedString(record.layer))
    writer = IGESCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    writer.SetLayerMode(True)
    if not writer.Transfer(doc):
        raise ValueError("IGES CAF transfer failed")
    if not writer.Write(path):
        raise ValueError(f"IGES CAF write failed for {path}")


def _read_iges_caf(path: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.IGESCAFControl import IGESCAFControl_Reader
    from nanocct.NCollection import NCollection_Sequence__TDF_Label
    from nanocct.TCollection import TCollection_ExtendedString
    from nanocct.TDataStd import TDataStd_Name
    from nanocct.XCAFApp import XCAFApp_Application
    from nanocct.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
    from .step_io import _label_color, _label_layer

    reader = IGESCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise ValueError(f"IGES file {path} could not be read")
    app = XCAFApp_Application.GetApplication_s()
    doc = app.NewDocument(TCollection_ExtendedString("BinXCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)
    if not reader.Transfer(doc):
        raise ValueError(f"IGES file {path} could not be transferred")
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    layer_tool = XCAFDoc_DocumentTool.LayerTool_s(doc.Main())
    labels = NCollection_Sequence__TDF_Label()
    shape_tool.GetFreeShapes(labels)
    parts: list[dict[str, Any]] = []
    for index in range(1, labels.Length() + 1):
        label = labels.Value(index)
        shape = XCAFDoc_ShapeTool.GetShape_s(label)
        if shape is None or shape.IsNull():
            continue
        found, attr = label.FindAttribute(TDataStd_Name.GetID_s())
        part_name = None
        if found:
            text = str(TDataStd_Name(attr).Get().ToExtString()).strip()
            if text:
                part_name = text
        parts.append({
            "name": part_name,
            "shape": shape,
            "color": _label_color(color_tool, shape),
            "layer": _label_layer(layer_tool, label),
        })
    units = {"length": ["MM"], "system_mm": 1.0, "converted_to": "mm", "reader": "caf"}
    return parts, units


def _ensure_solids(shape: Any) -> Any:
    """IGES often stores a closed body as faces. Sew them into a solid."""
    if store.indexed_shapes(shape, "solid"):
        return shape
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from nanocct.ShapeFix import ShapeFix_Solid
    from nanocct.TopoDS import Shell

    sewing = BRepBuilderAPI_Sewing(1.0e-4)
    sewing.Add(shape)
    sewing.Perform()
    sewed = sewing.SewedShape()
    if sewed is None or sewed.IsNull():
        raise ValueError("IGES sewing produced an empty shape")
    if store.indexed_shapes(sewed, "solid"):
        return sewed
    shells = store.indexed_shapes(sewed, "shell")
    if not shells:
        raise ValueError("IGES shape contains no solid or closed shell")
    solids = []
    for shell in shells:
        maker = BRepBuilderAPI_MakeSolid(Shell(shell))
        if not maker.IsDone():
            raise ValueError("IGES shell could not be closed into a solid")
        solid = maker.Solid()
        fixer = ShapeFix_Solid(solid)
        fixer.Perform()
        solids.append(fixer.Solid())
    if len(solids) == 1:
        return solids[0]
    return build.compound(solids)


def _path(filepath: Any, suffixes: tuple[str, ...], *, must_exist: bool) -> str:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty path")
    path = os.path.abspath(filepath)
    lowered = path.lower()
    if not any(lowered.endswith(suffix) for suffix in suffixes):
        joined = " or ".join(suffixes)
        raise ValueError(f"filepath must end with {joined}")
    if must_exist and not os.path.isfile(path):
        raise ValueError(f"file {path} does not exist")
    if must_exist and os.path.getsize(path) <= 0:
        raise ValueError(f"file {path} is empty")
    return path

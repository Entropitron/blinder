# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""STEP import and export for stored B-Rep solids, in millimeters."""

from __future__ import annotations

import os
from typing import Any

from . import build, store

_SCHEMAS = {
    "AP203": "AP203",
    "AP214": "AP214IS",
    "AP214IS": "AP214IS",
    "AP242": "AP242DIS",
    "AP242DIS": "AP242DIS",
}
_MM_PER_UNIT = 0.001


def export_step(
    filepath: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
    schema: str | None = None,
) -> dict[str, Any]:
    path = _step_path(filepath, must_exist=False)
    selected = _export_names(name, names)
    schema_name, schema_token = _schema(schema)
    _prepare_writer(schema_token)
    records = [store.get(item) for item in selected]
    _write_shapes(path, [(record.name, record.shape) for record in records])
    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise ValueError(f"STEP export wrote no file at {path}")
    return {
        "filepath": path,
        "exported_names": selected,
        "solid_count": len(selected),
        "file_size_bytes": os.path.getsize(path),
        "schema": schema_name,
        "units": "MM",
    }


def import_step(
    filepath: str,
    *,
    name: str | None = None,
    split_solids: bool = True,
    auto_tessellate: bool = True,
    linear_deflection_mm: float | None = None,
    angular_deflection_deg: float | None = None,
) -> dict[str, Any]:
    path = _step_path(filepath, must_exist=True)
    if not isinstance(split_solids, bool):
        raise ValueError("split_solids must be a boolean")
    if not isinstance(auto_tessellate, bool):
        raise ValueError("auto_tessellate must be a boolean")
    linear = 0.1 if linear_deflection_mm is None else build.positive(linear_deflection_mm, "linear_deflection_mm")
    angular = 20.0 if angular_deflection_deg is None else build.positive(angular_deflection_deg, "angular_deflection_deg")
    prefix = _prefix(name, path)
    parts, units = _read_parts(path)
    if not parts:
        raise ValueError(f"STEP file {path} contains no transferable shape")

    imported: list[tuple[str, Any]] = []
    if split_solids:
        used: set[str] = set()
        unnamed = 0
        for part_name, shape in parts:
            solids = store.indexed_shapes(shape, "solid")
            if not solids:
                raise ValueError(f"STEP part {part_name or prefix!r} contains no solid")
            for index, solid in enumerate(solids, start=1):
                if part_name and len(solids) == 1:
                    candidate = part_name
                elif part_name:
                    candidate = f"{part_name}_{index}"
                else:
                    unnamed += 1
                    candidate = f"{prefix}_{unnamed}"
                imported.append((_unique(candidate, used), solid))
    else:
        compound = parts[0][1] if len(parts) == 1 else build.compound([shape for _, shape in parts])
        imported.append((prefix, compound))

    warnings: list[str] = []
    records = []
    total_volume = 0.0
    bbox = None
    meshes = []
    for solid_name, shape in imported:
        fixed, warning = _validated(shape, solid_name)
        if warning:
            warnings.append(warning)
        record = store.SolidRecord(
            name=solid_name,
            shape=fixed,
            kind="step",
            recipe={"filepath": path, "source_units": units, "split_solids": split_solids},
        )
        store.put(record)
        records.append(record)
        info = store.inspect_record(record)
        total_volume += float(info["volume_mm3"])
        bbox = _union_bbox(bbox, info["bbox_mm"])
        if auto_tessellate:
            from .meshing import tessellate_record

            meshes.append(tessellate_record(
                record,
                mesh_name=solid_name,
                linear_deflection_mm=linear,
                angular_deflection_deg=angular,
            ))

    result = {
        "imported_names": [record.name for record in records],
        "solid_count": len(records),
        "total_volume_mm3": total_volume,
        "bbox_mm": bbox or [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "warnings": warnings,
        "units": units,
        "filepath": path,
        "split_solids": split_solids,
    }
    if meshes:
        result["meshes"] = meshes
    return result


def _export_names(name: str | None, names: list[str] | None) -> list[str]:
    if name is not None and names is not None:
        raise ValueError("export accepts name or names, not both")
    if name is not None:
        return [build.name(name)]
    if names is not None:
        if not isinstance(names, list) or not names:
            raise ValueError("names must be a non-empty list of solid names")
        selected = [build.name(item) for item in names]
        if len(selected) != len(set(selected)):
            raise ValueError("names must not repeat a solid")
        return selected
    selected = store.names()
    if not selected:
        raise ValueError("no solids are stored to export")
    return selected


def _schema(schema: str | None) -> tuple[str, str]:
    if schema is None:
        return "AP214", _SCHEMAS["AP214"]
    if not isinstance(schema, str) or schema not in _SCHEMAS:
        raise ValueError("schema must be AP203, AP214, or AP242")
    public = "AP214" if schema.startswith("AP214") else "AP242" if schema.startswith("AP242") else "AP203"
    return public, _SCHEMAS[schema]


def _prepare_writer(schema_token: str) -> None:
    from nanocct.Interface import Interface_Static
    from nanocct.STEPControl import STEPControl_Controller

    if not STEPControl_Controller.Init_s():
        raise ValueError("STEP controller failed to initialize")
    if not Interface_Static.SetCVal_s("write.step.schema", schema_token):
        raise ValueError(f"STEP schema {schema_token} is not supported")
    if not Interface_Static.SetCVal_s("write.step.unit", "MM"):
        raise ValueError("STEP millimeter units could not be set")


def _write_shapes(path: str, parts: list[tuple[str, Any]]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        _write_caf(path, parts)
        return
    except Exception:
        _write_control(path, [shape for _, shape in parts])


def _write_caf(path: str, parts: list[tuple[str, Any]]) -> None:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.STEPCAFControl import STEPCAFControl_Writer
    from nanocct.STEPControl import STEPControl_AsIs
    from nanocct.TCollection import TCollection_ExtendedString
    from nanocct.TDataStd import TDataStd_Name
    from nanocct.XCAFApp import XCAFApp_Application
    from nanocct.XCAFDoc import XCAFDoc_DocumentTool

    app = XCAFApp_Application.GetApplication_s()
    doc = app.NewDocument(TCollection_ExtendedString("BinXCAF"))
    # XCAF length units are meters. 0.001 keeps the stored millimeter coordinates.
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, _MM_PER_UNIT)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    for name, shape in parts:
        label = shape_tool.AddShape(shape, False)
        if label.IsNull():
            raise ValueError(f"STEP export could not add solid {name!r}")
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    if not writer.Transfer(doc, STEPControl_AsIs):
        raise ValueError("STEP CAF transfer failed")
    if writer.Write(path) != IFSelect_RetDone:
        raise ValueError(f"STEP CAF write failed for {path}")


def _write_control(path: str, shapes: list[Any]) -> None:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.STEPControl import STEPControl_AsIs, STEPControl_Writer

    writer = STEPControl_Writer()
    for shape in shapes:
        if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
            raise ValueError("STEP transfer failed")
    if writer.Write(path) != IFSelect_RetDone:
        raise ValueError(f"STEP write failed for {path}")


def _read_parts(path: str) -> tuple[list[tuple[str | None, Any]], dict[str, Any]]:
    try:
        parts, units = _read_caf(path)
        if parts:
            return parts, units
    except Exception:
        pass
    return _read_control(path)


def _read_caf(path: str) -> tuple[list[tuple[str | None, Any]], dict[str, Any]]:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.NCollection import NCollection_Sequence__TDF_Label
    from nanocct.STEPCAFControl import STEPCAFControl_Reader
    from nanocct.STEPControl import STEPControl_Controller
    from nanocct.TCollection import TCollection_ExtendedString
    from nanocct.TDataStd import TDataStd_Name
    from nanocct.XCAFApp import XCAFApp_Application
    from nanocct.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    if not STEPControl_Controller.Init_s():
        raise ValueError("STEP controller failed to initialize")
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise ValueError(f"STEP file {path} could not be read")
    app = XCAFApp_Application.GetApplication_s()
    doc = app.NewDocument(TCollection_ExtendedString("BinXCAF"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, _MM_PER_UNIT)
    if not reader.Transfer(doc):
        raise ValueError(f"STEP file {path} could not be transferred")
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels = NCollection_Sequence__TDF_Label()
    shape_tool.GetFreeShapes(labels)
    parts: list[tuple[str | None, Any]] = []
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
        parts.append((part_name, shape))
    units = _units_from_control(path)
    units["reader"] = "caf"
    return parts, units


def _read_control(path: str) -> tuple[list[tuple[str | None, Any]], dict[str, Any]]:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.STEPControl import STEPControl_Controller, STEPControl_Reader

    if not STEPControl_Controller.Init_s():
        raise ValueError("STEP controller failed to initialize")
    reader = STEPControl_Reader()
    reader.SetSystemLengthUnit(1.0)
    status = reader.ReadFile(path)
    if status != IFSelect_RetDone:
        raise ValueError(f"STEP file {path} could not be read")
    transferred = reader.TransferRoots()
    if transferred <= 0 or reader.NbShapes() <= 0:
        raise ValueError(f"STEP file {path} contains no transferable shape")
    parts = []
    for index in range(1, reader.NbShapes() + 1):
        shape = reader.Shape(index)
        if shape is not None and not shape.IsNull():
            parts.append((None, shape))
    if not parts:
        shape = reader.OneShape()
        if shape is None or shape.IsNull():
            raise ValueError(f"STEP file {path} contains no transferable shape")
        parts.append((None, shape))
    units = _file_units(reader)
    units["reader"] = "control"
    return parts, units


def _units_from_control(path: str) -> dict[str, Any]:
    from nanocct.IFSelect import IFSelect_RetDone
    from nanocct.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    reader.SetSystemLengthUnit(1.0)
    if reader.ReadFile(path) != IFSelect_RetDone:
        return {"length": [], "system_mm": 1.0, "converted_to": "mm"}
    return _file_units(reader)


def _file_units(reader: Any) -> dict[str, Any]:
    from nanocct.NCollection import NCollection_Sequence__TCollection_AsciiString

    lengths = NCollection_Sequence__TCollection_AsciiString()
    angles = NCollection_Sequence__TCollection_AsciiString()
    solids = NCollection_Sequence__TCollection_AsciiString()
    reader.FileUnits(lengths, angles, solids)
    names = [lengths.Value(index).ToCString() for index in range(1, lengths.Length() + 1)]
    return {
        "length": names,
        "system_mm": float(reader.SystemLengthUnit()),
        "converted_to": "mm",
    }


def _validated(shape: Any, name: str) -> tuple[Any, str | None]:
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.ShapeFix import ShapeFix_Shape

    if shape is None or shape.IsNull():
        raise ValueError(f"imported solid {name!r} is empty")
    warning = None
    if not BRepCheck_Analyzer(shape).IsValid():
        fixer = ShapeFix_Shape(shape)
        fixer.Perform()
        shape = fixer.Shape()
        if shape is None or shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
            warning = f"{name} failed BRepCheck_Analyzer"
        else:
            warning = f"{name} was repaired before import"
    solids = store.indexed_shapes(shape, "solid")
    if not solids:
        raise ValueError(f"imported shape {name!r} contains no solid")
    return shape, warning


def _step_path(filepath: Any, *, must_exist: bool) -> str:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty path")
    path = os.path.abspath(filepath)
    lowered = path.lower()
    if not (lowered.endswith(".step") or lowered.endswith(".stp")):
        raise ValueError("filepath must end with .step or .stp")
    if must_exist and not os.path.isfile(path):
        raise ValueError(f"STEP file {path} does not exist")
    if must_exist and os.path.getsize(path) <= 0:
        raise ValueError(f"STEP file {path} is empty")
    return path


def _prefix(name: str | None, path: str) -> str:
    if name is not None:
        return build.name(name)
    stem = os.path.splitext(os.path.basename(path))[0]
    if not stem:
        raise ValueError("name must be a non-empty string")
    return stem


def _unique(name: str, used: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate in used:
        candidate = f"{name}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _union_bbox(current: list[float] | None, bbox: list[float]) -> list[float]:
    if current is None:
        return list(bbox)
    return [
        min(current[0], bbox[0]), min(current[1], bbox[1]), min(current[2], bbox[2]),
        max(current[3], bbox[3]), max(current[4], bbox[4]), max(current[5], bbox[5]),
    ]

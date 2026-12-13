# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bind a Preview Surface in a stronger layer without importing the scene.

Targets are editable meshes or face GeomSubsets in the materialBind family.
Subset topology is checked with UsdGeom.Subset.ValidateFamily before binding.
"""

import math
import os
from pathlib import Path
import tempfile

from . import stage_edits


def _channels(types):
    return {
        "base_color": ("diffuseColor", types.Color3f, "rgb"),
        "normal": ("normal", types.Normal3f, "rgb"),
        "roughness": ("roughness", types.Float, "r"),
        "metallic": ("metallic", types.Float, "r"),
        "height": ("displacement", types.Float, "r"),
        "ao": ("occlusion", types.Float, "r"),
    }


def _network(stage, path, pbr, files, uv, height_scale):
    from pxr import Sdf, UsdShade

    types = Sdf.ValueTypeNames
    material = UsdShade.Material.Define(stage, path)

    def shader(name, identifier):
        node = UsdShade.Shader.Define(stage, path + "/" + name)
        node.CreateIdAttr(identifier)
        return node

    def connect(target, source):
        if not target.ConnectToSource(source):
            raise ValueError(f"Cannot connect {source.GetFullName()} to {target.GetFullName()}")

    surface = shader("Surface", "UsdPreviewSurface")
    connect(material.CreateSurfaceOutput(), surface.CreateOutput("surface", types.Token))
    rgba = pbr.get("base_color", [.18, .18, .18, 1])
    surface.CreateInput("diffuseColor", types.Color3f).Set(tuple(rgba[:3]))
    surface.CreateInput("opacity", types.Float).Set(rgba[3])
    for name in ("roughness", "metallic", "ior", "clearcoat", "clearcoatRoughness"):
        if name in pbr:
            surface.CreateInput(name, types.Float).Set(pbr[name])
    if not files:
        return material
    reader = shader("UV", "UsdPrimvarReader_float2")
    reader.CreateInput("varname", types.String).Set(uv)
    coords = reader.CreateOutput("result", types.Float2)
    channels = _channels(types)
    for name, relative in files.items():
        target, value_type, channel = channels[name]
        image = shader(name, "UsdUVTexture")
        image.CreateInput("file", types.Asset).Set(Sdf.AssetPath(relative))
        image.CreateInput("sourceColorSpace", types.Token).Set("sRGB" if name == "base_color" else "raw")
        for axis in ("wrapS", "wrapT"):
            image.CreateInput(axis, types.Token).Set("repeat")
        if name == "normal":
            image.CreateInput("scale", types.Float4).Set((2, 2, 2, 1))
            image.CreateInput("bias", types.Float4).Set((-1, -1, -1, 0))
        elif name == "height":
            image.CreateInput("scale", types.Float4).Set((height_scale, 1, 1, 1))
            image.CreateInput("bias", types.Float4).Set((-.5 * height_scale, 0, 0, 0))
            connect(material.CreateDisplacementOutput(), surface.CreateOutput("displacement", types.Token))
        connect(image.CreateInput("st", types.Float2), coords)
        output = image.CreateOutput(channel, types.Float3 if channel == "rgb" else types.Float)
        connect(surface.CreateInput(target, value_type), output)
    return material


def _stage_units(metres, stage):
    from pxr import UsdGeom

    per_unit = float(UsdGeom.GetStageMetersPerUnit(stage))
    if not math.isfinite(per_unit) or per_unit <= 0.0:
        raise ValueError(f"Stage metersPerUnit must be positive and finite, got {per_unit!r}")
    return metres / per_unit


def _geom_target(stage, target, validated):
    from pxr import UsdGeom, UsdShade

    prim = stage.GetPrimAtPath(stage_edits._canonical_prim(target))
    if not prim or prim.IsInstanceProxy():
        raise ValueError(f"Not an editable mesh: {target}")
    if prim.IsA(UsdGeom.Subset):
        subset = UsdGeom.Subset(prim)
        parent = prim.GetParent()
        element = subset.GetElementTypeAttr().Get()
        family = subset.GetFamilyNameAttr().Get()
        if (element != UsdGeom.Tokens.face or family != UsdShade.Tokens.materialBind
                or not parent or not parent.IsA(UsdGeom.Mesh)):
            raise ValueError(f"Not a materialBind face subset: {target}")
        if parent.GetPath() in validated:
            return prim, parent
        # An omitted family type also reports as unrestricted, and ValidateFamily
        # accepts that family even when subset indices overlap.
        mesh = UsdGeom.Mesh(parent)
        family_type = UsdGeom.Subset.GetFamilyType(mesh, UsdShade.Tokens.materialBind)
        if family_type == UsdGeom.Tokens.unrestricted:
            raise ValueError(f"unrestricted materialBind family on {parent.GetPath()}")
        if family_type not in (UsdGeom.Tokens.partition, UsdGeom.Tokens.nonOverlapping):
            raise ValueError(f"materialBind family on {parent.GetPath()} must be partition or nonOverlapping")
        ok, reason = UsdGeom.Subset.ValidateFamily(mesh, UsdGeom.Tokens.face, UsdShade.Tokens.materialBind)
        if not ok:
            raise ValueError(reason or f"Invalid face subsets on {parent.GetPath()}")
        validated.add(parent.GetPath())
        return prim, parent
    if not prim.IsA(UsdGeom.Mesh):
        raise ValueError(f"Not an editable mesh: {target}")
    return prim, prim


def bind(filepath, output_layer, targets, material_path, pbr, *, uv="st", height_scale=None):
    from pxr import UsdGeom, UsdShade
    from .api import _finite_metres

    src = stage_edits._existing_stage_path(filepath)
    dst = Path(stage_edits._prepare_output(output_layer, create_dirs=True))
    path = stage_edits._canonical_prim(material_path)
    if dst.exists():
        raise FileExistsError(f"USD layer already exists: {dst}")
    if not pbr or len(set(targets)) != len(targets):
        raise ValueError("Supply PBR fields and unique target prims")
    if pbr.get("normal_convention", "OPENGL") != "OPENGL":
        raise ValueError("Expected OpenGL tangent normals")
    # Explicit height_scale is already in stage units, including zero. Only the
    # embedded metre value is converted, and only when that argument is omitted.
    explicit = None if height_scale is None else _finite_metres("height_scale", height_scale, unit="stage units")
    embedded = pbr.get("height_scale", None)
    if embedded is not None:
        embedded = _finite_metres("pbr.height_scale", embedded)
    files = {}
    for field, filename in pbr.items():
        if field.endswith("_image"):
            texture = Path(filename).absolute()
            if not texture.is_file():
                raise ValueError(f"Missing map: {texture}")
            files[field[:-6]] = stage_edits._layer_ref(str(texture), str(dst.parent), True)
    # Stage the layer next to its destination: relative asset and sublayer
    # paths must resolve identically before and after exclusive publication.
    fd, tmp = tempfile.mkstemp(dir=dst.parent, suffix=dst.suffix)
    os.close(fd)
    os.unlink(tmp)
    try:
        stage, layer, _ = stage_edits._open_edit_stage(src, tmp, create_dirs=False, relative_paths=True)
        if stage.GetCompositionErrors() or stage.GetPrimAtPath(path):
            raise ValueError("Fix composition errors and choose a new material path")
        bound = []
        validated = set()
        for target in targets:
            prim, mesh = _geom_target(stage, target, validated)
            if files:
                st = UsdGeom.PrimvarsAPI(mesh).FindPrimvarWithInheritance(uv)
                if not st or not st.HasValue() or str(st.GetTypeName()) not in ("texCoord2f[]", "float2[]"):
                    raise ValueError(f"{target}: expected a float2 or texCoord2f primvar named {uv}")
            bound.append(prim)
        if explicit is None:
            height_scale = 0.0 if embedded is None else _stage_units(embedded, stage)
        else:
            height_scale = explicit
        if height_scale and not pbr.get("height_image"):
            raise ValueError("A displacement scale requires a height map")
        # Looking up the UV primvar may load a value-clip manifest. Snapshot
        # the resolved inputs after those reads, just before the first edit.
        before = stage_edits._hash_weaker_layers(stage, layer)
        material = _network(stage, path, pbr, files, uv, height_scale)
        for prim in bound:
            binding = UsdShade.MaterialBindingAPI.Apply(prim)
            if not binding.Bind(material) or binding.ComputeBoundMaterial()[0].GetPrim() != material.GetPrim():
                raise ValueError(f"Stronger binding prevents the requested finish on {prim.GetPath()}")
        if not layer.Save() or stage.GetCompositionErrors():
            raise ValueError("Failed to write composed material layer")
        if before != stage_edits._hash_weaker_layers(stage, layer):
            raise ValueError("Source layers changed during material binding")
        digest = stage_edits._file_sha256(tmp)
        os.link(tmp, dst)
        return {"filepath": str(dst), "sha256": digest, "material": path, "bindings": targets,
                "maps": files, "height_scale": height_scale, "weaker_layers_unchanged": True}
    finally:
        Path(tmp).unlink(missing_ok=True)

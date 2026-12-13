# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author and inspect USD Core, Geom, Shade, Lux, and Volume schemas.

Concrete prims are defined here and registered with ``usd_author``. Abstract
bases (Typed, Imageable, Boundable, Gprim, PointBased, Xformable, Curves,
BoundableLightBase, NonboundableLightBase, FieldBase, FieldAsset,
VolumeFieldBase, VolumeFieldAsset) and non-applied APIs (APISchemaBase,
XformCommonAPI, ModelAPI, ConnectableAPI) are exercised on those prims.
``stage_edits.inspect_stage`` records the same reads in ``schemas``.
"""

from __future__ import annotations

from typing import Any

_NUMBER = {"type": "number"}
_INT = {"type": "integer"}
_STRING = {"type": "string", "minLength": 1}
_BOOL = {"type": "boolean"}
_VISIBILITY = {"type": "string", "enum": ["inherited", "invisible"]}
_VEC2 = {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2}
_VEC3 = {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3}
_EXTENT = {"type": "array", "minItems": 2, "maxItems": 2, "items": _VEC3}
_PATHS = {"type": "array", "minItems": 1, "items": _STRING}
_CACHE = {"type": "string", "enum": ["consumeAndHalt", "consumeAndContinue", "ignore"]}

_INPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "type", "value"],
    "properties": {
        "name": _STRING,
        "type": {"type": "string", "enum": ["float", "string", "token", "color3f", "int", "bool"]},
        "value": {},
    },
}
_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "type"],
    "properties": {
        "name": _STRING,
        "type": {"type": "string", "enum": ["float", "token", "color3f", "int"]},
    },
}
_GRAPH_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "type", "source"],
    "properties": {**_OUTPUT["properties"], "source": _STRING},
}
_COLLECTION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "expansion_rule", "includes"],
    "properties": {
        "name": _STRING,
        "expansion_rule": {
            "type": "string",
            "enum": ["explicitOnly", "expandPrims", "expandPrimsAndProperties"],
        },
        "include_root": _BOOL,
        "includes": _PATHS,
        "excludes": {"type": "array", "items": _STRING},
    },
}
_COLOR_DEF = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "red_chroma", "green_chroma", "blue_chroma", "white_point"],
    "properties": {
        "name": _STRING,
        "instance": _STRING,
        "red_chroma": _VEC2,
        "green_chroma": _VEC2,
        "blue_chroma": _VEC2,
        "white_point": _VEC2,
        "gamma": _NUMBER,
        "linear_bias": _NUMBER,
    },
}
_XFORM_COMMON = {
    "type": "object",
    "additionalProperties": False,
    "required": ["translation", "rotation", "scale"],
    "properties": {
        "translation": _VEC3,
        "rotation": _VEC3,
        "scale": _VEC3,
        "pivot": _VEC3,
        "rotation_order": {"type": "string", "enum": ["XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"]},
    },
}
_GEOM_MODEL = {
    "type": "object",
    "additionalProperties": False,
    "required": ["draw_mode", "card_geometry"],
    "properties": {
        "draw_mode": {"type": "string", "enum": ["origin", "bounds", "cards", "default", "inherited"]},
        "card_geometry": {"type": "string", "enum": ["cross", "box", "fromTexture"]},
        "apply_draw_mode": _BOOL,
    },
}
_MOTION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["blur_scale", "velocity_scale", "nonlinear_sample_count"],
    "properties": {
        "blur_scale": _NUMBER,
        "velocity_scale": _NUMBER,
        "nonlinear_sample_count": {"type": "integer", "minimum": 1},
    },
}
_VIS_API = {
    "type": "object",
    "additionalProperties": False,
    "required": ["guide", "proxy", "render"],
    "properties": {"guide": _VISIBILITY, "proxy": _VISIBILITY, "render": _VISIBILITY},
}
_LIGHT_LIST = {
    "type": "object",
    "additionalProperties": False,
    "required": ["lights"],
    "properties": {"lights": _PATHS, "cache_behavior": _CACHE},
}
_API_FIELDS = {
    "xform_common": _XFORM_COMMON,
    "geom_model": _GEOM_MODEL,
    "motion": _MOTION,
    "visibility_api": _VIS_API,
    "collection": _COLLECTION,
    "color_space": _STRING,
    "color_space_definition": _COLOR_DEF,
    "light_list": _LIGHT_LIST,
    "lux_list": _LIGHT_LIST,
}
_BACK_PLATE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["image"],
    "properties": {
        "instance": _STRING,
        "image": _STRING,
        "plate_visibility": {"type": "string", "enum": ["all", "solo", "mute"]},
        "scale": _VEC2,
        "rotate_xyz": _VEC3,
        "translate": _VEC3,
    },
}
_MESH_LIGHT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["intensity"],
    "properties": {"intensity": _NUMBER, "color": _VEC3, "shader_id": _STRING},
}
_SHADOW = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "enable": _BOOL,
        "color": _VEC3,
        "distance": _NUMBER,
        "falloff": _NUMBER,
        "falloff_gamma": _NUMBER,
    },
}
_SHAPING = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "focus": _NUMBER,
        "focus_tint": _VEC3,
        "cone_angle": _NUMBER,
        "cone_softness": _NUMBER,
        "ies_normalize": _BOOL,
    },
}
_FIELD_REL = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "prim"],
    "properties": {"name": _STRING, "prim": _STRING},
}
_VOLUME_LIGHT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["intensity"],
    "properties": {"intensity": _NUMBER, "color": _VEC3, "shader_id": _STRING},
}
_COORD = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "binding"],
    "properties": {"name": _STRING, "binding": _STRING},
}

PRIM_TYPES = (
    "Scope",
    "NurbsCurves",
    "HermiteCurves",
    "NurbsPatch",
    "TetMesh",
    "Material",
    "Shader",
    "NodeGraph",
    "GeometryLight",
    "PortalLight",
    "PluginLight",
    "LightFilter",
    "PluginLightFilter",
    "Volume",
    "OpenVDBAsset",
    "Field3DAsset",
)
TYPE_EXTRA: dict[str, dict[str, Any]] = {
    "Xform": dict(_API_FIELDS),
    "Scope": dict(_API_FIELDS),
    "Camera": {"back_plate": _BACK_PLATE},
    "Mesh": {"mesh_light": _MESH_LIGHT},
    "NurbsCurves": {
        "points": {"type": "array", "minItems": 2, "items": _VEC3},
        "curve_vertex_counts": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 2}},
        "order": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 2}},
        "knots": {"type": "array", "minItems": 4, "items": _NUMBER},
        "ranges": {"type": "array", "minItems": 1, "items": _VEC2},
        "width": {"type": "number", "minimum": 0},
        "extent": _EXTENT,
    },
    "HermiteCurves": {
        "points": {"type": "array", "minItems": 2, "items": _VEC3},
        "curve_vertex_counts": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 2}},
        "tangents": {"type": "array", "minItems": 4, "items": _VEC3},
        "width": {"type": "number", "minimum": 0},
        "extent": _EXTENT,
    },
    "NurbsPatch": {
        "points": {"type": "array", "minItems": 4, "items": _VEC3},
        "u_vertex_count": {"type": "integer", "minimum": 2},
        "v_vertex_count": {"type": "integer", "minimum": 2},
        "u_order": {"type": "integer", "minimum": 2},
        "v_order": {"type": "integer", "minimum": 2},
        "u_knots": {"type": "array", "minItems": 4, "items": _NUMBER},
        "v_knots": {"type": "array", "minItems": 4, "items": _NUMBER},
        "u_range": _VEC2,
        "v_range": _VEC2,
        "extent": _EXTENT,
    },
    "TetMesh": {
        "points": {"type": "array", "minItems": 4, "items": _VEC3},
        "tet_vertex_indices": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer", "minimum": 0}},
        },
        "surface_face_vertex_indices": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "integer", "minimum": 0}},
        },
        "extent": _EXTENT,
    },
    "Material": {"surface": _STRING, "coord_sys": _COORD},
    "Shader": {
        "shader_id": _STRING,
        "inputs": {"type": "array", "items": _INPUT},
        "outputs": {"type": "array", "minItems": 1, "items": _OUTPUT},
    },
    "NodeGraph": {"outputs": {"type": "array", "items": _GRAPH_OUTPUT}},
    "GeometryLight": {
        "geometry": _STRING,
        "intensity": _NUMBER,
        "color": _VEC3,
        "shader_id": _STRING,
        "filters": _PATHS,
        "shadow": _SHADOW,
        "shaping": _SHAPING,
    },
    "PortalLight": {
        "width": {"type": "number", "exclusiveMinimum": 0},
        "height": {"type": "number", "exclusiveMinimum": 0},
        "intensity": _NUMBER,
        "color": _VEC3,
        "shader_id": _STRING,
        "extent": _EXTENT,
    },
    "PluginLight": {
        "node_id": _STRING,
        "intensity": _NUMBER,
        "shader_id": _STRING,
        "filters": _PATHS,
    },
    "LightFilter": {"shader_id": _STRING},
    "PluginLightFilter": {"shader_id": _STRING, "node_id": _STRING},
    "Volume": {
        "extent": _EXTENT,
        "fields": {"type": "array", "minItems": 1, "items": _FIELD_REL},
        "volume_light": _VOLUME_LIGHT,
    },
    "OpenVDBAsset": {
        "file_path": _STRING,
        "field_name": _STRING,
        "field_data_type": _STRING,
        "field_class": _STRING,
    },
    "Field3DAsset": {
        "file_path": _STRING,
        "field_name": _STRING,
        "field_data_type": _STRING,
        "field_purpose": _STRING,
    },
}
REQUIRED = {
    "NurbsCurves": ("points", "curve_vertex_counts", "order", "knots", "ranges"),
    "HermiteCurves": ("points", "curve_vertex_counts", "tangents"),
    "NurbsPatch": ("points", "u_vertex_count", "v_vertex_count", "u_order", "v_order", "u_knots", "v_knots"),
    "TetMesh": ("points", "tet_vertex_indices", "surface_face_vertex_indices"),
    "Material": ("surface",),
    "Shader": ("shader_id", "outputs"),
    "GeometryLight": ("geometry",),
    "PortalLight": ("width", "height"),
    "PluginLight": ("node_id",),
    "LightFilter": ("shader_id",),
    "PluginLightFilter": ("shader_id", "node_id"),
    "Volume": ("extent", "fields"),
    "OpenVDBAsset": ("file_path", "field_name", "field_data_type"),
    "Field3DAsset": ("file_path", "field_name", "field_data_type"),
}

_OWNED_TYPES = set(PRIM_TYPES)
_APPLIED_NAMES = {
    "CollectionAPI",
    "ColorSpaceAPI",
    "ColorSpaceDefinitionAPI",
    "GeomModelAPI",
    "MotionAPI",
    "VisibilityAPI",
    "BackPlateAPI",
    "CoordSysAPI",
    "LightAPI",
    "LightListAPI",
    "ListAPI",
    "MeshLightAPI",
    "VolumeLightAPI",
    "ShadowAPI",
    "ShapingAPI",
    "NodeDefAPI",
}
_ROTATION = {
    "XYZ": "RotationOrderXYZ",
    "XZY": "RotationOrderXZY",
    "YXZ": "RotationOrderYXZ",
    "YZX": "RotationOrderYZX",
    "ZXY": "RotationOrderZXY",
    "ZYX": "RotationOrderZYX",
}
_SDF_INPUT = {
    "float": "Float",
    "string": "String",
    "token": "Token",
    "color3f": "Color3f",
    "int": "Int",
    "bool": "Bool",
}


def _author():
    from . import usd_author as author
    return author


def payload(kind: str, prim: dict[str, Any], times: list[float]) -> dict[str, Any]:
    """Normalize one concrete prim. ``times`` is unused; these schemas are static."""
    del times
    author = _author()
    if kind == "Scope":
        return {}
    if kind == "NurbsCurves":
        return _nurbs(author, prim)
    if kind == "HermiteCurves":
        return _hermite(author, prim)
    if kind == "NurbsPatch":
        return _patch(author, prim)
    if kind == "TetMesh":
        return _tets(author, prim)
    if kind == "Material":
        return {
            "surface": author._prim_path(prim["surface"], "surface"),
            "coord_sys": _coord(author, prim.get("coord_sys")),
        }
    if kind == "Shader":
        return _shader(author, prim)
    if kind == "NodeGraph":
        return {"outputs": _graph_outputs(author, prim.get("outputs"))}
    if kind == "GeometryLight":
        return _geometry_light(author, prim)
    if kind == "PortalLight":
        return _portal(author, prim)
    if kind == "PluginLight":
        return _plugin_light(author, prim)
    if kind == "LightFilter":
        return {"shader_id": author._ident(prim["shader_id"], "shader_id")}
    if kind == "PluginLightFilter":
        return {
            "shader_id": author._ident(prim["shader_id"], "shader_id"),
            "node_id": author._ident(prim["node_id"], "node_id"),
        }
    if kind == "Volume":
        return _volume(author, prim)
    if kind == "OpenVDBAsset":
        return _field_asset(author, prim, "field_class")
    if kind == "Field3DAsset":
        return _field_asset(author, prim, "field_purpose")
    raise ValueError(f"unsupported prim type {kind!r}")


def enrich(kind: str, prim: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Attach optional API payloads that ride on an existing or new prim."""
    del kind
    author = _author()
    block: dict[str, Any] = {}
    if "xform_common" in prim:
        if prim.get("xform_ops"):
            raise ValueError("xform_common replaces xform_ops")
        block["xform_common"] = _xform_common(author, prim["xform_common"])
    if "geom_model" in prim:
        block["geom_model"] = _geom_model(author, prim["geom_model"])
    if "motion" in prim:
        block["motion"] = _motion(author, prim["motion"])
    if "visibility_api" in prim:
        block["visibility_api"] = _visibility_api(author, prim["visibility_api"])
    if "collection" in prim:
        block["collection"] = _collection(author, prim["collection"])
    if "color_space" in prim:
        block["color_space"] = author._ident(prim["color_space"], "color_space")
    if "color_space_definition" in prim:
        block["color_space_definition"] = _color_def(author, prim["color_space_definition"])
    if "light_list" in prim:
        block["light_list"] = _light_list(author, prim["light_list"])
    if "lux_list" in prim:
        block["lux_list"] = _light_list(author, prim["lux_list"])
    if "back_plate" in prim:
        block["back_plate"] = _back_plate(author, prim["back_plate"])
    if "mesh_light" in prim:
        block["mesh_light"] = _radiance(author, prim["mesh_light"], "mesh_light")
    if block:
        data["_geom"] = block
    return data


def define_prim(stage: Any, path: str, kind: str, data: dict[str, Any]) -> Any:
    """Define one concrete schema prim. Relationships are finished in ``finalize``."""
    from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade, UsdVol, Vt

    author = _author()
    if kind == "Scope":
        prim = UsdGeom.Scope.Define(stage, path).GetPrim()
    elif kind == "NurbsCurves":
        prim = _define_nurbs(stage, path, data, author, UsdGeom, Vt)
    elif kind == "HermiteCurves":
        prim = _define_hermite(stage, path, data, author, UsdGeom, Vt)
    elif kind == "NurbsPatch":
        prim = _define_patch(stage, path, data, author, UsdGeom, Gf, Vt)
    elif kind == "TetMesh":
        prim = _define_tets(stage, path, data, author, UsdGeom, Gf, Vt)
    elif kind == "Material":
        _require_container(stage, path, UsdGeom, parents=("Xform", "Scope"))
        prim = UsdShade.Material.Define(stage, path).GetPrim()
    elif kind == "Shader":
        _require_shade_parent(stage, path, UsdShade)
        shader = UsdShade.Shader.Define(stage, path)
        _node_id(shader.GetPrim(), data["shader_id"], UsdShade)
        _author_shader_io(shader, data, Sdf, Gf)
        prim = shader.GetPrim()
    elif kind == "NodeGraph":
        _require_shade_parent(stage, path, UsdShade)
        prim = UsdShade.NodeGraph.Define(stage, path).GetPrim()
    elif kind == "GeometryLight":
        light = UsdLux.GeometryLight.Define(stage, path)
        _light_inputs(light.GetPrim(), data, UsdLux, Gf)
        _shadow_shaping(light.GetPrim(), data, UsdLux, Gf)
        prim = light.GetPrim()
    elif kind == "PortalLight":
        light = UsdLux.PortalLight.Define(stage, path)
        light.CreateWidthAttr(data["width"])
        light.CreateHeightAttr(data["height"])
        _light_inputs(light.GetPrim(), data, UsdLux, Gf)
        _bound_extent(light.GetPrim(), data.get("extent"), author, UsdGeom)
        prim = light.GetPrim()
    elif kind == "PluginLight":
        light = UsdLux.PluginLight.Define(stage, path)
        _node_id(light.GetPrim(), data["node_id"], UsdShade)
        _light_inputs(light.GetPrim(), data, UsdLux, Gf)
        prim = light.GetPrim()
    elif kind == "LightFilter":
        filt = UsdLux.LightFilter.Define(stage, path)
        filt.CreateShaderIdAttr(data["shader_id"])
        prim = filt.GetPrim()
    elif kind == "PluginLightFilter":
        filt = UsdLux.PluginLightFilter.Define(stage, path)
        filt.CreateShaderIdAttr(data["shader_id"])
        _node_id(filt.GetPrim(), data["node_id"], UsdShade)
        prim = filt.GetPrim()
    elif kind == "Volume":
        volume = UsdVol.Volume.Define(stage, path)
        volume.CreateExtentAttr(author._vec3f_array(data["extent"]))
        if data.get("volume_light"):
            _apply_light(volume.GetPrim(), UsdLux.VolumeLightAPI, data["volume_light"], UsdLux, Gf)
        prim = volume.GetPrim()
    elif kind == "OpenVDBAsset":
        field = UsdVol.OpenVDBAsset.Define(stage, path)
        _author_field(field, data, Sdf)
        if data.get("field_class"):
            field.CreateFieldClassAttr(data["field_class"])
        prim = field.GetPrim()
    elif kind == "Field3DAsset":
        field = UsdVol.Field3DAsset.Define(stage, path)
        _author_field(field, data, Sdf)
        if data.get("field_purpose"):
            field.CreateFieldPurposeAttr(data["field_purpose"])
        prim = field.GetPrim()
    else:
        raise ValueError(f"unsupported prim type {kind!r}")
    if not prim or not prim.IsValid():
        raise RuntimeError(f"failed to define {path}")
    return prim


def apply_schemas(prim: Any, data: dict[str, Any]) -> None:
    """Apply API schemas whose attributes do not depend on later prims."""
    geom = data.get("_geom")
    if not geom:
        return
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux

    if "xform_common" in geom:
        _apply_xform_common(prim, geom["xform_common"], UsdGeom, Gf)
    if "geom_model" in geom:
        model = UsdGeom.ModelAPI.Apply(prim)
        spec = geom["geom_model"]
        model.CreateModelDrawModeAttr(spec["draw_mode"])
        model.CreateModelCardGeometryAttr(spec["card_geometry"])
        if spec["apply_draw_mode"] is not None:
            model.CreateModelApplyDrawModeAttr(spec["apply_draw_mode"])
    if "motion" in geom:
        motion = UsdGeom.MotionAPI.Apply(prim)
        spec = geom["motion"]
        motion.CreateMotionBlurScaleAttr(spec["blur_scale"])
        motion.CreateVelocityScaleAttr(spec["velocity_scale"])
        motion.CreateNonlinearSampleCountAttr(spec["nonlinear_sample_count"])
    if "visibility_api" in geom:
        vis = UsdGeom.VisibilityAPI.Apply(prim)
        spec = geom["visibility_api"]
        vis.CreateGuideVisibilityAttr(spec["guide"])
        vis.CreateProxyVisibilityAttr(spec["proxy"])
        vis.CreateRenderVisibilityAttr(spec["render"])
    if "collection" in geom:
        spec = geom["collection"]
        coll = Usd.CollectionAPI.Apply(prim, spec["name"])
        coll.CreateExpansionRuleAttr(spec["expansion_rule"])
        coll.CreateIncludeRootAttr(spec["include_root"])
    if "color_space" in geom:
        Usd.ColorSpaceAPI.Apply(prim).CreateColorSpaceNameAttr(geom["color_space"])
    if "color_space_definition" in geom:
        spec = geom["color_space_definition"]
        defin = Usd.ColorSpaceDefinitionAPI.Apply(prim, spec["instance"])
        defin.CreateNameAttr(spec["name"])
        defin.CreateRedChromaAttr(Gf.Vec2f(*spec["red_chroma"]))
        defin.CreateGreenChromaAttr(Gf.Vec2f(*spec["green_chroma"]))
        defin.CreateBlueChromaAttr(Gf.Vec2f(*spec["blue_chroma"]))
        defin.CreateWhitePointAttr(Gf.Vec2f(*spec["white_point"]))
        defin.CreateGammaAttr(spec["gamma"])
        defin.CreateLinearBiasAttr(spec["linear_bias"])
    if "back_plate" in geom:
        spec = geom["back_plate"]
        plate = UsdGeom.BackPlateAPI.Apply(prim, spec["instance"])
        plate.CreateImageAttr(Sdf.AssetPath(spec["image"]))
        plate.CreatePlateVisibilityAttr(spec["plate_visibility"])
        plate.CreateScaleTweakAttr(Gf.Vec2f(*spec["scale"]))
        plate.CreateRotateXYZTweakAttr(Gf.Vec3f(*spec["rotate_xyz"]))
        plate.CreateTranslateTweakAttr(Gf.Vec3f(*spec["translate"]))
    if "mesh_light" in geom:
        _apply_light(prim, UsdLux.MeshLightAPI, geom["mesh_light"], UsdLux, Gf)
    for key, api in (("light_list", UsdLux.LightListAPI), ("lux_list", UsdLux.ListAPI)):
        if key in geom:
            applied = api.Apply(prim)
            applied.CreateLightListCacheBehaviorAttr(geom[key]["cache_behavior"])


def finalize(stage: Any, items: list[dict[str, Any]]) -> None:
    """Author relationships and connections once every target prim exists."""
    from pxr import Sdf, Usd, UsdLux, UsdShade, UsdVol

    for item in items:
        prim = stage.GetPrimAtPath(item["path"])
        data = item["data"]
        geom = data.get("_geom") or {}
        if "collection" in geom:
            spec = geom["collection"]
            coll = Usd.CollectionAPI(prim, spec["name"])
            _set_targets(stage, coll.CreateIncludesRel(), spec["includes"], "collection includes")
            if spec["excludes"]:
                _set_targets(stage, coll.CreateExcludesRel(), spec["excludes"], "collection excludes")
        for key, api in (("light_list", UsdLux.LightListAPI), ("lux_list", UsdLux.ListAPI)):
            if key in geom:
                rel = api(prim).CreateLightListRel()
                _set_targets(stage, rel, geom[key]["lights"], key)
        kind = item["type"]
        if kind == "Material":
            shader = stage.GetPrimAtPath(data["surface"])
            if not shader or not shader.IsA(UsdShade.Shader):
                raise ValueError(f"Material surface {data['surface']} is not a Shader")
            source = UsdShade.Shader(shader).GetOutput("surface")
            if not source:
                raise ValueError(f"Shader {data['surface']} has no surface output")
            UsdShade.Material(prim).CreateSurfaceOutput().ConnectToSource(source)
            if data.get("coord_sys"):
                spec = data["coord_sys"]
                binding = UsdShade.CoordSysAPI.Apply(prim, spec["name"]).CreateBindingRel()
                _set_targets(stage, binding, [spec["binding"]], "coordSys")
        elif kind == "NodeGraph":
            graph = UsdShade.NodeGraph(prim)
            for output in data["outputs"]:
                created = graph.CreateOutput(output["name"], _sdf_type(output["type"]))
                created.ConnectToSource(_output_source(stage, output["source"], UsdShade))
        elif kind == "GeometryLight":
            _set_targets(stage, UsdLux.GeometryLight(prim).CreateGeometryRel(), [data["geometry"]], "geometry")
            if data.get("filters"):
                _set_targets(stage, UsdLux.LightAPI(prim).CreateFiltersRel(), data["filters"], "filters")
        elif kind == "PluginLight" and data.get("filters"):
            _set_targets(stage, UsdLux.LightAPI(prim).CreateFiltersRel(), data["filters"], "filters")
        elif kind == "Volume":
            volume = UsdVol.Volume(prim)
            seen: set[str] = set()
            for field in data["fields"]:
                if field["name"] in seen:
                    raise ValueError(f"duplicate volume field {field['name']}")
                seen.add(field["name"])
                target = stage.GetPrimAtPath(field["prim"])
                if not target or not target.IsA(UsdVol.FieldBase):
                    raise ValueError(f"volume field {field['prim']} is not a FieldBase")
                volume.CreateFieldRelationship(field["name"], target.GetPath())


def inspect_prim(prim: Any) -> dict[str, Any] | None:
    """Read schema APIs for prims this module authors. Other prims stay untouched."""
    from pxr import Usd, UsdGeom, UsdLux, UsdShade, UsdVol

    type_name = str(prim.GetTypeName())
    applied = [str(name) for name in prim.GetAppliedSchemas()]
    order_attr = prim.GetAttribute("xformOpOrder")
    order = [str(token) for token in (order_attr.Get() or [])] if order_attr and order_attr.IsValid() else []
    pivot = "xformOp:translate:pivot" in order
    bases = {name.split(":", 1)[0] for name in applied}
    kind = str(Usd.ModelAPI(prim).GetKind() or "")
    if type_name not in _OWNED_TYPES and not (bases & _APPLIED_NAMES) and not pivot and not kind:
        return None
    facts: dict[str, Any] = {
        "type_name": type_name,
        "typed": bool(prim.IsA(Usd.Typed) and Usd.Typed(prim)),
        "is_a": _is_a(prim, Usd, UsdGeom, UsdLux, UsdShade, UsdVol),
        "applied_api": applied,
    }
    if prim.IsA(UsdGeom.Imageable):
        facts["visibility"] = str(UsdGeom.Imageable(prim).ComputeVisibility(Usd.TimeCode.Default()))
    if prim.IsA(UsdGeom.Xformable):
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        facts["local_to_world"] = [float(matrix[row][col]) for row in range(4) for col in range(4)]
    if prim.IsA(UsdGeom.Boundable):
        extent = UsdGeom.Boundable(prim).ComputeExtent(Usd.TimeCode.Default())
        if extent is not None and len(extent) == 2:
            facts["extent"] = [_xyz(corner) for corner in extent]
    if prim.IsA(UsdGeom.PointBased):
        points = UsdGeom.PointBased(prim).GetPointsAttr().Get()
        if points is not None:
            facts["point_count"] = len(points)
            if len(points) <= 64:
                facts["points"] = [_xyz(point) for point in points]
    if prim.IsA(UsdGeom.Curves):
        counts = UsdGeom.Curves(prim).GetCurveVertexCountsAttr().Get()
        if counts is not None:
            facts["curve_vertex_counts"] = [int(value) for value in counts]
    if prim.IsA(UsdGeom.NurbsCurves):
        nurbs = UsdGeom.NurbsCurves(prim)
        facts["order"] = [int(value) for value in nurbs.GetOrderAttr().Get()]
        facts["knots"] = [float(value) for value in nurbs.GetKnotsAttr().Get()]
    if prim.IsA(UsdGeom.HermiteCurves):
        facts["tangent_count"] = len(UsdGeom.HermiteCurves(prim).GetTangentsAttr().Get())
    if prim.IsA(UsdGeom.NurbsPatch):
        patch = UsdGeom.NurbsPatch(prim)
        facts["u_order"] = int(patch.GetUOrderAttr().Get())
        facts["v_order"] = int(patch.GetVOrderAttr().Get())
        facts["u_vertex_count"] = int(patch.GetUVertexCountAttr().Get())
        facts["v_vertex_count"] = int(patch.GetVVertexCountAttr().Get())
    if prim.IsA(UsdGeom.TetMesh):
        tet = UsdGeom.TetMesh(prim)
        facts["tet_count"] = len(tet.GetTetVertexIndicesAttr().Get())
        facts["surface_face_count"] = len(tet.GetSurfaceFaceVertexIndicesAttr().Get())
    if pivot:
        vectors = UsdGeom.XformCommonAPI(prim).GetXformVectors(Usd.TimeCode.Default())
        facts["xform_common"] = {
            "translation": _xyz(vectors[0]),
            "rotation": _xyz(vectors[1]),
            "scale": _xyz(vectors[2]),
            "pivot": _xyz(vectors[3]),
            "rotation_order": _rotation_name(vectors[4]),
        }
        facts["xform_common_api"] = bool(UsdGeom.XformCommonAPI(prim)) and not UsdGeom.XformCommonAPI(prim).IsAppliedAPISchema()
    if kind:
        facts["kind"] = kind
        model = Usd.ModelAPI(prim)
        facts["model_api"] = bool(model) and not model.IsAppliedAPISchema()
    _inspect_applied(prim, facts, applied, Usd, UsdGeom, UsdLux, UsdShade, UsdVol)
    return facts


def _author_field(field: Any, data: dict[str, Any], sdf: Any) -> None:
    field.CreateFilePathAttr(sdf.AssetPath(data["file_path"]))
    field.CreateFieldNameAttr(data["field_name"])
    field.CreateFieldDataTypeAttr(data["field_data_type"])


def _define_nurbs(stage, path, data, author, usd_geom, vt):
    curves = usd_geom.NurbsCurves.Define(stage, path)
    curves.CreatePointsAttr(author._vec3f_array(data["points"]))
    curves.CreateCurveVertexCountsAttr(vt.IntArray(data["curve_vertex_counts"]))
    curves.CreateOrderAttr(vt.IntArray(data["order"]))
    curves.CreateKnotsAttr(vt.DoubleArray(data["knots"]))
    curves.CreateRangesAttr(vt.Vec2dArray([_vec2d(pair) for pair in data["ranges"]]))
    _width(curves, data.get("width"), usd_geom, vt)
    _bound_extent(curves.GetPrim(), data.get("extent"), author, usd_geom)
    return curves.GetPrim()


def _define_hermite(stage, path, data, author, usd_geom, vt):
    from pxr import Gf

    curves = usd_geom.HermiteCurves.Define(stage, path)
    curves.CreatePointsAttr(author._vec3f_array(data["points"]))
    curves.CreateCurveVertexCountsAttr(vt.IntArray(data["curve_vertex_counts"]))
    curves.CreateTangentsAttr(vt.Vec3fArray([Gf.Vec3f(*tangent) for tangent in data["tangents"]]))
    _width(curves, data.get("width"), usd_geom, vt)
    _bound_extent(curves.GetPrim(), data.get("extent"), author, usd_geom)
    return curves.GetPrim()


def _define_patch(stage, path, data, author, usd_geom, gf, vt):
    patch = usd_geom.NurbsPatch.Define(stage, path)
    patch.CreatePointsAttr(author._vec3f_array(data["points"]))
    patch.CreateUVertexCountAttr(data["u_vertex_count"])
    patch.CreateVVertexCountAttr(data["v_vertex_count"])
    patch.CreateUOrderAttr(data["u_order"])
    patch.CreateVOrderAttr(data["v_order"])
    patch.CreateUKnotsAttr(vt.DoubleArray(data["u_knots"]))
    patch.CreateVKnotsAttr(vt.DoubleArray(data["v_knots"]))
    patch.CreateUFormAttr("open")
    patch.CreateVFormAttr("open")
    patch.CreateURangeAttr(gf.Vec2d(*data["u_range"]))
    patch.CreateVRangeAttr(gf.Vec2d(*data["v_range"]))
    _bound_extent(patch.GetPrim(), data.get("extent"), author, usd_geom)
    return patch.GetPrim()


def _define_tets(stage, path, data, author, usd_geom, gf, vt):
    mesh = usd_geom.TetMesh.Define(stage, path)
    mesh.CreatePointsAttr(author._vec3f_array(data["points"]))
    mesh.CreateTetVertexIndicesAttr(vt.Vec4iArray([gf.Vec4i(*tet) for tet in data["tet_vertex_indices"]]))
    mesh.CreateSurfaceFaceVertexIndicesAttr(
        vt.Vec3iArray([gf.Vec3i(*face) for face in data["surface_face_vertex_indices"]])
    )
    _bound_extent(mesh.GetPrim(), data.get("extent"), author, usd_geom)
    return mesh.GetPrim()


def _nurbs(author, prim: dict[str, Any]) -> dict[str, Any]:
    points = author._points(prim["points"], "points")
    counts = [author._int(value, "curve_vertex_counts", 2) for value in author._list(prim["curve_vertex_counts"], "curve_vertex_counts")]
    orders = [author._int(value, "order", 2) for value in author._list(prim["order"], "order")]
    knots = [author._num(value, "knots") for value in author._list(prim["knots"], "knots")]
    ranges = [_pair(author, value, "ranges") for value in author._list(prim["ranges"], "ranges")]
    if len(orders) != len(counts) or len(ranges) != len(counts):
        raise ValueError("order and ranges must have one entry per NURBS curve")
    if sum(counts) != len(points):
        raise ValueError("curveVertexCounts do not match points")
    if any(knots[index] > knots[index + 1] for index in range(len(knots) - 1)):
        raise ValueError("knots must be non-decreasing")
    cursor = 0
    for index, (count, order) in enumerate(zip(counts, orders)):
        if count < order:
            raise ValueError(f"order {order} is not valid for {count} NURBS points")
        segment = knots[cursor:cursor + count + order]
        if len(segment) != count + order:
            raise ValueError("knots length must be order plus the point count for each curve")
        start, end = segment[order - 1], segment[len(segment) - order]
        low, high = ranges[index]
        if not start <= low <= high <= end:
            raise ValueError("ranges must lie inside the knot domain")
        cursor += count + order
    if cursor != len(knots):
        raise ValueError("knots length must be order plus the point count for each curve")
    return {
        "points": points,
        "curve_vertex_counts": counts,
        "order": orders,
        "knots": knots,
        "ranges": ranges,
        "width": _optional_width(author, prim),
        "extent": _optional_extent(author, prim),
    }


def _hermite(author, prim: dict[str, Any]) -> dict[str, Any]:
    points = author._points(prim["points"], "points")
    counts = [author._int(value, "curve_vertex_counts", 2) for value in author._list(prim["curve_vertex_counts"], "curve_vertex_counts")]
    tangents = author._points(prim["tangents"], "tangents")
    if sum(counts) != len(points):
        raise ValueError("curveVertexCounts do not match points")
    if len(tangents) != 2 * len(points):
        raise ValueError("tangents must provide an incoming and outgoing vector per point")
    return {
        "points": points,
        "curve_vertex_counts": counts,
        "tangents": tangents,
        "width": _optional_width(author, prim),
        "extent": _optional_extent(author, prim),
    }


def _patch(author, prim: dict[str, Any]) -> dict[str, Any]:
    points = author._points(prim["points"], "points")
    u_count = author._int(prim["u_vertex_count"], "u_vertex_count", 2)
    v_count = author._int(prim["v_vertex_count"], "v_vertex_count", 2)
    u_order = author._int(prim["u_order"], "u_order", 2)
    v_order = author._int(prim["v_order"], "v_order", 2)
    u_knots = [author._num(value, "u_knots") for value in author._list(prim["u_knots"], "u_knots")]
    v_knots = [author._num(value, "v_knots") for value in author._list(prim["v_knots"], "v_knots")]
    if u_count < u_order or v_count < v_order:
        raise ValueError("NURBS patch order cannot exceed its vertex count")
    if len(points) != u_count * v_count:
        raise ValueError("patch points must equal u_vertex_count times v_vertex_count")
    u_range = _knot_range(author, prim, "u_range", u_knots, u_order, u_count)
    v_range = _knot_range(author, prim, "v_range", v_knots, v_order, v_count)
    return {
        "points": points,
        "u_vertex_count": u_count,
        "v_vertex_count": v_count,
        "u_order": u_order,
        "v_order": v_order,
        "u_knots": u_knots,
        "v_knots": v_knots,
        "u_range": u_range,
        "v_range": v_range,
        "extent": _optional_extent(author, prim),
    }


def _tets(author, prim: dict[str, Any]) -> dict[str, Any]:
    points = author._points(prim["points"], "points")
    tets = [_quad(author, value, "tet_vertex_indices", len(points)) for value in author._list(prim["tet_vertex_indices"], "tet_vertex_indices")]
    faces = [_tri(author, value, "surface_face_vertex_indices", len(points)) for value in author._list(prim["surface_face_vertex_indices"], "surface_face_vertex_indices")]
    return {
        "points": points,
        "tet_vertex_indices": tets,
        "surface_face_vertex_indices": faces,
        "extent": _optional_extent(author, prim),
    }


def _shader(author, prim: dict[str, Any]) -> dict[str, Any]:
    outputs = []
    raw_outputs = prim.get("outputs")
    for index, item in enumerate(author._list(raw_outputs, "outputs") if raw_outputs is not None else []):
        author._mapping(item, ("name", "type"), ("name", "type"), f"outputs[{index}]")
        outputs.append({
            "name": author._ident(item["name"], f"outputs[{index}].name"),
            "type": author._choice(item["type"], ("float", "token", "color3f", "int"), f"outputs[{index}].type"),
        })
    if not any(item["name"] == "surface" for item in outputs) and author._ident(prim["shader_id"], "shader_id") == "UsdPreviewSurface":
        outputs.append({"name": "surface", "type": "token"})
    return {
        "shader_id": author._ident(prim["shader_id"], "shader_id"),
        "inputs": _inputs(author, prim.get("inputs")),
        "outputs": outputs,
    }


def _graph_outputs(author, raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    outputs = []
    for index, item in enumerate(author._list(raw, "outputs")):
        author._mapping(item, ("name", "type", "source"), ("name", "type", "source"), f"outputs[{index}]")
        source = author._text(item["source"], f"outputs[{index}].source")
        if "." not in source or not source.startswith("/"):
            raise ValueError("NodeGraph output source must be an absolute output path")
        outputs.append({
            "name": author._ident(item["name"], f"outputs[{index}].name"),
            "type": author._choice(item["type"], ("float", "token", "color3f", "int"), f"outputs[{index}].type"),
            "source": source,
        })
    return outputs


def _inputs(author, raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    inputs = []
    seen: set[str] = set()
    for index, item in enumerate(author._list(raw, "inputs")):
        label = f"inputs[{index}]"
        author._mapping(item, ("name", "type", "value"), ("name", "type", "value"), label)
        name = author._ident(item["name"], f"{label}.name")
        if name in seen:
            raise ValueError(f"duplicate shader input {name}")
        seen.add(name)
        type_name = author._choice(item["type"], tuple(_SDF_INPUT), f"{label}.type")
        inputs.append({"name": name, "type": type_name, "value": _input_value(author, type_name, item["value"], label)})
    return inputs


def _input_value(author, type_name: str, value: Any, label: str) -> Any:
    if type_name == "float":
        return author._num(value, label)
    if type_name == "int":
        return author._int(value, label)
    if type_name == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be a boolean")
        return value
    if type_name in ("string", "token"):
        return author._text(value, label)
    return author._vec(value, 3, label)


def _geometry_light(author, prim: dict[str, Any]) -> dict[str, Any]:
    data = {
        "geometry": author._prim_path(prim["geometry"], "geometry"),
        "filters": _optional_paths(author, prim, "filters"),
        "shadow": _shadow(author, prim.get("shadow")),
        "shaping": _shaping(author, prim.get("shaping")),
    }
    data.update(_radiance(author, prim, "GeometryLight"))
    return data


def _portal(author, prim: dict[str, Any]) -> dict[str, Any]:
    data = {
        "width": author._positive(prim["width"], "width"),
        "height": author._positive(prim["height"], "height"),
        "extent": _optional_extent(author, prim),
    }
    data.update(_radiance(author, prim, "PortalLight"))
    return data


def _plugin_light(author, prim: dict[str, Any]) -> dict[str, Any]:
    data = {
        "node_id": author._ident(prim["node_id"], "node_id"),
        "filters": _optional_paths(author, prim, "filters"),
    }
    data.update(_radiance(author, prim, data["node_id"]))
    return data


def _volume(author, prim: dict[str, Any]) -> dict[str, Any]:
    fields = []
    seen: set[str] = set()
    for index, item in enumerate(author._list(prim["fields"], "fields")):
        label = f"fields[{index}]"
        author._mapping(item, ("name", "prim"), ("name", "prim"), label)
        name = author._ident(item["name"], f"{label}.name")
        if name in seen:
            raise ValueError(f"duplicate volume field {name}")
        seen.add(name)
        fields.append({"name": name, "prim": author._prim_path(item["prim"], f"{label}.prim")})
    light = None
    if "volume_light" in prim:
        light = _radiance(author, prim["volume_light"], "VolumeLight")
    return {"extent": _extent_box(author, prim["extent"]), "fields": fields, "volume_light": light}


def _field_asset(author, prim: dict[str, Any], extra: str) -> dict[str, Any]:
    data = {
        "file_path": _asset_path(author, prim["file_path"], "file_path"),
        "field_name": author._ident(prim["field_name"], "field_name"),
        "field_data_type": author._ident(prim["field_data_type"], "field_data_type"),
    }
    if extra in prim:
        data[extra] = author._ident(prim[extra], extra)
    return data


def _coord(author, raw: Any) -> dict[str, str] | None:
    if raw is None:
        return None
    author._mapping(raw, ("name", "binding"), ("name", "binding"), "coord_sys")
    return {"name": author._ident(raw["name"], "coord_sys.name"), "binding": author._prim_path(raw["binding"], "coord_sys.binding")}


def _xform_common(author, raw: dict[str, Any]) -> dict[str, Any]:
    author._mapping(raw, ("translation", "rotation", "scale", "pivot", "rotation_order"), ("translation", "rotation", "scale"), "xform_common")
    scale = author._vec(raw["scale"], 3, "xform_common.scale")
    if any(component <= 0 for component in scale):
        raise ValueError("xform_common scale must be positive")
    return {
        "translation": author._vec(raw["translation"], 3, "xform_common.translation"),
        "rotation": author._vec(raw["rotation"], 3, "xform_common.rotation"),
        "scale": scale,
        "pivot": author._vec(raw["pivot"], 3, "xform_common.pivot") if "pivot" in raw else [0.0, 0.0, 0.0],
        "rotation_order": author._choice(raw.get("rotation_order", "XYZ"), tuple(_ROTATION), "xform_common.rotation_order"),
    }


def _geom_model(author, raw: dict[str, Any]) -> dict[str, Any]:
    author._mapping(raw, ("draw_mode", "card_geometry", "apply_draw_mode"), ("draw_mode", "card_geometry"), "geom_model")
    return {
        "draw_mode": author._choice(raw["draw_mode"], ("origin", "bounds", "cards", "default", "inherited"), "geom_model.draw_mode"),
        "card_geometry": author._choice(raw["card_geometry"], ("cross", "box", "fromTexture"), "geom_model.card_geometry"),
        "apply_draw_mode": author._optional_bool(raw, "apply_draw_mode") if "apply_draw_mode" in raw else None,
    }


def _motion(author, raw: dict[str, Any]) -> dict[str, Any]:
    author._mapping(raw, ("blur_scale", "velocity_scale", "nonlinear_sample_count"), ("blur_scale", "velocity_scale", "nonlinear_sample_count"), "motion")
    return {
        "blur_scale": author._nonnegative(raw["blur_scale"], "motion.blur_scale"),
        "velocity_scale": author._nonnegative(raw["velocity_scale"], "motion.velocity_scale"),
        "nonlinear_sample_count": author._int(raw["nonlinear_sample_count"], "motion.nonlinear_sample_count", 1),
    }


def _visibility_api(author, raw: dict[str, Any]) -> dict[str, str]:
    author._mapping(raw, ("guide", "proxy", "render"), ("guide", "proxy", "render"), "visibility_api")
    return {
        "guide": author._choice(raw["guide"], ("inherited", "invisible"), "visibility_api.guide"),
        "proxy": author._choice(raw["proxy"], ("inherited", "invisible"), "visibility_api.proxy"),
        "render": author._choice(raw["render"], ("inherited", "invisible"), "visibility_api.render"),
    }


def _collection(author, raw: dict[str, Any]) -> dict[str, Any]:
    author._mapping(raw, ("name", "expansion_rule", "include_root", "includes", "excludes"), ("name", "expansion_rule", "includes"), "collection")
    excludes = []
    if "excludes" in raw:
        excludes = [author._prim_path(path, "collection.excludes") for path in author._list(raw["excludes"], "collection.excludes")]
    return {
        "name": author._ident(raw["name"], "collection.name"),
        "expansion_rule": author._choice(
            raw["expansion_rule"], ("explicitOnly", "expandPrims", "expandPrimsAndProperties"), "collection.expansion_rule"
        ),
        "include_root": bool(raw["include_root"]) if "include_root" in raw else False,
        "includes": [author._prim_path(path, "collection.includes") for path in author._list(raw["includes"], "collection.includes")],
        "excludes": excludes,
    }


def _color_def(author, raw: dict[str, Any]) -> dict[str, Any]:
    allowed = ("name", "instance", "red_chroma", "green_chroma", "blue_chroma", "white_point", "gamma", "linear_bias")
    author._mapping(raw, allowed, ("name", "red_chroma", "green_chroma", "blue_chroma", "white_point"), "color_space_definition")
    name = author._ident(raw["name"], "color_space_definition.name")
    return {
        "name": name,
        "instance": author._ident(raw["instance"], "color_space_definition.instance") if "instance" in raw else name,
        "red_chroma": author._vec(raw["red_chroma"], 2, "color_space_definition.red_chroma"),
        "green_chroma": author._vec(raw["green_chroma"], 2, "color_space_definition.green_chroma"),
        "blue_chroma": author._vec(raw["blue_chroma"], 2, "color_space_definition.blue_chroma"),
        "white_point": author._vec(raw["white_point"], 2, "color_space_definition.white_point"),
        "gamma": author._positive(raw["gamma"], "color_space_definition.gamma") if "gamma" in raw else 1.0,
        "linear_bias": author._num(raw["linear_bias"], "color_space_definition.linear_bias") if "linear_bias" in raw else 0.0,
    }


def _light_list(author, raw: dict[str, Any]) -> dict[str, Any]:
    author._mapping(raw, ("lights", "cache_behavior"), ("lights",), "light_list")
    return {
        "lights": [author._prim_path(path, "lights") for path in author._list(raw["lights"], "lights")],
        "cache_behavior": author._choice(raw.get("cache_behavior", "ignore"), ("consumeAndHalt", "consumeAndContinue", "ignore"), "cache_behavior"),
    }


def _back_plate(author, raw: dict[str, Any]) -> dict[str, Any]:
    allowed = ("instance", "image", "plate_visibility", "scale", "rotate_xyz", "translate")
    author._mapping(raw, allowed, ("image",), "back_plate")
    return {
        "instance": author._ident(raw["instance"], "back_plate.instance") if "instance" in raw else "main",
        "image": _asset_path(author, raw["image"], "back_plate.image"),
        "plate_visibility": author._choice(raw.get("plate_visibility", "solo"), ("all", "solo", "mute"), "back_plate.plate_visibility"),
        "scale": author._vec(raw["scale"], 2, "back_plate.scale") if "scale" in raw else [1.0, 1.0],
        "rotate_xyz": author._vec(raw["rotate_xyz"], 3, "back_plate.rotate_xyz") if "rotate_xyz" in raw else [0.0, 0.0, 0.0],
        "translate": author._vec(raw["translate"], 3, "back_plate.translate") if "translate" in raw else [0.0, 0.0, 0.0],
    }


def _radiance(author, raw: dict[str, Any], default_shader: str) -> dict[str, Any]:
    if "intensity" not in raw and "color" not in raw and "shader_id" not in raw:
        return {"intensity": None, "color": None, "shader_id": default_shader}
    intensity = author._num(raw["intensity"], "intensity") if "intensity" in raw else None
    color = author._vec(raw["color"], 3, "color") if "color" in raw else None
    shader_id = author._ident(raw["shader_id"], "shader_id") if "shader_id" in raw else default_shader
    return {"intensity": intensity, "color": color, "shader_id": shader_id}


def _shadow(author, raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    author._mapping(raw, ("enable", "color", "distance", "falloff", "falloff_gamma"), (), "shadow")
    data: dict[str, Any] = {}
    if "enable" in raw:
        if not isinstance(raw["enable"], bool):
            raise ValueError("shadow.enable must be a boolean")
        data["enable"] = raw["enable"]
    if "color" in raw:
        data["color"] = author._vec(raw["color"], 3, "shadow.color")
    if "distance" in raw:
        data["distance"] = author._nonnegative(raw["distance"], "shadow.distance")
    if "falloff" in raw:
        data["falloff"] = author._nonnegative(raw["falloff"], "shadow.falloff")
    if "falloff_gamma" in raw:
        data["falloff_gamma"] = author._positive(raw["falloff_gamma"], "shadow.falloff_gamma")
    return data


def _shaping(author, raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    allowed = ("focus", "focus_tint", "cone_angle", "cone_softness", "ies_normalize")
    author._mapping(raw, allowed, (), "shaping")
    data: dict[str, Any] = {}
    if "focus" in raw:
        data["focus"] = author._nonnegative(raw["focus"], "shaping.focus")
    if "focus_tint" in raw:
        data["focus_tint"] = author._vec(raw["focus_tint"], 3, "shaping.focus_tint")
    if "cone_angle" in raw:
        angle = author._num(raw["cone_angle"], "shaping.cone_angle")
        if not 0 <= angle <= 180:
            raise ValueError("shaping.cone_angle must be from 0 to 180")
        data["cone_angle"] = angle
    if "cone_softness" in raw:
        data["cone_softness"] = author._nonnegative(raw["cone_softness"], "shaping.cone_softness")
    if "ies_normalize" in raw:
        if not isinstance(raw["ies_normalize"], bool):
            raise ValueError("shaping.ies_normalize must be a boolean")
        data["ies_normalize"] = raw["ies_normalize"]
    return data


def _optional_paths(author, prim: dict[str, Any], key: str) -> list[str]:
    if key not in prim:
        return []
    return [author._prim_path(path, key) for path in author._list(prim[key], key)]


def _optional_width(author, prim: dict[str, Any]) -> float | None:
    if "width" not in prim:
        return None
    return author._nonnegative(prim["width"], "width")


def _optional_extent(author, prim: dict[str, Any]) -> list[list[float]] | None:
    if "extent" not in prim:
        return None
    return _extent_box(author, prim["extent"])


def _extent_box(author, raw: Any) -> list[list[float]]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError("extent must be two points")
    box = [author._vec(corner, 3, "extent") for corner in raw]
    if any(box[0][index] > box[1][index] for index in range(3)):
        raise ValueError("extent min must be <= max")
    return box


def _pair(author, value: Any, label: str) -> list[float]:
    pair = author._vec(value, 2, label)
    if pair[0] > pair[1]:
        raise ValueError(f"{label} min must be <= max")
    return pair


def _quad(author, value: Any, label: str, count: int) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{label} must be four indices")
    indices = [author._int(item, label, 0) for item in value]
    if any(index >= count for index in indices):
        raise ValueError("tet vertex index out of range")
    if len(set(indices)) != 4:
        raise ValueError("degenerate tet")
    return indices


def _tri(author, value: Any, label: str, count: int) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be three indices")
    indices = [author._int(item, label, 0) for item in value]
    if any(index >= count for index in indices):
        raise ValueError("surface face index out of range")
    if len(set(indices)) != 3:
        raise ValueError("degenerate surface face")
    return indices


def _knot_range(author, prim: dict[str, Any], key: str, knots: list[float], order: int, count: int) -> list[float]:
    if any(knots[index] > knots[index + 1] for index in range(len(knots) - 1)):
        raise ValueError(f"{key.split('_')[0]}_knots must be non-decreasing")
    if len(knots) != count + order:
        axis = "u" if key.startswith("u") else "v"
        raise ValueError(f"{axis}_knots length must be {axis}_order plus {axis}_vertex_count")
    start, end = knots[order - 1], knots[len(knots) - order]
    if key in prim:
        low, high = _pair(author, prim[key], key)
    else:
        low, high = start, end
    if not start <= low <= high <= end:
        raise ValueError(f"{key} must lie inside the knot domain")
    return [low, high]


def _asset_path(author, value: Any, label: str) -> str:
    text = author._text(value, label)
    if "@" in text or "\\" in text:
        raise ValueError(f"{label} must be a USD asset path")
    return text


def _vec2d(pair: list[float]):
    from pxr import Gf
    return Gf.Vec2d(*pair)


def _width(schema: Any, width: float | None, usd_geom: Any, vt: Any) -> None:
    if width is None:
        return
    schema.CreateWidthsAttr(vt.FloatArray([width]))
    schema.SetWidthsInterpolation(usd_geom.Tokens.constant)


def _bound_extent(prim: Any, explicit: list[list[float]] | None, author, usd_geom: Any) -> None:
    from pxr import Usd

    computed = usd_geom.Boundable.ComputeExtentFromPlugins(usd_geom.Boundable(prim), Usd.TimeCode.Default())
    if computed is None or len(computed) != 2:
        if explicit is None:
            raise ValueError(f"Failed to compute extent on {prim.GetPath()}")
        usd_geom.Boundable(prim).CreateExtentAttr(author._vec3f_array(explicit))
        return
    if explicit is not None and not _encloses(explicit, computed):
        raise ValueError("extent must enclose the geometry")
    box = explicit if explicit is not None else [[float(computed[0][i]) for i in range(3)], [float(computed[1][i]) for i in range(3)]]
    usd_geom.Boundable(prim).CreateExtentAttr(author._vec3f_array(box))


def _encloses(box: list[list[float]], computed: Any, eps: float = 1e-4) -> bool:
    return all(box[0][index] <= float(computed[0][index]) + eps and box[1][index] >= float(computed[1][index]) - eps for index in range(3))


def _apply_xform_common(prim: Any, spec: dict[str, Any], usd_geom: Any, gf: Any) -> None:
    from pxr import Usd

    order = getattr(usd_geom.XformCommonAPI, _ROTATION[spec["rotation_order"]])
    ok = usd_geom.XformCommonAPI(prim).SetXformVectors(
        gf.Vec3d(*spec["translation"]),
        gf.Vec3f(*spec["rotation"]),
        gf.Vec3f(*spec["scale"]),
        gf.Vec3f(*spec["pivot"]),
        order,
        Usd.TimeCode.Default(),
    )
    if not ok:
        raise RuntimeError(f"failed to author XformCommonAPI on {prim.GetPath()}")


def _light_inputs(prim: Any, data: dict[str, Any], usd_lux: Any, gf: Any) -> None:
    light = usd_lux.LightAPI(prim)
    if data.get("intensity") is not None:
        light.CreateIntensityAttr(data["intensity"])
    if data.get("color") is not None:
        light.CreateColorAttr(gf.Vec3f(*data["color"]))
    if data.get("shader_id"):
        light.CreateShaderIdAttr(data["shader_id"])


def _apply_light(prim: Any, api: Any, data: dict[str, Any], usd_lux: Any, gf: Any) -> None:
    if not api.Apply(prim):
        raise RuntimeError(f"failed to apply {api} on {prim.GetPath()}")
    _light_inputs(prim, data, usd_lux, gf)


def _shadow_shaping(prim: Any, data: dict[str, Any], usd_lux: Any, gf: Any) -> None:
    shadow = data.get("shadow")
    if shadow:
        api = usd_lux.ShadowAPI.Apply(prim)
        if "enable" in shadow:
            api.CreateShadowEnableAttr(shadow["enable"])
        if "color" in shadow:
            api.CreateShadowColorAttr(gf.Vec3f(*shadow["color"]))
        if "distance" in shadow:
            api.CreateShadowDistanceAttr(shadow["distance"])
        if "falloff" in shadow:
            api.CreateShadowFalloffAttr(shadow["falloff"])
        if "falloff_gamma" in shadow:
            api.CreateShadowFalloffGammaAttr(shadow["falloff_gamma"])
    shaping = data.get("shaping")
    if shaping:
        api = usd_lux.ShapingAPI.Apply(prim)
        if "focus" in shaping:
            api.CreateShapingFocusAttr(shaping["focus"])
        if "focus_tint" in shaping:
            api.CreateShapingFocusTintAttr(gf.Vec3f(*shaping["focus_tint"]))
        if "cone_angle" in shaping:
            api.CreateShapingConeAngleAttr(shaping["cone_angle"])
        if "cone_softness" in shaping:
            api.CreateShapingConeSoftnessAttr(shaping["cone_softness"])
        if "ies_normalize" in shaping:
            api.CreateShapingIesNormalizeAttr(shaping["ies_normalize"])


def _node_id(prim: Any, node_id: str, usd_shade: Any) -> None:
    api = usd_shade.NodeDefAPI(prim)
    api.CreateIdAttr(node_id)
    api.CreateImplementationSourceAttr("id")


def _author_shader_io(shader: Any, data: dict[str, Any], sdf: Any, gf: Any) -> None:
    for item in data["inputs"]:
        authored = shader.CreateInput(item["name"], _sdf_type(item["type"], sdf))
        authored.Set(_pack_input(item["type"], item["value"], gf))
    for item in data["outputs"]:
        shader.CreateOutput(item["name"], _sdf_type(item["type"], sdf))


def _sdf_type(type_name: str, sdf: Any | None = None) -> Any:
    if sdf is None:
        from pxr import Sdf
        sdf = Sdf
    return getattr(sdf.ValueTypeNames, _SDF_INPUT.get(type_name, type_name[:1].upper() + type_name[1:]))


def _pack_input(type_name: str, value: Any, gf: Any) -> Any:
    if type_name == "color3f":
        return gf.Vec3f(*value)
    return value


def _require_shade_parent(stage: Any, path: str, usd_shade: Any) -> None:
    parent = stage.GetPrimAtPath(path.rsplit("/", 1)[0])
    if not parent or not (parent.IsA(usd_shade.Material) or parent.IsA(usd_shade.NodeGraph)):
        raise ValueError(f"{path} must be inside a Material or NodeGraph")


def _require_container(stage: Any, path: str, usd_geom: Any, parents: tuple[str, ...]) -> None:
    parent_path = path.rsplit("/", 1)[0]
    parent = stage.GetPrimAtPath(parent_path) if parent_path else None
    if parent and parent.IsA(usd_geom.Gprim):
        raise ValueError(f"{path} cannot be parented under a Gprim")
    del parents


def _set_targets(stage: Any, relationship: Any, paths: list[str], label: str) -> None:
    from pxr import Sdf

    missing = [path for path in paths if not stage.GetPrimAtPath(path)]
    if missing:
        raise ValueError(f"{label} target {missing[0]} is not defined")
    relationship.SetTargets([Sdf.Path(path) for path in paths])


def _output_source(stage: Any, source: str, usd_shade: Any):
    prim_path, attr = source.rsplit(".", 1)
    prim = stage.GetPrimAtPath(prim_path)
    if not prim:
        raise ValueError(f"missing connection source {source}")
    output = usd_shade.ConnectableAPI(prim).GetOutput(attr.split(":")[-1])
    if not output:
        raise ValueError(f"missing connection source {source}")
    return output


def _is_a(prim, usd, usd_geom, usd_lux, usd_shade, usd_vol) -> list[str]:
    checks = (
        ("Typed", usd.Typed),
        ("Imageable", usd_geom.Imageable),
        ("Xformable", usd_geom.Xformable),
        ("Boundable", usd_geom.Boundable),
        ("Gprim", usd_geom.Gprim),
        ("PointBased", usd_geom.PointBased),
        ("Curves", usd_geom.Curves),
        ("Scope", usd_geom.Scope),
        ("Xform", usd_geom.Xform),
        ("NurbsCurves", usd_geom.NurbsCurves),
        ("HermiteCurves", usd_geom.HermiteCurves),
        ("NurbsPatch", usd_geom.NurbsPatch),
        ("TetMesh", usd_geom.TetMesh),
        ("Camera", usd_geom.Camera),
        ("Mesh", usd_geom.Mesh),
        ("Material", usd_shade.Material),
        ("Shader", usd_shade.Shader),
        ("NodeGraph", usd_shade.NodeGraph),
        ("BoundableLightBase", usd_lux.BoundableLightBase),
        ("NonboundableLightBase", usd_lux.NonboundableLightBase),
        ("GeometryLight", usd_lux.GeometryLight),
        ("PortalLight", usd_lux.PortalLight),
        ("PluginLight", usd_lux.PluginLight),
        ("LightFilter", usd_lux.LightFilter),
        ("PluginLightFilter", usd_lux.PluginLightFilter),
        ("Volume", usd_vol.Volume),
        ("OpenVDBAsset", usd_vol.OpenVDBAsset),
        ("Field3DAsset", usd_vol.Field3DAsset),
        ("FieldBase", usd_vol.FieldBase),
        ("FieldAsset", usd_vol.FieldAsset),
        ("VolumeFieldBase", usd_vol.VolumeFieldBase),
        ("VolumeFieldAsset", usd_vol.VolumeFieldAsset),
    )
    return [name for name, schema in checks if prim.IsA(schema)]


def _inspect_applied(prim, facts, applied, usd, usd_geom, usd_lux, usd_shade, usd_vol) -> None:
    for name in applied:
        instance = name.split(":", 1)[1] if ":" in name else None
        base = name.split(":", 1)[0]
        if base == "CollectionAPI" and instance:
            api = usd.CollectionAPI(prim, instance)
            facts["api_schema_base"] = bool(api.IsAPISchema() and api.IsAppliedAPISchema() and api.IsMultipleApplyAPISchema())
            facts["collection"] = {
                "name": instance,
                "expansion_rule": str(api.GetExpansionRuleAttr().Get()),
                "include_root": bool(api.GetIncludeRootAttr().Get()),
                "includes": [str(path) for path in api.GetIncludesRel().GetTargets()],
                "excludes": [str(path) for path in api.GetExcludesRel().GetTargets()],
            }
        elif base == "ColorSpaceAPI":
            facts["color_space"] = str(usd.ColorSpaceAPI(prim).GetColorSpaceNameAttr().Get())
        elif base == "ColorSpaceDefinitionAPI" and instance:
            api = usd.ColorSpaceDefinitionAPI(prim, instance)
            facts["color_space_definition"] = {
                "instance": instance,
                "name": str(api.GetNameAttr().Get()),
                "red_chroma": _xyz(api.GetRedChromaAttr().Get()),
                "green_chroma": _xyz(api.GetGreenChromaAttr().Get()),
                "blue_chroma": _xyz(api.GetBlueChromaAttr().Get()),
                "white_point": _xyz(api.GetWhitePointAttr().Get()),
                "gamma": float(api.GetGammaAttr().Get()),
                "linear_bias": float(api.GetLinearBiasAttr().Get()),
            }
        elif base == "BackPlateAPI" and instance:
            api = usd_geom.BackPlateAPI(prim, instance)
            facts["back_plate"] = {
                "instance": instance,
                "image": str(api.GetImageAttr().Get().path),
                "plate_visibility": str(api.GetPlateVisibilityAttr().Get()),
                "scale": _xyz(api.GetScaleTweakAttr().Get()),
            }
        elif base == "CoordSysAPI" and instance:
            facts["coord_sys"] = {
                "name": instance,
                "binding": [str(path) for path in usd_shade.CoordSysAPI(prim, instance).GetBindingRel().GetTargets()],
            }
    if prim.HasAPI(usd_geom.ModelAPI):
        api = usd_geom.ModelAPI(prim)
        facts["draw_mode"] = str(api.GetModelDrawModeAttr().Get())
        facts["card_geometry"] = str(api.GetModelCardGeometryAttr().Get())
    if prim.HasAPI(usd_geom.MotionAPI):
        motion = usd_geom.MotionAPI(prim)
        facts["motion_blur_scale"] = float(motion.GetMotionBlurScaleAttr().Get())
        facts["velocity_scale"] = float(motion.GetVelocityScaleAttr().Get())
        facts["nonlinear_sample_count"] = int(motion.GetNonlinearSampleCountAttr().Get())
    if prim.HasAPI(usd_geom.VisibilityAPI):
        visibility = usd_geom.VisibilityAPI(prim)
        facts["guide_visibility"] = str(visibility.GetGuideVisibilityAttr().Get())
        facts["proxy_visibility"] = str(visibility.GetProxyVisibilityAttr().Get())
        facts["render_visibility"] = str(visibility.GetRenderVisibilityAttr().Get())
    if prim.HasAPI(usd_lux.LightAPI):
        intensity = usd_lux.LightAPI(prim).GetIntensityAttr().Get()
        if intensity is not None:
            facts["intensity"] = float(intensity)
        shader = usd_lux.LightAPI(prim).GetShaderIdAttr().Get()
        if shader:
            facts["light_shader_id"] = str(shader)
        facts["has_light_api"] = True
    if prim.IsA(usd_lux.GeometryLight):
        facts["geometry"] = [str(path) for path in usd_lux.GeometryLight(prim).GetGeometryRel().GetTargets()]
    if prim.IsA(usd_lux.PortalLight):
        portal = usd_lux.PortalLight(prim)
        facts["width"] = float(portal.GetWidthAttr().Get())
        facts["height"] = float(portal.GetHeightAttr().Get())
    if prim.HasAPI(usd_lux.ShadowAPI):
        facts["shadow_enable"] = bool(usd_lux.ShadowAPI(prim).GetShadowEnableAttr().Get())
    if prim.HasAPI(usd_lux.ShapingAPI):
        facts["cone_angle"] = float(usd_lux.ShapingAPI(prim).GetShapingConeAngleAttr().Get())
    if prim.HasAPI(usd_lux.LightListAPI):
        facts["light_list"] = [str(path) for path in usd_lux.LightListAPI(prim).GetLightListRel().GetTargets()]
    if prim.HasAPI(usd_lux.ListAPI):
        facts["lux_list"] = [str(path) for path in usd_lux.ListAPI(prim).GetLightListRel().GetTargets()]
    if prim.HasAPI(usd_lux.MeshLightAPI):
        facts["mesh_light"] = True
    if prim.HasAPI(usd_lux.VolumeLightAPI):
        facts["volume_light"] = True
    if prim.IsA(usd_shade.Shader) or prim.IsA(usd_shade.Material) or prim.IsA(usd_shade.NodeGraph):
        connectable = usd_shade.ConnectableAPI(prim)
        facts["connectable"] = bool(connectable) and connectable.IsAPISchema() and not connectable.IsAppliedAPISchema()
        facts["outputs"] = [output.GetBaseName() for output in connectable.GetOutputs()]
    if prim.IsA(usd_shade.Material):
        source = usd_shade.Material(prim).GetSurfaceOutput().GetConnectedSource()
        if source:
            facts["surface"] = str(source[0].GetPrim().GetPath())
    if prim.HasAPI(usd_shade.NodeDefAPI):
        node = usd_shade.NodeDefAPI(prim)
        facts["node_def"] = True
        node_id = node.GetIdAttr().Get()
        if node_id:
            facts["node_id"] = str(node_id)
    if prim.IsA(usd_lux.PluginLightFilter):
        facts["filter_shader_id"] = str(usd_lux.PluginLightFilter(prim).GetShaderIdAttr().Get())
    elif prim.IsA(usd_lux.LightFilter):
        facts["filter_shader_id"] = str(usd_lux.LightFilter(prim).GetShaderIdAttr().Get())
    field = _field_schema(prim, usd_vol)
    if field is not None:
        facts["file_path"] = str(field.GetFilePathAttr().Get().path)
        facts["field_name"] = str(field.GetFieldNameAttr().Get())
        facts["field_data_type"] = str(field.GetFieldDataTypeAttr().Get())
        if prim.IsA(usd_vol.OpenVDBAsset):
            facts["field_class"] = str(usd_vol.OpenVDBAsset(prim).GetFieldClassAttr().Get())
        if prim.IsA(usd_vol.Field3DAsset):
            facts["field_purpose"] = str(usd_vol.Field3DAsset(prim).GetFieldPurposeAttr().Get())
    if prim.IsA(usd_vol.Volume):
        facts["fields"] = {str(name): str(path) for name, path in dict(usd_vol.Volume(prim).GetFieldPaths()).items()}


def _field_schema(prim, usd_vol):
    if prim.IsA(usd_vol.OpenVDBAsset):
        return usd_vol.OpenVDBAsset(prim)
    if prim.IsA(usd_vol.Field3DAsset):
        return usd_vol.Field3DAsset(prim)
    if prim.IsA(usd_vol.FieldAsset):
        return usd_vol.FieldAsset(prim)
    return None


def _xyz(value: Any) -> list[float]:
    return [float(value[index]) for index in range(len(value))]


def _rotation_name(value: Any) -> str:
    text = str(value)
    for name in _ROTATION:
        if text.endswith(name):
            return name
    raise ValueError(f"unknown rotation order {text}")

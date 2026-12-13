# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Inspect and strictly edit glTF extension objects without reindexing the document."""

import re

from .gltf_data import item
from .scene_ir_schema import validate_instance

_I = {"type": "integer", "minimum": 0}
_N = {"type": "number"}
_S = {"type": "string", "minLength": 1}
_B = {"type": "boolean"}
_U = {"type": "number", "minimum": 0, "maximum": 1}
_NN = {"type": "number", "minimum": 0}
_INFO = {"type": "object", "additionalProperties": False, "required": ["index"],
         "properties": {"index": _I, "texCoord": _I}}
_VEC3 = {"type": "array", "minItems": 3, "maxItems": 3, "items": _N}
_RGB = {"type": "array", "minItems": 3, "maxItems": 3, "items": _U}
LOCATIONS = ("root", "asset", "scene", "node", "mesh", "primitive", "material", "texture", "image",
             "buffer", "bufferView", "accessor", "animation")
_COLLECTIONS = {
    "scene": "scenes", "node": "nodes", "mesh": "meshes", "material": "materials", "texture": "textures",
    "image": "images", "buffer": "buffers", "bufferView": "bufferViews", "accessor": "accessors",
    "animation": "animations",
}
GAUSSIAN = "KHR_gaussian_splatting"
INTERACTIVITY = "KHR_interactivity"
LEGACY_XMP = "KHR_xmp"
TECHNIQUES = "KHR_techniques_webgl"
SPECULAR = "KHR_materials_pbrSpecularGlossiness"
RETRO = "KHR_materials_retroreflection"
_SIGNATURES = {"bool", "float", "float2", "float3", "float4", "float2x2", "float3x3", "float4x4",
               "int", "ref", "custom"}
_GRAPH_KEYS = {"declarations", "nodes", "variables", "events", "types", "name", "extras", "extensions"}
_SPLAT_CORE = {
    "KHR_gaussian_splatting:ROTATION": "VEC4", "_ROTATION": "VEC4",
    "KHR_gaussian_splatting:SCALE": "VEC3", "_SCALE": "VEC3",
    "KHR_gaussian_splatting:OPACITY": "SCALAR", "_OPACITY": "SCALAR",
}
_SH = re.compile(r"(?:KHR_gaussian_splatting:)?SH_DEGREE_([0-3])_COEF_(\d+)$")
_SH_WIDTH = {0: 1, 1: 3, 2: 5, 3: 7}


def _obj(**properties):
    return {"type": "object", "additionalProperties": False, "properties": properties}


def _arr(item_schema, minimum=1):
    return {"type": "array", "minItems": minimum, "items": item_schema}


def _summarize(value):
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        keys = sorted({key for item in value for key in item if key not in ("extensions", "extras")})
        return {"count": len(value), "keys": keys}
    return value


def _used(document, extension, required=False):
    used = document.setdefault("extensionsUsed", [])
    if not isinstance(used, list):
        raise ValueError("Expected an extensionsUsed array")
    if extension not in used:
        used.append(extension)
    if not required:
        return
    listed = document.setdefault("extensionsRequired", [])
    if not isinstance(listed, list):
        raise ValueError("Expected an extensionsRequired array")
    if extension not in listed:
        listed.append(extension)


def _extensions_of(owner, label):
    extensions = owner.setdefault("extensions", {})
    if not isinstance(extensions, dict):
        raise ValueError(f"Expected a {label} extensions object")
    return extensions


def _accessor(document, index, kind):
    accessor = item(document, "accessors", index)
    if accessor.get("type") != kind:
        raise ValueError(f"Expected a {kind} accessor at {index}")
    return accessor


def _media_index(document, index, label):
    if type(index) is not int or index < 0:
        raise ValueError(f"{label} media index must be a non-negative integer")
    media = document.get("extensions", {}).get("MPEG_media", {}).get("media")
    if isinstance(media, list) and index >= len(media):
        raise ValueError(f"{label} media index is outside MPEG_media")


def splat_kind(name):
    """Accessor type for an official or underscore Gaussian splat attribute, or None."""
    if name in _SPLAT_CORE:
        return _SPLAT_CORE[name]
    match = _SH.fullmatch(name)
    if not match:
        return None
    degree, coef = int(match.group(1)), int(match.group(2))
    if coef >= _SH_WIDTH[degree]:
        raise ValueError(f"Spherical harmonic {name} exceeds degree {degree}")
    return "VEC3"


def _splat_degrees(names):
    groups = {}
    for name in names:
        match = _SH.fullmatch(name)
        if not match:
            continue
        prefix = "KHR_gaussian_splatting:" if name.startswith("KHR_gaussian_splatting:") else ""
        groups.setdefault(prefix, {}).setdefault(int(match.group(1)), set()).add(int(match.group(2)))
    for prefix, found in groups.items():
        for degree, coefs in found.items():
            if coefs != set(range(_SH_WIDTH[degree])):
                raise ValueError(f"Incomplete spherical harmonics degree {degree}")
            if any(lower not in found for lower in range(degree)):
                raise ValueError(f"Spherical harmonics degree {degree} requires lower degrees")
        if prefix and 0 not in found:
            raise ValueError("Official splat attributes require SH degree 0")


def _family(attributes, prefix):
    if prefix:
        names = (f"{prefix}ROTATION", f"{prefix}SCALE", f"{prefix}OPACITY", f"{prefix}SH_DEGREE_0_COEF_0")
    else:
        names = ("_ROTATION", "_SCALE", "_OPACITY", "SH_DEGREE_0_COEF_0")
    present = [name for name in names if name in attributes]
    if present and len(present) != 4:
        raise ValueError("Ellipse splats need rotation, scale, opacity, and SH degree 0 together")
    return bool(present)


def _check_graph(graph, label):
    if not isinstance(graph, dict) or set(graph) - _GRAPH_KEYS:
        raise ValueError(f"{label} has unexpected fields")
    for key in ("types", "declarations", "nodes", "variables", "events"):
        if key in graph and not isinstance(graph[key], list):
            raise ValueError(f"{label} {key} must be an array")
    types = graph.get("types", [])
    declarations = graph.get("declarations", [])
    nodes = graph.get("nodes", [])
    variables = graph.get("variables", [])
    events = graph.get("events", [])
    if nodes and not declarations:
        raise ValueError(f"{label} nodes require declarations")
    if variables and not types:
        raise ValueError(f"{label} variables require types")
    for declaration in declarations:
        if not isinstance(declaration, dict) or not isinstance(declaration.get("op"), str) or not declaration["op"]:
            raise ValueError(f"{label} declaration needs an op")
    for node in nodes:
        if not isinstance(node, dict) or type(node.get("declaration")) is not int:
            raise ValueError(f"{label} node needs a declaration index")
        if not 0 <= node["declaration"] < len(declarations):
            raise ValueError(f"{label} node declaration is outside the declaration table")
        for key in ("configuration", "flows", "values"):
            if key in node and (not isinstance(node[key], dict) or not node[key]):
                raise ValueError(f"{label} node {key} must be a non-empty object")
    for variable in variables:
        if not isinstance(variable, dict) or type(variable.get("type")) is not int:
            raise ValueError(f"{label} variable needs a type index")
        if not 0 <= variable["type"] < len(types):
            raise ValueError(f"{label} variable type is outside the type table")
    for entry in types:
        signature = entry.get("signature") if isinstance(entry, dict) else None
        if signature not in _SIGNATURES:
            raise ValueError(f"Unsupported behavior graph type {signature!r}")
    for event in events:
        if not isinstance(event, dict):
            raise ValueError(f"{label} event must be an object")
        if "id" in event and (not isinstance(event["id"], str) or not event["id"]):
            raise ValueError(f"{label} event id must be a non-empty string")
    if not any((declarations, nodes, variables, events, types)):
        raise ValueError(f"{label} is empty")


def _godot(document):
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 1 or document.get("scene", 0) != 0:
        raise ValueError("GODOT_single_root requires one scene at index 0")
    if scenes[0].get("nodes") != [0]:
        raise ValueError("GODOT_single_root reserves node 0 as the only scene root")
    node = item(document, "nodes", 0)
    defaults = {"translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1],
                "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]}
    for key, default in defaults.items():
        if key in node and node[key] != default:
            raise ValueError(f"GODOT_single_root root {key} must be omitted or left at the default")


def _ies(document, block, edit):
    if edit["location"] == "root":
        lights = block.get("lights")
        if not isinstance(lights, list) or not lights:
            raise ValueError("EXT_lights_ies requires lights")
        for light in lights:
            uri, view = "uri" in light, "bufferView" in light
            if uri == view:
                raise ValueError("EXT_lights_ies light needs a uri or a bufferView, not both")
            if view:
                if not isinstance(light.get("mimeType"), str) or not light["mimeType"]:
                    raise ValueError("EXT_lights_ies bufferView requires mimeType")
                item(document, "bufferViews", light["bufferView"])
            elif not isinstance(light.get("uri"), str) or not light["uri"]:
                raise ValueError("EXT_lights_ies uri must be a non-empty string")
        return
    lights = document.get("extensions", {}).get("EXT_lights_ies", {}).get("lights")
    index = block.get("light")
    if not isinstance(lights, list) or type(index) is not int or not 0 <= index < len(lights):
        raise ValueError("EXT_lights_ies node light is outside the profile table")


def _image_light(document, block, edit):
    if edit["location"] == "root":
        lights = block.get("lights")
        if not isinstance(lights, list) or not lights:
            raise ValueError("EXT_lights_image_based requires lights")
        for light in lights:
            coeffs = light.get("irradianceCoefficients")
            if not isinstance(coeffs, list) or len(coeffs) != 9 or any(
                    not isinstance(row, list) or len(row) != 3 for row in coeffs):
                raise ValueError("Image-based light irradianceCoefficients must be 9 vec3 rows")
            images = light.get("specularImages")
            if not isinstance(images, list) or not images:
                raise ValueError("Image-based light requires specularImages")
            for mip in images:
                if not isinstance(mip, list) or len(mip) != 6:
                    raise ValueError("Each specular mip needs six image indices")
                for image in mip:
                    item(document, "images", image)
            if type(light.get("specularImageSize")) is not int or light["specularImageSize"] < 1:
                raise ValueError("specularImageSize must be a positive integer")
        return
    lights = document.get("extensions", {}).get("EXT_lights_image_based", {}).get("lights")
    index = block.get("light")
    if not isinstance(lights, list) or type(index) is not int or not 0 <= index < len(lights):
        raise ValueError("Scene image-based light is outside the light table")


def _manifold(document, block, edit):
    primitive = block.get("manifoldPrimitive")
    if not isinstance(primitive, dict) or not isinstance(primitive.get("attributes"), dict):
        raise ValueError("EXT_mesh_manifold requires manifoldPrimitive.attributes")
    if "POSITION" not in primitive["attributes"]:
        raise ValueError("Manifold primitive requires POSITION")
    _accessor(document, primitive["attributes"]["POSITION"], "VEC3")
    if "mergeIndices" in block:
        _accessor(document, block["mergeIndices"], "SCALAR")
    if "mergeValues" in block:
        _accessor(document, block["mergeValues"], "VEC3")


def _edges(document, block, edit):
    if "visibility" in block:
        _accessor(document, block["visibility"], "SCALAR")
    if "material" in block:
        item(document, "materials", block["material"])
    if "silhouetteNormals" in block:
        _accessor(document, block["silhouetteNormals"], "VEC3")
    mesh = item(document, "meshes", edit["index"])
    for line in block.get("lineStrings", []):
        if not isinstance(line, dict) or "indices" not in line:
            raise ValueError("Edge lineStrings require indices")
        _accessor(document, line["indices"], "SCALAR")
        if "material" in line:
            item(document, "materials", line["material"])
    if "visibility" not in block and "lineStrings" not in block:
        raise ValueError("EXT_mesh_primitive_edge_visibility needs visibility or lineStrings")


def _restart(document, block, edit):
    mesh = item(document, "meshes", edit["index"])
    groups = block.get("primitiveGroups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("EXT_mesh_primitive_restart requires primitiveGroups")
    count = len(mesh.get("primitives", []))
    for group in groups:
        primitives = group.get("primitives") if isinstance(group, dict) else None
        if not isinstance(primitives, list) or not primitives or len(primitives) != len(set(primitives)):
            raise ValueError("Primitive restart group needs unique primitive indices")
        if any(type(index) is not int or not 0 <= index < count for index in primitives):
            raise ValueError("Primitive restart index is outside the mesh")
        _accessor(document, group.get("indices"), "SCALAR")


def _texture_source(document, block, edit):
    if "source" not in block:
        raise ValueError(f"{edit['name']} requires an image source")
    item(document, "images", block["source"])


def _lod(document, block, edit):
    table = "nodes" if edit["location"] == "node" else "materials"
    ids = block.get("ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("MSFT_lod requires ids")
    for index in ids:
        item(document, table, index)


def _agi(document, block, edit):
    if edit["location"] != "root":
        if "articulationName" not in block and "isAttachPoint" not in block:
            raise ValueError("AGI_articulations node needs articulationName or isAttachPoint")
        return
    rows = block.get("articulations")
    if not isinstance(rows, list) or not rows:
        raise ValueError("AGI_articulations requires articulations")
    names = set()
    for row in rows:
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or " " in name or name in names:
            raise ValueError(f"Invalid articulation name {name!r}")
        names.add(name)
        stages = row.get("stages")
        if not isinstance(stages, list) or not stages:
            raise ValueError(f"Articulation {name} requires stages")
        seen = set()
        for stage in stages:
            if not isinstance(stage, dict) or any(key not in stage for key in (
                    "name", "type", "minimumValue", "maximumValue", "initialValue")):
                raise ValueError("Articulation stage needs name, type, and value bounds")
            stage_name = stage["name"]
            if not isinstance(stage_name, str) or not stage_name or " " in stage_name or stage_name in seen:
                raise ValueError(f"Invalid articulation stage {stage_name!r}")
            seen.add(stage_name)
            if stage["minimumValue"] > stage["maximumValue"]:
                raise ValueError(f"Articulation stage {stage_name} minimum exceeds maximum")


def _stk(document, block, edit):
    if edit["location"] != "root":
        if "solarPanelGroupName" not in block and "noObscuration" not in block:
            raise ValueError("AGI_stk_metadata node needs a group name or noObscuration")
        return
    groups = block.get("solarPanelGroups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("AGI_stk_metadata requires solarPanelGroups")


def _griffel(document, block, edit):
    if edit["location"] == "root":
        for key in ("propertyNames", "propertyValues", "properties"):
            if not isinstance(block.get(key), list) or not block[key]:
                raise ValueError(f"GRIFFEL_bim_data requires {key}")
        return
    if "bufferView" in block:
        item(document, "bufferViews", block["bufferView"])


def _circular(document, block, edit):
    _media_index(document, block.get("media"), "MPEG_buffer_circular")
    if block.get("count", 2) < 2:
        raise ValueError("MPEG_buffer_circular count must be at least 2")


def _audio(document, block, edit):
    for source in block.get("sources", []):
        if not isinstance(source, dict) or type(source.get("id")) is not int:
            raise ValueError("MPEG_audio_spatial source needs an id")
        if source.get("type") not in ("Object", "HOA"):
            raise ValueError("MPEG_audio_spatial source type must be Object or HOA")
        accessors = source.get("accessors")
        if not isinstance(accessors, list) or not accessors:
            raise ValueError("MPEG_audio_spatial source needs accessors")
        for index in accessors:
            item(document, "accessors", index)
    listener = block.get("listener")
    if listener is not None and (not isinstance(listener, dict) or type(listener.get("id")) is not int):
        raise ValueError("MPEG_audio_spatial listener needs an id")


def _mesh_link(document, block, edit):
    for key, kind in (("correspondence", "SCALAR"), ("mesh", "SCALAR"), ("pose", "SCALAR"), ("weights", "SCALAR")):
        if key in block:
            _accessor(document, block[key], kind)
    for key in ("correspondence", "mesh", "pose"):
        if key not in block:
            raise ValueError(f"MPEG_mesh_linking requires {key}")


def _dynamic(document, block, edit):
    _media_index(document, block.get("media"), "MPEG_scene_dynamic")


def _timed(document, block, edit):
    if "bufferView" in block:
        item(document, "bufferViews", block["bufferView"])


def _video(document, block, edit):
    item(document, "accessors", block.get("accessor"))
    if not (isinstance(block.get("width"), (int, float)) and isinstance(block.get("height"), (int, float))
            and block["width"] > 0 and block["height"] > 0):
        raise ValueError("MPEG_texture_video width and height must be positive")


def _nv(document, block, edit):
    if edit["location"] == "material":
        calls = document.get("extensions", {}).get("NV_materials_mdl", {}).get("functionCalls")
        index = block.get("functionCall")
        if not isinstance(calls, list) or type(index) is not int or not 0 <= index < len(calls):
            raise ValueError("NV_materials_mdl functionCall is outside the function table")
        return
    modules = block.get("modules", [])
    for call in block.get("functionCalls", []):
        if not isinstance(call, dict) or not isinstance(call.get("functionName"), str) or not call["functionName"]:
            raise ValueError("NV_materials_mdl function call needs functionName")
        if not isinstance(call.get("type"), dict) or not isinstance(call["type"].get("typeName"), str):
            raise ValueError("NV_materials_mdl function call needs a type name")
        if "module" in call:
            if type(call["module"]) is not int or not 0 <= call["module"] < len(modules):
                raise ValueError("NV_materials_mdl module index is outside the module table")
    if "modules" not in block and "functionCalls" not in block and "bsdfMeasurements" not in block:
        raise ValueError("NV_materials_mdl requires modules, function calls, or measurements")


def _fb(document, block, edit):
    bounds = block.get("sceneBounds")
    if "sceneBounds" in block and (not isinstance(bounds, dict) or set(bounds) < {"min", "max"}):
        raise ValueError("FB_geometry_metadata sceneBounds needs min and max")


def _media_root(document, block, edit):
    if not isinstance(block.get("media"), list) or not block["media"]:
        raise ValueError("MPEG_media requires media")


def _cesium(document, block, edit):
    if "indices" not in block:
        raise ValueError("CESIUM_primitive_outline requires indices")
    _accessor(document, block["indices"], "SCALAR")


def _xmp_fields(block, _owner):
    if isinstance(block.get("packets"), list):
        return {"packets": len(block["packets"]), "context": sorted(block.get("@context") or {})}
    if "packet" in block:
        return {"packet": block["packet"]}
    return {}


def _technique_fields(block, _owner):
    if any(key in block for key in ("programs", "shaders", "techniques")):
        return {key: len(block[key]) for key in ("programs", "shaders", "techniques")
                if isinstance(block.get(key), list)}
    fields = {}
    if "technique" in block:
        fields["technique"] = block["technique"]
    if isinstance(block.get("values"), dict):
        fields["values"] = sorted(block["values"])
    return fields


def _interactivity_fields(block, _owner):
    graphs = block.get("graphs") if isinstance(block.get("graphs"), list) else []
    return {
        "graph": block.get("graph", 0), "graphs": len(graphs),
        "parts": [{key: len(graph[key]) for key in ("declarations", "nodes", "variables", "events", "types")
                   if isinstance(graph.get(key), list)} for graph in graphs if isinstance(graph, dict)],
    }


def _reports_splat(name):
    return name in _SPLAT_CORE or _SH.fullmatch(name) is not None


def _gaussian_fields(block, owner):
    attributes = owner.get("attributes") if isinstance(owner, dict) else {}
    fields = {key: block[key] for key in ("kernel", "colorSpace", "sortingMethod", "projection") if key in block}
    fields["attributes"] = sorted(name for name in attributes if _reports_splat(name))
    return fields


def _spec(locations, schema=None, after=None, flag=False, fields=None, author=True):
    return {"locations": locations, "schema": schema or _obj(), "after": after, "flag": flag,
            "fields": fields, "author": author, "keys": tuple((schema or {}).get("properties", ()))}


_STAGE = _obj(name=_S, type={"type": "string", "enum": [
    "xTranslate", "yTranslate", "zTranslate", "xRotate", "yRotate", "zRotate", "xScale", "yScale", "zScale",
    "uniformScale"]}, minimumValue=_N, maximumValue=_N, initialValue=_N)
_LIGHT = _obj(name=_S, uri=_S, mimeType=_S, bufferView=_I)
_IBL = _obj(name=_S, intensity=_NN, rotation={"type": "array", "minItems": 4, "maxItems": 4, "items": _N},
            irradianceCoefficients=_arr(_VEC3, 9), specularImages=_arr(_arr(_I, 6)), specularImageSize=_I)
_ALT = _obj(uri=_S, mimeType=_S)
_MEDIA = _obj(name=_S, startTime=_NN, alternatives=_arr(_ALT))
_CALL = _obj(functionName=_S, module=_I, type=_obj(typeName=_S), name=_S)

CATALOG = {
    RETRO: _spec(("material",), _obj(retroreflectionFactor=_U, retroreflectionRoughnessFactor=_U,
                                    retroreflectionTexture=_INFO), author=False),
    SPECULAR: _spec(("material",), _obj(
        diffuseFactor={"type": "array", "minItems": 4, "maxItems": 4, "items": _U}, specularFactor=_RGB,
        glossinessFactor=_U, diffuseTexture=_INFO, specularGlossinessTexture=_INFO), author=False),
    TECHNIQUES: _spec(("root", "material"), fields=_technique_fields, author=False),
    LEGACY_XMP: _spec(("root", "asset", "scene", "node", "mesh", "material"), fields=_xmp_fields, author=False),
    GAUSSIAN: _spec(("primitive",), fields=_gaussian_fields, author=False),
    INTERACTIVITY: _spec(("root",), fields=_interactivity_fields, author=False),
    "ADOBE_materials_clearcoat_specular": _spec(("material",), _obj(
        clearcoatIor={"type": "number", "minimum": 0, "maximum": 4}, clearcoatSpecularFactor=_U,
        clearcoatSpecularTexture=_INFO)),
    "ADOBE_materials_clearcoat_tint": _spec(("material",), _obj(clearcoatTintFactor=_RGB, clearcoatTintTexture=_INFO)),
    "ADOBE_materials_thin_transparency": _spec(("material",), _obj(
        transmissionFactor=_U, transmissionTexture=_INFO, ior={"type": "number", "minimum": 1, "maximum": 4})),
    "AGI_articulations": _spec(("root", "node"), _obj(
        articulations=_arr(_obj(name=_S, stages=_arr(_STAGE), pointingVector=_VEC3)),
        articulationName=_S, isAttachPoint=_B), _agi),
    "AGI_stk_metadata": _spec(("root", "node"), _obj(
        solarPanelGroups=_arr(_obj(name=_S, efficiency={"type": "number", "minimum": 0, "maximum": 100})),
        solarPanelGroupName=_S, noObscuration=_B), _stk),
    "CESIUM_primitive_outline": _spec(("primitive",), _obj(indices=_I), _cesium),
    "EXT_lights_ies": _spec(("root", "node"), _obj(
        lights=_arr(_LIGHT), light=_I, multiplier=_NN, color=_RGB), _ies),
    "EXT_lights_image_based": _spec(("root", "scene"), _obj(lights=_arr(_IBL), light=_I), _image_light),
    "EXT_mesh_manifold": _spec(("mesh",), _obj(
        manifoldPrimitive={"type": "object"}, mergeIndices=_I, mergeValues=_I), _manifold),
    "EXT_mesh_primitive_edge_visibility": _spec(("primitive",), _obj(
        visibility=_I, material=_I, silhouetteNormals=_I, lineStrings=_arr(_obj(indices=_I, material=_I))), _edges),
    "EXT_mesh_primitive_restart": _spec(("primitive",), _obj(
        primitiveGroups=_arr(_obj(primitives=_arr(_I), indices=_I))), _restart),
    "EXT_texture_astc": _spec(("texture",), _obj(source=_I), _texture_source),
    "FB_geometry_metadata": _spec(("scene",), _obj(
        vertexCount=_NN, primitiveCount=_NN, sceneBounds=_obj(min=_VEC3, max=_VEC3)), _fb),
    "GODOT_single_root": _spec(("root",), flag=True),
    "GRIFFEL_bim_data": _spec(("root", "node"), _obj(
        propertyNames=_arr(_S), propertyValues=_arr({"type": ["string", "number", "boolean"]}), properties=_arr(_I),
        types=_arr(_S), bufferView=_I, type=_I), _griffel),
    "MPEG_accessor_timed": _spec(("accessor",), _obj(immutable=_B, bufferView=_I, suggestedUpdateRate=_NN), _timed),
    "MPEG_animation_timing": _spec(("animation",), _obj(accessor=_I),
                                  lambda document, block, edit: item(document, "accessors", block.get("accessor"))),
    "MPEG_audio_spatial": _spec(("root",), _obj(
        sources=_arr(_obj(id=_I, type=_S, accessors=_arr(_I), pregain=_NN,
                          playbackSpeed={"type": "number", "minimum": 0.5, "maximum": 2})),
        listener=_obj(id=_I)), _audio),
    "MPEG_buffer_circular": _spec(("buffer",), _obj(count=_I, media=_I, tracks=_arr(_I)), _circular),
    "MPEG_media": _spec(("root",), _obj(name=_S, media=_arr(_MEDIA)), _media_root),
    "MPEG_mesh_linking": _spec(("mesh",), _obj(correspondence=_I, mesh=_I, pose=_I, weights=_I), _mesh_link),
    "MPEG_scene_dynamic": _spec(("scene",), _obj(media=_I, track=_I), _dynamic),
    "MPEG_texture_video": _spec(("texture",), _obj(accessor=_I, width=_NN, height=_NN, format=_S), _video),
    "MPEG_viewport_recommended": _spec(("root",), _obj(viewports=_arr(_obj(
        name=_S, type=_S, translation=_I, rotation=_I, parameters=_I)))),
    "MSFT_lod": _spec(("node", "material"), _obj(ids=_arr(_I)), _lod),
    "MSFT_packing_normalRoughnessMetallic": _spec(("material",), _obj(normalRoughnessMetallicTexture=_INFO)),
    "MSFT_packing_occlusionRoughnessMetallic": _spec(("material",), _obj(
        occlusionRoughnessMetallicTexture=_INFO, roughnessMetallicOcclusionTexture=_INFO, normalTexture=_INFO)),
    "MSFT_texture_dds": _spec(("texture",), _obj(source=_I), _texture_source),
    "NV_materials_mdl": _spec(("root", "material"), _obj(
        modules=_arr(_obj(name=_S, uri=_S, mimeType=_S)), functionCalls=_arr(_CALL), functionCall=_I), _nv),
}
UNDERSTOOD = frozenset(CATALOG)
_AUTHORABLE = tuple(sorted(name for name, spec in CATALOG.items() if spec["author"]))
EDIT = {
    "type": "object", "additionalProperties": False, "required": ["name", "location"],
    "description": "Merge one known extension object. Named properties replace that field and leave every "
                   "other field in place. required also lists the extension in extensionsRequired. "
                   "GODOT_single_root is a flag: it has no properties and is not required. "
                   "primitive attachments use index as the mesh index.",
    "properties": {
        "name": {"type": "string", "enum": list(_AUTHORABLE)},
        "location": {"type": "string", "enum": list(LOCATIONS)},
        "index": _I, "primitive": _I, "required": _B, "properties": {"type": "object"},
    },
}
SPLATS = {
    "type": "object", "additionalProperties": False, "required": ["mesh", "primitive"],
    "description": "Merge KHR_gaussian_splatting onto a POINTS primitive. Attributes may use the official "
                   "KHR_gaussian_splatting:ROTATION, SCALE, OPACITY, and SH_DEGREE_<d>_COEF_<c> semantics or the "
                   "_ROTATION, _SCALE, _OPACITY, and SH_DEGREE_<d>_COEF_<c> aliases. An ellipse kernel needs one "
                   "complete family, including SH degree 0. Accessor types and counts must match POSITION.",
    "properties": {
        "mesh": _I, "primitive": _I, "kernel": _S, "colorSpace": _S, "sortingMethod": _S, "projection": _S,
        "attributes": {"type": "object", "minProperties": 1, "additionalProperties": _I},
    },
}
INTERACTIVITY_EDIT = {
    "type": "object", "additionalProperties": False,
    "description": "Author KHR_interactivity. graphs appends behavior graphs. replace rewrites declarations, "
                   "nodes, variables, events, or types of an existing graph by index. graph selects the root "
                   "graph index. Declaration indices, variable types, and type signatures are checked. "
                   "The extension is listed in extensionsUsed and left out of extensionsRequired.",
    "properties": {
        "graph": _I,
        "graphs": {"type": "array", "minItems": 1, "items": {"type": "object"}},
        "replace": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["index"],
            "properties": {"index": _I, "declarations": {"type": "array"}, "nodes": {"type": "array"},
                           "variables": {"type": "array"}, "events": {"type": "array"}, "types": {"type": "array"}},
        }},
    },
}


def _host(document, edit):
    name, location = edit["name"], edit["location"]
    if location not in CATALOG[name]["locations"]:
        raise ValueError(f"{name} cannot attach to {location}")
    if location == "root":
        if "index" in edit or "primitive" in edit:
            raise ValueError(f"{name} root attachment does not take an index")
        return document, f"/extensions/{name}"
    if "primitive" in edit and location != "primitive":
        raise ValueError(f"{name} does not take a primitive index")
    if location == "primitive":
        if "index" not in edit or "primitive" not in edit:
            raise ValueError(f"{name} primitive attachment requires a mesh index and primitive")
        mesh = item(document, "meshes", edit["index"])
        primitive = item(mesh, "primitives", edit["primitive"])
        return primitive, f"/meshes/{edit['index']}/primitives/{edit['primitive']}/extensions/{name}"
    if "index" not in edit:
        raise ValueError(f"{name} {location} attachment requires index")
    collection = _COLLECTIONS[location]
    return item(document, collection, edit["index"]), f"/{collection}/{edit['index']}/extensions/{name}"


def apply_extension(document, edit):
    """Merge one catalog extension. Returns edited JSON pointers."""
    validate_instance(edit, EDIT)
    name = edit["name"]
    spec = CATALOG[name]
    props = edit.get("properties") or {}
    if spec["flag"]:
        if props or edit.get("required"):
            raise ValueError(f"{name} has no properties and is not required")
        _godot(document)
        _used(document, name)
        return [f"/extensionsUsed/{document['extensionsUsed'].index(name)}"]
    if not props:
        raise ValueError(f"Supply at least one {name} field")
    validate_instance(props, spec["schema"])
    for key, value in props.items():
        if key.endswith("Texture") or key.endswith("TextureInfo"):
            _texture(document, value, key)
    owner, pointer = _host(document, edit)
    extensions = _extensions_of(owner, name)
    block = extensions.get(name)
    if block is None:
        block = extensions[name] = {}
    elif not isinstance(block, dict):
        raise ValueError(f"Expected a {name} object")
    paths = []
    for key, value in props.items():
        block[key] = value
        paths.append(f"{pointer}/{key}")
    if spec["after"]:
        spec["after"](document, block, edit)
    _used(document, name, edit.get("required", False))
    return paths


def _texture(document, info, label):
    if isinstance(info, dict) and "index" in info:
        item(document, "textures", info["index"])


def apply_splats(document, spec):
    """Merge KHR_gaussian_splatting onto one POINTS primitive."""
    validate_instance(spec, SPLATS)
    fields = {key: spec[key] for key in ("kernel", "colorSpace", "sortingMethod", "projection") if key in spec}
    attributes = spec.get("attributes") or {}
    if not fields and not attributes:
        raise ValueError("Supply a Gaussian splat field or attribute")
    mesh_index, primitive_index = spec["mesh"], spec["primitive"]
    primitive = item(item(document, "meshes", mesh_index), "primitives", primitive_index)
    if primitive.get("mode", 4) != 0:
        raise ValueError("KHR_gaussian_splatting requires a POINTS primitive")
    current = primitive.get("attributes")
    if not isinstance(current, dict) or "POSITION" not in current:
        raise ValueError("POINTS primitive is missing POSITION")
    position = _accessor(document, current["POSITION"], "VEC3")
    extensions = _extensions_of(primitive, GAUSSIAN)
    block = extensions.get(GAUSSIAN)
    if block is None:
        block = extensions[GAUSSIAN] = {}
    elif not isinstance(block, dict):
        raise ValueError("Expected a KHR_gaussian_splatting object")
    paths = []
    prefix = f"/meshes/{mesh_index}/primitives/{primitive_index}"
    for key, value in fields.items():
        block[key] = value
        paths.append(f"{prefix}/extensions/{GAUSSIAN}/{key}")
    if "kernel" not in block or "colorSpace" not in block:
        raise ValueError("Gaussian splats require kernel and colorSpace")
    for name, index in attributes.items():
        kind = splat_kind(name)
        if kind is None:
            raise ValueError(f"Unsupported splat attribute {name}")
        accessor = _accessor(document, index, kind)
        if accessor.get("count") != position.get("count"):
            raise ValueError(f"{name} count must match POSITION")
        current[name] = index
        paths.append(f"{prefix}/attributes/{name}")
    merged = {name for name in current if splat_kind(name)}
    _splat_degrees(merged)
    if block.get("kernel") == "ellipse" and not (_family(merged, "KHR_gaussian_splatting:") or _family(merged, "")):
        raise ValueError("Ellipse splats need rotation, scale, opacity, and SH degree 0 attributes")
    _used(document, GAUSSIAN)
    return paths


def apply_interactivity(document, spec):
    """Append or edit KHR_interactivity behavior graphs."""
    validate_instance(spec, INTERACTIVITY_EDIT)
    if not spec:
        raise ValueError("Supply a behavior graph, graph index, or graph edit")
    root = document.setdefault("extensions", {})
    if not isinstance(root, dict):
        raise ValueError("Expected a glTF extensions object")
    block = root.get(INTERACTIVITY)
    if block is None:
        block = root[INTERACTIVITY] = {"graphs": []}
    graphs = block.get("graphs") if isinstance(block, dict) else None
    if not isinstance(graphs, list):
        raise ValueError("Expected a KHR_interactivity graphs array")
    paths = []
    for graph in spec.get("graphs", []):
        _check_graph(graph, "Behavior graph")
        graphs.append(graph)
        paths.append(f"/extensions/{INTERACTIVITY}/graphs/{len(graphs) - 1}")
    for edit in spec.get("replace", []):
        index = edit["index"]
        if not 0 <= index < len(graphs) or not isinstance(graphs[index], dict):
            raise ValueError(f"Missing behavior graph {index}")
        graph = graphs[index]
        for key in ("declarations", "nodes", "variables", "events", "types"):
            if key in edit:
                graph[key] = edit[key]
                paths.append(f"/extensions/{INTERACTIVITY}/graphs/{index}/{key}")
        _check_graph(graph, f"Behavior graph {index}")
    if "graph" in spec:
        if spec["graph"] >= len(graphs):
            raise ValueError("Behavior graph index is outside the graph table")
        block["graph"] = spec["graph"]
        paths.append(f"/extensions/{INTERACTIVITY}/graph")
    if not paths:
        raise ValueError("Supply a behavior graph, graph index, or graph edit")
    _used(document, INTERACTIVITY)
    return paths


def _legacy_hosts(document):
    asset = document.get("asset")
    if isinstance(asset, dict):
        yield asset, "/asset"
    for location, collection in _COLLECTIONS.items():
        if location not in CATALOG[LEGACY_XMP]["locations"]:
            continue
        for index, entry in enumerate(document.get(collection) or []):
            if isinstance(entry, dict):
                yield entry, f"/{collection}/{index}"


def migrate_legacy_xmp(document):
    """Copy KHR_xmp packets into KHR_xmp_json_ld and retarget packet indices."""
    root = document.get("extensions")
    block = root.get(LEGACY_XMP) if isinstance(root, dict) else None
    if not isinstance(block, dict):
        raise ValueError("Missing KHR_xmp packets")
    allowed = {"@context", "packets", "extensions", "extras"}
    if set(block) - allowed:
        raise ValueError("KHR_xmp has fields this migration does not preserve")
    context, packets = block.get("@context"), block.get("packets")
    if not isinstance(context, dict) or not context or any(
            not isinstance(key, str) or not key or not isinstance(value, str) or not value
            for key, value in context.items()):
        raise ValueError("KHR_xmp @context must map prefixes to non-empty URIs")
    if not isinstance(packets, list) or not packets:
        raise ValueError("KHR_xmp packets must be a non-empty array")
    converted = []
    for packet in packets:
        if not isinstance(packet, dict) or not packet or "@context" in packet:
            raise ValueError("KHR_xmp packet must be an object without @context")
        converted.append({"@context": context, **packet})
    target = root.get("KHR_xmp_json_ld")
    if target is None:
        target = root["KHR_xmp_json_ld"] = {"packets": []}
    current = target.get("packets") if isinstance(target, dict) else None
    if not isinstance(current, list):
        raise ValueError("Invalid KHR_xmp_json_ld packets")
    base = len(current)
    current.extend(converted)
    paths = [f"/extensions/KHR_xmp_json_ld/packets/{base + index}" for index in range(len(converted))]
    found = False
    for host, pointer in _legacy_hosts(document):
        extensions = host.get("extensions")
        legacy = extensions.get(LEGACY_XMP) if isinstance(extensions, dict) else None
        if legacy is None:
            continue
        if not isinstance(legacy, dict) or type(legacy.get("packet")) is not int:
            raise ValueError(f"KHR_xmp at {pointer} needs a packet index")
        index = legacy["packet"]
        if not 0 <= index < len(packets):
            raise ValueError(f"KHR_xmp packet {index} is outside the packet table")
        found = True
        moved = _extensions_of(host, "XMP target")
        destination = moved.get("KHR_xmp_json_ld")
        if destination is None:
            destination = moved["KHR_xmp_json_ld"] = {}
        elif not isinstance(destination, dict):
            raise ValueError(f"Expected KHR_xmp_json_ld at {pointer}")
        if "packet" in destination and destination["packet"] != base + index:
            raise ValueError(f"KHR_xmp_json_ld at {pointer} already points at another packet")
        destination["packet"] = base + index
        paths.append(f"{pointer}/extensions/KHR_xmp_json_ld/packet")
        del moved[LEGACY_XMP]
        if not moved:
            del host["extensions"]
    if not found:
        raise ValueError("KHR_xmp has no asset, scene, node, mesh, or material packet reference")
    for key in ("extensions", "extras"):
        if key in block:
            if key in target and target[key] != block[key]:
                raise ValueError(f"Cannot merge KHR_xmp {key} into KHR_xmp_json_ld")
            target.setdefault(key, block[key])
    del root[LEGACY_XMP]
    if not root:
        del document["extensions"]
    required = LEGACY_XMP in document.get("extensionsRequired", [])
    for key in ("extensionsUsed", "extensionsRequired"):
        values = document.get(key)
        if isinstance(values, list) and LEGACY_XMP in values:
            values.remove(LEGACY_XMP)
            if not values:
                del document[key]
    _used(document, "KHR_xmp_json_ld", required)
    return paths


def extension_report(document):
    """Known extension objects with location, JSON pointer, and key fields."""
    rows = []
    seen = set()

    def add(name, location, pointer, block, owner, index=None, primitive=None):
        spec = CATALOG.get(name)
        if spec is None or not isinstance(block, dict):
            return
        if spec["fields"]:
            fields = spec["fields"](block, owner)
        else:
            fields = {key: _summarize(block[key]) for key in spec["keys"] if key in block}
        row = {"name": name, "location": location, "pointer": pointer, "fields": fields}
        if index is not None:
            row["index"] = index
        if primitive is not None:
            row["primitive"] = primitive
        rows.append(row)
        seen.add(name)

    root = document.get("extensions")
    if isinstance(root, dict):
        for name, block in root.items():
            add(name, "root", f"/extensions/{name}", block, document)
    asset = document.get("asset")
    if isinstance(asset, dict) and isinstance(asset.get("extensions"), dict):
        for name, block in asset["extensions"].items():
            add(name, "asset", f"/asset/extensions/{name}", block, asset)
    for location, collection in _COLLECTIONS.items():
        for index, entry in enumerate(document.get(collection) or []):
            if not isinstance(entry, dict):
                continue
            extensions = entry.get("extensions") if isinstance(entry.get("extensions"), dict) else {}
            for name, block in extensions.items():
                add(name, location, f"/{collection}/{index}/extensions/{name}", block, entry, index)
            if collection != "meshes":
                continue
            for primitive_index, primitive in enumerate(entry.get("primitives") or []):
                if not isinstance(primitive, dict) or not isinstance(primitive.get("extensions"), dict):
                    continue
                for name, block in primitive["extensions"].items():
                    add(name, "primitive",
                        f"/meshes/{index}/primitives/{primitive_index}/extensions/{name}",
                        block, primitive, index, primitive_index)
    for index, name in enumerate(document.get("extensionsUsed") or []):
        if name in CATALOG and name not in seen:
            rows.append({"name": name, "location": "extensionsUsed", "pointer": f"/extensionsUsed/{index}",
                         "fields": {}})
    return rows

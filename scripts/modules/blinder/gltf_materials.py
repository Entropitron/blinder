# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Typed glTF material edits. Never replace texture infos or reindex resources."""

from .gltf_data import item
from .scene_ir_schema import validate_instance

_UNIT = {"type": "number", "minimum": 0, "maximum": 1}
_RGB = {"type": "array", "minItems": 3, "maxItems": 3, "items": _UNIT}
_RGBA = {"type": "array", "minItems": 4, "maxItems": 4, "items": _UNIT}
_INFO = {"type": "object", "additionalProperties": False, "required": ["index"],
         "properties": {"index": {"type": "integer", "minimum": 0},
                        "texCoord": {"type": "integer", "minimum": 0}}}
_NONNEGATIVE = {"type": "number", "minimum": 0}
_IOR = {"type": "number", "minimum": 1}
SPECULAR = "KHR_materials_pbrSpecularGlossiness"
_TEXTURE_SLOTS = {
    "KHR_materials_clearcoat": ("clearcoatTexture", "clearcoatRoughnessTexture", "clearcoatNormalTexture"),
    "KHR_materials_sheen": ("sheenColorTexture", "sheenRoughnessTexture"),
    "KHR_materials_anisotropy": ("anisotropyTexture",),
    "KHR_materials_iridescence": ("iridescenceTexture", "iridescenceThicknessTexture"),
    "KHR_materials_volume": ("thicknessTexture",),
    "KHR_materials_retroreflection": ("retroreflectionTexture",),
    SPECULAR: ("diffuseTexture", "specularGlossinessTexture"),
}
FACTORS = {
    "KHR_materials_clearcoat": {
        "clearcoatFactor": _UNIT, "clearcoatRoughnessFactor": _UNIT,
        "clearcoatTexture": _INFO, "clearcoatRoughnessTexture": _INFO, "clearcoatNormalTexture": _INFO,
    },
    "KHR_materials_sheen": {
        "sheenColorFactor": _RGB, "sheenRoughnessFactor": _UNIT,
        "sheenColorTexture": _INFO, "sheenRoughnessTexture": _INFO,
    },
    "KHR_materials_anisotropy": {
        "anisotropyStrength": _UNIT, "anisotropyRotation": {"type": "number"},
        "anisotropyTexture": _INFO,
    },
    "KHR_materials_iridescence": {
        "iridescenceFactor": _UNIT, "iridescenceIor": _IOR,
        "iridescenceThicknessMinimum": _NONNEGATIVE, "iridescenceThicknessMaximum": _NONNEGATIVE,
        "iridescenceTexture": _INFO, "iridescenceThicknessTexture": _INFO,
    },
    "KHR_materials_specular": {"specularFactor": _UNIT, "specularColorFactor": _RGB},
    "KHR_materials_emissive_strength": {"emissiveStrength": _NONNEGATIVE},
    "KHR_materials_ior": {"ior": {"anyOf": [_IOR, {"type": "number", "const": 0}]}},
    "KHR_materials_transmission": {"transmissionFactor": _UNIT},
    "KHR_materials_volume": {
        "thicknessFactor": _NONNEGATIVE, "attenuationDistance": {"type": "number", "exclusiveMinimum": 0},
        "attenuationColor": _RGB, "thicknessTexture": _INFO,
    },
    "KHR_materials_dispersion": {"dispersion": _NONNEGATIVE},
    "KHR_materials_diffuse_roughness": {"diffuseRoughnessFactor": _UNIT},
    "KHR_materials_diffuse_transmission": {"diffuseTransmissionFactor": _UNIT, "diffuseTransmissionColorFactor": _RGB},
    "KHR_materials_retroreflection": {
        "retroreflectionFactor": _UNIT, "retroreflectionRoughnessFactor": _UNIT, "retroreflectionTexture": _INFO,
    },
    SPECULAR: {
        "diffuseFactor": _RGBA, "specularFactor": _RGB, "glossinessFactor": _UNIT,
        "diffuseTexture": _INFO, "specularGlossinessTexture": _INFO,
    },
}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "Merge named KHR factor fields, keeping existing textures. Rotation in radians, "
                   "iridescence thickness in nm. New extensions are optional and retain the base PBR fallback.",
    "properties": {key: {"type": "object", "additionalProperties": False, "properties": fields}
                   for key, fields in FACTORS.items()},
}


def _bind_textures(doc, index, updates):
    for key, properties in updates.items():
        for slot in _TEXTURE_SLOTS.get(key, ()):
            if slot not in properties:
                continue
            item(doc, "textures", properties[slot]["index"])
            if "texCoord" in properties[slot]:
                _check_uv_sets(doc, index, [f"TEXCOORD_{properties[slot]['texCoord']}"])


def apply_specular_glossiness(doc, index, properties):
    """Merge archived specular-glossiness factors without dropping existing texture infos."""
    if not properties:
        raise ValueError("Supply at least one specular-glossiness field")
    material = doc["materials"][index]
    extensions = material.setdefault("extensions", {})
    blocked = (set(extensions) & set(FACTORS)) - {SPECULAR}
    if "KHR_materials_unlit" in extensions or blocked:
        raise ValueError("Specular-glossiness cannot share a material with unlit or metallic-roughness extensions")
    _bind_textures(doc, index, {SPECULAR: properties})
    used = doc.setdefault("extensionsUsed", [])
    if SPECULAR not in used:
        used.append(SPECULAR)
    extensions.setdefault(SPECULAR, {}).update(properties)
    return [f"/materials/{index}/extensions/{SPECULAR}/{field}" for field in properties]


def apply_factors(doc, index, updates):
    validate_instance(updates, SCHEMA)
    if not updates or not all(updates.values()):
        raise ValueError("Supply at least one factor per material extension")
    if SPECULAR in updates:
        if set(updates) != {SPECULAR}:
            raise ValueError("Specify specular-glossiness separately from metallic-roughness extensions")
        return apply_specular_glossiness(doc, index, updates[SPECULAR])
    material = doc["materials"][index]
    extensions = material.setdefault("extensions", {})
    if {"KHR_materials_unlit", SPECULAR} & extensions.keys():
        raise ValueError("Physical factors require a metallic-roughness material")
    _bind_textures(doc, index, updates)
    paths = []
    for key, properties in updates.items():
        used = doc.setdefault("extensionsUsed", [])
        if key not in used:
            used.append(key)
        extensions.setdefault(key, {}).update(properties)
        paths.extend(f"/materials/{index}/extensions/{key}/{field}" for field in properties)
    film = extensions.get("KHR_materials_iridescence", {})
    if film.get("iridescenceThicknessMinimum", 100) > film.get("iridescenceThicknessMaximum", 400):
        raise ValueError("Iridescence minimum exceeds maximum thickness")
    if "KHR_materials_volume" in updates and "KHR_materials_transmission" not in extensions:
        raise ValueError("Add transmission to the material before defining the volume")
    if "KHR_materials_dispersion" in updates and "KHR_materials_volume" not in extensions:
        raise ValueError("Dispersion needs a volume material")
    return paths


EXTENSION = "KHR_texture_transform"
# Core metallic-roughness textureInfo slots. The first two live under pbrMetallicRoughness.
_PBR_SLOTS = ("baseColorTexture", "metallicRoughnessTexture")
_CORE_SLOTS = (*_PBR_SLOTS, "normalTexture", "occlusionTexture", "emissiveTexture")
_VEC2 = {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}}
_TRANSFORM = {
    "type": "object", "additionalProperties": False,
    "description": "Fields to merge into KHR_texture_transform. Omitted fields stay omitted or keep "
                   "their existing values; defaults are not written. offset and rotation are unrestricted "
                   "finite numbers (rotation in radians, counter-clockwise). scale may be negative or zero. "
                   "texCoord is an integer >= 0 that overrides textureInfo.texCoord: at least one primitive "
                   "must use the material, and every such primitive, including variant mappings, must have "
                   "TEXCOORD_<texCoord>.",
    "properties": {
        "offset": _VEC2,
        "rotation": {"type": "number"},
        "scale": _VEC2,
        "texCoord": {"type": "integer", "minimum": 0},
    },
}
TEXTURES = {
    "type": "object", "additionalProperties": False,
    "description": "Merge KHR_texture_transform onto existing core PBR textureInfo slots. "
                   "Does not create textures or replace texture indices.",
    "properties": {slot: _TRANSFORM for slot in _CORE_SLOTS},
}


def _check_uv_sets(document, index, required):
    """A shared material's UV overrides must also work on its variant users."""
    found = False
    for mesh in document.get("meshes", []):
        for primitive in mesh["primitives"]:
            variants = primitive.get("extensions", {}).get("KHR_materials_variants", {})
            if primitive.get("material") != index and not any(
                    mapping["material"] == index for mapping in variants.get("mappings", [])):
                continue
            found = True
            attributes = primitive["attributes"]
            for name in required:
                if name not in attributes:
                    raise ValueError(f"{name} is missing on a primitive that uses material {index}")
                uv = item(document, "accessors", attributes[name])
                if uv["type"] != "VEC2":
                    raise ValueError(f"{name} must be a VEC2 accessor")
    if not found:
        raise ValueError(f"texCoord override needs a primitive that uses material {index}")


def apply_texture_transforms(doc, index, updates):
    """Merge KHR_texture_transform into existing core texture infos. Returns edited JSON pointers."""
    validate_instance(updates, TEXTURES)
    if not updates or any(not fields for fields in updates.values()):
        raise ValueError("Supply at least one KHR_texture_transform field")
    material = doc["materials"][index]
    textures = doc.get("textures")
    required = sorted({f"TEXCOORD_{fields['texCoord']}" for fields in updates.values() if "texCoord" in fields})
    if required:
        _check_uv_sets(doc, index, required)
    paths = []
    for slot, fields in updates.items():
        parent = material.get("pbrMetallicRoughness") if slot in _PBR_SLOTS else material
        info = parent.get(slot) if isinstance(parent, dict) else None
        if not isinstance(info, dict) or "index" not in info:
            raise ValueError(f"{slot} is not an existing textureInfo on material {index}")
        texture = info["index"]
        if type(texture) is not int or texture < 0 or not isinstance(textures, list) or texture >= len(textures):
            raise ValueError(f"{slot} texture index is outside the texture table")
        extensions = info.setdefault("extensions", {})
        if not isinstance(extensions, dict):
            raise ValueError(f"{slot} extensions must be an object")
        block = extensions.setdefault(EXTENSION, {})
        if not isinstance(block, dict):
            raise ValueError(f"{slot} KHR_texture_transform must be an object")
        block.update(fields)
        prefix = f"/materials/{index}/" + ("pbrMetallicRoughness/" if slot in _PBR_SLOTS else "")
        paths.extend(f"{prefix}{slot}/extensions/{EXTENSION}/{key}" for key in fields)
    used = doc.setdefault("extensionsUsed", [])
    if not isinstance(used, list):
        raise ValueError("Expected an extensionsUsed array")
    if EXTENSION not in used:
        used.append(EXTENSION)
    return paths

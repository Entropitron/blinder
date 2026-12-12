# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Factor-only glTF material edits. Never replace texture infos or reindex resources."""

from .scene_ir_schema import validate_instance

_UNIT = {"type": "number", "minimum": 0, "maximum": 1}
_RGB = {"type": "array", "minItems": 3, "maxItems": 3, "items": _UNIT}
_NONNEGATIVE = {"type": "number", "minimum": 0}
_IOR = {"type": "number", "minimum": 1}
FACTORS = {
    "KHR_materials_clearcoat": {"clearcoatFactor": _UNIT, "clearcoatRoughnessFactor": _UNIT},
    "KHR_materials_sheen": {"sheenColorFactor": _RGB, "sheenRoughnessFactor": _UNIT},
    "KHR_materials_anisotropy": {"anisotropyStrength": _UNIT, "anisotropyRotation": {"type": "number"}},
    "KHR_materials_iridescence": {
        "iridescenceFactor": _UNIT, "iridescenceIor": _IOR,
        "iridescenceThicknessMinimum": _NONNEGATIVE, "iridescenceThicknessMaximum": _NONNEGATIVE,
    },
    "KHR_materials_specular": {"specularFactor": _UNIT, "specularColorFactor": _RGB},
    "KHR_materials_emissive_strength": {"emissiveStrength": _NONNEGATIVE},
    "KHR_materials_ior": {"ior": {"anyOf": [_IOR, {"type": "number", "const": 0}]}},
    "KHR_materials_transmission": {"transmissionFactor": _UNIT},
    "KHR_materials_volume": {
        "thicknessFactor": _NONNEGATIVE, "attenuationDistance": {"type": "number", "exclusiveMinimum": 0},
        "attenuationColor": _RGB,
    },
    "KHR_materials_dispersion": {"dispersion": _NONNEGATIVE},
    "KHR_materials_diffuse_roughness": {"diffuseRoughnessFactor": _UNIT},
}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "Merge named KHR factor fields, keeping existing textures. Rotation in radians, "
                   "iridescence thickness in nm. New extensions are optional and retain the base PBR fallback.",
    "properties": {key: {"type": "object", "additionalProperties": False, "properties": fields}
                   for key, fields in FACTORS.items()},
}


def apply_factors(doc, index, updates):
    validate_instance(updates, SCHEMA)
    if not updates or not all(updates.values()):
        raise ValueError("Supply at least one factor per material extension")
    material = doc["materials"][index]
    extensions = material.setdefault("extensions", {})
    if {"KHR_materials_unlit", "KHR_materials_pbrSpecularGlossiness"} & extensions.keys():
        raise ValueError("Physical factors require a metallic-roughness material")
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

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Inspect and vary glTF documents without evaluating or reindexing the source."""

import json
import math
import os
from pathlib import Path
import shutil
import tempfile

from . import export
from .gltf_data import expand_sparse, open_asset


def _read(source):
    with open_asset(source) as asset:
        return asset.doc


def inspect(filepath, *, section=None, start=0, limit=16):
    """Inventory document structure, including opaque extensions; no scene import."""
    document = _read(Path(filepath))
    kinds = ("scenes", "nodes", "meshes", "skins", "materials", "animations", "cameras",
             "textures", "images", "samplers", "accessors", "buffers", "bufferViews")
    report = {
        "sha256": export._sha256_file(filepath),
        "scene": document.get("scene"),
        "counts": {kind: len(document.get(kind, [])) for kind in kinds},
        "extensions_used": document.get("extensionsUsed", []),
        "extensions_required": document.get("extensionsRequired", []),
        "sparse_interleaved": [
            i for i, spec in enumerate(document.get("accessors", []))
            if "sparse" in spec and "bufferView" in spec
            and "byteStride" in document["bufferViews"][spec["bufferView"]]
        ],
        "materials": [
            {"index": i, "name": material.get("name"), "extensions": sorted(material.get("extensions", {}))}
            for i, material in enumerate(document.get("materials", []))
        ],
        "clips": [
            {"index": i, "name": clip.get("name"), "channels": len(clip["channels"])}
            for i, clip in enumerate(document.get("animations", []))
        ],
        "variants": document.get("extensions", {}).get("KHR_materials_variants", {}).get("variants", []),
    }
    if section is not None:
        if section not in kinds or not 0 <= start <= report["counts"][section] or not 1 <= limit <= 128:
            raise ValueError("Invalid glTF table or page")
        entries = document.get(section, [])
        end = min(start + limit, len(entries))
        rows = []
        for entry in entries[start:end]:
            if section in ("buffers", "images") and entry.get("uri", "").startswith("data:"):
                entry = {**entry, "uri": "data:…"}
            rows.append(entry)
        report["page"] = {"section": section, "start": start, "next": end if end < len(entries) else None,
                          "entries": rows}
    return report


def _material_change(document, change):
    index = change["index"]
    materials = document.get("materials", [])
    if not 0 <= index < len(materials):
        raise ValueError(f"Missing material {index}")
    material = materials[index]
    if "style_path" in change:
        from .stylize import validate_style

        if set(change) != {"index", "style_path"}:
            raise ValueError("Specify a style separately from any PBR adjustments")
        style = json.loads(Path(change["style_path"]).read_text(encoding="utf-8"))
        validate_style(style)
        extension = "KHR_materials_unlit"
        if set(material.get("extensions", {})) - {extension}:
            raise ValueError("Cannot apply an unlit style over existing material extensions")
        pbr = material.setdefault("pbrMetallicRoughness", {})
        if "baseColorTexture" in pbr:
            raise ValueError("Flat style requires a material without a base color texture")
        params = style["parameters"]

        def linear(value):
            return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4

        rgb = [linear(a) * linear(b) for a, b in zip(params["local_color"], params["albedo"])]
        alpha = pbr.get("baseColorFactor", [1, 1, 1, 1])[3]
        pbr["baseColorFactor"] = [*rgb, alpha]
        material.setdefault("extensions", {})[extension] = {}
        used = document.setdefault("extensionsUsed", [])
        if extension not in used:
            used.append(extension)
        return
    for key, value in change.items():
        if key == "index":
            continue
        if key == "doubleSided":
            material[key] = value
            continue
        vals = value if isinstance(value, list) else [value]
        if any(not math.isfinite(x) or not 0 <= x <= 1 for x in vals):
            raise ValueError(f"{key} factors must be finite numbers in [0,1]")
        if key == "emissiveFactor":
            material[key] = value
        else:
            material.setdefault("pbrMetallicRoughness", {})[key] = value


def _variant(document, name):
    registry = document.get("extensions", {}).get("KHR_materials_variants", {})
    matches = [i for i, v in enumerate(registry.get("variants", [])) if v["name"] == name]
    if len(matches) != 1:
        raise ValueError(f"Expected one material variant named {name!r}")
    count = 0
    for mesh in document.get("meshes", []):
        for primitive in mesh["primitives"]:
            ext = primitive.get("extensions", {}).get("KHR_materials_variants", {})
            for mapping in ext.get("mappings", []):
                if matches[0] in mapping["variants"]:
                    if not 0 <= mapping["material"] < len(document.get("materials", [])):
                        raise ValueError("Variant refers to an absent material")
                    primitive["material"] = mapping["material"]
                    count += 1
    if not count:
        raise ValueError("No primitive bindings for the requested variant")
    return count


def derive(filepath, output, *, expected_sha256, materials=None, variant=None, dense_sparse=False):
    """Produce a sibling file, keeping every URI, index, extension and binary chunk in place."""
    source, target = Path(filepath).absolute(), Path(output).absolute()
    if source.parent != target.parent or source.suffix.lower() != target.suffix.lower():
        raise ValueError("Output must use the same directory and format to preserve relative URIs")
    if not materials and variant is None and not dense_sparse:
        raise ValueError("Specify a material change, variant or sparse expansion")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        shutil.copyfile(source, staged)
        if export._sha256_file(staged) != expected_sha256:
            raise ValueError("Source changed; inspect again before deriving")
        with open_asset(staged) as asset:
            asset.directory = source.parent.resolve()
            document = asset.doc
            expanded = expand_sparse(asset) if dense_sparse else []
        bindings = _variant(document, variant) if variant is not None else 0
        for change in materials or ():
            _material_change(document, change)
        if target.suffix.lower() == ".glb":
            export._replace_glb_json(str(staged), document)
        else:
            staged.write_text(json.dumps(document, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if _read(staged) != document:
            raise ValueError("Written document differs from the requested revision")
        os.link(staged, target)  # Atomic, exclusive publication, including against other writers.
    return {"filepath": str(target), "sha256": export._sha256_file(target),
            "expanded_accessors": expanded,
            "unlit_fallbacks": [c["index"] for c in materials or () if "style_path" in c],
            "variant_bindings": bindings, "materials_changed": [c["index"] for c in materials or ()]}

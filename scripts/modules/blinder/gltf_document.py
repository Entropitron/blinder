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
from .gltf_animation import append_clip, target_path
from .gltf_data import expand_sparse, item, local_resource, open_asset
from .gltf_instances import EXTENSION as INSTANCING, append_instances
from .gltf_extensions import (
    UNDERSTOOD as _KNOWN_EXTENSIONS, apply_extension, apply_interactivity, apply_splats, extension_report,
    migrate_legacy_xmp,
)
from .gltf_materials import EXTENSION as TEXTURE_TRANSFORM, FACTORS, apply_factors, apply_texture_transforms
from .gltf_optics import EXTENSION as PUNCTUAL, apply_camera, apply_light, punctual_lights
from .scene_ir_schema import validate_instance


def _external_resources(document):
    return sorted({entry["uri"] for kind in ("buffers", "images") for entry in document.get(kind, [])
                   if "uri" in entry and not entry["uri"].startswith("data:")})


def _hash_resources(document, directory):
    return {uri: export._sha256_file(local_resource(directory, uri)) for uri in _external_resources(document)}


_NODE_FLAGS = {
    "KHR_node_visibility": "visible",
    "KHR_node_selectability": "selectable",
    "KHR_node_hoverability": "hoverable",
}
_XMP = "KHR_xmp_json_ld"
_XMP_COLLECTIONS = {"scene": "scenes", "node": "nodes", "material": "materials", "mesh": "meshes"}
NODE_EXTENSIONS = {
    "type": "object", "additionalProperties": False,
    "description": "Merge optional node interactivity flags. Each extension is listed in extensionsUsed "
                   "and left out of extensionsRequired. Unknown keys are rejected.",
    "properties": {
        ext: {"type": "object", "additionalProperties": False, "required": [field],
              "properties": {field: {"type": "boolean"}}}
        for ext, field in _NODE_FLAGS.items()
    },
}
XMP = {
    "type": "object", "additionalProperties": False, "required": ["context", "properties"],
    "description": "Append one KHR_xmp_json_ld packet and point asset (the default), scene, node, material "
                   "or mesh at it. context maps a prefix to a URI. properties are JSON values and must not "
                   "include @context. Existing packets stay.",
    "properties": {
        "context": {"type": "object", "minProperties": 1,
                    "additionalProperties": {"type": "string", "minLength": 1}},
        "properties": {"type": "object", "minProperties": 1},
        "target": {"type": "string", "enum": ["asset", "scene", "node", "material", "mesh"]},
        "target_index": {"type": "integer", "minimum": 0},
    },
}


def _opaque(document):
    # This is the edit policy, not a claim that the scene importer or a player supports these.
    understood = {"KHR_animation_pointer", "KHR_materials_variants", "KHR_materials_unlit", PUNCTUAL,
                  INSTANCING, TEXTURE_TRANSFORM, _XMP, *_NODE_FLAGS, *FACTORS, *_KNOWN_EXTENSIONS}
    return sorted((set(document.get("extensionsUsed", [])) | set(document.get("extensionsRequired", [])))
                  - understood)


def _animated_paths(document):
    for clip in document.get("animations", []):
        for channel in clip["channels"]:
            path = target_path(channel["target"])
            if path:
                yield path


def _read(source):
    with open_asset(source) as asset:
        return asset.doc


def inspect(filepath, *, section=None, start=0, limit=16, resources=False, audit=False,
            max_normal_tangent_dot=1e-4):
    """Inventory document structure, including opaque extensions; no scene import.

    ``audit=True`` also reads binary geometry and attaches ``gltf_audit``. Existing
    keys are unchanged when ``audit`` is false.
    """
    if not isinstance(audit, bool):
        raise TypeError("audit must be a boolean")
    document = _read(Path(filepath))
    kinds = ("scenes", "nodes", "meshes", "skins", "materials", "animations", "cameras",
             "textures", "images", "samplers", "accessors", "buffers", "bufferViews")
    counts = {kind: len(document.get(kind, [])) for kind in kinds}
    counts["lights"] = len(punctual_lights(document))
    report = {
        "sha256": export._sha256_file(filepath),
        "scene": document.get("scene"),
        "counts": counts,
        "extensions_used": document.get("extensionsUsed", []),
        "extensions_required": document.get("extensionsRequired", []),
        "opaque_to_editor": _opaque(document),
        "animated_paths": sorted(set(_animated_paths(document))),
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
        "extension_report": extension_report(document),
    }
    if resources:
        report["resource_sha256"] = _hash_resources(document, Path(filepath).parent.resolve())
    if section is not None:
        if section not in {*kinds, "lights"} or not 0 <= start <= report["counts"][section] or not 1 <= limit <= 128:
            raise ValueError("Invalid glTF table or page")
        entries = punctual_lights(document) if section == "lights" else document.get(section, [])
        end = min(start + limit, len(entries))
        rows = []
        for entry in entries[start:end]:
            if section in ("buffers", "images") and entry.get("uri", "").startswith("data:"):
                entry = {**entry, "uri": "data:…"}
            rows.append(entry)
        report["page"] = {"section": section, "start": start, "next": end if end < len(entries) else None,
                          "entries": rows}
    if audit:
        from .gltf_audit import audit_gltf

        report["gltf_audit"] = audit_gltf(filepath, max_normal_tangent_dot=max_normal_tangent_dot)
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
        if key in ("index", "extensions", "texture_transforms"):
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


def _variants(document, selected, additions):
    """Check the registry and each primitive before selecting or appending bindings."""
    key = "KHR_materials_variants"
    extensions = document.get("extensions", {})
    if not isinstance(extensions, dict):
        raise ValueError("Expected a glTF extensions object")
    registry = extensions.get(key, {"variants": []})
    table = registry.get("variants") if isinstance(registry, dict) else None
    if not isinstance(table, list) or (key in extensions and not table):
        raise ValueError("Invalid material variant registry")
    names = set()
    for entry in table:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name or name in names:
            raise ValueError(f"Invalid or duplicate material variant {name!r}")
        names.add(name)
    if selected is not None and selected not in names:
        raise ValueError(f"Expected one material variant named {selected!r}")
    count = 0
    for mesh in document.get("meshes", []):
        for primitive in mesh["primitives"]:
            ext = primitive.get("extensions", {})
            if key not in ext:
                continue
            block = ext[key]
            mappings = block.get("mappings") if isinstance(block, dict) else None
            if not isinstance(mappings, list) or not mappings:
                raise ValueError("Invalid material variant mappings")
            seen = set()
            for mapping in mappings:
                indices = mapping.get("variants") if isinstance(mapping, dict) else None
                if not isinstance(indices, list) or not indices:
                    raise ValueError("Invalid material variant mapping")
                item(document, "materials", mapping.get("material"))
                for index in indices:
                    if type(index) is not int or not 0 <= index < len(table):
                        raise ValueError("Invalid material variant index")
                    if index in seen:
                        raise ValueError("Ambiguous material variant for one primitive")
                    seen.add(index)
                    if table[index]["name"] == selected:
                        primitive["material"] = mapping["material"]
                        count += 1
    if selected is not None:
        if not count:
            raise ValueError("No primitive bindings for the requested variant")
        return count

    # The document is a private staged copy. Never rewrite old mapping
    # objects: their extras and extensions can carry runtime semantics.
    document.setdefault("extensions", {})[key] = registry
    used = document.setdefault("extensionsUsed", [])
    if not isinstance(used, list):
        raise ValueError("Expected an extensionsUsed array")
    if key not in used:
        used.append(key)
    for spec in additions:
        name = spec["name"]
        if name in names:
            raise ValueError(f"Duplicate material variant {name!r}")
        names.add(name)
        table.append({"name": name})
        slots = set()
        for binding in spec["bindings"]:
            slot = binding["mesh"], binding["primitive"]
            if slot in slots:
                raise ValueError(f"Duplicate binding for mesh {slot[0]} primitive {slot[1]}")
            slots.add(slot)
            mesh = item(document, "meshes", slot[0])
            primitive = item(mesh, "primitives", slot[1])
            item(document, "materials", binding["material"])
            block = primitive.setdefault("extensions", {}).setdefault(key, {"mappings": []})
            block["mappings"].append({"material": binding["material"], "variants": [len(table) - 1]})
            count += 1
    return count


def _pointer_forms(path):
    """JSON pointer plus Blender's one-token spot angle spelling, spot.innerConeAngle."""
    forms = [path]
    for name in ("innerConeAngle", "outerConeAngle"):
        slash, dotted = f"/spot/{name}", f"/spot.{name}"
        if path.endswith(slash):
            forms.append(path[:-len(slash)] + dotted)
        elif path.endswith(dotted):
            forms.append(path[:-len(dotted)] + slash)
    return forms


def _json_value(value):
    if value is None or isinstance(value, str) or type(value) is bool:
        return True
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _json_value(item) for key, item in value.items())
    return False


def _used(document, extension):
    used = document.setdefault("extensionsUsed", [])
    if not isinstance(used, list):
        raise ValueError("Expected an extensionsUsed array")
    if extension not in used:
        used.append(extension)


def _extension_object(owner, label):
    extensions = owner.setdefault("extensions", {})
    if not isinstance(extensions, dict):
        raise ValueError(f"Expected a {label} extensions object")
    return extensions


def _apply_node_extensions(document, index, node, updates):
    validate_instance(updates, NODE_EXTENSIONS)
    if not updates:
        raise ValueError("Supply at least one node extension")
    extensions = _extension_object(node, "node")
    paths = []
    for ext, properties in updates.items():
        if not properties:
            raise ValueError(f"Supply at least one {ext} field")
        _used(document, ext)
        block = extensions.get(ext)
        if block is None:
            block = extensions[ext] = {}
        elif not isinstance(block, dict):
            raise ValueError(f"Expected a {ext} object")
        for field, value in properties.items():
            if type(value) is not bool:
                raise ValueError(f"{ext}.{field} must be a boolean")
            block[field] = value
            paths.append(f"/nodes/{index}/extensions/{ext}/{field}")
    return paths


def _apply_xmp(document, spec):
    validate_instance(spec, XMP)
    context, properties = spec["context"], spec["properties"]
    if not context or any(not isinstance(key, str) or not key or not isinstance(value, str) or not value
                          for key, value in context.items()):
        raise ValueError("XMP context must map prefixes to non-empty URIs")
    if not properties or "@context" in properties or not _json_value(properties):
        raise ValueError("XMP properties must be a non-empty JSON object without @context")
    target = spec.get("target", "asset")
    if target == "asset":
        if "target_index" in spec:
            raise ValueError("Asset XMP does not take target_index")
        host = document.get("asset")
        if not isinstance(host, dict):
            raise ValueError("Expected a glTF asset object")
        pointer = f"/asset/extensions/{_XMP}/packet"
    else:
        if "target_index" not in spec:
            raise ValueError(f"XMP target {target} requires target_index")
        collection = _XMP_COLLECTIONS[target]
        host = item(document, collection, spec["target_index"])
        pointer = f"/{collection}/{spec['target_index']}/extensions/{_XMP}/packet"
    extensions = document.setdefault("extensions", {})
    if not isinstance(extensions, dict):
        raise ValueError("Expected a glTF extensions object")
    block = extensions.get(_XMP)
    if block is None:
        block = extensions[_XMP] = {"packets": []}
    packets = block.get("packets") if isinstance(block, dict) else None
    if not isinstance(packets, list):
        raise ValueError("Invalid KHR_xmp_json_ld packets")
    packet_index = len(packets)
    packets.append({"@context": context, **properties})
    _used(document, _XMP)
    current = _extension_object(host, "XMP target").get(_XMP)
    if current is None:
        current = host["extensions"][_XMP] = {}
    elif not isinstance(current, dict):
        raise ValueError("Expected a KHR_xmp_json_ld object")
    current["packet"] = packet_index
    return [f"/extensions/{_XMP}/packets/{packet_index}", pointer]


def _edit_properties(document, nodes, materials, cameras=(), lights=(), xmp=None, extension_edits=(),
                     splats=None, interactivity=None, migrate_xmp=False):
    animated = set(_animated_paths(document))
    paths = set()

    def record(path):
        if path in paths:
            raise ValueError(f"Duplicate edit to {path}")
        for form in _pointer_forms(path):
            if any(p == form or p.startswith(form + "/") or form.startswith(p + "/") for p in animated):
                raise ValueError(f"Animation controls {path}; edit the clip instead")
        paths.add(path)

    for kind, changes in (("nodes", nodes), ("materials", materials)):
        for change in changes:
            index = change["index"]
            obj = item(document, kind, index)
            if len(change) == 1:
                raise ValueError(f"Missing changes to {kind}[{index}]")
            for key, value in change.items():
                if key == "index":
                    continue
                if kind == "materials" and key == "extensions":
                    for field in apply_factors(document, index, value):
                        record(field)
                    continue
                if kind == "nodes" and key == "extensions":
                    for field in _apply_node_extensions(document, index, obj, value):
                        record(field)
                    continue
                if kind == "materials" and key == "texture_transforms":
                    for field in apply_texture_transforms(document, index, value):
                        record(field)
                    continue
                path = f"/{kind}/{index}/"
                if kind == "materials" and key not in ("doubleSided", "emissiveFactor"):
                    path += "pbrMetallicRoughness/"
                path += {"style_path": "baseColorFactor", "instances": f"extensions/{INSTANCING}"}.get(key, key)
                record(path)
                if kind == "nodes":
                    if key == "instances":
                        append_instances(document, index, value)
                        continue
                    if "matrix" in obj:
                        raise ValueError("Cannot set TRS on a matrix node")
                    if not all(math.isfinite(v) for v in value):
                        raise ValueError("Expected finite transform components")
                    if key == "rotation" and abs(math.hypot(*value) - 1) > 1e-6:
                        raise ValueError("Expected a unit quaternion [x, y, z, w]")
                    obj[key] = value
            if kind == "materials":
                _material_change(document, change)
    for change in cameras:
        apply_camera(document, change, record)
    for change in lights:
        apply_light(document, change, record)
    if xmp:
        for field in _apply_xmp(document, xmp):
            record(field)
    for edit in extension_edits or ():
        for field in apply_extension(document, edit):
            record(field)
    if splats:
        for field in apply_splats(document, splats):
            record(field)
    if interactivity:
        for field in apply_interactivity(document, interactivity):
            record(field)
    if migrate_xmp:
        for field in migrate_legacy_xmp(document):
            record(field)
    return sorted(paths)


def derive(filepath, output, *, expected_sha256, materials=None, variant=None, dense_sparse=False,
           nodes=None, strict=False, expected_resources=None, add_animation=None, cameras=None, lights=None,
           variants=None, xmp=None, extension_edits=None, splats=None, interactivity=None, migrate_xmp=False):
    """Produce a sibling file, keeping every URI, index, extension, variant entry and binary chunk in place."""
    source, target = Path(filepath).absolute(), Path(output).absolute()
    if source.parent != target.parent or source.suffix.lower() != target.suffix.lower():
        raise ValueError("Output must use the same directory and format to preserve relative URIs")
    if variants and variant is not None:
        raise ValueError("Conflicting variant selection and authoring")
    if not any((nodes, materials, cameras, lights, dense_sparse, add_animation, variants, xmp, extension_edits,
                splats, interactivity, migrate_xmp)) and variant is None:
        raise ValueError("Specify a transform, material change, variant, sparse expansion, animation, camera, light, "
                         "extension, or metadata edit")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        shutil.copyfile(source, staged)
        if export._sha256_file(staged) != expected_sha256:
            raise ValueError("Source changed; inspect again before deriving")
        with open_asset(staged) as asset:
            asset.directory = source.parent.resolve()
            document = asset.doc
            opaque = _opaque(document)
            if strict and opaque:
                raise ValueError(f"Opaque extensions in strict edit: {opaque}")
            if strict and expected_resources is None and _external_resources(document):
                raise ValueError("Inspect with resources=true and pass expected_resources for strict edits")
            if expected_resources is not None and expected_resources != _hash_resources(document, asset.directory):
                raise ValueError("Source dependencies changed; inspect again before deriving")
            expanded = expand_sparse(asset) if dense_sparse else []
        bindings = _variants(document, variant, variants) if variants or variant is not None else 0
        paths = _edit_properties(document, nodes or (), materials or (), cameras or (), lights or (), xmp,
                                 extension_edits, splats, interactivity, migrate_xmp)
        clip = append_clip(document, add_animation) if add_animation else None
        if target.suffix.lower() == ".glb":
            export._replace_glb_json(str(staged), document)
        else:
            staged.write_text(json.dumps(document, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if _read(staged) != document:
            raise ValueError("Written document differs from the requested revision")
        if expected_resources is not None and expected_resources != _hash_resources(document, source.parent.resolve()):
            raise ValueError("Source dependencies changed during derivation")
        os.link(staged, target)  # Atomic, exclusive publication, including against other writers.
    return {"filepath": str(target), "sha256": export._sha256_file(target),
            "edited_properties": paths, "opaque_to_editor": opaque,
            "added_animation": clip,
            "expanded_accessors": expanded,
            "unlit_fallbacks": [c["index"] for c in materials or () if "style_path" in c],
            "variant_bindings": bindings, "authored_variants": [v["name"] for v in variants or ()],
            "materials_changed": [c["index"] for c in materials or ()],
            "cameras_changed": [c["index"] for c in cameras or ()],
            "lights_changed": [c["index"] for c in lights or ()]}

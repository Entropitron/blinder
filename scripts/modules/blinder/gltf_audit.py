# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Binary glTF geometry audit. Reads accessors directly; it does not import a scene."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .gltf_data import item, open_asset, triangle_chunks


_CORE_TEXTURES = (
    ("pbrMetallicRoughness.baseColorTexture", ("pbrMetallicRoughness", "baseColorTexture")),
    ("pbrMetallicRoughness.metallicRoughnessTexture", ("pbrMetallicRoughness", "metallicRoughnessTexture")),
    ("normalTexture", ("normalTexture",)),
    ("occlusionTexture", ("occlusionTexture",)),
    ("emissiveTexture", ("emissiveTexture",)),
)
_TRANSFORM = "KHR_texture_transform"


class GlTFAuditError(RuntimeError):
    """Raised when a strict post-export audit rejects a written glTF file."""

    def __init__(self, report):
        self.report = report
        summary = report.get("summary") or {}
        super().__init__(
            "glTF geometry audit failed: "
            f"max |N·T|={summary.get('max_normal_tangent_dot')} "
            f"misoriented={summary.get('misoriented_triangles')} "
            f"zero_tangents={summary.get('zero_tangents')}"
        )


def _positive(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def _json_float(value):
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _dig(mapping, path):
    current = mapping
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _texture_slots(material):
    slots = []
    if not isinstance(material, dict):
        return slots
    for label, path in _CORE_TEXTURES:
        info = _dig(material, path)
        if isinstance(info, dict) and isinstance(info.get("index"), int) and not isinstance(info.get("index"), bool):
            slots.append((label, info))
    extensions = material.get("extensions")
    if isinstance(extensions, dict):
        for name, payload in extensions.items():
            if not isinstance(payload, dict):
                continue
            for key, info in payload.items():
                if isinstance(info, dict) and isinstance(info.get("index"), int) and not isinstance(info.get("index"), bool):
                    slots.append((f"extensions.{name}.{key}", info))
    return slots


def _texcoord_and_transform(info):
    extensions = info.get("extensions") if isinstance(info.get("extensions"), dict) else {}
    transform = extensions.get(_TRANSFORM)
    if not isinstance(transform, dict):
        transform = None
    source = transform if transform is not None and "texCoord" in transform else info
    texcoord = source.get("texCoord", 0)
    if isinstance(texcoord, bool) or not isinstance(texcoord, int) or texcoord < 0:
        texcoord = None
    reported = None
    if transform is not None:
        reported = {}
        for key in ("offset", "rotation", "scale", "texCoord"):
            if key not in transform:
                continue
            value = transform[key]
            if isinstance(value, bool):
                reported[key] = value
            elif isinstance(value, (int, float)):
                reported[key] = _json_float(value)
            elif isinstance(value, list):
                reported[key] = [_json_float(item) if isinstance(item, (int, float)) and not isinstance(item, bool) else None for item in value]
            else:
                reported[key] = None
    return texcoord, reported


def _has_normal_map(material):
    info = material.get("normalTexture") if isinstance(material, dict) else None
    return isinstance(info, dict) and isinstance(info.get("index"), int) and not isinstance(info.get("index"), bool)


def _active_meshes(doc):
    scenes = doc.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return None, [], ["Document has no scenes"]
    scene_index = doc.get("scene", 0)
    if isinstance(scene_index, bool) or not isinstance(scene_index, int) or not 0 <= scene_index < len(scenes):
        scene_index = 0
    scene = scenes[scene_index]
    if not isinstance(scene, dict):
        return scene_index, [], ["Active scene is not an object"]
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), list) else []
    roots = scene.get("nodes") if isinstance(scene.get("nodes"), list) else []
    queue = [index for index in roots if isinstance(index, int) and not isinstance(index, bool)]
    seen = set()
    meshes = []
    notes = []
    head = 0
    while head < len(queue):
        index = queue[head]
        head += 1
        if index in seen:
            continue
        if not 0 <= index < len(nodes) or not isinstance(nodes[index], dict):
            notes.append(f"Skipped node {index}")
            continue
        seen.add(index)
        node = nodes[index]
        mesh = node.get("mesh")
        if isinstance(mesh, int) and not isinstance(mesh, bool):
            meshes.append(mesh)
        children = node.get("children") if isinstance(node.get("children"), list) else []
        queue.extend(child for child in children if isinstance(child, int) and not isinstance(child, bool))
    unique = []
    used = set()
    for mesh in meshes:
        if mesh not in used:
            used.add(mesh)
            unique.append(mesh)
    return scene_index, unique, notes


def _read_all(accessor):
    step = 65536
    parts = []
    for start in range(0, accessor.count, step):
        parts.append(np.asarray(accessor.read(start, min(step, accessor.count - start), allow_nonfinite=True)))
    if not parts:
        return np.zeros((0, accessor.width), dtype=np.float64)
    return np.concatenate(parts, axis=0).astype(np.float64, copy=False)


def _bounded(entries, limit):
    if len(entries) <= limit:
        return entries, False
    return entries[:limit], True


def _vector_stats(values, *, width, mesh, primitive, limit, unit=True):
    """Finiteness, zeros, and unit-length error for a VEC3 or the xyz of a VEC4."""
    columns = values[:, :width]
    finite_row = np.isfinite(columns).all(axis=1)
    length = np.linalg.norm(np.where(finite_row[:, None], columns, 0.0), axis=1)
    zero = finite_row & (length < 1e-8)
    nonfinite = np.flatnonzero(~finite_row)
    zeros = np.flatnonzero(zero)
    unit_error = np.zeros(len(columns), dtype=np.float64)
    measurable = finite_row & ~zero
    unit_error[measurable] = np.abs(length[measurable] - 1.0)
    max_unit = float(unit_error[measurable].max()) if np.any(measurable) else 0.0
    return {
        "count": int(len(columns)),
        "nonfinite": int(nonfinite.size),
        "zero": int(zeros.size),
        "max_unit_error": _json_float(max_unit) if unit else 0.0,
        "nonfinite_vertices": [int(index) for index in nonfinite[:limit]],
        "zero_vertices": [int(index) for index in zeros[:limit]],
        "unit_error": unit_error,
        "finite": finite_row,
        "length": length,
    }


def _shell(faces):
    """Closed manifold test: every directed edge has exactly one opposite mate."""
    if len(faces) == 0:
        return False, False, 0.0
    counts = {}
    for triangle in faces:
        a, b, c = (int(triangle[0]), int(triangle[1]), int(triangle[2]))
        if a == b or b == c or c == a:
            continue
        for edge in ((a, b), (b, c), (c, a)):
            counts[edge] = counts.get(edge, 0) + 1
    if not counts:
        return False, False, 0.0
    closed = True
    for (a, b), count in counts.items():
        if count != 1 or counts.get((b, a), 0) != 1:
            closed = False
            break
    return closed, closed, None


def _audit_primitive(asset, doc, mesh_index, primitive_index, primitive, material, limits):
    mesh = item(doc, "meshes", mesh_index)
    record = {
        "mesh": mesh_index,
        "mesh_name": mesh.get("name") if isinstance(mesh.get("name"), str) else None,
        "primitive": primitive_index,
        "material": primitive.get("material") if isinstance(primitive.get("material"), int) else None,
        "mode": primitive.get("mode", 4) if isinstance(primitive.get("mode", 4), int) else None,
        "skipped": None,
        "vertices": None,
    }
    attributes = primitive.get("attributes")
    if not isinstance(attributes, dict) or "POSITION" not in attributes:
        record["skipped"] = "Primitive has no POSITION accessor"
        return record, [_finding("warning", "skipped_primitive", mesh_index, primitive_index, record["skipped"])]
    try:
        positions = asset.accessor(attributes["POSITION"], primitive)
        if positions.kind != "VEC3":
            raise ValueError(f"Expected VEC3 POSITION, got {positions.kind}")
        points = _read_all(positions)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        record["skipped"] = str(exc)
        return record, [_finding("warning", "skipped_primitive", mesh_index, primitive_index, record["skipped"])]

    record["vertices"] = int(positions.count)
    findings = []
    limit = limits["max_offenders"]
    dot_limit = limits["max_normal_tangent_dot"]
    unit_limit = limits["max_unit_error"]

    normals = None
    normal_stats = None
    if "NORMAL" in attributes:
        try:
            normal_accessor = asset.accessor(attributes["NORMAL"], primitive)
            if normal_accessor.kind != "VEC3" or normal_accessor.count != positions.count:
                raise ValueError("NORMAL accessor does not match POSITION")
            normals = _read_all(normal_accessor)
            normal_stats = _vector_stats(normals, width=3, mesh=mesh_index, primitive=primitive_index, limit=limit)
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            findings.append(_finding("error", "normal_decode", mesh_index, primitive_index, str(exc)))
    else:
        findings.append(_finding("warning", "missing_normals", mesh_index, primitive_index, "Primitive has no NORMAL accessor"))

    if normal_stats is not None:
        record["normals"] = _public_vector(normal_stats, mesh_index, primitive_index, limit, unit_limit, "normal")
        if normal_stats["nonfinite"]:
            findings.append(_finding("error", "nonfinite_normal", mesh_index, primitive_index,
                                     f"{normal_stats['nonfinite']} non-finite normals", count=normal_stats["nonfinite"]))
        if normal_stats["zero"]:
            findings.append(_finding("error", "zero_normal", mesh_index, primitive_index,
                                     f"{normal_stats['zero']} zero-length normals", count=normal_stats["zero"]))
        finite_nonzero = normal_stats["finite"] & (normal_stats["length"] >= 1e-8)
        outliers = int(np.count_nonzero(finite_nonzero & (normal_stats["unit_error"] > unit_limit)))
        record["normals"]["unit_outliers"] = outliers
        if outliers:
            findings.append(_finding("error", "normal_unit_error", mesh_index, primitive_index,
                                     f"{outliers} normals exceed unit length tolerance", count=outliers,
                                     max_unit_error=record["normals"]["max_unit_error"]))

    tangents = None
    tangent_stats = None
    required = bool(limits["require_tangents_for_normal_map"] and _has_normal_map(material))
    record["tangents_required"] = required
    if "TANGENT" not in attributes:
        record["tangents"] = {"present": False, "required": required}
        if required:
            findings.append(_finding("error", "missing_tangent", mesh_index, primitive_index,
                                     "Material has a normalTexture and the primitive has no TANGENT"))
        elif _has_normal_map(material):
            findings.append(_finding("warning", "missing_tangent", mesh_index, primitive_index,
                                     "Material has a normalTexture and the primitive has no TANGENT"))
    else:
        try:
            tangent_accessor = asset.accessor(attributes["TANGENT"], primitive)
            if tangent_accessor.kind != "VEC4" or tangent_accessor.count != positions.count:
                raise ValueError("TANGENT accessor does not match POSITION")
            tangents = _read_all(tangent_accessor)
            tangent_stats = _vector_stats(tangents, width=3, mesh=mesh_index, primitive=primitive_index, limit=limit)
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            findings.append(_finding("error", "tangent_decode", mesh_index, primitive_index, str(exc)))
            record["tangents"] = {"present": True, "required": required, "skipped": str(exc)}

    if tangent_stats is not None:
        handed = tangents[:, 3]
        valid_hand = np.isfinite(handed) & (np.abs(np.abs(handed) - 1.0) <= 1e-3)
        invalid = np.flatnonzero(~valid_hand)
        dots = np.zeros(len(tangents), dtype=np.float64)
        comparable = np.zeros(len(tangents), dtype=bool)
        if normals is not None and normal_stats is not None:
            # Zero tangents are reported separately; a zero dot is not an orthogonality miss.
            comparable = normal_stats["finite"] & tangent_stats["finite"] & (tangent_stats["length"] >= 1e-8)
            dots[comparable] = np.abs(np.einsum(
                "ij,ij->i", normals[comparable, :3], tangents[comparable, :3],
            ))
        outlier_index = np.flatnonzero(comparable & (dots > dot_limit))
        order = outlier_index[np.argsort(-dots[outlier_index])] if len(outlier_index) else outlier_index
        offenders, truncated = _bounded([
            {"mesh": mesh_index, "primitive": primitive_index, "vertex": int(index), "dot": _json_float(dots[index])}
            for index in order
        ], limit)
        max_dot = _json_float(dots[comparable].max()) if np.any(comparable) else 0.0
        record["tangents"] = {
            "present": True,
            "required": required,
            "count": tangent_stats["count"],
            "nonfinite": tangent_stats["nonfinite"],
            "zero": tangent_stats["zero"],
            "invalid_handedness": int(invalid.size),
            "max_unit_error": tangent_stats["max_unit_error"],
            "unit_outliers": int(np.count_nonzero(
                tangent_stats["finite"] & (tangent_stats["length"] >= 1e-8) & (tangent_stats["unit_error"] > unit_limit)
            )),
            "max_normal_tangent_dot": max_dot,
            "orthogonal_outliers": int(outlier_index.size),
            "offenders": offenders,
            "offenders_truncated": truncated,
            "handedness_vertices": [int(index) for index in invalid[:limit]],
            "zero_vertices": tangent_stats["zero_vertices"],
            "nonfinite_vertices": tangent_stats["nonfinite_vertices"],
        }
        if tangent_stats["nonfinite"]:
            findings.append(_finding("error", "nonfinite_tangent", mesh_index, primitive_index,
                                     f"{tangent_stats['nonfinite']} non-finite tangents", count=tangent_stats["nonfinite"]))
        if tangent_stats["zero"]:
            findings.append(_finding("error", "zero_tangent", mesh_index, primitive_index,
                                     f"{tangent_stats['zero']} zero-length tangents", count=tangent_stats["zero"]))
        if invalid.size:
            findings.append(_finding("error", "invalid_handedness", mesh_index, primitive_index,
                                     f"{int(invalid.size)} tangent w components are not -1 or +1", count=int(invalid.size)))
        if record["tangents"]["unit_outliers"]:
            findings.append(_finding("error", "tangent_unit_error", mesh_index, primitive_index,
                                     f"{record['tangents']['unit_outliers']} tangents exceed unit length tolerance",
                                     count=record["tangents"]["unit_outliers"]))
        if outlier_index.size:
            findings.append(_finding("error", "normal_tangent_dot", mesh_index, primitive_index,
                                     f"{int(outlier_index.size)} tangents exceed |N·T| {dot_limit}",
                                     count=int(outlier_index.size), max_dot=max_dot))

    record["triangles"] = _audit_triangles(
        asset, primitive, points, normals, mesh_index, primitive_index, findings, limit,
    )
    record["texcoords"] = _audit_texcoords(
        asset, primitive, attributes, material, positions.count, mesh_index, primitive_index, findings, limit,
    )
    return record, findings


def _public_vector(stats, mesh, primitive, limit, unit_limit, kind):
    error = stats["unit_error"]
    offenders = []
    for index in np.flatnonzero(~stats["finite"]):
        offenders.append({"mesh": mesh, "primitive": primitive, "vertex": int(index), "issue": "nonfinite"})
    for index in np.flatnonzero(stats["finite"] & (stats["length"] < 1e-8)):
        offenders.append({"mesh": mesh, "primitive": primitive, "vertex": int(index), "issue": "zero", "length": 0.0})
    unit_order = np.argsort(-error)
    for index in unit_order:
        if not stats["finite"][index] or stats["length"][index] < 1e-8:
            continue
        if error[index] <= unit_limit:
            continue
        offenders.append({
            "mesh": mesh, "primitive": primitive, "vertex": int(index),
            "length": _json_float(stats["length"][index]),
            "unit_error": _json_float(error[index]),
        })
    truncated = len(offenders) > limit
    return {
        "present": True,
        "count": stats["count"],
        "nonfinite": stats["nonfinite"],
        "zero": stats["zero"],
        "max_unit_error": stats["max_unit_error"],
        "offenders": offenders[:limit],
        "offenders_truncated": truncated,
        "kind": kind,
    }


def _audit_triangles(asset, primitive, points, normals, mesh, primitive_index, findings, limit):
    mode = primitive.get("mode", 4)
    report = {
        "count": 0,
        "degenerate": 0,
        "misoriented": 0,
        "misoriented_indices": [],
        "misoriented_truncated": False,
        "closed_shell": None,
        "signed_volume": None,
        "volume_consistent": None,
        "winding": "skipped" if mode != 4 else "triangles",
    }
    if mode != 4:
        report["reason"] = f"Primitive mode {mode} is not TRIANGLES"
        return report
    if normals is None:
        report["winding"] = "skipped"
        report["reason"] = "No NORMAL accessor"
        return report
    try:
        batches = list(triangle_chunks(asset, primitive, len(points)))
        faces = np.concatenate(batches) if batches else np.zeros((0, 3), dtype=np.int64)
    except ValueError as exc:
        report["winding"] = "skipped"
        report["reason"] = str(exc)
        findings.append(_finding("warning", "skipped_winding", mesh, primitive_index, str(exc)))
        return report
    if len(faces) == 0:
        return report
    faces = faces.astype(np.int64, copy=False)
    report["count"] = int(len(faces))
    repeated = (faces[:, 0] == faces[:, 1]) | (faces[:, 1] == faces[:, 2]) | (faces[:, 2] == faces[:, 0])
    corners = points[faces]
    a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
    geometric = np.cross(b - a, c - a)
    geometric_length = np.linalg.norm(geometric, axis=1)
    area_degenerate = ~np.isfinite(geometric_length) | (geometric_length < 1e-12)
    degenerate = repeated | area_degenerate
    report["degenerate"] = int(np.count_nonzero(degenerate))
    if report["degenerate"]:
        findings.append(_finding("warning", "degenerate_triangle", mesh, primitive_index,
                                 f"{report['degenerate']} degenerate triangles", count=report["degenerate"]))

    normal_corners = normals[faces]
    corner_finite = np.isfinite(normal_corners).all(axis=(1, 2))
    average = normal_corners.sum(axis=1)
    average_length = np.linalg.norm(average, axis=1)
    usable = (~degenerate) & corner_finite & np.isfinite(average_length) & (average_length >= 1e-8) & (geometric_length >= 1e-12)
    dots = np.ones(len(faces), dtype=np.float64)
    if np.any(usable):
        geo = geometric[usable] / geometric_length[usable, None]
        direction = average[usable] / average_length[usable, None]
        dots[usable] = np.einsum("ij,ij->i", geo, direction)
    # Any negative dot is counted. Smooth shading on a concave face can tilt the
    # averaged vertex normal a few degrees past the face plane (Suzanne does this
    # on two triangles, dot about -0.16) without inverting the winding. A flipped
    # triangle opposes its vertex normals by about -1, so only that decisive
    # opposition is an error.
    opposing = usable & (dots < 0.0)
    inverted = usable & (dots <= -0.5)
    mild = opposing & ~inverted
    indices = np.flatnonzero(opposing)
    inverted_indices = np.flatnonzero(inverted)
    stored, truncated = _bounded([int(index) for index in indices], limit)
    stored_inverted, _inverted_truncated = _bounded([int(index) for index in inverted_indices], limit)
    report["misoriented"] = int(indices.size)
    report["inverted"] = int(inverted_indices.size)
    report["misoriented_indices"] = stored
    report["inverted_indices"] = stored_inverted
    report["misoriented_truncated"] = truncated
    report["misoriented_vertices"] = [
        {"mesh": mesh, "primitive": primitive_index, "triangle": int(index),
         "vertices": [int(v) for v in faces[index]], "dot": _json_float(dots[index])}
        for index in indices[:limit]
    ]
    if inverted_indices.size:
        findings.append(_finding("error", "misoriented_triangle", mesh, primitive_index,
                                 f"{int(inverted_indices.size)} triangles oppose their vertex normals",
                                 count=int(inverted_indices.size), triangles=stored_inverted))
    if mild.any():
        findings.append(_finding("warning", "smooth_normal_opposition", mesh, primitive_index,
                                 f"{int(np.count_nonzero(mild))} triangles have smoothed normals across the face plane",
                                 count=int(np.count_nonzero(mild))))

    volume = float(np.nansum(np.einsum("ij,ij->i", a, np.cross(b, c))) / 6.0)
    report["signed_volume"] = _json_float(volume)
    kept = faces[~repeated]
    closed, _, _unused = _shell(kept)
    report["closed_shell"] = bool(closed)
    if closed:
        # A positive signed volume agrees with outward, right-handed winding.
        report["volume_consistent"] = bool(math.isfinite(volume) and volume > 1e-12)
        if not report["volume_consistent"]:
            findings.append(_finding("warning", "shell_volume", mesh, primitive_index,
                                     "Closed shell signed volume is not outward-positive"))
    return report


def _audit_texcoords(asset, primitive, attributes, material, vertex_count, mesh, primitive_index, findings, limit):
    bindings = []
    missing = []
    nonfinite = 0
    offenders = []
    transforms = []
    for slot, info in _texture_slots(material):
        texcoord, transform = _texcoord_and_transform(info)
        attribute = None if texcoord is None else f"TEXCOORD_{texcoord}"
        present = attribute in attributes if attribute else False
        finite = None
        if transform is not None:
            transforms.append({"slot": slot, "texCoord": texcoord, **{key: transform[key] for key in transform}})
        binding = {"slot": slot, "texCoord": texcoord, "attribute": attribute, "present": present, "transform": transform}
        if texcoord is None:
            missing.append(slot)
            findings.append(_finding("error", "invalid_texcoord", mesh, primitive_index,
                                     f"{slot} has an invalid texCoord"))
        elif not present:
            missing.append(attribute)
            findings.append(_finding("error", "missing_texcoord", mesh, primitive_index,
                                     f"{slot} uses {attribute}, which is missing on the primitive", attribute=attribute))
        else:
            try:
                accessor = asset.accessor(attributes[attribute], primitive)
                if accessor.kind != "VEC2" or accessor.count != vertex_count:
                    raise ValueError(f"{attribute} does not match POSITION")
                values = _read_all(accessor)
                bad = np.flatnonzero(~np.isfinite(values).all(axis=1))
                finite = int(bad.size) == 0
                nonfinite += int(bad.size)
                for index in bad[:limit]:
                    offenders.append({"mesh": mesh, "primitive": primitive_index, "vertex": int(index), "attribute": attribute})
                if bad.size:
                    findings.append(_finding("error", "nonfinite_texcoord", mesh, primitive_index,
                                             f"{int(bad.size)} non-finite {attribute} values",
                                             count=int(bad.size), attribute=attribute))
            except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
                finite = False
                findings.append(_finding("error", "texcoord_decode", mesh, primitive_index, f"{attribute}: {exc}", attribute=attribute))
        binding["finite"] = finite
        bindings.append(binding)
    return {
        "bindings": bindings,
        "missing": missing,
        "nonfinite": nonfinite,
        "offenders": offenders[:limit],
        "texture_transforms": transforms,
    }


def _finding(severity, code, mesh, primitive, message, **extra):
    finding = {"severity": severity, "code": code, "mesh": mesh, "primitive": primitive, "message": message}
    for key, value in extra.items():
        finding[key] = value
    return finding


def _summary(records, findings, scene_index):
    def total(key, bucket):
        return sum(int((record.get(bucket) or {}).get(key) or 0) for record in records if not record.get("skipped"))

    dots = [
        (record.get("tangents") or {}).get("max_normal_tangent_dot")
        for record in records
        if isinstance((record.get("tangents") or {}).get("max_normal_tangent_dot"), (int, float))
    ]
    unit_normals = [
        (record.get("normals") or {}).get("max_unit_error")
        for record in records
        if isinstance((record.get("normals") or {}).get("max_unit_error"), (int, float))
    ]
    unit_tangents = [
        (record.get("tangents") or {}).get("max_unit_error")
        for record in records
        if isinstance((record.get("tangents") or {}).get("max_unit_error"), (int, float))
    ]
    return {
        "scene": scene_index,
        "meshes": len({record["mesh"] for record in records}),
        "primitives": len(records),
        "decoded": sum(record.get("skipped") is None for record in records),
        "skipped": sum(record.get("skipped") is not None for record in records),
        "max_normal_unit_error": max(unit_normals) if unit_normals else 0.0,
        "max_tangent_unit_error": max(unit_tangents) if unit_tangents else 0.0,
        "max_normal_tangent_dot": max(dots) if dots else 0.0,
        "orthogonal_outliers": total("orthogonal_outliers", "tangents"),
        "zero_normals": total("zero", "normals"),
        "zero_tangents": total("zero", "tangents"),
        "nonfinite_normals": total("nonfinite", "normals"),
        "nonfinite_tangents": total("nonfinite", "tangents"),
        "invalid_handedness": total("invalid_handedness", "tangents"),
        "missing_tangents": sum(1 for finding in findings if finding["code"] == "missing_tangent"),
        "misoriented_triangles": total("misoriented", "triangles"),
        "inverted_triangles": total("inverted", "triangles"),
        "degenerate_triangles": total("degenerate", "triangles"),
        "missing_texcoords": sum(1 for finding in findings if finding["code"] in {"missing_texcoord", "invalid_texcoord"}),
        "nonfinite_texcoords": total("nonfinite", "texcoords"),
        "closed_shells": sum(1 for record in records if (record.get("triangles") or {}).get("closed_shell") is True),
        "inconsistent_shells": sum(
            1 for record in records
            if (record.get("triangles") or {}).get("closed_shell") is True
            and (record.get("triangles") or {}).get("volume_consistent") is False
        ),
        "texture_transforms": [
            {"mesh": record["mesh"], "primitive": record["primitive"], "material": record.get("material"),
             "transforms": (record.get("texcoords") or {}).get("texture_transforms") or []}
            for record in records
            if (record.get("texcoords") or {}).get("texture_transforms")
        ],
    }


def audit_gltf(
    filepath,
    *,
    max_normal_tangent_dot=1e-4,
    max_unit_error=1e-3,
    require_tangents_for_normal_map=True,
    max_offenders=32,
    scene=None,
):
    """Audit active-scene mesh primitives in a ``.glb`` or ``.gltf`` file.

    Draco and meshopt streams are decoded with the existing readers. A primitive
    whose geometry cannot be decoded is reported in ``primitives`` with
    ``skipped`` set, and does not abort the rest of the file.
    """
    if not isinstance(require_tangents_for_normal_map, bool):
        raise TypeError("require_tangents_for_normal_map must be a boolean")
    if isinstance(max_offenders, bool) or not isinstance(max_offenders, int) or not 1 <= max_offenders <= 256:
        raise ValueError("max_offenders must be an integer from 1 to 256")
    limits = {
        "max_normal_tangent_dot": _positive("max_normal_tangent_dot", max_normal_tangent_dot),
        "max_unit_error": _positive("max_unit_error", max_unit_error),
        "require_tangents_for_normal_map": require_tangents_for_normal_map,
        "max_offenders": max_offenders,
    }
    path = Path(filepath)
    findings = []
    records = []
    with open_asset(path) as asset:
        doc = asset.doc
        scene_index, meshes, notes = _active_meshes(doc)
        if scene is not None:
            scenes = doc.get("scenes") if isinstance(doc.get("scenes"), list) else []
            if isinstance(scene, bool) or not isinstance(scene, int) or not 0 <= scene < len(scenes):
                raise ValueError(f"scene {scene} is outside the file")
            scene_index, meshes, notes = _active_meshes({**doc, "scene": scene})
        for note in notes:
            findings.append({"severity": "warning", "code": "scene_graph", "mesh": None, "primitive": None, "message": note})
        mesh_table = doc.get("meshes") if isinstance(doc.get("meshes"), list) else []
        materials = doc.get("materials") if isinstance(doc.get("materials"), list) else []
        for mesh_index in meshes:
            if not 0 <= mesh_index < len(mesh_table) or not isinstance(mesh_table[mesh_index], dict):
                findings.append(_finding("warning", "skipped_primitive", mesh_index, None, "Missing mesh"))
                records.append({"mesh": mesh_index, "primitive": None, "skipped": "Missing mesh", "vertices": None})
                continue
            primitives = mesh_table[mesh_index].get("primitives")
            if not isinstance(primitives, list):
                findings.append(_finding("warning", "skipped_primitive", mesh_index, None, "Mesh has no primitives array"))
                records.append({"mesh": mesh_index, "primitive": None, "skipped": "Mesh has no primitives array", "vertices": None})
                continue
            for primitive_index, primitive in enumerate(primitives):
                if not isinstance(primitive, dict):
                    findings.append(_finding("warning", "skipped_primitive", mesh_index, primitive_index, "Primitive is not an object"))
                    records.append({"mesh": mesh_index, "primitive": primitive_index, "skipped": "Primitive is not an object", "vertices": None})
                    continue
                material = None
                material_index = primitive.get("material")
                if isinstance(material_index, int) and not isinstance(material_index, bool) and 0 <= material_index < len(materials):
                    material = materials[material_index]
                try:
                    record, primitive_findings = _audit_primitive(
                        asset, doc, mesh_index, primitive_index, primitive, material, limits,
                    )
                except (ValueError, RuntimeError, OSError, KeyError, TypeError, IndexError) as exc:
                    record = {
                        "mesh": mesh_index, "primitive": primitive_index, "skipped": str(exc), "vertices": None,
                    }
                    primitive_findings = [_finding("warning", "skipped_primitive", mesh_index, primitive_index, str(exc))]
                records.append(record)
                findings.extend(primitive_findings)
    summary = _summary(records, findings, scene_index)
    errors = [finding for finding in findings if finding["severity"] == "error"]
    return {
        "ok": not errors,
        "summary": summary,
        "limits": limits,
        "findings": findings,
        "primitives": records,
    }

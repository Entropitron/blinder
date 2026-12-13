# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake one trusted point cell into a world-space GLB without importing a scene."""

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile

import numpy as np

from . import export, realtime, world
from .gltf_data import item, open_asset
from .gltf_instances import EXTENSION as INSTANCING


_TRIANGLE_BUDGET = 1_000_000
_READ_BUDGET = 1_000_000
_BANNED = {
    "KHR_draco_mesh_compression",
    "KHR_materials_unlit",
    "KHR_materials_pbrSpecularGlossiness",
    "KHR_materials_variants",
}
_LIMITATIONS = (
    "World-space triangles for one static point cell. Opaque untextured "
    "metallic-roughness only. Draws merge when every factor except base color "
    "matches; that color is then COLOR_0. Normals use the inverse transpose of "
    "the node and placement matrix, and a negative determinant flips winding. "
    "Unused texture coordinates are not copied. No lighting, occlusion, "
    "collision, or frustum culling. Ranges are triangle indices for placement picking."
)


def _rows(accessor, *, raw=False):
    if accessor.count > _READ_BUDGET:
        raise ValueError("Accessor exceeds the HLOD read budget")
    step = 65536
    parts = [accessor.read(start, min(step, accessor.count - start), raw=raw)
             for start in range(0, accessor.count, step)]
    return parts[0] if len(parts) == 1 else np.vstack(parts)


def _normal_matrix(linear):
    det = float(np.linalg.det(linear))
    if not math.isfinite(det) or abs(det) < 1e-12:
        raise ValueError("Degenerate transform")
    return np.linalg.inv(linear).T, det < 0


def _apply(matrix, positions, normals):
    linear = matrix[:3, :3]
    normal_matrix, flip = _normal_matrix(linear)
    points = positions @ linear.T + matrix[:3, 3]
    transformed = normals @ normal_matrix.T
    lengths = np.linalg.norm(transformed, axis=2)
    if not np.isfinite(points).all() or not np.isfinite(transformed).all() or np.any(lengths < 1e-12):
        raise ValueError("Degenerate transformed triangle")
    transformed /= lengths[..., None]
    if flip:
        points = points[:, [0, 2, 1]]
        transformed = transformed[:, [0, 2, 1]]
    return points, transformed, flip


def _color(accessor):
    if accessor.kind not in {"VEC3", "VEC4"}:
        raise ValueError("COLOR_0 must be a vector")
    if accessor.component != 5126 and not accessor.normalized:
        raise ValueError("COLOR_0 must be float or normalized")
    values = np.asarray(_rows(accessor), dtype=np.float64)
    if accessor.kind == "VEC3":
        values = np.column_stack([values, np.ones(len(values))])
    return values


def _triangles(asset, primitive, count):
    if "indices" not in primitive:
        if count % 3:
            raise ValueError("Triangle list length is not a multiple of 3")
        return np.arange(count, dtype=np.uint32).reshape(-1, 3)
    accessor = asset.accessor(primitive["indices"], primitive)
    if accessor.kind != "SCALAR" or accessor.normalized or accessor.component not in {5121, 5123, 5125}:
        raise ValueError("Triangle indices must be unsigned scalars")
    values = _rows(accessor, raw=True).ravel().astype(np.uint32)
    if len(values) % 3 or (len(values) and int(values.max()) >= count):
        raise ValueError("Triangle indices are incomplete or out of range")
    return values.reshape(-1, 3)


def _factor(value, default, width):
    if value is None:
        value = default
    if width == 1:
        if not world._finite_number(value):
            raise ValueError("Non-finite material factor")
        return float(value)
    if not world._vec(value, width):
        raise ValueError("Invalid material factor")
    return tuple(float(item) for item in value)


def _material(doc, index):
    materials = doc.get("materials") or []
    if index is None:
        material = {}
    else:
        if not isinstance(index, int) or not 0 <= index < len(materials) or not isinstance(materials[index], dict):
            raise ValueError(f"Missing material {index}")
        material = materials[index]
    if material.get("extensions"):
        raise ValueError("Unsupported material extension")
    allowed = {"name", "extras", "pbrMetallicRoughness", "emissiveFactor", "alphaMode", "alphaCutoff", "doubleSided"}
    unknown = set(material) - allowed
    if unknown:
        raise ValueError(f"Unsupported material property: {sorted(unknown)[0]}")
    pbr = material.get("pbrMetallicRoughness") or {}
    if not isinstance(pbr, dict):
        raise ValueError("Unreadable metallic-roughness block")
    unknown = set(pbr) - {"baseColorFactor", "metallicFactor", "roughnessFactor"}
    if unknown:
        raise ValueError(f"Unsupported PBR property: {sorted(unknown)[0]}")
    if material.get("alphaMode", "OPAQUE") != "OPAQUE":
        raise ValueError("Only opaque materials can be baked")
    double = material.get("doubleSided", False)
    if type(double) is not bool:
        raise ValueError("doubleSided must be a boolean")
    base = _factor(pbr.get("baseColorFactor"), (1.0, 1.0, 1.0, 1.0), 4)
    group = (
        ("doubleSided", double),
        ("emissiveFactor", _factor(material.get("emissiveFactor"), (0.0, 0.0, 0.0), 3)),
        ("metallicFactor", _factor(pbr.get("metallicFactor"), 1.0, 1)),
        ("roughnessFactor", _factor(pbr.get("roughnessFactor"), 1.0, 1)),
    )
    return group, np.asarray(base, dtype=np.float64)


def _primitive(asset, primitive, matrix):
    if not isinstance(primitive, dict):
        raise ValueError("Unreadable primitive")
    if primitive.get("mode", 4) != 4:
        raise ValueError("Only triangle lists can be baked into an HLOD")
    if primitive.get("targets") or primitive.get("extensions"):
        raise ValueError("Morphs and primitive extensions cannot be baked")
    attributes = primitive.get("attributes") or {}
    if not isinstance(attributes, dict) or "POSITION" not in attributes or "NORMAL" not in attributes:
        raise ValueError("HLOD triangles need positions and normals")
    extra = [name for name in attributes if name not in {"POSITION", "NORMAL", "COLOR_0", "TANGENT"}
             and not name.startswith("TEXCOORD_")]
    if extra:
        raise ValueError(f"Unsupported attribute: {sorted(extra)[0]}")
    skipped_uv = any(name.startswith("TEXCOORD_") for name in attributes)
    skipped_tangent = "TANGENT" in attributes
    positions = asset.accessor(attributes["POSITION"])
    normals = asset.accessor(attributes["NORMAL"])
    if (positions.kind != "VEC3" or positions.component != 5126 or normals.kind != "VEC3"
            or normals.component != 5126 or normals.count != positions.count):
        raise ValueError("Positions and normals must be matching float VEC3 arrays")
    points = np.asarray(_rows(positions), dtype=np.float64)
    norms = np.asarray(_rows(normals), dtype=np.float64)
    colors = np.ones((len(points), 4), dtype=np.float64)
    if "COLOR_0" in attributes:
        painted = _color(asset.accessor(attributes["COLOR_0"]))
        if len(painted) != len(points):
            raise ValueError("COLOR_0 does not cover every position")
        colors = painted
    indices = _triangles(asset, primitive, len(points))
    if not len(indices):
        return None, skipped_uv, skipped_tangent
    points, norms, flip = _apply(matrix, points[indices], norms[indices])
    corners = colors[indices]
    if flip:
        corners = corners[:, [0, 2, 1]]
    group, base = _material(asset.doc, primitive.get("material"))
    return {
        "group": group, "positions": points, "normals": norms, "colors": corners * base,
    }, skipped_uv, skipped_tangent


def _prototype(path):
    with open_asset(path, external=False) as asset:
        doc = asset.doc
        blocker = world._document_blocker(doc)
        if blocker:
            raise ValueError(f"Unsupported static mesh ({blocker})")
        used = doc.get("extensionsUsed") or []
        if not isinstance(used, list):
            raise ValueError("Unreadable extensions")
        banned = sorted(set(used) & _BANNED)
        if banned:
            raise ValueError(f"Unsupported glTF extension: {banned[0]}")
        nodes = doc.get("nodes") or []
        meshes = doc.get("meshes") or []
        if not isinstance(nodes, list) or not isinstance(meshes, list):
            raise ValueError("Unreadable scene")
        parts = []
        skipped_uv = False
        skipped_tangent = False
        stack = set()

        def walk(index, parent):
            nonlocal skipped_uv, skipped_tangent
            if not isinstance(index, int) or not 0 <= index < len(nodes) or index in stack:
                raise ValueError("Unreadable node graph")
            node = nodes[index]
            if not isinstance(node, dict):
                raise ValueError("Unreadable node")
            if "skin" in node or INSTANCING in (node.get("extensions") or {}):
                raise ValueError("Skinned or instanced nodes cannot be baked")
            try:
                matrix = parent @ world._node_matrix(node)
            except world._Unknown as exc:
                raise ValueError(f"Unreadable node transform ({exc.reason})") from exc
            if "mesh" in node:
                mesh = item(doc, "meshes", node["mesh"]) if isinstance(node["mesh"], int) else None
                primitives = mesh.get("primitives") if isinstance(mesh, dict) else None
                if mesh is None or not isinstance(primitives, list) or mesh.get("weights"):
                    raise ValueError("Unreadable or morphing mesh")
                for primitive in primitives:
                    baked, uv, tangent = _primitive(asset, primitive, matrix)
                    skipped_uv = skipped_uv or uv
                    skipped_tangent = skipped_tangent or tangent
                    if baked is not None:
                        parts.append(baked)
            children = node.get("children") or []
            if not isinstance(children, list):
                raise ValueError("Unreadable node children")
            stack.add(index)
            for child in children:
                walk(child, matrix)
            stack.remove(index)

        try:
            roots = world._scene_roots(doc)
        except world._Unknown as exc:
            raise ValueError(f"Unreadable scene ({exc.reason})") from exc
        for root in roots:
            walk(root, np.eye(4))
        if not parts:
            raise ValueError("Prototype has no triangles")
        return parts, skipped_uv, skipped_tangent


def _placement(item):
    scale = item.get("scale", 1)
    yaw = item.get("yaw_degrees", 0)
    position = item.get("position")
    if not world._finite_number(scale) or scale <= 0 or not world._finite_number(yaw) or not world._point3(position):
        raise ValueError(f"Invalid placement on {item.get('id')}")
    angle = math.radians(float(yaw))
    cosine, sine, factor = math.cos(angle), math.sin(angle), float(scale)
    matrix = np.eye(4)
    matrix[0, 0], matrix[0, 2] = cosine * factor, sine * factor
    matrix[1, 1] = factor
    matrix[2, 0], matrix[2, 2] = -sine * factor, cosine * factor
    matrix[:3, 3] = position
    return matrix


def _cell(root, manifest, key):
    if not isinstance(key, str) or len(key) != 64 or set(key) - set("0123456789abcdef"):
        raise ValueError("Expected a cell content key")
    entry = next((item for item in manifest["cells"] if item.get("key") == key), None)
    if entry is None:
        raise ValueError(f"Unknown cell {key}")
    published = world._published_bounds(root, entry, include_payload=True)
    if published is None:
        raise ValueError(f"Stale cell {key}; rebuild before building an HLOD")
    if published["resident"]:
        raise ValueError(f"Unbounded cell {key} has no static HLOD")
    payload = published["payload"]
    if payload.get("usd_layout") != "points":
        raise ValueError(f"Cell {key} is not a static point cell")
    prototypes = payload.get("prototypes")
    instances = payload.get("instances")
    if not isinstance(prototypes, dict) or not isinstance(instances, list) or not instances:
        raise ValueError("Unreadable point cell")
    for prototype in prototypes.values():
        if not isinstance(prototype, dict) or prototype.get("collision_boxes"):
            raise ValueError("Point-cell HLOD does not include collision proxies")
    return entry, prototypes, instances


def _pack(draws):
    blob = bytearray()
    views, accessors, primitives = [], [], []
    vertices = 0

    def view(data, target):
        blob.extend(b"\0" * (-len(blob) % 4))
        spec = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target}
        views.append(spec)
        blob.extend(data)
        return len(views) - 1

    def accessor(values, kind, component, target, *, bounds=False):
        data = np.ascontiguousarray(values)
        spec = {"bufferView": view(data.tobytes(), target), "componentType": component, "type": kind,
                "count": int(data.shape[0])}
        if bounds:
            spec["min"] = data.min(axis=0).astype(float).tolist()
            spec["max"] = data.max(axis=0).astype(float).tolist()
        accessors.append(spec)
        return len(accessors) - 1

    for positions, normals, colors, _material in draws:
        # Share only identical final vertices. The inverse map retains the
        # triangle order used for picking, including across placement ranges.
        streams = (positions, normals) if colors is None else (positions, normals, colors)
        rows = np.concatenate(streams, axis=1, dtype="<f4")
        if not np.isfinite(rows).all():
            raise ValueError("Non-finite HLOD attribute at float32 precision")
        unique, indices = np.unique(rows, axis=0, return_inverse=True)
        vertices += len(unique)
        attributes = {
            "POSITION": accessor(unique[:, :3], "VEC3", 5126, 34962, bounds=True),
            "NORMAL": accessor(unique[:, 3:6], "VEC3", 5126, 34962),
        }
        if colors is not None:
            attributes["COLOR_0"] = accessor(unique[:, 6:], "VEC4", 5126, 34962)
        # glTF reserves the largest representable index for primitive restart.
        dtype, component = ("<u2", 5123) if len(unique) <= 65535 else ("<u4", 5125)
        index = accessor(indices.reshape(-1).astype(dtype), "SCALAR", component, 34963)
        primitives.append({"attributes": attributes, "indices": index, "material": len(primitives)})
    materials = []
    for group, base in (draw[3] for draw in draws):
        factors = dict(group)
        material = {"pbrMetallicRoughness": {
            "baseColorFactor": [float(v) for v in base],
            "metallicFactor": factors["metallicFactor"],
            "roughnessFactor": factors["roughnessFactor"],
        }, "emissiveFactor": list(factors["emissiveFactor"]), "alphaMode": "OPAQUE", "doubleSided": factors["doubleSided"]}
        materials.append(material)
    doc = {
        "asset": {"version": "2.0", "generator": "blinder.world_hlod"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "HLOD", "mesh": 0}],
        "meshes": [{"name": "HLOD", "primitives": primitives}],
        "materials": materials, "accessors": accessors, "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    # Material index was assigned before materials existed; primitives and materials share order.
    text = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    text += b" " * (-len(text) % 4)
    blob.extend(b"\0" * (-len(blob) % 4))
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body, vertices


def _measure(path):
    report = realtime.analyze(path)
    if report["errors"] or report["geometry"]["draws"] is None or report["geometry"]["triangles"] is None:
        raise ValueError(f"Cannot measure {Path(path).name}")
    resident = report["textures"]["resident_bytes"]
    if resident not in (0, None) and resident:
        raise ValueError(f"Textured mesh cannot be baked: {Path(path).name}")
    if resident is None:
        raise ValueError(f"Unknown texture residency: {Path(path).name}")
    return report["geometry"]["draws"], report["geometry"]["triangles"], resident


def build(world_dir, key, output_dir):
    """Write ``hlod.glb`` and ``hlod.json`` for one bounded static point cell.

    The output directory must be new. A failure leaves it uncreated.
    """
    root, manifest = world._load_manifest(world_dir)
    entry, prototypes, instances = _cell(root, manifest, key)
    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("Choose a new output directory")
    loaded, skipped_uv, skipped_tangent = {}, False, False
    source_draws = source_tris = 0
    seen = {}
    for name, prototype in prototypes.items():
        filename = prototype.get("glb")
        if not isinstance(filename, str) or not filename.endswith(".glb"):
            raise ValueError(f"Invalid prototype GLB: {name}")
        path = root / filename
        digest = export._sha256_file(path) if path.is_file() else None
        if digest != filename[:-4]:
            raise ValueError(f"Missing or stale world GLB: {filename}")
        parts, uv, tangent = _prototype(path)
        draws, triangles, _resident = _measure(path)
        if sum(len(part["positions"]) for part in parts) != triangles or len(parts) != draws:
            raise ValueError(f"Prototype {name} changed while measuring")
        loaded[name] = parts
        seen[name] = digest
        skipped_uv = skipped_uv or uv
        skipped_tangent = skipped_tangent or tangent
    total = 0
    placed = []
    for instance in instances:
        name = instance.get("prototype")
        ident = instance.get("id")
        if name not in loaded or not isinstance(ident, str) or not ident:
            raise ValueError("Point cell instance is missing a prototype or id")
        matrix = _placement(instance)
        for part in loaded[name]:
            positions, normals, _flip = _apply(matrix, part["positions"], part["normals"])
            colors = part["colors"]
            if _flip:
                colors = colors[:, [0, 2, 1]]
            total += len(positions)
            if total > _TRIANGLE_BUDGET:
                raise ValueError("Cell exceeds the HLOD triangle budget")
            placed.append({
                "id": ident, "prototype": name, "group": part["group"],
                "positions": positions, "normals": normals, "colors": colors,
            })
        source_draws += len(loaded[name])
        source_tris += sum(len(part["positions"]) for part in loaded[name])
    if total != source_tris:
        raise ValueError("Triangle count changed during placement")
    grouped = defaultdict(list)
    for part in placed:
        grouped[part["group"]].append(part)
    draws = []
    ranges = defaultdict(list)
    for index, group in enumerate(sorted(grouped, key=str)):
        chunks = grouped[group]
        positions, normals, colors, cursor = [], [], [], 0
        by_id = defaultdict(list)
        order = []
        for part in chunks:
            if part["id"] not in by_id:
                order.append(part["id"])
            by_id[part["id"]].append(part)
        for ident in order:
            block = by_id[ident]
            count = sum(len(part["positions"]) for part in block)
            ranges[ident].append({"draw": index, "start": cursor, "count": count})
            cursor += count
            positions.extend(part["positions"].reshape(-1, 3) for part in block)
            normals.extend(part["normals"].reshape(-1, 3) for part in block)
            colors.extend(part["colors"].reshape(-1, 4) for part in block)
        painted = np.vstack(colors)
        base = painted[0]
        vertex_colors = None if np.all(painted == base) else painted
        material_color = [1.0, 1.0, 1.0, 1.0] if vertex_colors is not None else [float(v) for v in base]
        draws.append((np.vstack(positions), np.vstack(normals), vertex_colors, (group, material_color)))
    payload, vertices = _pack(draws)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".hlod-") as tmp:
        folder = Path(tmp)
        glb = folder / "hlod.glb"
        glb.write_bytes(payload)
        output_draws, output_tris, resident = _measure(glb)
        if output_draws != len(draws) or output_tris != source_tris or resident != 0:
            raise ValueError("Baked GLB does not match its triangle budget")
        body = {
            "version": 1, "cell": key, "usd_sha256": entry["usd_sha256"],
            "prototypes": {name: seen[name] for name in sorted(seen)},
            "output_sha256": hashlib.sha256(payload).hexdigest(),
            "placements": [{
                "id": instance["id"], "prototype": instance["prototype"],
                "triangles": ranges[instance["id"]],
            } for instance in instances],
            "counts": {"placements": len(instances), "triangles": source_tris, "draws": len(draws),
                       "vertices": vertices},
            "comparison": {
                "source": {"draws": source_draws, "triangles": source_tris, "resident_bytes": 0},
                "output": {"draws": output_draws, "triangles": output_tris, "resident_bytes": resident},
            },
            "limitations": _LIMITATIONS
            + ("" if skipped_uv else " This cell had no texture coordinates.")
            + (" Source tangents were omitted; this bake has no normal map." if skipped_tangent else ""),
        }
        body["signature"] = hashlib.sha256(world._canonical(
            {item: body[item] for item in body if item != "signature"})).hexdigest()
        manifest = world._canonical(body)
        (folder / "hlod.json").write_bytes(manifest)
        if export._sha256_file(glb) != body["output_sha256"]:
            raise ValueError("HLOD bytes changed while writing")
        folder.rename(destination)
    # Pin the file as written, without requiring another runtime to reproduce
    # Python's JSON encoding of floats when validating the internal signature.
    return {**body, "manifest_sha256": hashlib.sha256(manifest).hexdigest()}

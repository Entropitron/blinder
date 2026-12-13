# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a payload-based USD stage and matching runtime cells from paired assets.

Static prototypes use the union of GLB positions and composed USD bounds. Each instance
box is the image of that AABB's eight corners under uniform scale, yaw about
+Y, then translation, matching the cell's USD xform ops. The corner transform
is conservative once a placement rotates the box. Cells store the union, so a
mesh can extend into neighbouring cells. Animated, skinned, and otherwise
unmeasurable prototypes stay resident instead of publishing a box that would
cull them.
"""

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import shutil
import tempfile

import numpy as np

from . import export, gltf_document, gltf_instances
from .gltf_data import open_asset


class _Unknown(Exception):
    def __init__(self, reason):
        self.reason = reason


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _stage(path, name):
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/" + name).GetPrim())
    return stage


def _usd_bounds(stage):
    """Do not cull a larger USD representation using only the GLB's geometry."""
    from pxr import Usd, UsdGeom

    root = stage.GetDefaultPrim()
    for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if prim.GetTypeName() in {"SkelRoot", "Skeleton", "SkelAnimation", "BlendShape"}:
            return None
        if any(attr.ValueMightBeTimeVarying() for attr in prim.GetAttributes()):
            return None
    purposes = [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide]
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), purposes, False, True)
    box = cache.ComputeWorldBound(root).ComputeAlignedRange()
    if box.IsEmpty() or not all(math.isfinite(v) for v in (*box.GetMin(), *box.GetMax())):
        return None
    return list(box.GetMin()), list(box.GetMax())


def _collision_boxes(boxes):
    seen = set()
    for box in boxes:
        if not box["id"] or box["id"] in seen:
            raise ValueError("Collision box IDs must be nonempty and unique per prototype")
        seen.add(box["id"])
        if not _point3(box["center"]) or not _point3(box["size"]) or min(box["size"]) <= 0:
            raise ValueError("Expected a finite collision box center and positive dimensions")
    return sorted(boxes, key=lambda box: box["id"])


def _assets(root, prototypes):
    from pxr import Usd, UsdGeom

    assets = {}
    usd_bounds = {}
    for name, pair in prototypes.items():
        asset = {}
        if pair.get("collision_boxes"):
            asset["collision_boxes"] = _collision_boxes(pair["collision_boxes"])
        for ext in ("glb", "usdz"):
            path = Path(pair[ext])
            if path.suffix.lower() != "." + ext:
                raise ValueError(f"Expected a .{ext} file for {name}")
            digest = export._sha256_file(path)
            dest = root / f"{digest}.{ext}"
            if not dest.exists():
                shutil.copyfile(path, dest)
                if export._sha256_file(dest) != digest:
                    raise ValueError(f"Asset changed while copying: {name}")
            asset[ext] = dest.name
        doc = gltf_document._read(root / asset["glb"])
        for key in ("images", "buffers"):
            if any("uri" in entry and not entry["uri"].startswith("data:") for entry in doc.get(key, [])):
                raise ValueError(f"{name}: external {key} are not portable in a world package")
        stage = Usd.Stage.Open(str(root / asset["usdz"]))
        if (not stage.GetDefaultPrim() or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y
                or UsdGeom.GetStageMetersPerUnit(stage) != 1):
            raise ValueError(f"{name}: USDZ needs a default prim and Y-up metre coordinates")
        assets[name] = asset
        if asset["usdz"] not in usd_bounds:
            usd_bounds[asset["usdz"]] = _usd_bounds(stage)
    return assets, usd_bounds


def _write_cell(path, entries, assets):
    from pxr import Gf, UsdGeom

    stage = _stage(path, "Cell")
    for item in entries:
        # Instance ID stays independent of array order and USD identifier restrictions.
        name = "i_" + item["id"].encode().hex()
        placement = UsdGeom.Xform.Define(stage, "/Cell/" + name)
        placement.GetPrim().SetCustomDataByKey("blinder:id", item["id"])
        placement.AddTranslateOp().Set(Gf.Vec3d(*item["position"]))
        boxes = assets[item["prototype"]].get("collision_boxes", ())
        if boxes:
            placement.AddRotateYOp(UsdGeom.XformOp.PrecisionDouble).Set(item.get("yaw_degrees", 0))
            placement.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(item.get("scale", 1)))
        else:
            placement.AddRotateYOp().Set(item.get("yaw_degrees", 0))
            placement.AddScaleOp().Set(Gf.Vec3f(item.get("scale", 1)))
        child = stage.OverridePrim(placement.GetPath().AppendChild("Asset"))
        child.GetReferences().AddReference("./" + assets[item["prototype"]]["usdz"])
        child.SetInstanceable(True)
        if not child.IsInstance():
            raise ValueError(f"Could not instantiate {item['id']}")
        for box in boxes:
            token = "box_" + box["id"].encode().hex()
            shape = UsdGeom.Cube.Define(stage, placement.GetPath().AppendChild(token))
            shape.CreateSizeAttr(1.)
            shape.CreatePurposeAttr(UsdGeom.Tokens.guide)
            shape.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
            shape.AddTranslateOp().Set(Gf.Vec3d(*box["center"]))
            shape.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*box["size"]))
            collider = shape.GetPrim()
            collider.SetCustomDataByKey("blinder:collider", box["id"])
            # Minimal builds can author the API schema even without pxr.UsdPhysics.
            if not collider.AddAppliedSchema("PhysicsCollisionAPI"):
                raise ValueError(f"Could not apply collision to {collider.GetPath()}")
    stage.GetRootLayer().Save()


def _point_id(name):
    # Independent of placement order, prototype selection and cell partition.
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big") >> 1


def _write_points(path, entries, assets):
    from pxr import Gf, Sdf, Usd, UsdGeom

    stage = _stage(path, "Cell")
    points = UsdGeom.PointInstancer.Define(stage, "/Cell/Copies")
    UsdGeom.Scope.Define(stage, "/Cell/Copies/Prototypes")
    relationship = points.CreatePrototypesRel()
    indices = {}
    for i, name in enumerate(sorted(assets)):
        prim = stage.OverridePrim(f"/Cell/Copies/Prototypes/p_{i}")
        prim.GetReferences().AddReference("./" + assets[name]["usdz"])
        prim.SetCustomDataByKey("blinder:prototype", name)
        relationship.AddTarget(prim.GetPath())
        indices[name] = i
    points.CreateProtoIndicesAttr().Set([indices[e["prototype"]] for e in entries])
    points.CreatePositionsAttr().Set([Gf.Vec3f(*e["position"]) for e in entries])
    points.CreateScalesAttr().Set([Gf.Vec3f(e.get("scale", 1)) for e in entries])
    angles = (math.radians(e.get("yaw_degrees", 0)) / 2 for e in entries)
    points.CreateOrientationsfAttr().Set([Gf.Quatf(math.cos(a), 0, math.sin(a), 0) for a in angles])
    points.CreateIdsAttr().Set([_point_id(e["id"]) for e in entries])
    bindings = UsdGeom.PrimvarsAPI(points).CreatePrimvar(
        "blinder:id", Sdf.ValueTypeNames.StringArray, UsdGeom.Tokens.vertex)
    bindings.Set([e["id"] for e in entries])
    collection = Usd.CollectionAPI.Apply(stage.GetDefaultPrim(), "placements")
    collection.CreateExpansionRuleAttr().Set(Usd.Tokens.explicitOnly)
    collection.CreateIncludesRel().AddTarget(points.GetPath())
    if stage.GetCompositionErrors():
        raise ValueError("Could not compose USD point prototypes")
    stage.GetRootLayer().Save()


def _pad_point_bounds(bounds, entries):
    # Positions, rotations and scales in PointInstancer use float32, not the JSON doubles.
    epsilon = 32 * float(np.finfo(np.float32).eps)
    for row, item in zip(bounds["instances"], entries):
        margin = epsilon * max(1, *map(abs, (*row["min"], *row["max"], *item["position"])))
        row["min"] = [v - margin for v in row["min"]]
        row["max"] = [v + margin for v in row["max"]]
    for side, reduce in (("min", min), ("max", max)):
        bounds[side] = [reduce(row[side][axis] for row in bounds["instances"]) for axis in range(3)]


def _reuse(previous, path, key):
    if previous is None:
        return False
    entry = previous["index"].get(key)
    if not entry:
        return False
    source = previous["root"] / path.name
    if not source.is_file() or export._sha256_file(source) != entry["usd_sha256"]:
        return False
    shutil.copyfile(source, path)
    return True


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _point3(value):
    return isinstance(value, (list, tuple)) and len(value) == 3 and all(_finite_number(item) for item in value)


def _rotation(quaternion):
    x, y, z, w = (float(part) for part in quaternion)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy), 0.0),
        (2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx), 0.0),
        (2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy), 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _vec(value, size):
    return (
        isinstance(value, (list, tuple)) and len(value) == size
        and all(_finite_number(item) for item in value)
    )


def _node_matrix(node):
    if "matrix" in node:
        values = node["matrix"]
        if not _vec(values, 16):
            raise _Unknown("unreadable")
        # glTF matrices are column-major.
        return np.asarray(values, dtype=np.float64).reshape(4, 4).T
    translation = node.get("translation", (0.0, 0.0, 0.0))
    rotation = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    scale = node.get("scale", (1.0, 1.0, 1.0))
    if not (_vec(translation, 3) and _vec(rotation, 4) and _vec(scale, 3)):
        raise _Unknown("unreadable")
    matrix = np.array(_rotation(rotation))
    matrix[:3, :3] *= scale
    matrix[:3, 3] = translation
    return matrix


def _document_blocker(document):
    required = document.get("extensionsRequired", [])
    used = document.get("extensionsUsed", [])
    if not isinstance(required, list) or not isinstance(used, list):
        return "unreadable"
    # A loader may choose a different, uncompressed fallback for an optional codec.
    for codec in ("EXT_meshopt_compression", "KHR_meshopt_compression", "KHR_draco_mesh_compression"):
        if codec in used and codec not in required:
            return "compression"
    animations = document.get("animations") or []
    if not isinstance(animations, list):
        return "unreadable"
    if animations:
        return "animation"
    skins = document.get("skins") or []
    if not isinstance(skins, list):
        return "unreadable"
    if skins:
        return "skin"
    return None


def _scene_roots(document):
    scenes = document.get("scenes") or []
    index = document.get("scene", 0)
    if not isinstance(scenes, list) or not isinstance(index, int) or not 0 <= index < len(scenes):
        raise _Unknown("unreadable")
    scene = scenes[index]
    if not isinstance(scene, dict):
        raise _Unknown("unreadable")
    roots = scene.get("nodes") or []
    if not isinstance(roots, list):
        raise _Unknown("unreadable")
    return roots


def _mesh_draws(meshes, index, world, instances, required, *, posed=False):
    if not isinstance(index, int) or not 0 <= index < len(meshes):
        raise _Unknown("unreadable")
    mesh = meshes[index]
    if not isinstance(mesh, dict):
        raise _Unknown("unreadable")
    if mesh.get("weights") and not posed:
        raise _Unknown("morph")
    primitives = mesh.get("primitives") or []
    if not isinstance(primitives, list):
        raise _Unknown("unreadable")
    draws = []
    for primitive in primitives:
        if not isinstance(primitive, dict):
            raise _Unknown("unreadable")
        if primitive.get("targets") and not posed:
            raise _Unknown("morph")
        extensions = primitive.get("extensions") or {}
        if "EXT_meshopt_compression" in extensions or "KHR_meshopt_compression" in extensions:
            raise _Unknown("compression")
        if "KHR_draco_mesh_compression" in extensions:
            draco = extensions["KHR_draco_mesh_compression"]
            if (not isinstance(draco, dict) or "KHR_draco_mesh_compression" not in required or "indices" not in primitive
                    or primitive.get("mode", 4) != 4 or "POSITION" not in draco.get("attributes", {})):
                raise _Unknown("compression")
        attributes = primitive.get("attributes") or {}
        if not isinstance(attributes, dict) or "POSITION" not in attributes:
            raise _Unknown("unreadable")
        draws.append((world, primitive, instances))
    return draws


def _scene_draws(document):
    nodes = document.get("nodes") or []
    meshes = document.get("meshes") or []
    if not isinstance(nodes, list) or not isinstance(meshes, list):
        raise _Unknown("unreadable")
    draws = []
    stack = set()

    def walk(index, parent):
        if not isinstance(index, int) or not 0 <= index < len(nodes) or index in stack:
            raise _Unknown("unreadable")
        node = nodes[index]
        if not isinstance(node, dict):
            raise _Unknown("unreadable")
        if "skin" in node:
            raise _Unknown("skin")
        extensions = node.get("extensions") or {}
        instances = None
        if gltf_instances.EXTENSION in extensions:
            if gltf_instances.EXTENSION not in document.get("extensionsRequired", []) or "mesh" not in node:
                raise _Unknown("instancing")
            instances = extensions[gltf_instances.EXTENSION]["attributes"]
            if not instances:
                raise _Unknown("instancing")
        world = parent @ _node_matrix(node)
        if "mesh" in node:
            draws.extend(_mesh_draws(meshes, node["mesh"], world, instances, document.get("extensionsRequired", [])))
        children = node.get("children") or []
        if not isinstance(children, list):
            raise _Unknown("unreadable")
        stack.add(index)
        for child in children:
            walk(child, world)
        stack.remove(index)

    for root in _scene_roots(document):
        walk(root, np.eye(4))
    return draws


def _fresh_box():
    return [[math.inf, math.inf, math.inf], [-math.inf, -math.inf, -math.inf], 0]


def _add_box(box, x, y, z):
    low, high, count = box
    if x < low[0]:
        low[0] = x
    if y < low[1]:
        low[1] = y
    if z < low[2]:
        low[2] = z
    if x > high[0]:
        high[0] = x
    if y > high[1]:
        high[1] = y
    if z > high[2]:
        high[2] = z
    box[2] = count + 1


def _box_lists(box):
    if box[2] <= 0:
        return None
    return [float(value) for value in box[0]], [float(value) for value in box[1]]


def _place(x, y, z, item):
    # Match USD xform order: scale, then yaw about +Y, then translation.
    scale = float(item.get("scale", 1))
    yaw = math.radians(float(item.get("yaw_degrees", 0)))
    position = item["position"]
    x *= scale
    y *= scale
    z *= scale
    cosine = math.cos(yaw)
    sine = math.sin(yaw)
    return (
        cosine * x + sine * z + float(position[0]),
        y + float(position[1]),
        -sine * x + cosine * z + float(position[2]),
    )


def _blank_record(reason, cache_hit):
    return {"known": False, "reason": reason, "min": None, "max": None, "cache_hit": cache_hit}


def _measure_file(path):
    """Prototype-space AABB, conservative for rotated instances and cell placements."""
    try:
        low, high = np.full(3, np.inf), np.full(3, -np.inf)
        with open_asset(path, external=False) as asset:
            blocker = _document_blocker(asset.doc)
            if blocker:
                raise _Unknown(blocker)
            for matrix, primitive, instances in _scene_draws(asset.doc):
                positions = asset.accessor(primitive["attributes"]["POSITION"], primitive)
                if positions.kind != "VEC3":
                    raise _Unknown("unreadable")
                if instances is not None:
                    for a, b in gltf_instances.bounds(asset, instances, matrix, positions):
                        low, high = np.minimum(low, a), np.maximum(high, b)
                    continue
                for points in positions.chunks():
                    transformed = matrix[:3, :3] @ points.T + matrix[:3, 3:4]
                    if not np.isfinite(transformed).all():
                        raise _Unknown("unreadable")
                    low = np.minimum(low, transformed.min(axis=1))
                    high = np.maximum(high, transformed.max(axis=1))
        if not np.isfinite(low).all() or not np.isfinite(high).all():
            raise _Unknown("empty")
        return {
            "known": True, "reason": None, "min": low.tolist(), "max": high.tolist(), "cache_hit": False,
        }
    except _Unknown as exc:
        return _blank_record(exc.reason, False)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError, RuntimeError):
        return _blank_record("unreadable", False)


def _placed_bounds(low, high, item):
    box = _fresh_box()
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in (low[2], high[2]):
                _add_box(box, *_place(x, y, z, item))
    return _box_lists(box)


def _bind_instances(record, placements):
    if not record["known"]:
        record["instances"] = {
            item["id"]: {"known": False, "reason": record["reason"], "min": None, "max": None}
            for item in placements
        }
        return record
    instances = {}
    for item in placements:
        low, high = _placed_bounds(record["min"], record["max"], item)
        instances[item["id"]] = {"known": True, "reason": None, "min": low, "max": high}
    record["instances"] = instances
    return record


def _cache_body(digest, record):
    body = {
        "version": 4,
        "glb_sha256": digest,
        "known": bool(record["known"]),
        "reason": record["reason"],
    }
    if record["known"]:
        body["min"] = record["min"]
        body["max"] = record["max"]
    return body


def _write_cache(root, digest, record):
    body = _cache_body(digest, record)
    payload = dict(body)
    payload["signature"] = hashlib.sha256(_canonical(body)).hexdigest()
    (root / f"{digest}.bounds.json").write_bytes(_canonical(payload))


def _read_cache(root, digest):
    if root is None:
        return None
    path = root / f"{digest}.bounds.json"
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or not isinstance(record.get("signature"), str):
            return None
        body = {key: value for key, value in record.items() if key != "signature"}
        if record["signature"] != hashlib.sha256(_canonical(body)).hexdigest():
            return None
        if body.get("version") != 4 or body.get("glb_sha256") != digest:
            return None
        if body.get("known") is True:
            if not _point3(body.get("min")) or not _point3(body.get("max")):
                return None
            if any(body["min"][i] > body["max"][i] for i in range(3)):
                return None
            return body
        if body.get("known") is False and isinstance(body.get("reason"), str) and body["reason"]:
            return body
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return None


def _measure_prototypes(root, assets, instances, previous, usd_bounds):
    grouped = defaultdict(list)
    for item in instances:
        grouped[item["prototype"]].append(item)
    measured = {}
    cached = 0
    previous_root = None if previous is None else previous["root"]
    for name, asset in assets.items():
        digest = asset["glb"][: -len(".glb")]
        placements = grouped.get(name, [])
        cache = _read_cache(previous_root, digest)
        if cache is not None and cache.get("known") is False:
            record = _blank_record(cache["reason"], True)
            cached += 1
        elif cache is not None and cache.get("known") is True:
            # The signed local box is enough. Do not read the GLB vertices again.
            record = {
                "known": True,
                "reason": None,
                "min": [float(value) for value in cache["min"]],
                "max": [float(value) for value in cache["max"]],
                "cache_hit": True,
            }
            cached += 1
        else:
            record = _measure_file(root / asset["glb"])
        # Cache only the GLB scan. A replacement USDZ or a second pairing
        # using the same GLB must contribute its own bounds.
        _write_cache(root, digest, record)
        if record["known"]:
            usd_box = usd_bounds[asset["usdz"]]
            if usd_box is None:
                record = _blank_record("unbounded_usd", record["cache_hit"])
            else:
                record["min"], record["max"] = _union(usd_box, record["min"], record["max"])
                # A floor or wall may extend beyond both visual assets.
                # Never cache these bounds by GLB digest: boxes belong to the pairing.
                for box in asset.get("collision_boxes", ()):
                    center = np.array(box["center"], dtype=float)
                    half = np.array(box["size"], dtype=float) / 2
                    record["min"], record["max"] = _union(
                        (record["min"], record["max"]), center - half, center + half)
        _bind_instances(record, placements)
        measured[name] = record
    return measured, cached


def _union(bounds, low, high):
    if bounds is None:
        return [list(low), list(high)]
    return [
        [min(bounds[0][axis], low[axis]) for axis in range(3)],
        [max(bounds[1][axis], high[axis]) for axis in range(3)],
    ]


def _cell_bounds(entries, measured):
    resident = False
    union = None
    rows = []
    for item in entries:
        info = measured[item["prototype"]]["instances"][item["id"]]
        row = {"id": item["id"], "known": info["known"]}
        if not info["known"]:
            resident = True
            row["reason"] = info["reason"]
        else:
            row["min"] = info["min"]
            row["max"] = info["max"]
            union = _union(union, info["min"], info["max"])
        rows.append(row)
    payload = {"always_resident": resident, "instances": rows}
    if resident or union is None:
        payload["always_resident"] = True
        payload["min"] = None
        payload["max"] = None
    else:
        payload["min"] = union[0]
        payload["max"] = union[1]
    return payload


def _load_manifest(world_dir):
    root = Path(world_dir)
    try:
        manifest = json.loads((root / "world.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Damaged world cache") from exc
    if not isinstance(manifest, dict) or "version" not in manifest or not isinstance(manifest.get("cells"), list):
        raise ValueError("Damaged world cache")
    if manifest["version"] != 1:
        raise ValueError("Incompatible world version")
    seen = set()
    for entry in manifest["cells"]:
        key = entry.get("key") if isinstance(entry, dict) else None
        if (not isinstance(key, str) or len(key) != 64 or set(key) - set("0123456789abcdef")
                or key in seen or entry.get("runtime") != key + ".json" or entry.get("usd") != key + ".usda"):
            raise ValueError("Damaged world cache")
        seen.add(key)
    return root, manifest


def _trusted_cell(root, entry):
    runtime_name = entry.get("runtime")
    usd_name = entry.get("usd")
    digest = entry.get("usd_sha256")
    if not isinstance(runtime_name, str) or not isinstance(usd_name, str) or not isinstance(digest, str):
        return False
    runtime = root / runtime_name
    usd = root / usd_name
    if not runtime.is_file() or not usd.is_file():
        return False
    return export._sha256_file(runtime) == entry["key"] and export._sha256_file(usd) == digest


def _usable_bounds(bounds):
    if not isinstance(bounds, dict) or not _point3(bounds.get("min")) or not _point3(bounds.get("max")):
        return False
    return all(bounds["min"][axis] <= bounds["max"][axis] for axis in range(3))


def _same_point(left, right):
    return [float(value) for value in left] == [float(value) for value in right]


def _published_bounds(root, entry, *, include_payload=False):
    """Trust the index only when its box matches the hashed runtime payload."""
    if not _trusted_cell(root, entry):
        return None
    try:
        payload = json.loads((root / entry["runtime"]).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("bounds"), dict):
        return None
    hashed = payload["bounds"]
    if "always_resident" not in hashed:
        return None
    resident = bool(hashed.get("always_resident"))
    if resident != bool(entry.get("always_resident")):
        return None
    indexed = entry.get("bounds")
    if resident:
        if indexed is not None:
            return None
    else:
        if not _usable_bounds(indexed) or not _usable_bounds(hashed):
            return None
        if not _same_point(indexed["min"], hashed["min"]) or not _same_point(indexed["max"], hashed["max"]):
            return None
    result = {"resident": resident, "bounds": indexed}
    if include_payload:
        result["payload"] = payload
    return result


def _overlaps(load, bounds):
    return all(
        load[0][axis] <= bounds["max"][axis] and bounds["min"][axis] <= load[1][axis]
        for axis in range(3)
    )


def _load_box(load_aabb):
    if not isinstance(load_aabb, (list, tuple)) or len(load_aabb) != 2:
        raise ValueError("Expected a finite load AABB")
    box = []
    for corner in load_aabb:
        if not _point3(corner):
            raise ValueError("Expected a finite load AABB")
        box.append([float(value) for value in corner])
    if any(box[0][axis] > box[1][axis] for axis in range(3)):
        raise ValueError("Expected a finite load AABB")
    return box


def compile_world(output_dir, prototypes, instances, *, cell_size=32, previous_dir=None, point_instancing=False):
    """Use Y-up metre coordinates throughout. Partition by X/Z origin, not object extent.

    Runtime JSON and ``world.json`` record per-instance world AABBs and the
    conservative cell union. A signed prototype cache is reused without reading
    vertices. ``bounds_cached`` counts those hits. A damaged previous
    ``world.json`` raises ``ValueError``; a stale cell file is rebuilt.
    """
    from pxr import Usd, UsdGeom

    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("Choose a new output directory")
    if not math.isfinite(cell_size) or cell_size <= 0:
        raise ValueError("Expected positive cell_size in metres")
    previous = None
    if previous_dir:
        old, prior = _load_manifest(previous_dir)
        try:
            index = {entry["key"]: entry for entry in prior["cells"]}
        except (TypeError, KeyError) as exc:
            raise ValueError("Damaged world cache") from exc
        previous = {"root": old, "index": index}
    groups = defaultdict(list)
    seen = set()
    for item in instances:
        if not item["id"] or item["id"] in seen:
            raise ValueError(f"Missing or duplicate instance ID: {item['id']}")
        seen.add(item["id"])
        if item["prototype"] not in prototypes or item.get("scale", 1) <= 0:
            raise ValueError(f"Unknown prototype or invalid scale on {item['id']}")
        x, _, z = item["position"]
        groups[math.floor(x / cell_size), math.floor(z / cell_size)].append(item)
    if point_instancing and len({_point_id(name) for name in seen}) != len(seen):
        raise ValueError("Numeric point ID collision; use distinct names or disable point instancing")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".world-") as tmp:
        root = Path(tmp)
        assets, usd_bounds = _assets(root, prototypes)
        measured, bounds_cached = _measure_prototypes(root, assets, instances, previous, usd_bounds)
        stage = _stage(root / "world.usda", "World")
        manifest = {"version": 1, "up": "Y", "units": "meters", "cell_size": cell_size, "cells": []}
        reused = 0
        resident = 0
        for coord, entries in sorted(groups.items()):
            entries.sort(key=lambda item: item["id"])
            cell_assets = {item["prototype"]: assets[item["prototype"]] for item in entries}
            bounds = _cell_bounds(entries, measured)
            # Collision proxies need independently addressable prims per copy.
            use_points = (point_instancing and not bounds["always_resident"]
                          and not any(a.get("collision_boxes") for a in cell_assets.values()))
            if use_points:
                _pad_point_bounds(bounds, entries)
            data = _canonical({
                "version": 1,
                **({"usd_layout": "points"} if use_points else {}),
                "instances": entries,
                "prototypes": cell_assets,
                "bounds": bounds,
            })
            key = hashlib.sha256(data).hexdigest()
            path = root / (key + ".usda")
            path.with_suffix(".json").write_bytes(data)
            if _reuse(previous, path, key):
                reused += 1
            elif use_points:
                _write_points(path, entries, cell_assets)
            else:
                _write_cell(path, entries, cell_assets)
            name = ("c_%d_%d" % coord).replace("-", "n")
            prim = stage.OverridePrim("/World/" + name)
            prim.GetPayloads().AddPayload("./" + path.name)
            if bounds["always_resident"]:
                resident += 1
            manifest["cells"].append({
                "coord": coord, "key": key, "count": len(entries), "prim": str(prim.GetPath()),
                "runtime": path.with_suffix(".json").name, "usd": path.name,
                "usd_layout": "points" if use_points else "references",
                "usd_sha256": export._sha256_file(path),
                "always_resident": bounds["always_resident"],
                "bounds": None if bounds["always_resident"] else {"min": bounds["min"], "max": bounds["max"]},
            })
        stage.GetRootLayer().Save()
        check = Usd.Stage.Open(str(root / "world.usda"))
        actual = []
        for cell in manifest["cells"]:
            root_prim = check.GetPrimAtPath(cell["prim"])
            if cell["usd_layout"] == "points":
                points = UsdGeom.PointInstancer(root_prim.GetChild("Copies"))
                names = list(UsdGeom.PrimvarsAPI(points).GetPrimvar("blinder:id").Get())
                if list(points.GetIdsAttr().Get()) != [_point_id(name) for name in names]:
                    raise ValueError("USD numeric point IDs differ from the runtime bindings")
                now = Usd.TimeCode.Default()
                extent = points.ComputeExtentAtTime(now, now)
                box = cell["bounds"]
                if len(extent) != 2 or not all(box["min"][i] <= extent[0][i] <= extent[1][i] <= box["max"][i]
                                               for i in range(3)):
                    raise ValueError(f"Empty or out-of-bounds point instancer in {cell['prim']}")
                actual.extend(names)
            else:
                actual.extend(p.GetCustomDataByKey("blinder:id") for p in root_prim.GetChildren())
        if check.GetCompositionErrors():
            raise ValueError("Unresolved USD world composition")
        if sorted(actual) != sorted(seen):
            raise ValueError("Composed USD instance IDs differ from the runtime index")
        (root / "world.json").write_bytes(_canonical(manifest))
        root.rename(destination)
    return {
        "output_dir": str(destination), "cells": len(groups), "reused": reused,
        "instances": len(seen), "prototypes": len(assets),
        "collision_boxes": sum(len(assets[item["prototype"]].get("collision_boxes", ())) for item in instances),
        "point_cells": sum(c["usd_layout"] == "points" for c in manifest["cells"]),
        "always_resident": resident, "bounds_cached": bounds_cached,
    }


def query_payloads(world_dir, load_aabb, prior_ids=()):
    """Return cell payload ids that overlap ``load_aabb`` and the residency delta.

    Payload ids are the content keys recorded in ``world.json``. Always-resident
    cells (unknown bounds) overlap every finite load box. A cell is stale, and
    kept resident, when its USD or runtime hash disagrees with the index, or
    when the indexed box disagrees with the bounds inside that hashed runtime
    payload. ``load`` and ``unload`` are set differences against ``prior_ids``.
    """
    root, manifest = _load_manifest(world_dir)
    load = _load_box(load_aabb)
    selected = set()
    always = []
    stale = []
    details = {}
    for entry in manifest["cells"]:
        ident = entry["key"]
        published = _published_bounds(root, entry)
        resident = bool(entry.get("always_resident"))
        if published is None:
            stale.append(ident)
            selected.add(ident)
            bounds = None
            if resident:
                always.append(ident)
        elif published["resident"]:
            always.append(ident)
            selected.add(ident)
            bounds = None
        else:
            bounds = published["bounds"]
            if _overlaps(load, bounds):
                selected.add(ident)
        details[ident] = {
            "id": ident,
            "prim": entry.get("prim"),
            "coord": entry.get("coord"),
            "always_resident": resident,
            "stale": published is None,
            "bounds": bounds,
        }
    prior = set(prior_ids)
    overlap = sorted(selected)
    return {
        "overlap": overlap,
        "load": sorted(selected - prior),
        "unload": sorted(prior - selected),
        "always_resident": sorted(always),
        "stale": sorted(stale),
        "payloads": [details[ident] for ident in overlap],
    }

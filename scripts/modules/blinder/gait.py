# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake in-place glTF motion onto an articulated recipe with two-link leg IK."""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from mathutils import Quaternion, Vector

from . import gltf_animation, scene_ir
from .gltf_data import item, open_asset


def _zup(v):
    x, y, z = v
    return Vector((x, -z, y))


def _rotation(xyzw):
    x, y, z, w = xyzw
    q = Quaternion((w, x, -z, y))
    if abs(q.magnitude - 1) > 1e-5:
        raise ValueError("Expected a unit glTF rotation")
    return q.normalized()


def _solve(start, end, upper, lower, thigh, shin, pole):
    """Intersect the two reach spheres in the bend plane. Keep the donor twist."""
    axis = end - start
    distance, a, b = axis.length, upper.length, lower.length
    if not abs(a - b) + 1e-7 < distance < a + b - 1e-7:
        raise ValueError(f"Unreachable or singular ankle goal: {distance:.6g} m for {a:.6g} + {b:.6g} m")
    axis.normalize()
    bend = pole - axis * pole.dot(axis)
    if bend.length < 1e-6:
        raise ValueError("Ambiguous knee; supply a pole direction outside the leg axis")
    along = (a*a - b*b + distance*distance) / (2 * distance)
    knee = axis * along + bend.normalized() * math.sqrt(max(0, a*a - along*along))
    q1 = (thigh @ upper).rotation_difference(knee) @ thigh
    q2 = (shin @ lower).rotation_difference(end - start - knee) @ shin
    return q1, q2


def _mapping(doc, objects, root, rename):
    """Match by name only when unambiguous; require the same parent axes."""
    nodes = doc["nodes"]
    parents = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            item(doc, "nodes", child)
            if child in parents:
                raise ValueError("Ambiguous glTF parent")
            parents[child] = i
    lookup = {}
    for i, node in enumerate(nodes):
        if node.get("name"):
            lookup.setdefault(node["name"], []).append(i)
    if set(rename) - objects.keys():
        raise ValueError("Unknown target in source_names")
    mapping = {}
    for name in objects:
        candidates = lookup.get(rename.get(name, name), [])
        if len(candidates) > 1 or (name in rename and not candidates):
            raise ValueError(f"Missing or ambiguous source node for {name}")
        if candidates:
            mapping[name] = candidates[0]
    if len(set(mapping.values())) != len(mapping) or root not in mapping or objects[root].get("parent"):
        raise ValueError("Expected unique node mappings and an unparented root")
    for name, index in mapping.items():
        obj, node = objects[name], nodes[index]
        parent = obj.get("parent")
        if parents.get(index) != mapping.get(parent) or (parent and parent not in mapping):
            raise ValueError(f"Parent hierarchy mismatch at {name}")
        if ("matrix" in node or node.get("scale", [1]*3) != [1]*3 or obj.get("scale", [1]*3) != [1]*3
                or "parent_inverse" in obj or any(obj.get("rotation", [])) or any(obj.get("rotation_degrees", []))):
            raise ValueError(f"Expected aligned rigid pivots and neutral destination rotations at {name}")
    return mapping


def _clip(doc, asset, source, spec, mapping):
    index = spec["animation"]
    clip = item(doc, "animations", index)
    end = 0
    for sampler in clip["samplers"]:
        times = asset.accessor(sampler["input"])
        if times.kind != "SCALAR" or not times.count:
            raise ValueError("Expected a nonempty glTF time stream")
        end = max(end, float(times.read(times.count - 1, 1)[0, 0]))
    ticks = round(end * 24)
    if not 1 <= ticks <= 240 or abs(end * 24 - ticks) > 1e-4:
        raise ValueError("Expected a 24 Hz aligned clip of at most 10 seconds")
    samples = gltf_animation.sample(source, index, [i / 24 for i in range(ticks + 1)], asset=asset)
    reverse = {v: k for k, v in mapping.items()}
    channels = {}
    for path, values in samples["channels"].items():
        match = gltf_animation._NODE.fullmatch(path)
        if not match or int(match[1]) not in reverse or match[2] == "scale":
            raise ValueError(f"Unsupported or unmapped motion channel {path}")
        channels[reverse[int(match[1])], match[2]] = values
    return ticks, channels


def _complete_channels(doc, nodes, objects, samples):
    """A track omitted in one clip uses glTF defaults, not the previous clip's final key."""
    union = set().union(*(channels.keys() for _, channels in samples))
    shapes = {}
    for name, kind in sorted(union):
        node = nodes[name]
        if kind == "weights":
            mesh = item(doc, "meshes", node["mesh"])
            labels = mesh.get("extras", {}).get("targetNames", [])
            targets = {shape["name"] for shape in objects[name].get("morph_targets", [])}
            if not labels or len(set(labels)) != len(labels) or not set(labels) <= targets:
                raise ValueError(f"Missing or ambiguous morph target names at {name}")
            shapes[name] = labels
            default = node.get("weights", mesh.get("weights", [0] * len(labels)))
        elif kind == "translation":
            default = node.get("translation", [0, 0, 0])
        else:
            default = node.get("rotation", [0, 0, 0, 1])
        for ticks, channels in samples:
            if (name, kind) not in channels:
                channels[name, kind] = [default] * (ticks + 1)
            if kind == "weights" and len(channels[name, kind][0]) != len(shapes[name]):
                raise ValueError(f"Expected one weight per named shape at {name}")
    return shapes


def _chain(leg, root, mapping, objects, rest, offsets):
    names = (leg["hip"], leg["knee"], leg["ankle"], leg["contact"])
    for name, parent in zip(names, (root, *names)):
        if name not in mapping or objects[name].get("parent") != parent:
            raise ValueError(f"Expected {name} directly below {parent} in both rigs")
    _, knee, ankle, contact = names
    for vectors in (rest, offsets):
        for key in (knee, ankle, contact):
            v = vectors[key]
            if v.z >= -1e-5 or abs(v.x) + abs(v.y) > 1e-5:
                raise ValueError(f"Use a standing bind with {key} directly below its parent")
    ratio = (offsets[knee].length + offsets[ankle].length) / (rest[knee].length + rest[ankle].length)
    source_z = -sum(rest[key].z for key in names)
    return names, ratio, source_z


def _pose_key(rotations, locations, channels, morph_names, joints, previous, tick):
    pose = {}
    for name, q in rotations.items():
        if (name not in locations and name not in joints and (name, "rotation") not in channels
                and name not in previous and abs(q.w) > 1 - 1e-8):
            continue
        euler = q.to_euler("XYZ", previous[name]) if name in previous else q.to_euler("XYZ")
        previous[name] = euler
        pose[name] = {"rotation_degrees": [math.degrees(x) for x in euler]}
        if name in locations:
            pose[name]["location"] = list(locations[name])
    for name, names in morph_names.items():
        for shape, value in zip(names, channels[name, "weights"][tick]):
            pose[name, shape] = {"value": value}
    return pose


def _plant(anchors, side, goal, foot, sole, movement):
    if side not in anchors:
        # Keep yaw, but plant the entire sole rather than freezing a
        # tilted donor foot with its heel or toe below the floor.
        forward = foot @ Vector((0, 1, 0))
        if math.hypot(forward.x, forward.y) < 1e-6:
            raise ValueError(f"Vertical foot has ambiguous yaw on {side}")
        foot = Quaternion((0, 0, 1), math.atan2(-forward.x, forward.y))
        anchor = goal + foot @ sole + movement
        anchor.z = 0
        anchors[side] = anchor, foot
    anchor, foot = anchors[side]
    return anchor - movement - foot @ sole, foot


def _transfer(doc, asset, source, objects, mapping, root, legs, clips, stride_scale):
    nodes = {name: doc["nodes"][i] for name, i in mapping.items()}
    rest = {n: _zup(node.get("translation", [0]*3)) for n, node in nodes.items()}
    binds = {n: Vector(obj.get("location", [0]*3)) for n, obj in objects.items()}
    offsets = {n: p - binds[objects[n]["parent"]] if objects[n].get("parent") else p for n, p in binds.items()}
    chains = [_chain(leg, root, mapping, objects, rest, offsets) for leg in legs]
    scale, height = chains[0][1:]
    if any(abs(r - scale) > 1e-5 or abs(h - height) > 1e-5 or abs(binds[names[-1]].z) > 1e-5
           for names, r, h in chains):
        raise ValueError("Expected equal leg length ratios and contacts on the ground plane")
    joints = {name for chain, _, _ in chains for name in chain}
    sides = {leg["side"] for leg in legs}
    if len(joints) != 4 * len(legs) or len(sides) != len(legs):
        raise ValueError("Each limb needs distinct joints and a unique side")
    contacts = {leg["contact"] for leg in legs}
    if len({clip["name"] for clip in clips}) != len(clips):
        raise ValueError("Duplicate destination clip name")
    samples = [_clip(doc, asset, source, spec, mapping) for spec in clips]
    morph_names = _complete_channels(doc, nodes, objects, samples)
    tracks, previous, ranges, locomotion = {}, {}, {}, {}
    shapes = {}
    previous_keys = {}
    frame = 1
    raw_error = 0
    worst = 0
    for spec, (ticks, channels) in zip(clips, samples):
        label = spec["name"]
        if (root, "translation") not in channels:
            raise ValueError("Expected a donor root translation track")
        for n in joints:
            if (n, "translation") in channels or (n in contacts and (n, "rotation") in channels):
                raise ValueError(f"Use fixed limb offsets and fixed sole markers: {n}")
        travel = _zup(spec.get("translation_m_yup", [0]*3)) * (scale * stride_scale)
        stance = spec.get("stance_phase", {s: [0, 1] for s in sorted(sides)})
        if set(stance) != sides or abs(travel.z) > 1e-6 or (travel.length and "stance_phase" not in spec):
            raise ValueError("Supply horizontal stride and a stance interval for every side")
        spans = {}
        for side, (lo, hi) in stance.items():
            start, stop = round(lo * ticks), round(hi * ticks)
            if not (0 <= start < stop <= ticks and abs(start-lo*ticks) + abs(stop-hi*ticks) < 1e-5):
                raise ValueError("Stance endpoints must be distinct frame-aligned phases in 0..1")
            spans[side] = start, stop
        if travel.length:
            locomotion[label] = {"translation_m_yup": [travel.x, travel.z, -travel.y], "stance_phase": stance}
        anchors = {}
        for tick in range(ticks + 1):
            rotations = {}
            for name, node in nodes.items():
                keys = channels.get((name, "rotation"))
                rotations[name] = _rotation(keys[tick] if keys else node.get("rotation", [0, 0, 0, 1]))
            src = _zup(channels[root, "translation"][tick])
            pelvis = binds[root] + (src - Vector((0, 0, height))) * scale
            locations = {root: pelvis}
            for (name, kind), keys in channels.items():
                if kind == "translation" and name != root:
                    locations[name] = binds[name] + (_zup(keys[tick]) - rest[name])
            for leg, (chain, _, _) in zip(legs, chains):
                hip, knee, ankle, contact = chain
                parent = rotations[root]
                thigh = parent @ rotations[hip]
                shin = thigh @ rotations[knee]
                foot = shin @ rotations[ankle]
                start = pelvis + parent @ offsets[hip]
                delta = thigh @ rest[knee] + shin @ rest[ankle]
                raw = start + thigh @ offsets[knee] + shin @ offsets[ankle]
                # Scale the horizontal step separately from leg length. Preserve
                # the ankle's height above the ground, not the shoe thickness.
                goal = start + Vector((delta.x * stride_scale, delta.y * stride_scale, delta.z)) * scale
                side = leg["side"]
                first, last = spans[side]
                movement = travel * (tick / ticks)
                if first <= tick <= last:
                    goal, foot = _plant(anchors, side, goal, foot, offsets[contact], movement)
                    raw_error = max(raw_error, (raw - goal).length)
                pole = Vector(leg["pole"]) if "pole" in leg else thigh @ rest[knee]
                q1, q2 = _solve(start, goal, offsets[knee], offsets[ankle], thigh, shin, pole)
                rotations[hip] = parent.inverted() @ q1
                rotations[knee] = q1.inverted() @ q2
                rotations[ankle] = q2.inverted() @ foot
                solved = start + q1 @ offsets[knee] + q2 @ offsets[ankle]
                worst = max(worst, (solved - goal).length)
            pose = _pose_key(rotations, locations, channels, morph_names, joints, previous, tick)
            if not tick:
                shared = previous_keys.keys() == pose.keys() and all(_near(pose[k], previous_keys[k]) for k in pose)
                start_frame = frame - int(shared)
                ranges[label] = [start_frame, start_frame + ticks]
                first_keys = previous_keys if shared else pose
                if shared:
                    continue
            elif tick == ticks and spec.get("loop"):
                # Tiny IK roundoff changes edge coverage on a repeated frame.
                # Only weld matching poses; never conceal an actual discontinuity.
                if any(not _near(pose[k], first_keys[k]) for k in pose):
                    raise ValueError(f"Clip {label} does not close after transfer")
                pose = first_keys
            for target, key in pose.items():
                table = shapes if isinstance(target, tuple) else tracks
                table.setdefault(target, []).append({"frame": frame, **key})
            previous_keys = pose
            frame += 1
    for (name, label), keys in shapes.items():
        shape = next(s for s in objects[name]["morph_targets"] if s["name"] == label)
        shape.pop("value", None)
        shape.update(keyframes=keys, interpolation="LINEAR")
    animation = [{"type": "keyframes", "target": name, "interpolation": "LINEAR",
                  "frame_start": 1, "frame_end": frame - 1, "keyframes": keys} for name, keys in tracks.items()]
    return animation, {"game:clips": ranges, "game:locomotion": locomotion}, {
        "leg_scale": scale, "uncorrected_stance_error_m": raw_error, "solved_ankle_error_m": worst,
        "morph_tracks": len(shapes), "frames": frame - 1,
    }


def _near(a, b):
    return a.keys() == b.keys() and all(
        abs(a[k]-b[k]) < 1e-6 if k == "value" else math.dist(a[k], b[k]) < (1e-4 if k == "rotation_degrees" else 1e-6)
        for k in a)


def retarget(source, filepath, output, root, legs, clips, *, source_names=None, stride_scale=1.0):
    src, dst = Path(filepath).absolute(), Path(output).absolute()
    if src.parent != dst.parent or not dst.name.endswith(".blinder.json") or os.path.lexists(dst):
        raise ValueError("Choose a new sibling .blinder.json to preserve relative resources")
    raw = src.read_bytes()
    recipe = json.loads(raw)
    scene_ir.validate_scene_ir(recipe)
    if recipe.get("animation") or recipe.get("rigs") or recipe.get("units") != "meters":
        raise ValueError("Use a neutral articulated recipe in meters, without animation or armatures")
    objects = {obj["name"]: obj for obj in recipe["objects"]}
    if root not in objects or "scene" not in recipe.get("runtime", {}):
        raise ValueError("Missing destination root or runtime scene")
    if any(s.get("keyframes") for obj in objects.values() for s in obj.get("morph_targets", [])):
        raise ValueError("Destination morphs must not already be animated")
    components = recipe["runtime"]["scene"]["components"]
    if any(name in components for name in ("game:clips", "game:locomotion", "game:motion")):
        raise ValueError("Remove stale motion and clip metadata from the neutral recipe")
    with open_asset(source) as asset:
        mapping = _mapping(asset.doc, objects, root, source_names or {})
        animation, metadata, report = _transfer(asset.doc, asset, source, objects, mapping, root, legs, clips, stride_scale)
    recipe["animation"] = animation
    components.update(metadata)
    scene_ir.validate_scene_ir(recipe)
    encoded = json.dumps(recipe, allow_nan=False, separators=(",", ":")).encode()
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        staged.write_bytes(encoded)
        if src.read_bytes() != raw:
            raise ValueError("Destination rig changed during retargeting")
        os.link(staged, dst)
    return {**report, "filepath": str(dst), "sha256": hashlib.sha256(encoded).hexdigest(),
            "clips": metadata["game:clips"], "locomotion": metadata["game:locomotion"],
            "limitations": "24 Hz resampling, aligned rigid pivots, flat floor, one full-sole interval per leg. "
                           "Errors are at solved keys only; verify exported vertices during playback."}

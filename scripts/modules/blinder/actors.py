# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile independent locomotion clocks and check a finite interval of straight-line motion."""

from collections import Counter
import hashlib
import math
from pathlib import Path
import shutil
import tempfile

import numpy as np

from . import export, gltf_animation, world, world_clearance, world_path
from .gltf_data import item, open_asset


def _loop(path, name):
    with open_asset(path, external=False) as asset:
        doc = asset.doc
        if any(not entry.get("uri", "data:").startswith("data:")
               for table in ("images", "buffers") for entry in doc.get(table, ())):
            raise ValueError("Actors require a self-contained GLB")
        scene = item(doc, "scenes", doc.get("scene", 0))
        runtime = scene.get("extras", {}).get("blinder_runtime", {})
        motion = runtime.get("components", {}).get("game:locomotion", {}).get(name, {})
        stride = motion.get("translation_m_yup")
        if not world._point3(stride) or stride[1] != 0:
            raise ValueError(f"Expected a level game:locomotion translation_m_yup for {name}")
        clips = [i for i, clip in enumerate(doc.get("animations", ())) if clip.get("name") == name]
        if len(clips) != 1 or not doc["animations"][clips[0]].get("channels"):
            raise ValueError(f"Expected one nonempty animation named {name}")

        # Read only referenced clocks, not potentially stale accessor bounds or unused samplers.
        clip = doc["animations"][clips[0]]
        clocks = {item(clip, "samplers", channel["sampler"])["input"] for channel in clip["channels"]}
        duration = 0.0
        for index in clocks:
            stream = asset.accessor(index)
            if stream.kind != "SCALAR" or stream.component != 5126:
                raise ValueError(f"Expected float timestamps for {name}")
            duration = max(duration, float(stream.read(stream.count - 1, 1)[0, 0]))
        if duration <= 0:
            raise ValueError(f"Expected positive duration for {name}")
        # Sampling validates every referenced clock and channel shape. In-place playback
        # must not add the stride twice or snap the pose back at the loop boundary.
        samples = gltf_animation.sample(path, clips[0], [0, duration], asset=asset)
        for target, (first, last) in samples["channels"].items():
            delta = math.dist(first, last)
            if target.endswith("/rotation"):
                delta = min(delta, math.dist(first, [-x for x in last]))
            if not delta <= 1e-5:
                raise ValueError(f"Loop {name} has an endpoint mismatch at {target}: {delta}")
        return duration, stride


def _rotate(vector, yaw):
    x, y, z = vector
    c, s = math.cos(yaw), math.sin(yaw)
    return x*c + z*s, y, z*c - x*s


def _trajectory(actor, prototype, horizon):
    half = tuple(d / 2 for d in prototype["size"])
    x, y, z = actor["position"]
    start = (x, y + half[1], z)
    cycles = horizon * actor["speed"] / prototype["duration_s"]
    travel = _rotate(prototype["translation_m_yup"], actor["yaw"])
    end = tuple(p + cycles * delta for p, delta in zip(start, travel))
    if not world._point3(end):
        raise ValueError(f"Nonfinite travel for {actor['id']}")
    return actor["id"], start, end, half, actor["yaw"]


def _envelope(trajectory):
    """Conservative world bounds of the entire translation, not just the starting pose."""
    _, start, end, (x, y, z), yaw = trajectory
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    radius = (x*c + z*s, y, z*c + x*s)
    return (tuple(min(a, b) - r for a, b, r in zip(start, end, radius)),
            tuple(max(a, b) + r for a, b, r in zip(start, end, radius)))


def _clearance(actors, prototypes, horizon, world_dir):
    # In A's yaw frame, A is axis aligned and B translates without turning.
    # Subtract B's motion to reuse the continuous static-box sweep.
    moving = [_trajectory(actor, prototypes[actor["prototype"]], horizon) for actor in actors]
    envelopes = np.asarray([_envelope(a) for a in moving])
    lows, highs = envelopes[:, 0], envelopes[:, 1]
    hit = None
    unmodeled = 0

    def test(a, b, box=None):
        nonlocal hit
        name, start, end, half, yaw = a
        other, first, last, extents, angle = b
        p = _rotate(tuple(x - y for x, y in zip(start, first)), -yaw)
        q = _rotate(tuple(x - y for x, y in zip(end, last)), -yaw)
        interval = world_clearance._interval(p, q, half, (0, 0, 0), extents, angle - yaw)
        if interval and (hit is None or interval[0] * horizon < hit["enter_s"]):
            hit = {"actor": name, "other": other, "static_box": box,
                   "enter_s": interval[0] * horizon, "exit_s": interval[1] * horizon}

    def candidates(lo, hi, stop=None):
        return np.flatnonzero(np.all((lows[:stop] <= hi) & (highs[:stop] >= lo), axis=1))

    for i, a in enumerate(moving):
        for j in candidates(lows[i], highs[i], i):
            test(a, moving[j])
    if world_dir:
        ids = {a[0] for a in moving}
        previous = None
        for key, bounds, placement, boxes in world_clearance._instances(world_dir):
            if placement["id"] in ids:
                raise ValueError(f"Actor ID conflicts with world placement: {placement['id']}")
            unmodeled += not boxes
            if key != previous:
                reached = moving if bounds is None else [moving[i] for i in candidates(bounds["min"], bounds["max"])]
                previous = key
            for box, center, extents, angle in world_clearance._proxies(placement, boxes):
                for a in reached:
                    test(a, (placement["id"], center, center, extents, angle), box)
    return hit, unmodeled


def compile_actors(prototypes, instances, horizon_s, *, output_dir=None, world_dir=None, budgets=None):
    """Publish a content-addressed GLB per distinct asset, with an independent clock per instance."""
    target = Path(output_dir).absolute() if output_dir is not None else None
    if target and target.exists():
        raise ValueError("Choose a new actor output directory")
    counts = Counter(entry["prototype"] for entry in instances)
    if len({entry["id"] for entry in instances}) != len(instances):
        raise ValueError("Duplicate actor ID")
    if len(counts) != len(prototypes) or set(counts) != {p["id"] for p in prototypes}:
        raise ValueError("Expected exactly one definition for each used prototype")
    actors = []
    for entry in sorted(instances, key=lambda e: e["id"]):
        actor = {"phase": 0, "speed": 1, **entry}
        actor["yaw"] = math.radians(actor.pop("yaw_degrees", 0) % 360)
        actors.append(actor)

    assets, definitions = {}, {}
    for spec in sorted(prototypes, key=lambda p: p["id"]):
        name, source = spec["id"], Path(spec["glb"])
        if source.suffix.lower() != ".glb" or min(spec["size"]) < 1e-6:
            raise ValueError(f"Expected GLB and positive box dimensions of at least 1 µm for {name}")
        digest = export._sha256_file(source)
        if spec.get("expected_sha256", digest) != digest:
            raise ValueError(f"Stale actor GLB: {name}")
        duration, stride = _loop(source, spec["clip"])
        if digest not in assets:
            assets[digest] = (source, world_path._measure(source))
        definitions[name] = {"id": name, "file": digest + ".glb", "sha256": digest, "size": spec["size"],
                             "clip": spec["clip"], "translation_m_yup": stride, "duration_s": duration}

    metrics = {"glb_bytes": sum(cost["bytes"] for _, cost in assets.values())}
    for key in ("draws", "triangles", "resident_bytes"):
        # Texture residency assumes reuse within each imported prototype. Draws are per actor.
        metrics[key] = world_path._sum(
            assets[p["sha256"]][1][key] for p in definitions.values()
            for _ in range(1 if key == "resident_bytes" else counts[p["id"]]))
    exceeded = []
    for key, limit in (budgets or {}).items():
        value = metrics[key.removeprefix("max_")]
        if value is None or value > limit:
            exceeded.append({"budget": key, "limit": limit, "value": value})
    hit, unmodeled = _clearance(actors, definitions, horizon_s, world_dir)
    result = {"ok": hit is None and not exceeded, "published": False, "first_hit": hit,
              "static_instances_without_boxes": unmodeled if world_dir else None, "horizon_s": horizon_s,
              "instances": len(actors), "prototypes": len(definitions), "glbs": len(assets),
              "estimates": metrics, "budget_errors": exceeded}
    if not target or not result["ok"]:
        return result

    manifest = world._canonical({"schema": "blinder.actors.v1", "prototypes": list(definitions.values()),
                                 "instances": actors, "horizon_s": horizon_s})
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".actors-", dir=target.parent) as tmp:
        root = Path(tmp)
        for digest, (source, _) in assets.items():
            path = root / (digest + ".glb")
            shutil.copyfile(source, path)
            if export._sha256_file(path) != digest:
                raise ValueError(f"Actor changed while copying: {source}")
        (root / "actors.json").write_bytes(manifest)
        root.rename(target)
    return {**result, "published": True, "manifest_sha256": hashlib.sha256(manifest).hexdigest()}

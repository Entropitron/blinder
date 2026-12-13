# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline cost model for a sequence of runtime cell loads, not a frame timer."""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

from . import export, realtime, world


METRICS = ("cells", "instances", "collision_boxes", "draws", "triangles",
           "resident_bytes", "staging_bytes", "load_bytes")


def _asset(root, name, basis_target):
    if not re.fullmatch(r"[0-9a-f]{64}\.glb", name):
        raise ValueError(f"Invalid world GLB name: {name}")
    path = root / name
    if not path.is_file() or export._sha256_file(path) != name[:-4]:
        raise ValueError(f"Missing or stale world GLB: {name}")
    return _measure(path, basis_target)


def _measure(path, basis_target):
    report = realtime.analyze(path, basis_target=basis_target)
    if report["errors"]:
        raise ValueError(f"Cannot measure {path.name}: {report['errors'][:3]}")
    return {
        "bytes": report["file"]["bytes"],
        "draws": report["geometry"]["draws"],
        "triangles": report["geometry"]["triangles"],
        "resident_bytes": report["textures"]["resident_bytes"],
    }


def _sum(values):
    # A missing measurement must not masquerade as a zero-cost prototype.
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def actor_costs(instances, prototypes, assets):
    """Layers reuse textures per imported digest but submit geometry per instance."""
    costs = {p["id"]: assets[p["sha256"]] for p in prototypes}
    return {
        "glb_bytes": sum(asset["bytes"] for asset in assets.values()),
        "resident_bytes": _sum(asset["resident_bytes"] for asset in assets.values()),
        **{key: _sum(costs[i["prototype"]][key] for i in instances) for key in ("draws", "triangles")},
    }


def _actor_layer(directory, manifest_sha256, basis_target):
    root = Path(directory)
    raw = (root / "actors.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest_sha256:
        raise ValueError("Stale actor manifest")
    data = json.loads(raw)
    if data.get("schema") != "blinder.actors.v1":
        raise ValueError("Unknown actor layer schema")
    actors, prototypes = data["instances"], data["prototypes"]
    used = {actor["prototype"] for actor in actors}
    if (not 1 <= len(actors) <= 512 or len({actor["id"] for actor in actors}) != len(actors)
            or len(used) != len(prototypes) or used != {p["id"] for p in prototypes}):
        raise ValueError("Invalid actor layer references")
    assets = {}
    for p in prototypes:
        digest = p["sha256"]
        if p["file"] != digest + ".glb":
            raise ValueError("Actor filename and digest disagree")
        if digest not in assets:
            assets[digest] = _asset(root, p["file"], basis_target)
    return {**actor_costs(actors, prototypes, assets), "instances": len(actors), "json_bytes": len(raw),
            "manifest_sha256": manifest_sha256}, {d + ".glb" for d in assets}


def _cell(root, entry, data, assets, batch_points, basis_target):
    counts = Counter()
    boxes = 0
    for placement in data["instances"]:
        prototype = data["prototypes"][placement["prototype"]]
        name = prototype["glb"]
        if name not in assets:
            assets[name] = _asset(root, name, basis_target)
        counts[name] += 1
        boxes += len(prototype.get("collision_boxes", ()))
    batch = batch_points and data.get("usd_layout") == "points"

    def cost(metric):
        for name, count in counts.items():
            value = assets[name][metric]
            copies = 1 if batch and metric == "draws" else count
            yield None if value is None else value * copies

    return {
        "json_bytes": (root / entry["runtime"]).stat().st_size,
        "instances": len(data["instances"]), "collision_boxes": boxes,
        "draws": _sum(cost("draws")), "triangles": _sum(cost("triangles")),
        "assets": tuple(counts),
    }


def _bake(key, tier, assets, basis_target):
    """Pin both files like the adapter. Measure the GLB, not the manifest's estimates."""
    directory = Path(tier["directory"])
    path = directory / "hlod.json"
    if not path.is_file():
        raise ValueError(f"Missing HLOD manifest for {key}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != tier["manifest_sha256"]:
        raise ValueError(f"Stale HLOD manifest for {key}")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("cell") != key:
        raise ValueError(f"Wrong HLOD manifest for {key}")
    glb = directory / "hlod.glb"
    if not glb.is_file() or export._sha256_file(glb) != data.get("output_sha256"):
        raise ValueError(f"Missing or stale HLOD GLB for {key}")
    name = data["output_sha256"] + ".glb"
    if name not in assets:
        assets[name] = _measure(glb, basis_target)
    return {"json_bytes": len(raw), "assets": (name,), "draws": assets[name]["draws"],
            "triangles": assets[name]["triangles"]}


def _far_cells(lod, index, selected, bounds, retained):
    eye = lod["viewers"][index]
    far = set()
    for key in selected.intersection(lod["tiers"]):
        box = bounds[key]
        nearest = [min(max(x, lo), hi) for x, lo, hi in zip(eye, box["min"], box["max"])]
        distance = math.dist(eye, nearest)
        if distance >= lod["far_m"] or (key in retained and distance > lod["near_m"]):
            far.add(key)
    return far


def _cache(cells, bakes, selected, far, scope):
    return {(key if scope == "cell" else None, name)
            for key in selected for name in (bakes if key in far else cells)[key]["assets"]}


def analyze(world_dir, load_aabbs, *, budgets=None, batch_points=False, cache_scope="world", lod=None, actors=None,
            basis_target=None):
    """Scan each cell once and analyze only GLBs reached by at least one load box."""
    realtime.validate_basis_target(basis_target)
    root, manifest = world._load_manifest(world_dir)
    loads = [world._load_box(box) for box in load_aabbs]
    selections = [set() for _ in loads]
    cells, assets, bounds, bakes = {}, {}, {}, {}
    layer, actor_files = _actor_layer(**actors, basis_target=basis_target) if actors else (None, set())
    if lod is not None:
        if len(lod["viewers"]) != len(loads) or not all(map(world._point3, lod["viewers"])):
            raise ValueError("Expected one finite LOD viewer per load box")
        near, far = lod["near_m"], lod["far_m"]
        if not world._finite_number(near) or not world._finite_number(far) or not 0 <= near < far:
            raise ValueError("Expected finite LOD thresholds 0 <= near_m < far_m")
    for entry in manifest["cells"]:
        published = world._published_bounds(root, entry, include_payload=True)
        key = entry["key"]
        if published is None:
            raise ValueError(f"Stale cell {key}; rebuild before budgeting")
        if lod is not None and key in lod["tiers"]:
            if published["resident"] or published["payload"].get("usd_layout") != "points":
                raise ValueError(f"HLOD requires a bounded point cell: {key}")
            bounds[key] = published["bounds"]
        for box, selected in zip(loads, selections):
            if published["resident"] or world._overlaps(box, published["bounds"]):
                if key not in cells:
                    cells[key] = _cell(root, entry, published["payload"], assets, batch_points, basis_target)
                selected.add(key)

    if lod is not None and lod["tiers"].keys() - bounds.keys():
        raise ValueError("Unknown HLOD cell key")
    previous, cached, distant = set(), set(), set()
    steps, errors = [], []
    peak = dict.fromkeys(METRICS, 0)
    for index, selected in enumerate(selections):
        added = selected - previous
        # apply_delta imports new cells at full detail, even if update_lod
        # immediately swaps them out. Each phase retains its own outgoing set.
        retained = distant & selected
        interim = _cache(cells, bakes, selected, retained, cache_scope)
        load_bytes = (sum(cells[k]["json_bytes"] for k in added)
                      + sum(assets[name]["bytes"] for _, name in interim - cached))
        staging = _sum(assets[name]["resident_bytes"] for _, name in interim | cached)
        current = interim
        step = {metric: sum(cells[k][metric] for k in selected) for metric in ("instances", "collision_boxes")}
        if lod is not None:
            distant = _far_cells(lod, index, selected, bounds, retained)
            to_far, to_near = distant - retained, retained - distant
            for key in sorted(to_far):
                if key not in bakes:
                    bakes[key] = _bake(key, lod["tiers"][key], assets, basis_target)
                load_bytes += bakes[key]["json_bytes"]
            load_bytes += sum(cells[k]["json_bytes"] for k in to_near)
            current = _cache(cells, bakes, selected, distant, cache_scope)
            load_bytes += sum(assets[name]["bytes"] for _, name in current - interim)
            swap = _sum(assets[name]["resident_bytes"] for _, name in current | interim)
            staging = None if staging is None or swap is None else max(staging, swap)
            step.update(far=sorted(distant), to_far=sorted(to_far), to_near=sorted(to_near))
        for metric in ("draws", "triangles"):
            step[metric] = _sum((bakes if k in distant else cells)[k][metric] for k in selected)
        step.update(
            cells=len(selected), load=sorted(added), unload=sorted(previous - selected),
            # A count alone cannot detect applying a step to a different set
            # of equally many cells. Keys are fixed-width lowercase hex.
            prior_sha256=hashlib.sha256("".join(sorted(previous)).encode("ascii")).hexdigest(),
            resident_bytes=_sum(assets[name]["resident_bytes"] for _, name in current),
            staging_bytes=staging, load_bytes=load_bytes,
        )
        if layer:
            # The separate actor loader survives even an empty cell selection.
            if index == 0:
                step["load_bytes"] += layer["json_bytes"] + layer["glb_bytes"]
            for metric in ("instances", "draws", "triangles", "resident_bytes"):
                step[metric] = _sum((step[metric], layer[metric]))
            step["staging_bytes"] = _sum((staging, layer["resident_bytes"]))
        for metric in METRICS:
            value = step[metric]
            peak[metric] = None if value is None or peak[metric] is None else max(peak[metric], value)
            budget = "max_" + metric
            limit = (budgets or {}).get(budget)
            if limit is not None and (value is None or value > limit):
                errors.append({"step": index, "budget": budget, "limit": limit, "actual": value,
                               "code": "missing_metric" if value is None else "over_budget"})
        steps.append(step)
        previous, cached = selected, current
    return {
        "ok": not errors, "steps": steps, "peak": peak, "budget_errors": errors,
        **({"basis_target": basis_target} if basis_target else {}),
        "batch_points": batch_points, "cache_scope": cache_scope, "unique_glbs": len(assets.keys() | actor_files),
        **({"actors": layer} if layer else {}),
        "total_load_bytes": sum(step["load_bytes"] for step in steps),
        "limitations": "Estimates for all resident placements, no visibility culling or extra passes. "
                       "Batching assumes compatible point-cell prototypes. Residency counts mipmapped textures "
                       "only. Staging includes outgoing and incoming textures together, not decoder scratch space. "
                       "Loading counts JSON and GLB payloads for both residency and optional tier changes, "
                       "not the index, repeated hash reads, USD or protocol overhead. "
                       "No device timing. Unknown costs are null and fail requested limits.",
    }

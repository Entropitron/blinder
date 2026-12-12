# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline cost model for a sequence of runtime cell loads, not a frame timer."""

from collections import Counter
import hashlib
import re

from . import export, realtime, world


METRICS = ("cells", "instances", "collision_boxes", "draws", "triangles",
           "resident_bytes", "staging_bytes", "load_bytes")


def _asset(root, name):
    if not re.fullmatch(r"[0-9a-f]{64}\.glb", name):
        raise ValueError(f"Invalid world GLB name: {name}")
    path = root / name
    if not path.is_file() or export._sha256_file(path) != name[:-4]:
        raise ValueError(f"Missing or stale world GLB: {name}")
    report = realtime.analyze(path)
    if report["errors"]:
        raise ValueError(f"Cannot measure {name}: {report['errors'][:3]}")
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


def _cell(root, entry, data, assets, batch_points):
    counts = Counter()
    boxes = 0
    for placement in data["instances"]:
        prototype = data["prototypes"][placement["prototype"]]
        name = prototype["glb"]
        if name not in assets:
            assets[name] = _asset(root, name)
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


def analyze(world_dir, load_aabbs, *, budgets=None, batch_points=False, cache_scope="world"):
    """Scan each cell once and analyze only GLBs reached by at least one load box."""
    root, manifest = world._load_manifest(world_dir)
    loads = [world._load_box(box) for box in load_aabbs]
    selections = [set() for _ in loads]
    cells, assets = {}, {}
    for entry in manifest["cells"]:
        published = world._published_bounds(root, entry, include_payload=True)
        key = entry["key"]
        if published is None:
            raise ValueError(f"Stale cell {key}; rebuild before budgeting")
        for box, selected in zip(loads, selections):
            if published["resident"] or world._overlaps(box, published["bounds"]):
                if key not in cells:
                    cells[key] = _cell(root, entry, published["payload"], assets, batch_points)
                selected.add(key)

    previous, cached = set(), set()
    steps, errors = [], []
    peak = dict.fromkeys(METRICS, 0)
    for index, selected in enumerate(selections):
        added = selected - previous
        # Whole-world loaders can keep one copy across adjacent cells. A
        # loader instantiating each cell independently cannot assume reuse.
        current = {(key if cache_scope == "cell" else None, name)
                   for key in selected for name in cells[key]["assets"]}
        step = {metric: _sum(cells[k][metric] for k in selected)
                for metric in ("instances", "collision_boxes", "draws", "triangles")}
        step.update(
            cells=len(selected), load=sorted(added), unload=sorted(previous - selected),
            # A count alone cannot detect applying a step to a different set
            # of equally many cells. Keys are fixed-width lowercase hex.
            prior_sha256=hashlib.sha256("".join(sorted(previous)).encode("ascii")).hexdigest(),
            resident_bytes=_sum(assets[name]["resident_bytes"] for _, name in current),
            # apply_delta retains every outgoing cell until the entire load succeeds.
            staging_bytes=_sum(assets[name]["resident_bytes"] for _, name in current | cached),
            load_bytes=(sum(cells[k]["json_bytes"] for k in added)
                        + sum(assets[name]["bytes"] for _, name in current - cached)),
        )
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
        "batch_points": batch_points, "cache_scope": cache_scope, "unique_glbs": len(assets),
        "total_load_bytes": sum(step["load_bytes"] for step in steps),
        "limitations": "Estimates for all resident placements, no visibility culling or extra passes. "
                       "Batching assumes compatible point-cell prototypes. Residency counts mipmapped textures "
                       "only. Staging includes outgoing and incoming textures together, not decoder scratch space. "
                       "Loading counts new cell JSON and GLBs, not the index, USD or protocol overhead. "
                       "No device timing. Unknown costs are null and fail requested limits.",
    }

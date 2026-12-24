# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import a SkinTokens or UniRig prediction into the current scene.

``load_prediction`` is pure Python and does not import ``blinder``. Tests use
that function without a Blinder binary. ``apply_prediction`` builds an
armature from the predicted joints and binds it to a mesh.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

PROP = "blinder_neural_rig"
MIN_INFLUENCES = 1
MAX_INFLUENCES = 8
DEFAULT_INFLUENCES = 4


def _fail(message: str) -> None:
    raise ValueError(message)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _vec3(value: Any, label: str) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail(f"{label} must be a 3-vector")
    coords = []
    for item in value:
        if not _finite(item):
            _fail(f"{label} must be a finite 3-vector")
        coords.append(float(item))
    return coords


def _prediction_path(path: str | Path) -> Path:
    if not isinstance(path, (str, Path)) or not str(path).strip():
        _fail("prediction path must be a non-empty string")
    target = Path(path)
    if target.is_dir():
        candidate = target / "rig.json"
        if not candidate.is_file():
            _fail(f"Job directory {target} has no rig.json")
        return candidate
    if target.is_file():
        return target
    _fail(f"Prediction is not a file or job directory: {target}")
    raise AssertionError("unreachable")


def load_prediction(path: str | Path) -> dict[str, Any]:
    """Read and validate a neural-rig prediction. No Blinder import."""
    source = _prediction_path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail(f"Prediction JSON is invalid: {source} ({exc})")
    if not isinstance(document, dict):
        _fail("Prediction must be a JSON object")
    version = document.get("version", 1)
    if version != 1:
        _fail(f"Prediction version must be 1, got {version!r}")
    up = document.get("up", "z")
    if up != "z":
        _fail("Prediction joints must be Z-up")
    hint = document.get("template_hint", "auto")
    if hint is not None and not isinstance(hint, str):
        _fail("template_hint must be a string")
    joints = document.get("joints")
    if not isinstance(joints, list) or not joints:
        _fail("Prediction has no joints")
    cleaned: list[dict[str, Any]] = []
    names: list[str] = []
    seen: set[str] = set()
    for index, joint in enumerate(joints):
        if not isinstance(joint, dict):
            _fail(f"joints[{index}] must be an object")
        name = joint.get("name")
        if not isinstance(name, str) or not name.strip():
            _fail(f"joints[{index}].name must be a non-empty string")
        name = name.strip()
        if name in seen:
            _fail(f"Duplicate joint name {name!r}")
        seen.add(name)
        names.append(name)
        parent = joint.get("parent")
        if parent is not None:
            if not isinstance(parent, str) or not parent.strip():
                _fail(f"joints[{index}].parent must be a bone name or null")
            parent = parent.strip()
            if parent == name:
                _fail(f"Joint {name!r} cannot parent itself")
        head = _vec3(joint.get("head"), f"joints[{index}].head")
        tail = _vec3(joint.get("tail"), f"joints[{index}].tail")
        if math.sqrt(sum((tail[i] - head[i]) ** 2 for i in range(3))) <= 1e-8:
            _fail(f"Joint {name!r} tail must differ from head")
        cleaned.append({"name": name, "parent": parent, "head": head, "tail": tail})
    known = set(names)
    for joint in cleaned:
        parent = joint["parent"]
        if parent is not None and parent not in known:
            _fail(f"Joint {joint['name']!r} parent {parent!r} is not in the prediction")
    pending = list(cleaned)
    placed: set[str] = set()
    while pending:
        progressed = False
        remain = []
        for joint in pending:
            parent = joint["parent"]
            if parent and parent not in placed:
                remain.append(joint)
                continue
            placed.add(joint["name"])
            progressed = True
        if not progressed:
            _fail("Prediction joints contain a parent cycle")
        pending = remain
    weights = document.get("weights")
    cleaned_weights = None
    if weights is not None:
        if not isinstance(weights, dict):
            _fail("weights must be an object")
        count = weights.get("vertex_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            _fail("weights.vertex_count must be a non-negative integer")
        influences = weights.get("influences")
        if not isinstance(influences, list) or len(influences) != count:
            _fail("weights.influences must be a list with one row per vertex")
        rows = []
        for index, row in enumerate(influences):
            if not isinstance(row, list):
                _fail(f"weights.influences[{index}] must be a list")
            parsed = []
            for item in row:
                if not isinstance(item, dict):
                    _fail(f"weights.influences[{index}] entries must be objects")
                bone = item.get("bone")
                weight = item.get("weight")
                if not isinstance(bone, str) or bone not in known:
                    _fail(f"weights.influences[{index}] names an unknown bone")
                if not _finite(weight) or float(weight) < 0.0:
                    _fail(f"weights.influences[{index}] weight must be a finite number >= 0")
                if float(weight) > 1e-8:
                    parsed.append({"bone": bone, "weight": float(weight)})
            rows.append(parsed)
        cleaned_weights = {"vertex_count": count, "influences": rows}
    return {
        "version": 1,
        "up": "z",
        "template_hint": hint if isinstance(hint, str) else "auto",
        "joints": cleaned,
        "weights": cleaned_weights,
        "path": str(source),
    }


def _limit_row(row: list[dict[str, Any]], cap: int) -> dict[str, float]:
    merged: dict[str, float] = {}
    for item in row:
        merged[item["bone"]] = merged.get(item["bone"], 0.0) + float(item["weight"])
    ranked = sorted(merged.items(), key=lambda pair: (-pair[1], pair[0]))[:cap]
    total = math.fsum(weight for _, weight in ranked)
    if total <= 1e-8:
        return {}
    values = [(name, weight / total) for name, weight in ranked]
    best = max(range(len(values)), key=lambda index: values[index][1])
    adjusted = [weight for _, weight in values]
    adjusted[best] += 1.0 - math.fsum(adjusted)
    return {values[index][0]: adjusted[index] for index in range(len(values)) if adjusted[index] > 1e-8}


def _write_weights(mesh: Any, rows: list[dict[str, float]], bone_names: list[str]) -> None:
    existing = {group.name: group for group in mesh.vertex_groups}
    for name in bone_names:
        if name not in existing:
            existing[name] = mesh.vertex_groups.new(name=name)
    indexes = list(range(len(mesh.data.vertices)))
    for name in bone_names:
        if indexes:
            existing[name].remove(indexes)
    for index, row in enumerate(rows):
        for name, weight in row.items():
            if weight > 1e-8 and name in existing:
                existing[name].add([int(index)], float(weight), "REPLACE")


def apply_prediction(
    mesh: str,
    prediction: str,
    *,
    name: str | None = None,
    max_influences: int = DEFAULT_INFLUENCES,
) -> dict[str, Any]:
    """Create an armature from a prediction and bind it to ``mesh``."""
    if not isinstance(mesh, str) or not mesh.strip():
        _fail("mesh must name a mesh object")
    if isinstance(max_influences, bool) or not isinstance(max_influences, int):
        _fail("max_influences must be an integer")
    if not MIN_INFLUENCES <= max_influences <= MAX_INFLUENCES:
        _fail(f"max_influences must be an integer from {MIN_INFLUENCES} to {MAX_INFLUENCES}")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        _fail("name must be a non-empty string")
    try:
        document = load_prediction(prediction)
    except ValueError:
        raise
    import blinder
    from blinder.rigging import bind_skinned, create_armature

    obj = blinder.data.objects.get(mesh)
    if obj is None or obj.type != "MESH":
        _fail(f"Mesh {mesh!r} was not found")
    if len(obj.data.vertices) == 0:
        _fail(f"Mesh {mesh!r} has no vertices")
    rig_name = name.strip() if isinstance(name, str) else f"{obj.name}_Rig"
    bones = []
    for joint in document["joints"]:
        bones.append({
            "name": joint["name"],
            "parent": joint["parent"],
            "head": joint["head"],
            "tail": joint["tail"],
        })
    created = create_armature(rig_name, bones, replace=True)
    arm = blinder.data.objects[created["armature"]]
    weights = document.get("weights")
    vertex_count = len(obj.data.vertices)
    weighted = False
    method = "proximity"
    if (
        isinstance(weights, dict)
        and weights.get("vertex_count") == vertex_count
        and isinstance(weights.get("influences"), list)
    ):
        rows = [_limit_row(row, max_influences) for row in weights["influences"]]
        if any(rows):
            bind_skinned(obj, arm, method="nearest_bone", max_influences=max_influences)
            _write_weights(obj, rows, [joint["name"] for joint in document["joints"]])
            weighted = True
            method = "predicted"
    if not weighted:
        bind_skinned(obj, arm, method="nearest_bone", max_influences=max_influences)
        method = "proximity"
    arm[PROP] = json.dumps({
        "mesh": obj.name,
        "prediction": document["path"],
        "template_hint": document["template_hint"],
        "joints": len(document["joints"]),
        "weighted": weighted,
        "method": method,
        "max_influences": max_influences,
    })
    from blinder import api

    api.sync()
    return {
        "ok": True,
        "mesh": obj.name,
        "armature": arm.name,
        "joints": len(document["joints"]),
        "weighted": weighted,
        "template_hint": document["template_hint"],
    }

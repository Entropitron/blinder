# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Place template joints from mesh vertices."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

try:
    from .templates import TemplateError, axis_vector, limits_payload
except ImportError:  # python joints.py
    from templates import TemplateError, axis_vector, limits_payload


class PlacementError(TemplateError):
    pass


def place_joints(
    template: dict[str, Any],
    points: np.ndarray,
    *,
    method: str = "hybrid",
    landmarks: dict[str, np.ndarray] | None = None,
    snap: bool = True,
    scale: float | None = None,
    up: np.ndarray | None = None,
    forward: np.ndarray | None = None,
) -> dict[str, Any]:
    """Return armature bone specs in template order, plus a placement report."""
    coords = np.asarray(points, dtype=np.float64)
    if coords.ndim != 2 or coords.shape[1] != 3 or len(coords) == 0 or not np.isfinite(coords).all():
        raise PlacementError("INVALID_PARAM", "Joint placement needs finite mesh vertices.", "mesh", {})
    if method not in ("landmarks", "proportions", "hybrid"):
        raise PlacementError(
            "INVALID_PARAM",
            "placement.method must be landmarks, proportions, or hybrid.",
            "placement.method",
            {"valid": ["landmarks", "proportions", "hybrid"]},
        )
    lo = coords.min(axis=0)
    hi = coords.max(axis=0)
    size = np.maximum(hi - lo, 1e-8)
    bbox = {"min": lo, "max": hi, "size": size}
    supplied = landmarks or {}
    missing, required_missing = _landmark_report(template, supplied)
    if method == "landmarks" and required_missing:
        raise PlacementError(
            "LANDMARK_MISSING",
            "Required landmarks are missing: " + ", ".join(required_missing) + ".",
            "placement.landmarks",
            {"missing": required_missing},
        )
    up_vec = _unit(up) if up is not None else np.array(axis_vector(str(template.get("up", "z")), "up"))
    forward_vec = _unit(forward) if forward is not None else np.array(axis_vector(str(template.get("forward", "+y")), "forward"))
    positions: dict[str, np.ndarray] = {}
    estimated: list[str] = []
    used: list[str] = []
    for joint in template["joints"]:
        position, was_estimated, used_name = _resolve(joint, template, bbox, positions, supplied, method)
        positions[joint["name"]] = position
        if was_estimated:
            estimated.append(joint["name"])
        if used_name:
            used.append(used_name)
    if scale is not None:
        center = (lo + hi) * 0.5
        for name, position in positions.items():
            positions[name] = center + (position - center) * float(scale)
    shift_max = 0.0
    snapped = 0
    if snap:
        diagonal = float(np.linalg.norm(size))
        for joint in template["joints"]:
            name = joint["name"]
            parent = joint.get("parent")
            direction = None
            if parent and parent in positions:
                direction = positions[name] - positions[parent]
            updated, shift = _snap(coords, positions[name], direction, diagonal)
            if shift > 1e-6:
                snapped += 1
            shift_max = max(shift_max, shift)
            positions[name] = updated
    bones = _bones(template, positions, bbox, up_vec, forward_vec)
    outside = _outside(coords, positions, float(np.linalg.norm(size)))
    return {
        "bones": bones,
        "positions": {name: _vec(position) for name, position in positions.items()},
        "placement": {
            "method": "proportions" if method == "proportions" or (method == "hybrid" and not used) else method,
            "estimated_joints": estimated,
            "snapped": int(snapped),
            "medial_shift_m_max": float(shift_max),
        },
        "landmarks_used": used,
        "landmarks_missing": missing,
        "outside": outside,
    }


def _landmark_report(template: dict[str, Any], supplied: dict[str, np.ndarray]) -> tuple[list[str], list[str]]:
    missing = []
    required = []
    for landmark in template.get("landmarks") or []:
        if not isinstance(landmark, dict) or not isinstance(landmark.get("name"), str):
            continue
        if landmark["name"] in supplied:
            continue
        missing.append(landmark["name"])
        if not landmark.get("optional", False):
            required.append(landmark["name"])
    return missing, required


def _resolve(
    joint: dict[str, Any],
    template: dict[str, Any],
    bbox: dict[str, np.ndarray],
    positions: dict[str, np.ndarray],
    landmarks: dict[str, np.ndarray],
    method: str,
) -> tuple[np.ndarray, bool, str | None]:
    rule = joint["rest"]["rule"]
    args = joint["rest"].get("args") or {}
    name = joint["name"]
    if name in landmarks and method != "proportions":
        return np.array(landmarks[name], dtype=np.float64), False, name
    if rule == "landmark":
        landmark_name = str(args.get("name") or name)
        if landmark_name in landmarks and method != "proportions":
            return np.array(landmarks[landmark_name], dtype=np.float64), False, landmark_name
        if isinstance(args.get("proportion"), dict):
            return _proportion(args["proportion"], bbox), True, None
        proportions = template.get("proportions") or {}
        if name in proportions and isinstance(proportions[name], dict):
            return _proportion(proportions[name], bbox), True, None
        return _proportion({"x": 0.5, "y": 0.5, "z": 0.5}, bbox), True, None
    if rule in ("proportion", "medial"):
        return _proportion(args, bbox), True, None
    if rule == "between":
        return _between(name, args, positions), True, None
    if rule == "offset":
        return _offset(name, args, positions, bbox), True, None
    raise PlacementError("INVALID_PARAM", f"Joint {name} has unknown rest rule {rule!r}.", "rest.rule", {})


def _proportion(args: dict[str, Any], bbox: dict[str, np.ndarray]) -> np.ndarray:
    fractions = np.array([float(args.get("x", 0.5)), float(args.get("y", 0.5)), float(args.get("z", 0.5))], dtype=np.float64)
    if not np.isfinite(fractions).all():
        raise PlacementError("INVALID_PARAM", "proportion args must be finite numbers.", "rest.args", {})
    return bbox["min"] + fractions * bbox["size"]


def _between(name: str, args: dict[str, Any], positions: dict[str, np.ndarray]) -> np.ndarray:
    try:
        start = positions[args["a"]]
        end = positions[args["b"]]
    except KeyError as exc:
        raise PlacementError(
            "INVALID_PARAM",
            f"Joint {name} between-rule names a joint that is not placed yet.",
            "rest.args",
            {},
        ) from exc
    weight = float(args.get("t", 0.5))
    return start * (1.0 - weight) + end * weight


def _offset(name: str, args: dict[str, Any], positions: dict[str, np.ndarray], bbox: dict[str, np.ndarray]) -> np.ndarray:
    try:
        base = positions[args["joint"]]
    except KeyError as exc:
        raise PlacementError(
            "INVALID_PARAM",
            f"Joint {name} offset-rule names a joint that is not placed yet.",
            "rest.args",
            {},
        ) from exc
    delta = np.asarray(args.get("delta") or [0.0, 0.0, 0.0], dtype=np.float64)
    if delta.shape != (3,) or not np.isfinite(delta).all():
        raise PlacementError("INVALID_PARAM", f"Joint {name} offset delta must be a 3-vector.", "rest.args.delta", {})
    return base + delta * bbox["size"]


def _snap(points: np.ndarray, position: np.ndarray, direction: np.ndarray | None, diagonal: float) -> tuple[np.ndarray, float]:
    current = np.array(position, dtype=np.float64)
    start = np.array(current, copy=True)
    radius = max(0.08 * diagonal, 1e-4)
    limit = max(0.25 * diagonal, radius)
    axis = None
    if direction is not None and float(np.linalg.norm(direction)) > 1e-8:
        axis = direction / float(np.linalg.norm(direction))
    for _ in range(3):
        distance = np.linalg.norm(points - current, axis=1)
        mask = distance <= radius
        while int(mask.sum()) < 3 and radius < limit:
            radius = min(limit, radius * 1.6)
            mask = distance <= radius
        if int(mask.sum()) < 1:
            break
        centroid = points[mask].mean(axis=0)
        offset = centroid - current
        if axis is not None:
            offset = offset - axis * float(np.dot(offset, axis))
        length = float(np.linalg.norm(offset))
        cap = 0.5 * radius
        if length > cap > 0.0:
            offset = offset * (cap / length)
        current = current + offset
    return current, float(np.linalg.norm(current - start))


def _bones(
    template: dict[str, Any],
    positions: dict[str, np.ndarray],
    bbox: dict[str, np.ndarray],
    up: np.ndarray,
    forward: np.ndarray,
) -> list[dict[str, Any]]:
    successor: dict[str, str] = {}
    for chain in template.get("chains") or []:
        names = chain.get("joints") or []
        for left, right in zip(names, names[1:]):
            successor.setdefault(left, right)
    children: dict[str, list[str]] = {}
    for joint in template["joints"]:
        parent = joint.get("parent")
        if parent:
            children.setdefault(parent, []).append(joint["name"])
    minimum = max(1e-3, 0.02 * float(np.max(bbox["size"])))
    bones = []
    for joint in template["joints"]:
        name = joint["name"]
        head = positions[name]
        if name in successor and successor[name] in positions:
            tail = np.array(positions[successor[name]], copy=True)
        elif children.get(name):
            tail = np.array(positions[children[name][0]], copy=True)
        else:
            tail = head + _leaf_direction(joint, positions, up, forward) * minimum
        if float(np.linalg.norm(tail - head)) < 1e-4:
            tail = head + _unit(up) * max(minimum, 1e-3)
        bone: dict[str, Any] = {
            "name": name,
            "head": _vec(head),
            "tail": _vec(tail),
            "roll": math.radians(float(joint.get("roll_deg", 0.0))),
            "connected": False,
            "rotation_mode": "XYZ",
        }
        if joint.get("parent"):
            bone["parent"] = joint["parent"]
        limits = limits_payload(joint)
        if limits:
            bone["limits"] = limits
        bones.append(bone)
    return bones


def _leaf_direction(
    joint: dict[str, Any],
    positions: dict[str, np.ndarray],
    up: np.ndarray,
    forward: np.ndarray,
) -> np.ndarray:
    rule = joint.get("length_rule") or "continue"
    if rule == "up":
        return _unit(up)
    if rule == "forward":
        return _unit(forward)
    parent = joint.get("parent")
    if parent and parent in positions:
        incoming = positions[joint["name"]] - positions[parent]
        if float(np.linalg.norm(incoming)) > 1e-8:
            return _unit(incoming)
    return _unit(up)


def _outside(points: np.ndarray, positions: dict[str, np.ndarray], diagonal: float) -> list[str]:
    outside = []
    limit = max(0.35 * diagonal, 1e-3)
    for name, position in positions.items():
        if float(np.min(np.linalg.norm(points - position, axis=1))) > limit:
            outside.append(name)
    return outside


def _unit(vector: np.ndarray) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    length = float(np.linalg.norm(array))
    if length < 1e-8 or not np.isfinite(length):
        raise PlacementError("INVALID_PARAM", "A placement axis must be a non-zero 3-vector.", "placement.orientation", {})
    return array / length


def _vec(vector: np.ndarray) -> list[float]:
    return [float(vector[0]), float(vector[1]), float(vector[2])]


def _self_check() -> None:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent / "data" / "biped.json"
    template = json.loads(path.read_text(encoding="utf-8"))
    xs = np.linspace(-0.5, 0.5, 12)
    zs = np.linspace(0.0, 1.4, 16)
    cloud = [[0.0, 0.0, z] for z in zs]
    cloud += [[x, 0.0, 1.05] for x in xs]
    cloud += [[-0.08, 0.0, z] for z in np.linspace(0.05, 0.5, 8)]
    cloud += [[0.08, 0.0, z] for z in np.linspace(0.05, 0.5, 8)]
    report = place_joints(template, np.array(cloud, dtype=np.float64))
    names = [bone["name"] for bone in report["bones"]]
    if names != [joint["name"] for joint in template["joints"]]:
        raise SystemExit(f"order {names}")
    for bone in report["bones"]:
        head = np.array(bone["head"])
        tail = np.array(bone["tail"])
        if not np.isfinite(head).all() or float(np.linalg.norm(tail - head)) < 1e-4:
            raise SystemExit(bone)
    if "forearm_l" not in names or report["placement"]["snapped"] < 1:
        raise SystemExit(report["placement"])
    custom = {
        "name": "inline",
        "version": 1,
        "up": "z",
        "forward": "+y",
        "symmetry": "none",
        "joints": [
            {"name": "root", "parent": None, "rest": {"rule": "proportion", "args": {"x": 0.0, "y": 0.5, "z": 0.5}}},
            {"name": "mid", "parent": "root", "rest": {"rule": "between", "args": {"a": "root", "b": "tip", "t": 0.5}}},
            {"name": "tip", "parent": "mid", "rest": {"rule": "proportion", "args": {"x": 1.0, "y": 0.5, "z": 0.5}}},
        ],
        "chains": [{"name": "arm", "joints": ["root", "mid", "tip"]}],
    }
    try:
        place_joints(custom, np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64), snap=False)
    except PlacementError:
        pass
    else:
        raise SystemExit("between-rule should reject a joint that is not placed yet")
    custom["joints"][1]["rest"]["args"] = {"a": "root", "b": "tip", "t": 0.5}
    custom["joints"] = [custom["joints"][0], custom["joints"][2], custom["joints"][1]]
    # tip is still after mid in this swap... rebuild a valid order: root, tip, mid is invalid
    # because mid's parent is root (ok) but between needs tip first. Put tip before mid and
    # parent mid to root so the parent exists, with the chain still root-mid-tip.
    custom["joints"] = [
        {"name": "root", "parent": None, "rest": {"rule": "proportion", "args": {"x": 0.0, "y": 0.5, "z": 0.5}}},
        {"name": "tip", "parent": "root", "rest": {"rule": "proportion", "args": {"x": 1.0, "y": 0.5, "z": 0.5}}},
        {"name": "mid", "parent": "root", "rest": {"rule": "between", "args": {"a": "root", "b": "tip", "t": 0.5}}},
    ]
    placed = place_joints(custom, np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64), snap=False)
    mid = placed["positions"]["mid"]
    if abs(mid[0] - 0.5) > 1e-6:
        raise SystemExit(mid)
    print(f"joints ok: {len(names)} biped bones, snapped {report['placement']['snapped']}")


if __name__ == "__main__":
    _self_check()

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pose library, FK, IK, and posed-sculpt rest mapping.

Library entries are template-relative JSON: a template name and local XYZ
rotations in degrees against that template's rest. Stock poses live under
``data/poses``. Saved poses are written under the runtime output directory
``blinder_out/poses/<template>/<name>.pose.json`` and indexed in
``blinder_out/poses/index.json``.

FK writes pose-bone rotations through ``blinder.set_pose``. IK calls
``blinder.rig_controls.add_ik``. Baking a pose for export stays
``blinder.rig_controls.bake_pose``.

``to_rest`` maps a posed-space edit by the inverse of linear blend skinning.
A vertex whose blended 3x3 has a singular value below ``SINGULAR_SIGMA`` and a
non-zero edit is refused (``SINGULAR_SKIN``).

``from_image`` takes keypoints the caller supplies. When keypoints are
missing and ``image`` is set, ``BLINDER_POSE_ESTIMATOR`` may point at a JSON
file of keypoints. This module does not run a model. A mocap_anything
``image_pose`` job can write that JSON. Without keypoints and without that
file, ``from_image`` returns ``ESTIMATOR_MISSING``.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from .weights import linear_blend_skin


DESCRIPTION = (
    "Pose a rig. action is exactly one of set, ik, library, from_image, evaluate, to_rest, reset. "
    "set writes pose-bone rotations (FK) through blinder.set_pose. pose names a library entry. "
    "ik calls blinder_add_ik. A target point creates an empty; a target string names an object. "
    "library save, list, load, apply, mirror, blend, retarget, and export store template-relative local rotations as JSON. "
    "from_image uses keypoints the caller supplies, or a JSON file named by BLINDER_POSE_ESTIMATOR. A missing estimator returns ESTIMATOR_MISSING. "
    "evaluate reports closed-mesh volume change and edge-stretch against rest. "
    "Defaults: volume loss 15 percent, stretch p99 1.6. "
    "to_rest maps a posed-space FLOAT_VECTOR edit back by the inverse of linear blend skinning "
    "and refuses a near-singular blended matrix (SINGULAR_SKIN). "
    "Baking for export is blinder_bake_pose. This tool does not modify that tool or blinder_add_ik."
)

VOLUME_LOSS_PCT = 15.0
STRETCH_P99_LIMIT = 1.6
REST_ROUNDTRIP_M = 1e-5
SINGULAR_SIGMA = 1e-5
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
_ACTIONS = ("set", "ik", "library", "from_image", "evaluate", "to_rest", "reset")
_LIBRARY_OPS = ("save", "load", "apply", "list", "delete", "mirror", "blend", "retarget", "export")
_MODES = ("absolute", "relative_to_rest", "additive")
_SPACES = ("local", "parent", "world")
_SET_KEYS = ("rig", "pose", "template", "bones", "mode", "blend", "mirror")
_IK_KEYS = ("rig", "targets", "iterations", "respect_limits")
_TARGET_KEYS = ("chain", "target", "pole", "weight", "keep_foot_planted")
_LIBRARY_KEYS = ("op", "rig", "name", "template", "tags", "from", "to", "weight", "path", "source", "target", "mapping")
_IMAGE_KEYS = ("rig", "mesh", "image", "camera", "mask", "keypoints", "views", "objective", "priors", "init", "max_iter", "restarts", "name")
_EVAL_KEYS = ("rig", "mesh", "output", "name", "space", "thresholds")
_REST_KEYS = ("rig", "mesh", "posed_deltas", "into")
_RESET_KEYS = ("rig", "bones")
_BONE_KEYS = ("bone", "rot_deg", "loc", "scale", "space")
_SIDE_PAIRS = (
    ("_l", "_r"),
    ("_L", "_R"),
    (".l", ".r"),
    (".L", ".R"),
    ("_left", "_right"),
    ("_Left", "_Right"),
)
_STOCK = Path(__file__).resolve().parent / "data" / "poses"

__all__ = [
    "DESCRIPTION",
    "PoseError",
    "REST_ROUNDTRIP_M",
    "SINGULAR_SIGMA",
    "STRETCH_P99_LIMIT",
    "VOLUME_LOSS_PCT",
    "bent_limb_report",
    "deformation_report",
    "limb_fixture",
    "map_to_rest",
    "mirror_channels",
    "pose",
    "prepare_from_image",
]


class PoseError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}


def pose(
    *,
    action: dict[str, Any] | None = None,
    dry_run: bool = False,
    verify: Any = None,
    checkpoint: Any = None,
    device: Any = None,
    threads: Any = None,
    seed: int = 0,
    request_id: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Run one ``blinder_pose`` action."""
    started = time.perf_counter()
    try:
        if extra:
            unknown = sorted(extra)
            _fail("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", unknown[0], {"valid_keys": ["action"]})
        if not isinstance(dry_run, bool):
            _fail("INVALID_PARAM", "dry_run must be a boolean.", "dry_run", {})
        if type(seed) is not int:
            _fail("INVALID_PARAM", "seed must be an integer.", "seed", {})
        if request_id is not None and not isinstance(request_id, str):
            _fail("INVALID_PARAM", "request_id must be a string.", "request_id", {})
        _checkpoint_name(checkpoint)
        if not isinstance(action, dict):
            _fail("INVALID_PARAM", "action must be an object with one of " + ", ".join(_ACTIONS) + ".", "action", {})
        unknown = sorted(set(action) - set(_ACTIONS))
        if unknown:
            _fail("INVALID_PARAM", f"Unknown action {unknown[0]!r}.", f"action.{unknown[0]}", {"valid": list(_ACTIONS)})
        chosen = [key for key in _ACTIONS if key in action]
        if len(chosen) != 1:
            _fail("INVALID_PARAM", "action needs exactly one of " + ", ".join(_ACTIONS) + ".", "action", {})
        key = chosen[0]
        body = action[key]
        if body is None:
            body = {}
        if not isinstance(body, dict):
            _fail("INVALID_PARAM", f"action.{key} must be an object.", f"action.{key}", {})
        warnings: list[dict[str, str]] = []
        if verify is not None:
            warnings.append({
                "code": "UNSUPPORTED_IN_V1",
                "message": "verify renders are not part of blinder_pose.",
            })
        _ = (device, threads)
        if key == "set":
            result = _set(body, dry_run=dry_run, warnings=warnings)
        elif key == "ik":
            result = _ik(body, dry_run=dry_run, warnings=warnings)
        elif key == "library":
            result = _library(body, dry_run=dry_run, warnings=warnings)
        elif key == "from_image":
            result = _from_image(body, dry_run=dry_run, warnings=warnings)
        elif key == "evaluate":
            result = _evaluate(body, dry_run=dry_run, warnings=warnings)
        elif key == "to_rest":
            result = _to_rest(body, dry_run=dry_run, warnings=warnings)
        else:
            result = _reset(body, dry_run=dry_run)
        if result.get("committed") and checkpoint is not False:
            label = checkpoint if isinstance(checkpoint, str) else f"pose {key}"
            result["checkpoint"] = _undo(label)
        return _envelope(result, request_id, seed, started, warnings)
    except PoseError as exc:
        return {
            "ok": False,
            "request_id": request_id,
            "committed": False,
            "warnings": [],
            "error": {
                "code": exc.code,
                "message": exc.message,
                "path": exc.path,
                "details": exc.details,
                "hint": exc.details.get("hint", ""),
            },
        }


def limb_fixture(angle_deg: float | None = None) -> dict[str, Any]:
    """Two-bone cylinder the pose proof skins. Faces are triangles."""
    bend = _stock_bend_deg() if angle_deg is None else float(angle_deg)
    positions, triangles = _cylinder()
    weights = _limb_weight_rows(positions[:, 0], float(positions[:, 0].max()))
    length = float(positions[:, 0].max())
    bones = [
        {"name": "upper", "head": [0.0, 0.0, 0.0], "tail": [length * 0.5, 0.0, 0.0], "roll": 0.0},
        {
            "name": "lower",
            "head": [length * 0.5, 0.0, 0.0],
            "tail": [length, 0.0, 0.0],
            "parent": "upper",
            "connected": True,
            "roll": 0.0,
        },
    ]
    return {
        "vertices": [[float(v) for v in row] for row in positions],
        "faces": [[int(i) for i in face] for face in triangles],
        "bones": bones,
        "locks": _locks(weights),
        "angle_deg": float(bend),
        "vertex_count": int(len(positions)),
        "template": "limb",
        "pose": "bend",
    }


def bent_limb_report(angle_deg: float | None = None) -> dict[str, Any]:
    """Volume, stretch, and ``to_rest`` error for the two-bone cylinder. No Blender."""
    bend = _stock_bend_deg() if angle_deg is None else float(angle_deg)
    positions, triangles = _cylinder()
    rows = _limb_weight_rows(positions[:, 0], float(positions[:, 0].max()))
    index, weight = _rows_to_arrays(rows, ["upper", "lower"])
    rest_mats, pose_mats = _hinge_mats(float(positions[:, 0].max()) * 0.5, bend)
    posed = linear_blend_skin(positions, index, weight, rest_mats, pose_mats)
    blend = _blend_matrices(index, weight, rest_mats, pose_mats)
    direct = _apply_blend(positions, blend)
    match = float(np.max(np.linalg.norm(posed - direct, axis=1)))
    report = deformation_report(positions, posed, triangles)
    deltas = np.zeros_like(positions)
    tip = int(np.argmax(positions[:, 0]))
    deltas[tip, 1] = 0.002
    mapped = map_to_rest(positions, blend, deltas)
    report.update({
        "vertex_count": int(len(positions)),
        "angle_deg": float(bend),
        "lbs_match_m": match,
        "to_rest_max_err_m": float(mapped["max_err_m"]),
        "singular_verts": int(mapped["singular_verts"]),
        "roundtrip_m": REST_ROUNDTRIP_M,
    })
    return report


def deformation_report(
    rest: np.ndarray,
    posed: np.ndarray,
    triangles: np.ndarray,
    *,
    volume_limit: float = VOLUME_LOSS_PCT,
    stretch_limit: float = STRETCH_P99_LIMIT,
) -> dict[str, Any]:
    """Closed-volume change and edge-length ratios of a posed mesh against rest.

    The volume sum is the same tetrahedron formula as ``sculpt.mesh.signed_volume``.
    Stretch is posed edge length over rest edge length.
    """
    rest_p = np.asarray(rest, dtype=np.float64)
    posed_p = np.asarray(posed, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    closed = _closed(tris)
    rest_v = _signed_volume(rest_p, tris)
    posed_v = _signed_volume(posed_p, tris)
    if rest_v < 0.0:
        rest_v = -rest_v
        posed_v = -posed_v
    valid = bool(closed and rest_v > 1e-12)
    loss = 100.0 * (rest_v - posed_v) / rest_v if valid else 0.0
    ratios = _edge_ratios(rest_p, posed_p, tris)
    if len(ratios):
        p50 = float(np.quantile(ratios, 0.50))
        p99 = float(np.quantile(ratios, 0.99))
        peak = float(np.max(ratios))
    else:
        p50 = p99 = peak = 1.0
    disp = np.linalg.norm(posed_p - rest_p, axis=1)
    return {
        "volume_loss_pct": float(loss),
        "volume_rest_m3": float(rest_v),
        "volume_posed_m3": float(posed_v),
        "volume_valid": valid,
        "stretch_p50": p50,
        "stretch_p99": p99,
        "stretch_max": peak,
        "max_disp_m": float(np.max(disp)) if len(disp) else 0.0,
        "volume_ok": bool(valid and abs(loss) <= float(volume_limit)),
        "stretch_ok": bool(p99 <= float(stretch_limit)),
        "tolerances": {"volume_loss_pct": float(volume_limit), "stretch_p99": float(stretch_limit)},
    }


def map_to_rest(
    rest: np.ndarray,
    blend: np.ndarray,
    deltas: np.ndarray,
    *,
    sigma: float = SINGULAR_SIGMA,
) -> dict[str, Any]:
    """Invert linear blend skinning for posed-space deltas.

    ``blend`` is ``(N, 4, 4)``. A vertex with a non-zero delta whose smallest
    singular value is below ``sigma`` raises ``SINGULAR_SKIN``.
    """
    rest_p = np.asarray(rest, dtype=np.float64)
    mats = np.asarray(blend, dtype=np.float64)
    delta = np.asarray(deltas, dtype=np.float64)
    if rest_p.shape != delta.shape or mats.shape != (len(rest_p), 4, 4):
        raise PoseError("INVALID_PARAM", "to_rest inputs must align per vertex.", "action.to_rest", {})
    singular = _singular_mask(mats, sigma)
    moved = np.linalg.norm(delta, axis=1) > 1e-12
    bad = singular & moved
    if np.any(bad):
        indices = [int(i) for i in np.nonzero(bad)[0][:32]]
        raise PoseError(
            "SINGULAR_SKIN",
            f"{int(bad.sum())} vertices have a near-singular skin matrix and a posed edit.",
            "action.to_rest.posed_deltas",
            {
                "singular_verts": int(bad.sum()),
                "vertices": indices,
                "hint": "lower the pose angle or fix weights",
            },
        )
    posed = _apply_blend(rest_p, mats)
    edited = posed + delta
    recovered = rest_p.copy()
    safe = ~singular
    if np.any(safe & moved):
        chosen = safe & moved
        recovered[chosen] = _apply_blend(edited[chosen], np.linalg.inv(mats[chosen]))
    reposed = posed.copy()
    if np.any(safe & moved):
        chosen = safe & moved
        reposed[chosen] = _apply_blend(recovered[chosen], mats[chosen])
    err = np.linalg.norm(reposed - edited, axis=1)
    return {
        "rest": recovered,
        "rest_delta": recovered - rest_p,
        "max_err_m": float(np.max(err)) if len(err) else 0.0,
        "singular_verts": int(np.count_nonzero(singular)),
    }


def mirror_channels(bones: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Swap left/right bone names and mirror local XYZ rotations.

    Euler Y and Z flip sign. Quaternion Y and Z flip sign. Location X flips
    sign. A bone with no side suffix keeps its name and the same sign flips,
    which is how a centered hinge stays a hinge.
    """
    mirrored: dict[str, dict[str, Any]] = {}
    for name, channels in bones.items():
        dest = _mirror_name(name) or name
        mirrored[dest] = _mirror_one(channels)
    return mirrored


def prepare_from_image(body: dict[str, Any]) -> dict[str, Any]:
    """Solve local rotations from supplied keypoints. No in-process estimator and no scene edit."""
    _keys(body, "action.from_image", _IMAGE_KEYS)
    keypoints = body.get("keypoints")
    views = body.get("views") or []
    if views is not None and not isinstance(views, list):
        _fail("INVALID_PARAM", "views must be a list.", "action.from_image.views", {})
    estimator_request = isinstance(keypoints, dict) and "estimator" in keypoints
    missing = keypoints is None or estimator_request
    if missing and body.get("image"):
        loaded = _keypoints_from_estimator_file()
        if loaded is not None:
            keypoints = loaded
            missing = False
            estimator_request = False
    if estimator_request or (missing and body.get("image")):
        _fail(
            "ESTIMATOR_MISSING",
            "A keypoint estimator is not part of v1. Pass keypoints, or set "
            "BLINDER_POSE_ESTIMATOR to a JSON file. A mocap_anything image_pose "
            "job can write keypoints JSON.",
            "action.from_image.keypoints",
            {
                "hint": "pass keypoints: [{joint, image_px, conf?}] or set BLINDER_POSE_ESTIMATOR",
                "estimator": keypoints.get("estimator") if isinstance(keypoints, dict) else None,
            },
        )
    packets = []
    if keypoints is not None:
        packets.append(_parse_keypoints(keypoints, "action.from_image.keypoints"))
    for index, view in enumerate(views):
        if not isinstance(view, dict):
            _fail("INVALID_PARAM", "each view must be an object.", f"action.from_image.views[{index}]", {})
        if "keypoints" in view:
            packets.append(_parse_keypoints(view["keypoints"], f"action.from_image.views[{index}].keypoints"))
    if not packets:
        _fail(
            "INVALID_PARAM",
            "from_image needs keypoints. An estimator is not part of v1. "
            "A mocap_anything image_pose job can write keypoints JSON.",
            "action.from_image.keypoints",
            {"hint": "pass keypoints: [{joint, image_px, conf?}]"},
        )
    solved = [_solve_chain(packet) for packet in packets]
    first = solved[0]
    ambiguous = True
    if len(solved) >= 2:
        ambiguous = _views_disagree(solved)
    return {
        "bones": first["bones"],
        "keypoint_error_px": float(first["keypoint_error_px"]),
        "ambiguous": bool(ambiguous),
        "restarts": [{"loss": float(item["keypoint_error_px"]), "depth_m": 0.0} for item in solved],
    }


def _blend_matrices(
    bone_index: np.ndarray,
    bone_weight: np.ndarray,
    rest_mats: np.ndarray,
    pose_mats: np.ndarray,
) -> np.ndarray:
    rest = np.asarray(rest_mats, dtype=np.float64)
    pose = np.asarray(pose_mats, dtype=np.float64)
    try:
        skin = pose @ np.linalg.inv(rest)
    except np.linalg.LinAlgError as exc:
        raise PoseError(
            "SINGULAR_SKIN",
            "A rest bone matrix is singular.",
            "action.to_rest",
            {"hint": "lower the pose angle or fix weights"},
        ) from exc
    index = np.asarray(bone_index, dtype=np.int32)
    weight = np.asarray(bone_weight, dtype=np.float64)
    blend = np.zeros((len(index), 4, 4), dtype=np.float64)
    for slot in range(index.shape[1]):
        blend += weight[:, slot, None, None] * skin[index[:, slot]]
    empty = np.sum(weight, axis=1) <= 1e-12
    if np.any(empty):
        blend[empty] = np.eye(4)
    return blend


def _apply_blend(points: np.ndarray, blend: np.ndarray) -> np.ndarray:
    homo = np.concatenate([points, np.ones((len(points), 1), dtype=np.float64)], axis=1)
    posed = np.einsum("nij,nj->ni", blend, homo)
    return posed[:, :3]


def _singular_mask(blend: np.ndarray, sigma: float) -> np.ndarray:
    linear = blend[:, :3, :3]
    values = np.linalg.svd(linear, compute_uv=False)
    return values[:, -1] < float(sigma)


def _signed_volume(positions: np.ndarray, triangles: np.ndarray) -> float:
    if len(triangles) == 0:
        return 0.0
    a = positions[triangles[:, 0]]
    b = positions[triangles[:, 1]]
    c = positions[triangles[:, 2]]
    return float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6.0)


def _edge_keys(triangles: np.ndarray) -> np.ndarray:
    pairs = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]], axis=0)
    low = np.minimum(pairs[:, 0], pairs[:, 1])
    high = np.maximum(pairs[:, 0], pairs[:, 1])
    return np.stack([low, high], axis=1)


def _closed(triangles: np.ndarray) -> bool:
    if len(triangles) == 0:
        return False
    _, counts = np.unique(_edge_keys(np.asarray(triangles, dtype=np.int64)), axis=0, return_counts=True)
    return bool(counts.size) and bool(np.all(counts == 2))


def _edge_ratios(rest: np.ndarray, posed: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    if len(triangles) == 0:
        return np.zeros((0,), dtype=np.float64)
    edges = np.unique(_edge_keys(np.asarray(triangles, dtype=np.int64)), axis=0)
    rest_len = np.linalg.norm(rest[edges[:, 1]] - rest[edges[:, 0]], axis=1)
    posed_len = np.linalg.norm(posed[edges[:, 1]] - posed[edges[:, 0]], axis=1)
    valid = rest_len > 1e-8
    return posed_len[valid] / rest_len[valid]


def _cylinder(radius: float = 0.03, length: float = 0.2, segments: int = 6, rings: int = 4) -> tuple[np.ndarray, np.ndarray]:
    positions: list[tuple[float, float, float]] = []
    for ring in range(rings + 1):
        x = length * ring / rings
        for seg in range(segments):
            ang = 2.0 * math.pi * seg / segments
            positions.append((x, radius * math.cos(ang), radius * math.sin(ang)))
    start = len(positions)
    positions.append((0.0, 0.0, 0.0))
    end = len(positions)
    positions.append((length, 0.0, 0.0))
    triangles: list[tuple[int, int, int]] = []
    for ring in range(rings):
        for seg in range(segments):
            nxt = (seg + 1) % segments
            a = ring * segments + seg
            b = ring * segments + nxt
            c = (ring + 1) * segments + nxt
            d = (ring + 1) * segments + seg
            triangles.append((a, b, c))
            triangles.append((a, c, d))
    for seg in range(segments):
        nxt = (seg + 1) % segments
        triangles.append((start, nxt, seg))
        triangles.append((end, rings * segments + seg, rings * segments + nxt))
    return np.array(positions, dtype=np.float64), np.array(triangles, dtype=np.int64)


def _limb_weight_rows(xs: np.ndarray, length: float) -> list[dict[str, float]]:
    joint = 0.5 * length
    band = 0.15 * length
    span = max(2.0 * band, 1e-8)
    raw = np.clip((xs - (joint - band)) / span, 0.0, 1.0)
    smooth = raw * raw * (3.0 - 2.0 * raw)
    rows = []
    for value in smooth:
        rows.append(_weight_pair(float(value)))
    return rows


def _weight_pair(lower: float) -> dict[str, float]:
    snapped = round(float(lower), 6)
    if snapped <= 0.0:
        return {"upper": 1.0}
    if snapped >= 1.0:
        return {"lower": 1.0}
    upper = round(1.0 - snapped, 6)
    drift = 1.0 - (upper + snapped)
    if upper >= snapped:
        upper += drift
    else:
        snapped += drift
    pair = {}
    if upper > 1e-8:
        pair["upper"] = float(upper)
    if snapped > 1e-8:
        pair["lower"] = float(snapped)
    if not pair:
        return {"upper": 1.0}
    return pair


def _locks(rows: list[dict[str, float]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[tuple[str, float], ...], list[int]] = {}
    for index, row in enumerate(rows):
        key = tuple(sorted((name, float(weight)) for name, weight in row.items()))
        grouped.setdefault(key, []).append(index)
    locks = []
    for key, vertices in grouped.items():
        locks.append({
            "vertices": [int(index) for index in vertices],
            "weights": {name: float(weight) for name, weight in key},
        })
    return locks


def _rows_to_arrays(rows: list[dict[str, float]], names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    lookup = {name: index for index, name in enumerate(names)}
    index = np.zeros((len(rows), 4), dtype=np.int32)
    weight = np.zeros((len(rows), 4), dtype=np.float64)
    for vertex, row in enumerate(rows):
        items = sorted(row.items(), key=lambda item: -item[1])[:4]
        for slot, (name, value) in enumerate(items):
            index[vertex, slot] = lookup[name]
            weight[vertex, slot] = float(value)
    return index, weight


def _hinge_mats(joint: float, angle_deg: float) -> tuple[np.ndarray, np.ndarray]:
    angle = math.radians(angle_deg)
    c, s = math.cos(angle), math.sin(angle)
    rot = np.eye(4)
    rot[0, 0] = c
    rot[0, 1] = -s
    rot[1, 0] = s
    rot[1, 1] = c
    trans = np.eye(4)
    trans[0, 3] = joint
    rest = np.stack([np.eye(4), trans])
    pose = np.stack([np.eye(4), trans @ rot])
    return rest, pose


def _stock_bend_deg() -> float:
    document = _read_pose_file(_STOCK / "limb" / "bend.pose.json")
    rot = document["bones"]["lower"]["rot_deg"]
    return float(rot[0])


def _mirror_name(name: str) -> str | None:
    for left, right in _SIDE_PAIRS:
        if name.endswith(left):
            return name[: -len(left)] + right
        if name.endswith(right):
            return name[: -len(right)] + left
    return None


def _mirror_one(channels: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "rot_deg" in channels:
        rot = [float(v) for v in channels["rot_deg"]]
        out["rot_deg"] = [rot[0], -rot[1], -rot[2]]
    if "quat" in channels:
        quat = [float(v) for v in channels["quat"]]
        out["quat"] = [quat[0], quat[1], -quat[2], -quat[3]]
    if "loc" in channels:
        loc = [float(v) for v in channels["loc"]]
        out["loc"] = [-loc[0], loc[1], loc[2]]
    if "scale" in channels:
        out["scale"] = [float(v) for v in channels["scale"]]
    return out


def _keypoints_from_estimator_file() -> list[dict[str, Any]] | None:
    """Load keypoints from BLINDER_POSE_ESTIMATOR. Does not run a model."""
    raw = os.environ.get("BLINDER_POSE_ESTIMATOR", "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    payload = document
    if isinstance(document, dict) and "keypoints" in document:
        payload = document["keypoints"]
    converted = _coerce_keypoint_list(payload)
    if converted is None or len(converted) < 2:
        return None
    return converted


def _image_px_from_coords(coords: Any) -> list[Any] | None:
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None
    if len(coords) >= 3:
        # Z-up pose JSON: front view uses X across and Z up.
        return [coords[0], coords[2]]
    return [coords[0], coords[1]]


def _coerce_keypoint_list(payload: Any) -> list[dict[str, Any]] | None:
    if isinstance(payload, list):
        out = []
        for item in payload:
            if not isinstance(item, dict):
                return None
            joint = item.get("joint") or item.get("name")
            px = item.get("image_px")
            if px is None:
                coords = item.get("xyz") or item.get("position")
                px = _image_px_from_coords(coords)
            if not isinstance(joint, str) or not joint:
                return None
            if not isinstance(px, (list, tuple)) or len(px) < 2:
                return None
            out.append({"joint": joint, "image_px": [px[0], px[1]]})
        return out
    if isinstance(payload, dict):
        out = []
        for name, coords in payload.items():
            if not isinstance(name, str) or not name:
                return None
            if isinstance(coords, dict):
                px = coords.get("image_px")
                if px is None:
                    px = _image_px_from_coords(coords.get("xyz") or coords.get("position"))
            else:
                px = _image_px_from_coords(coords)
            if px is None:
                return None
            if not isinstance(px, (list, tuple)) or len(px) < 2:
                return None
            out.append({"joint": name, "image_px": [px[0], px[1]]})
        return out
    return None


def _parse_keypoints(value: Any, path: str) -> list[tuple[str, tuple[float, float]]]:
    if not isinstance(value, list) or len(value) < 2:
        _fail("INVALID_PARAM", "keypoints must list at least two joints.", path, {})
    parsed = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            _fail("INVALID_PARAM", "a keypoint must be an object.", f"{path}[{index}]", {})
        joint = item.get("joint")
        px = item.get("image_px")
        if not isinstance(joint, str) or not joint:
            _fail("INVALID_PARAM", "keypoint.joint must be a name.", f"{path}[{index}].joint", {})
        if isinstance(px, (str, bytes)) or not isinstance(px, (list, tuple)) or len(px) != 2:
            _fail("INVALID_PARAM", "image_px must be [x, y].", f"{path}[{index}].image_px", {})
        parsed.append((joint, (_finite(px[0], f"{path}[{index}].image_px"), _finite(px[1], f"{path}[{index}].image_px"))))
    return parsed


def _solve_chain(points: list[tuple[str, tuple[float, float]]]) -> dict[str, Any]:
    """Local Z rotations that aim each segment at the next keypoint.

    Rest direction is +X in the image. The rotation is the turn from the
    previous segment, so a straight polyline stays at zero after the first bone.
    Reprojected keypoints land on the supplied pixels, so the error is numerical.
    """
    bones: dict[str, dict[str, Any]] = {}
    errors: list[float] = []
    prev_angle = 0.0
    for index in range(len(points) - 1):
        name_a, start = points[index]
        name_b, end = points[index + 1]
        delta_x = end[0] - start[0]
        delta_y = end[1] - start[1]
        length = math.hypot(delta_x, delta_y)
        if length < 1e-8:
            _fail("INVALID_PARAM", f"Keypoints {name_a!r} and {name_b!r} coincide.", "action.from_image.keypoints", {})
        angle = math.degrees(math.atan2(delta_y, delta_x))
        bones[name_b] = {"rot_deg": [0.0, 0.0, _wrap_deg(angle - prev_angle)]}
        landed_x = start[0] + length * math.cos(math.radians(angle))
        landed_y = start[1] + length * math.sin(math.radians(angle))
        errors.append(math.hypot(landed_x - end[0], landed_y - end[1]))
        prev_angle = angle
    return {"bones": bones, "keypoint_error_px": float(sum(errors) / len(errors))}


def _views_disagree(solved: list[dict[str, Any]]) -> bool:
    base = solved[0]["bones"]
    for other in solved[1:]:
        for name, channels in base.items():
            if name not in other["bones"]:
                return True
            a = channels["rot_deg"][2]
            b = other["bones"][name]["rot_deg"][2]
            if abs(_wrap_deg(a - b)) > 15.0:
                return True
    return False


def _wrap_deg(angle: float) -> float:
    wrapped = (angle + 180.0) % 360.0 - 180.0
    return float(wrapped)


def _read_pose_file(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PoseError("POSE_NOT_FOUND", f"Pose file {path.name} could not be read.", "pose", {"path": str(path)}) from exc
    _validate_document(document, path.stem)
    return document


def _validate_document(document: Any, label: str) -> None:
    if not isinstance(document, dict):
        _fail("INVALID_PARAM", f"{label} must be a pose object.", label, {})
    name = document.get("name")
    template = document.get("template")
    if not isinstance(name, str) or not _NAME.match(name):
        _fail("INVALID_PARAM", f"{label} needs a pose name of letters, digits, '_' or '-'.", f"{label}.name", {})
    if not isinstance(template, str) or not _NAME.match(template):
        _fail("INVALID_PARAM", f"{label} needs a template name.", f"{label}.template", {})
    version = document.get("version", 1)
    if type(version) is not int or version < 1:
        _fail("INVALID_PARAM", "version must be an integer >= 1.", f"{label}.version", {})
    bones = document.get("bones")
    if not isinstance(bones, dict):
        _fail("INVALID_PARAM", "bones must be an object of joint names.", f"{label}.bones", {})
    for bone, channels in bones.items():
        if not isinstance(bone, str) or not isinstance(channels, dict):
            _fail("INVALID_PARAM", "each bone maps a name to local channels.", f"{label}.bones", {})
        if "rot_deg" in channels:
            _vec3(channels["rot_deg"], f"{label}.bones.{bone}.rot_deg")


def _stock_paths() -> list[Path]:
    if not _STOCK.is_dir():
        return []
    return sorted(_STOCK.glob("*/*.pose.json"))


def _saved_root() -> Path:
    import blinder

    root = Path(blinder.app.tempdir) / "blinder_out" / "poses"
    return root


def _saved_paths() -> list[Path]:
    root = _saved_root()
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob("*/*.pose.json") if path.is_file())


def _find_pose(template: str, name: str) -> dict[str, Any]:
    saved = _saved_root() / template / f"{name}.pose.json"
    stock = _STOCK / template / f"{name}.pose.json"
    if saved.is_file():
        document = _read_pose_file(saved)
        document["_source"] = "saved"
        document["_path"] = str(saved)
        return document
    if stock.is_file():
        document = _read_pose_file(stock)
        document["_source"] = "stock"
        document["_path"] = str(stock)
        return document
    known = sorted({path.stem.replace(".pose", "") for path in _stock_paths() + _saved_paths()})
    _fail("POSE_NOT_FOUND", f"Pose {template}/{name} was not found.", "pose", {"poses": known, "hint": "library list"})


def _summaries() -> list[dict[str, Any]]:
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for path in _stock_paths():
        document = _read_pose_file(path)
        found[(document["template"], document["name"])] = _summary(document, "stock", path)
    for path in _saved_paths():
        try:
            document = _read_pose_file(path)
        except PoseError:
            continue
        found[(document["template"], document["name"])] = _summary(document, "saved", path)
    return [found[key] for key in sorted(found)]


def _summary(document: dict[str, Any], source: str, path: Path) -> dict[str, Any]:
    return {
        "name": document["name"],
        "template": document["template"],
        "version": int(document.get("version", 1)),
        "description": document.get("description") or "",
        "source": source,
        "bones": sorted(document["bones"]),
        "path": str(path),
    }


def _write_pose(template: str, name: str, document: dict[str, Any], *, dry_run: bool) -> str:
    path = _saved_root() / template / f"{name}.pose.json"
    if dry_run:
        return str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_index()
    return str(path)


def _write_index() -> None:
    root = _saved_root()
    rows = []
    for path in sorted(root.glob("*/*.pose.json")):
        rows.append({"template": path.parent.name, "name": path.name[: -len(".pose.json")], "path": str(path)})
    index = root / "index.json"
    index.write_text(json.dumps({"poses": rows}, indent=2) + "\n", encoding="utf-8")


def _set(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.set", _SET_KEYS)
    rig_name = _require_name(body.get("rig"), "action.set.rig")
    mode = body.get("mode", "absolute")
    if mode not in _MODES:
        _fail("INVALID_PARAM", f"mode must be one of {list(_MODES)}.", "action.set.mode", {"valid": list(_MODES)})
    blend = 1.0 if "blend" not in body else _unit(body.get("blend"), "action.set.blend")
    do_mirror = bool(body.get("mirror", False))
    template = body.get("template")
    channels: dict[str, dict[str, Any]] = {}
    pose_name = body.get("pose")
    if pose_name is not None:
        if not isinstance(pose_name, str) or not pose_name:
            _fail("INVALID_PARAM", "pose must be a library name.", "action.set.pose", {})
        template = _template_name(template, rig_name if not dry_run else None, "action.set.template")
        document = _find_pose(template, pose_name)
        channels.update(_document_channels(document))
    if "bones" in body:
        channels.update(_parse_bone_list(body["bones"], "action.set.bones"))
    if not channels:
        _fail("INVALID_PARAM", "set needs a pose name or bones.", "action.set", {})
    if do_mirror:
        channels = _merge_mirror(channels)
    if mode == "relative_to_rest":
        mode = "absolute"
    arm = None if dry_run else _armature(rig_name, "action.set.rig")
    if arm is not None and template:
        _remember_template(arm, template)
    applied = _apply_channels(arm, channels, mode=mode, blend=blend, dry_run=dry_run, warnings=warnings)
    return {
        "committed": (not dry_run) and bool(applied),
        "rig": rig_name,
        "pose": pose_name if isinstance(pose_name, str) else None,
        "bones": sorted(applied),
        "rotations_deg": applied,
    }


def _ik(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.ik", _IK_KEYS)
    rig_name = _require_name(body.get("rig"), "action.ik.rig")
    targets = body.get("targets")
    if not isinstance(targets, list) or not targets:
        _fail("INVALID_PARAM", "ik.targets must be a non-empty list.", "action.ik.targets", {})
    iterations = 500 if "iterations" not in body else body.get("iterations")
    if type(iterations) is not int or not 0 <= iterations <= 10000:
        _fail("INVALID_PARAM", "iterations must be an integer from 0 to 10000.", "action.ik.iterations", {})
    respect = True if "respect_limits" not in body else body.get("respect_limits")
    if not isinstance(respect, bool):
        _fail("INVALID_PARAM", "respect_limits must be a boolean.", "action.ik.respect_limits", {})
    parsed = [_parse_target(item, index) for index, item in enumerate(targets)]
    if dry_run:
        return {
            "committed": False,
            "rig": rig_name,
            "ik": {"residual_m": None, "iterations": iterations, "limits_hit": [], "targets": parsed},
        }
    import blinder
    from blinder.rig_controls import add_ik

    arm = _armature(rig_name, "action.ik.rig")
    residuals = []
    limits_hit: list[str] = []
    created: list[str] = []
    for item in parsed:
        tip, count = _resolve_chain(arm, item["chain"])
        if not respect:
            _clear_ik_limits(arm, tip, count)
        target_name, made = _target_object(item["target"], f"{rig_name}_ik_{item['chain']}")
        if made:
            created.append(target_name)
        pole_name = None
        if item["pole"] is not None:
            pole_name, pole_made = _target_object(item["pole"], f"{rig_name}_pole_{item['chain']}")
            if pole_made:
                created.append(pole_name)
        try:
            add_ik(
                arm,
                tip,
                target_name,
                chain_count=count,
                pole_target=pole_name,
                influence=item["weight"],
                iterations=iterations,
                use_stretch=False,
            )
        except (ValueError, KeyError, TypeError) as exc:
            _fail("INVALID_PARAM", str(exc), "action.ik.targets", {"hint": "check the chain tip and the target"})
        blinder.sync()
        residual = _tail_residual(arm, tip, target_name)
        residuals.append(residual)
        if _out_of_reach(arm, tip, count, target_name):
            warnings.append({
                "code": "IK_UNREACHABLE",
                "message": f"Chain {item['chain']} cannot reach the target. The extended pose is kept.",
            })
        limits_hit.extend(_limits_hit(arm, tip, count))
    return {
        "committed": True,
        "rig": rig_name,
        "ik": {
            "residual_m": float(max(residuals) if residuals else 0.0),
            "iterations": iterations,
            "limits_hit": limits_hit,
            "targets": created,
        },
    }


def _library(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.library", _LIBRARY_KEYS)
    op = body.get("op")
    if op not in _LIBRARY_OPS:
        _fail("INVALID_PARAM", f"library.op must be one of {list(_LIBRARY_OPS)}.", "action.library.op", {"valid": list(_LIBRARY_OPS)})
    if op == "list":
        template = body.get("template")
        rows = _summaries()
        if isinstance(template, str):
            rows = [row for row in rows if row["template"] == template]
        return {"committed": False, "poses": rows}
    if op == "delete":
        template = _require_name(body.get("template"), "action.library.template")
        name = _require_name(body.get("name"), "action.library.name")
        path = _saved_root() / template / f"{name}.pose.json"
        if not path.is_file():
            _fail("POSE_NOT_FOUND", f"Saved pose {template}/{name} was not found.", "action.library.name", {"hint": "stock poses are not deleted"})
        if not dry_run:
            path.unlink()
            _write_index()
        return {"committed": not dry_run, "pose": name, "template": template, "path": str(path)}
    if op == "mirror":
        return _library_mirror(body, dry_run=dry_run, warnings=warnings)
    if op == "blend":
        return _library_blend(body, dry_run=dry_run, warnings=warnings)
    if op == "retarget":
        return _library_retarget(body, dry_run=dry_run, warnings=warnings)
    if op == "export":
        return _library_export(body, dry_run=dry_run)
    if op == "save":
        return _library_save(body, dry_run=dry_run)
    return _library_load(body, dry_run=dry_run, warnings=warnings)


def _library_save(body: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    rig_name = _require_name(body.get("rig"), "action.library.rig")
    name = _require_name(body.get("name"), "action.library.name")
    template = _template_name(body.get("template"), None if dry_run else rig_name, "action.library.template")
    bones = {} if dry_run else _capture_rotations(_armature(rig_name, "action.library.rig"))
    document = {
        "bones": bones,
        "description": "",
        "name": name,
        "template": template,
        "version": 1,
    }
    path = _write_pose(template, name, document, dry_run=dry_run)
    return {"committed": not dry_run, "rig": rig_name, "pose": name, "template": template, "path": path, "bones": sorted(bones)}


def _library_load(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    rig_name = _require_name(body.get("rig"), "action.library.rig")
    name = _require_name(body.get("name") or body.get("from"), "action.library.name")
    template = _template_name(body.get("template"), None if dry_run else rig_name, "action.library.template")
    document = _find_pose(template, name)
    channels = _document_channels(document)
    arm = None if dry_run else _armature(rig_name, "action.library.rig")
    if arm is not None:
        _remember_template(arm, template)
    applied = _apply_channels(arm, channels, mode="absolute", blend=1.0, dry_run=dry_run, warnings=warnings)
    return {
        "committed": (not dry_run) and bool(applied),
        "rig": rig_name,
        "pose": name,
        "template": template,
        "bones": sorted(applied),
        "rotations_deg": applied,
    }


def _library_mirror(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    name = body.get("name") or body.get("from")
    rig_name = body.get("rig")
    if name is None and rig_name is None:
        _fail("INVALID_PARAM", "mirror needs a pose name or a rig.", "action.library", {})
    if isinstance(name, str):
        template = _template_name(body.get("template"), None, "action.library.template")
        document = _find_pose(template, name)
        channels = _document_channels(document)
    else:
        template = _template_name(body.get("template"), None if dry_run else rig_name, "action.library.template")
        channels = {} if dry_run else _capture_rotations(_armature(rig_name, "action.library.rig"))
    mirrored = mirror_channels(channels)
    dest = body.get("to")
    path = None
    committed = False
    if isinstance(dest, str):
        dest = _require_name(dest, "action.library.to")
        document = {
            "bones": mirrored,
            "description": f"Mirror of {name or 'current'}.",
            "name": dest,
            "template": template,
            "version": 1,
        }
        path = _write_pose(template, dest, document, dry_run=dry_run)
        committed = not dry_run
    applied = None
    if isinstance(rig_name, str) and not dry_run:
        arm = _armature(rig_name, "action.library.rig")
        _remember_template(arm, template)
        applied = _apply_channels(arm, mirrored, mode="absolute", blend=1.0, dry_run=False, warnings=warnings)
        committed = True
    elif isinstance(rig_name, str):
        applied = {bone: [float(v) for v in channels["rot_deg"]] for bone, channels in mirrored.items() if "rot_deg" in channels}
    return {
        "committed": committed,
        "rig": rig_name if isinstance(rig_name, str) else None,
        "pose": dest if isinstance(dest, str) else name,
        "template": template,
        "bones": sorted(mirrored),
        "rotations_deg": {
            bone: [float(v) for v in channels["rot_deg"]]
            for bone, channels in mirrored.items()
            if "rot_deg" in channels
        },
        "applied": applied,
        "path": path,
    }


def _library_blend(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    template = _template_name(body.get("template"), None if dry_run else body.get("rig"), "action.library.template")
    first = _require_name(body.get("from") or body.get("name"), "action.library.from")
    second = _require_name(body.get("to"), "action.library.to")
    weight = 0.5 if "weight" not in body else _unit(body.get("weight"), "action.library.weight")
    a = _document_channels(_find_pose(template, first))
    b = _document_channels(_find_pose(template, second))
    blended: dict[str, dict[str, Any]] = {}
    for name in sorted(set(a) | set(b)):
        left = a.get(name, {"rot_deg": [0.0, 0.0, 0.0]})
        right = b.get(name, {"rot_deg": [0.0, 0.0, 0.0]})
        blended[name] = {
            "rot_deg": [
                float(left["rot_deg"][i]) * (1.0 - weight) + float(right["rot_deg"][i]) * weight
                for i in range(3)
            ]
        }
    dest = body.get("name")
    path = None
    if isinstance(dest, str) and dest and dest not in (first, second):
        path = _write_pose(template, _require_name(dest, "action.library.name"), {
            "bones": blended,
            "description": f"Blend of {first} and {second} at {weight}.",
            "name": dest,
            "template": template,
            "version": 1,
        }, dry_run=dry_run)
    applied = None
    rig_name = body.get("rig")
    committed = bool(path) and not dry_run
    if isinstance(rig_name, str) and rig_name and not dry_run:
        arm = _armature(rig_name, "action.library.rig")
        _remember_template(arm, template)
        applied = _apply_channels(arm, blended, mode="absolute", blend=1.0, dry_run=False, warnings=warnings)
        committed = True
    return {
        "committed": committed,
        "rig": rig_name if isinstance(rig_name, str) else None,
        "pose": dest if isinstance(dest, str) else None,
        "template": template,
        "weight": weight,
        "bones": sorted(blended),
        "rotations_deg": {name: item["rot_deg"] for name, item in blended.items()},
        "applied": applied,
        "path": path,
    }


def _library_retarget(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    source_template = body.get("template")
    name = _require_name(body.get("name") or body.get("from"), "action.library.name")
    if not isinstance(source_template, str) or not source_template:
        source_template = "biped"
    document = _find_pose(source_template, name)
    channels = _document_channels(document)
    mapping = body.get("mapping") if isinstance(body.get("mapping"), dict) else {}
    rig_name = body.get("rig") or body.get("target")
    applied = None
    mapped: dict[str, dict[str, Any]] = {}
    if isinstance(rig_name, str) and rig_name and not dry_run:
        arm = _armature(rig_name, "action.library.rig")
        for src, item in channels.items():
            dest = mapping.get(src, src)
            if dest in arm.pose.bones:
                mapped[dest] = item
            else:
                warnings.append({"code": "INVALID_PARAM", "message": f"Rig has no bone {dest!r} for {src!r}."})
        applied = _apply_channels(arm, mapped, mode="absolute", blend=1.0, dry_run=False, warnings=warnings)
    else:
        for src, item in channels.items():
            mapped[mapping.get(src, src)] = item
    dest_name = body.get("to")
    path = None
    target_template = body.get("target") if isinstance(body.get("target"), str) and body.get("rig") else source_template
    if isinstance(dest_name, str) and dest_name:
        path = _write_pose(str(target_template or source_template), _require_name(dest_name, "action.library.to"), {
            "bones": mapped,
            "description": f"Retarget of {source_template}/{name}.",
            "name": dest_name,
            "template": str(target_template or source_template),
            "version": 1,
        }, dry_run=dry_run)
    return {
        "committed": (not dry_run) and (bool(applied) or bool(path)),
        "rig": rig_name if isinstance(rig_name, str) else None,
        "pose": name,
        "template": source_template,
        "bones": sorted(mapped),
        "rotations_deg": {bone: item["rot_deg"] for bone, item in mapped.items() if "rot_deg" in item},
        "applied": applied,
        "path": path,
    }


def _library_export(body: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    path_value = body.get("path")
    if not isinstance(path_value, str) or not path_value:
        _fail("INVALID_PARAM", "export needs a path.", "action.library.path", {})
    rig_name = body.get("rig")
    name = body.get("name")
    template = body.get("template")
    if isinstance(name, str) and name:
        template = _template_name(template, None, "action.library.template")
        document = _find_pose(template, name)
        bones = document["bones"]
    elif isinstance(rig_name, str) and rig_name:
        template = _template_name(template, None if dry_run else rig_name, "action.library.template")
        bones = {} if dry_run else _capture_rotations(_armature(rig_name, "action.library.rig"))
        name = name if isinstance(name, str) and name else "exported"
        document = {"bones": bones, "description": "Exported pose.", "name": name, "template": template, "version": 1}
    else:
        _fail("INVALID_PARAM", "export needs a pose name or a rig.", "action.library", {})
        document = {}
        bones = {}
        template = ""
        name = ""
    destination = Path(path_value)
    if not dry_run:
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "bones": bones,
            "description": document.get("description") or "",
            "name": document.get("name") or name,
            "template": document.get("template") or template,
            "version": int(document.get("version", 1)),
        }
        destination.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "committed": not dry_run,
        "rig": rig_name if isinstance(rig_name, str) else None,
        "pose": document.get("name") or name,
        "template": document.get("template") or template,
        "path": str(destination),
        "bones": sorted(bones),
    }


def _from_image(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    solved = prepare_from_image(body)
    if solved["ambiguous"]:
        warnings.append({
            "code": "POSE_FROM_IMAGE_AMBIGUOUS",
            "message": "One view leaves depth free. Add a view or a ground plane.",
        })
    rig_name = _require_name(body.get("rig"), "action.from_image.rig")
    arm = None if dry_run else _armature(rig_name, "action.from_image.rig")
    present = solved["bones"] if arm is None else {name: channels for name, channels in solved["bones"].items() if name in arm.pose.bones}
    if arm is not None and not present:
        warnings.append({
            "code": "POSE_FROM_IMAGE_AMBIGUOUS",
            "message": "No keypoint joint matched a pose bone. The rig was left unchanged.",
        })
    applied = _apply_channels(arm, present, mode="absolute", blend=1.0, dry_run=dry_run or arm is None, warnings=warnings)
    saved = None
    if isinstance(body.get("name"), str) and not dry_run and applied:
        template = _template_name(None, rig_name, "action.from_image.name")
        saved = _write_pose(template, _require_name(body["name"], "action.from_image.name"), {
            "bones": {bone: {"rot_deg": applied[bone]} for bone in applied},
            "description": "from_image",
            "name": body["name"],
            "template": template,
            "version": 1,
        }, dry_run=False)
    return {
        "committed": bool(applied) and not dry_run,
        "rig": rig_name,
        "pose": body.get("name") if isinstance(body.get("name"), str) else None,
        "path": saved,
        "from_image": {
            "keypoint_error_px": solved["keypoint_error_px"],
            "ambiguous": solved["ambiguous"],
            "restarts": solved["restarts"],
            "bones": sorted(applied),
        },
    }


def _evaluate(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.evaluate", _EVAL_KEYS)
    rig_name = _require_name(body.get("rig"), "action.evaluate.rig")
    mesh_name = body.get("mesh")
    if isinstance(mesh_name, list):
        if len(mesh_name) != 1:
            _fail("INVALID_PARAM", "evaluate accepts one mesh in v1.", "action.evaluate.mesh", {})
        mesh_name = mesh_name[0]
    mesh_name = _require_name(mesh_name, "action.evaluate.mesh")
    output = body.get("output", "none")
    if output not in ("none", "new_object", "shape_key", "apply"):
        _fail("INVALID_PARAM", "output must be none, new_object, shape_key, or apply.", "action.evaluate.output", {})
    if output in ("shape_key", "apply"):
        _fail(
            "UNSUPPORTED_IN_V1",
            f"evaluate output {output} is not in v1.",
            "action.evaluate.output",
            {"valid": ["none", "new_object"], "hint": "use output none or new_object"},
        )
    volume_limit, stretch_limit = _thresholds(body.get("thresholds"))
    arm = _armature(rig_name, "action.evaluate.rig")
    mesh = _mesh(mesh_name, "action.evaluate.mesh")
    rest, posed, triangles, names = _skin_pair(mesh, arm)
    report = deformation_report(rest, posed, triangles, volume_limit=volume_limit, stretch_limit=stretch_limit)
    if not report["volume_valid"]:
        warnings.append({
            "code": "VOLUME_INVALID",
            "message": "Volume is reported only for a closed mesh with non-zero volume.",
        })
    created = None
    committed = False
    if output == "new_object" and not dry_run:
        created = _posed_object(mesh, arm, posed, body.get("name") or f"{mesh_name}_posed")
        committed = True
    evaluated = {
        "object": created or mesh_name,
        "verts": int(len(rest)),
        "max_disp_m": report["max_disp_m"],
        "bones": names,
    }
    evaluated.update({key: report[key] for key in (
        "volume_loss_pct", "volume_rest_m3", "volume_posed_m3", "volume_valid",
        "stretch_p50", "stretch_p99", "stretch_max", "volume_ok", "stretch_ok", "tolerances",
    )})
    return {"committed": committed, "rig": rig_name, "evaluated": evaluated}


def _to_rest(body: dict[str, Any], *, dry_run: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    _keys(body, "action.to_rest", _REST_KEYS)
    rig_name = _require_name(body.get("rig"), "action.to_rest.rig")
    mesh_name = _require_name(body.get("mesh"), "action.to_rest.mesh")
    attr_name = body.get("posed_deltas")
    if not isinstance(attr_name, str) or not attr_name:
        _fail("INVALID_PARAM", "posed_deltas must be a FLOAT_VECTOR attribute name.", "action.to_rest.posed_deltas", {})
    into = body.get("into") or f"{attr_name}_rest"
    if not isinstance(into, str) or not into:
        _fail("INVALID_PARAM", "into must be an attribute name.", "action.to_rest.into", {})
    arm = _armature(rig_name, "action.to_rest.rig")
    mesh = _mesh(mesh_name, "action.to_rest.mesh")
    rest, _posed, _tris, names = _skin_pair(mesh, arm)
    deltas = _read_vectors(mesh.data, attr_name, len(rest))
    index, weight, rest_mats, pose_mats = _influence(mesh, arm, names)
    try:
        blend = _blend_matrices(index, weight, rest_mats, pose_mats)
        mapped = map_to_rest(rest, blend, deltas)
    except PoseError:
        raise
    if not dry_run:
        _write_vectors(mesh.data, into, mapped["rest_delta"])
    _ = warnings
    return {
        "committed": not dry_run,
        "rig": rig_name,
        "to_rest": {
            "layer": into,
            "shape_key": None,
            "singular_verts": int(mapped["singular_verts"]),
            "max_err_m": float(mapped["max_err_m"]),
        },
    }


def _reset(body: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    _keys(body, "action.reset", _RESET_KEYS)
    rig_name = _require_name(body.get("rig"), "action.reset.rig")
    bones = body.get("bones")
    if bones is not None and (not isinstance(bones, list) or not all(isinstance(item, str) for item in bones)):
        _fail("INVALID_PARAM", "bones must be a list of names.", "action.reset.bones", {})
    if dry_run:
        return {"committed": False, "rig": rig_name, "bones": list(bones or [])}
    import blinder

    arm = _armature(rig_name, "action.reset.rig")
    if not bones:
        blinder.reset_pose(arm)
        names = [bone.name for bone in arm.pose.bones]
    else:
        blinder.set_pose(arm, {name: {"rotation_degrees": [0.0, 0.0, 0.0], "location": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]} for name in bones})
        names = list(bones)
    return {"committed": True, "rig": rig_name, "bones": names}


def _apply_channels(
    arm: Any,
    channels: dict[str, dict[str, Any]],
    *,
    mode: str,
    blend: float,
    dry_run: bool,
    warnings: list[dict[str, str]],
) -> dict[str, list[float]]:
    if arm is None or dry_run:
        return {name: [float(v) for v in item["rot_deg"]] for name, item in channels.items() if "rot_deg" in item}
    import blinder

    poses: dict[str, dict[str, Any]] = {}
    written: dict[str, list[float]] = {}
    for name, item in channels.items():
        if name not in arm.pose.bones:
            warnings.append({"code": "INVALID_PARAM", "message": f"Rig has no bone {name!r}."})
            continue
        current = _current_euler_deg(arm.pose.bones[name])
        target = [float(v) for v in item["rot_deg"]]
        if mode == "additive":
            target = [current[i] + target[i] for i in range(3)]
        if blend < 1.0:
            target = [current[i] * (1.0 - blend) + target[i] * blend for i in range(3)]
        entry: dict[str, Any] = {"rotation_degrees": target}
        if "loc" in item:
            entry["location"] = [float(v) for v in item["loc"]]
        if "scale" in item:
            entry["scale"] = [float(v) for v in item["scale"]]
        if item.get("space") == "world":
            target = _world_to_local_deg(arm, arm.pose.bones[name], target)
            entry["rotation_degrees"] = target
        poses[name] = entry
        written[name] = target
    if poses:
        blinder.set_pose(arm, poses)
    return written


def _parse_bone_list(value: Any, path: str) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list) or not value:
        _fail("INVALID_PARAM", "bones must be a non-empty list.", path, {})
    parsed: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            _fail("INVALID_PARAM", "a bone pose must be an object.", f"{path}[{index}]", {})
        _keys(item, f"{path}[{index}]", _BONE_KEYS)
        bone = item.get("bone")
        if not isinstance(bone, str) or not bone:
            _fail("INVALID_PARAM", "bone must be a name.", f"{path}[{index}].bone", {})
        parsed[bone] = _channels_from_bone(item, f"{path}[{index}]")
    return parsed


def _channels_from_bone(item: dict[str, Any], path: str) -> dict[str, Any]:
    channels: dict[str, Any] = {"rot_deg": [0.0, 0.0, 0.0], "space": item.get("space", "local")}
    space = channels["space"]
    if space not in _SPACES:
        _fail("INVALID_PARAM", f"space must be one of {list(_SPACES)}.", f"{path}.space", {"valid": list(_SPACES)})
    if "rot_deg" in item:
        channels["rot_deg"] = _rotation_deg(item["rot_deg"], f"{path}.rot_deg")
    if "loc" in item:
        channels["loc"] = list(_vec3(item["loc"], f"{path}.loc"))
    if "scale" in item:
        channels["scale"] = list(_vec3(item["scale"], f"{path}.scale"))
    return channels


def _rotation_deg(value: Any, path: str) -> list[float]:
    if isinstance(value, dict):
        if "quat" in value:
            return _quat_to_euler_deg(value["quat"], f"{path}.quat")
        if "euler" in value:
            order = value.get("order", "XYZ")
            if order != "XYZ":
                _fail("INVALID_PARAM", "euler order must be XYZ in v1.", f"{path}.order", {})
            return list(_vec3(value["euler"], f"{path}.euler"))
        _fail("INVALID_PARAM", "rot_deg object needs euler or quat.", path, {})
    return list(_vec3(value, path))


def _quat_to_euler_deg(value: Any, path: str) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 4:
        _fail("INVALID_PARAM", "quat must be [w, x, y, z].", path, {})
    w, x, y, z = (_finite(v, path) for v in value)
    # XYZ euler from a wxyz quaternion.
    sin_r_cos_p = 2.0 * (w * x + y * z)
    cos_r_cos_p = 1.0 - 2.0 * (x * x + y * y)
    roll = math.atan2(sin_r_cos_p, cos_r_cos_p)
    sin_p = 2.0 * (w * y - z * x)
    sin_p = max(-1.0, min(1.0, sin_p))
    pitch = math.asin(sin_p)
    sin_y_cos_p = 2.0 * (w * z + x * y)
    cos_y_cos_p = 1.0 - 2.0 * (y * y + z * z)
    yaw = math.atan2(sin_y_cos_p, cos_y_cos_p)
    return [math.degrees(roll), math.degrees(pitch), math.degrees(yaw)]


def _document_channels(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    channels = {}
    for name, item in document["bones"].items():
        channels[name] = {"rot_deg": [float(v) for v in item["rot_deg"]], "space": "local"}
        if "loc" in item:
            channels[name]["loc"] = [float(v) for v in item["loc"]]
        if "scale" in item:
            channels[name]["scale"] = [float(v) for v in item["scale"]]
    return channels


def _merge_mirror(channels: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    merged = dict(channels)
    for name, item in mirror_channels(channels).items():
        merged.setdefault(name, item)
    return merged


def _capture_rotations(arm: Any) -> dict[str, dict[str, list[float]]]:
    bones = {}
    for pose_bone in arm.pose.bones:
        bones[pose_bone.name] = {"rot_deg": _current_euler_deg(pose_bone)}
    return bones


def _current_euler_deg(pose_bone: Any) -> list[float]:
    if pose_bone.rotation_mode == "QUATERNION":
        euler = pose_bone.rotation_quaternion.to_euler("XYZ")
    else:
        euler = pose_bone.rotation_euler
    return [math.degrees(float(euler.x)), math.degrees(float(euler.y)), math.degrees(float(euler.z))]


def _world_to_local_deg(arm: Any, pose_bone: Any, rot_deg: list[float]) -> list[float]:
    from mathutils import Euler, Matrix

    world = Euler((math.radians(rot_deg[0]), math.radians(rot_deg[1]), math.radians(rot_deg[2])), "XYZ").to_matrix().to_4x4()
    current = arm.matrix_world @ pose_bone.matrix
    world.translation = current.translation
    pose_space = arm.matrix_world.inverted() @ world
    local = arm.convert_space(pose_bone=pose_bone, matrix=pose_space, from_space="POSE", to_space="LOCAL")
    euler = local.to_euler("XYZ")
    _ = Matrix
    return [math.degrees(float(euler.x)), math.degrees(float(euler.y)), math.degrees(float(euler.z))]


def _parse_target(item: Any, index: int) -> dict[str, Any]:
    path = f"action.ik.targets[{index}]"
    if not isinstance(item, dict):
        _fail("INVALID_PARAM", "an IK target must be an object.", path, {})
    _keys(item, path, _TARGET_KEYS)
    chain = item.get("chain")
    if not isinstance(chain, str) or not chain:
        _fail("INVALID_PARAM", "chain must be a bone or chain name.", f"{path}.chain", {})
    if "target" not in item:
        _fail("INVALID_PARAM", "target is required.", f"{path}.target", {})
    weight = 1.0 if "weight" not in item else _unit(item.get("weight"), f"{path}.weight")
    return {
        "chain": chain,
        "target": _point_or_name(item["target"], f"{path}.target"),
        "pole": None if item.get("pole") is None else _point_or_name(item["pole"], f"{path}.pole"),
        "weight": weight,
    }


def _point_or_name(value: Any, path: str) -> list[float] | str:
    if isinstance(value, str) and value:
        return value
    return list(_vec3(value, path))


def _target_object(target: list[float] | str, name: str) -> tuple[str, bool]:
    import blinder

    if isinstance(target, str):
        if blinder.data.objects.get(target) is None:
            _fail("OBJECT_NOT_FOUND", f"Object {target!r} was not found.", "action.ik.targets", {})
        return target, False
    obj = blinder.create_empty(name, location=tuple(target), display_size=0.02)
    return obj.name, True


def _resolve_chain(arm: Any, chain: str) -> tuple[str, int]:
    state = _load_autorig(arm)
    template = state.get("template") if isinstance(state.get("template"), dict) else {}
    for item in template.get("chains") or []:
        if isinstance(item, dict) and item.get("name") == chain:
            joints = item.get("joints") or []
            if not joints:
                break
            return str(joints[-1]), max(1, len(joints))
    if chain not in arm.pose.bones:
        _fail("OBJECT_NOT_FOUND", f"Chain or bone {chain!r} was not found.", "action.ik.targets.chain", {"hint": "pass the tip bone name"})
    count = 0
    bone = arm.data.bones[chain]
    while bone is not None and count < 255:
        count += 1
        bone = bone.parent
    return chain, count


def _clear_ik_limits(arm: Any, tip: str, count: int) -> None:
    bone = arm.pose.bones[tip]
    seen = 0
    while bone is not None and seen < count:
        for axis in "xyz":
            if hasattr(bone, f"use_ik_limit_{axis}"):
                setattr(bone, f"use_ik_limit_{axis}", False)
        seen += 1
        bone = bone.parent


def _limits_hit(arm: Any, tip: str, count: int) -> list[str]:
    found = []
    bone = arm.pose.bones[tip]
    seen = 0
    while bone is not None and seen < count:
        euler = bone.rotation_euler
        for axis, value in zip("xyz", (euler.x, euler.y, euler.z)):
            if getattr(bone, f"use_ik_limit_{axis}", False):
                lo = float(getattr(bone, f"ik_min_{axis}"))
                hi = float(getattr(bone, f"ik_max_{axis}"))
                if float(value) <= lo + 1e-4 or float(value) >= hi - 1e-4:
                    found.append(bone.name)
                    break
        seen += 1
        bone = bone.parent
    return found


def _tail_residual(arm: Any, tip: str, target_name: str) -> float:
    import blinder

    target = blinder.data.objects[target_name]
    tail = arm.matrix_world @ arm.pose.bones[tip].tail
    goal = target.matrix_world.translation
    return float((tail - goal).length)


def _out_of_reach(arm: Any, tip: str, count: int, target_name: str) -> bool:
    import blinder

    target = blinder.data.objects[target_name]
    goal = target.matrix_world.translation
    length = 0.0
    bone = arm.data.bones[tip]
    root_head = arm.matrix_world @ bone.head_local
    seen = 0
    while bone is not None and seen < count:
        length += float(bone.length)
        root_head = arm.matrix_world @ bone.head_local
        seen += 1
        bone = bone.parent
    return float((goal - root_head).length) > length + 1e-4


def _skin_pair(mesh: Any, arm: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    import blinder

    blinder.sync()
    names = [bone.name for bone in arm.data.bones]
    rest_mats, pose_mats = _bone_matrices(arm, names)
    index, weight, _, _ = _influence(mesh, arm, names)
    rest = _armature_points(mesh, arm)
    posed = linear_blend_skin(rest, index, weight, rest_mats, pose_mats)
    triangles = _mesh_triangles(mesh.data)
    return rest, posed, triangles, names


def _influence(mesh: Any, arm: Any, names: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    from .checks import vertex_weight_rows

    rows = vertex_weight_rows(mesh, set(names))
    index, weight = _rows_to_arrays(rows, names)
    rest_mats, pose_mats = _bone_matrices(arm, names)
    return index, weight, rest_mats, pose_mats


def _bone_matrices(arm: Any, names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    rest = [_matrix_np(arm.data.bones[name].matrix_local) for name in names]
    pose = [_matrix_np(arm.pose.bones[name].matrix) for name in names]
    return np.stack(rest), np.stack(pose)


def _armature_points(mesh: Any, arm: Any) -> np.ndarray:
    local = _local_points(mesh.data)
    matrix = _matrix_np(arm.matrix_world.inverted() @ mesh.matrix_world)
    return _apply_matrix(local, matrix)


def _local_points(mesh: Any) -> np.ndarray:
    count = len(mesh.vertices)
    if count == 0:
        return np.zeros((0, 3), dtype=np.float64)
    flat = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", flat)
    return flat.reshape(-1, 3).astype(np.float64)


def _mesh_triangles(mesh: Any) -> np.ndarray:
    mesh.calc_loop_triangles()
    count = len(mesh.loop_triangles)
    if count == 0:
        return np.zeros((0, 3), dtype=np.int64)
    flat = np.empty(count * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", flat)
    return flat.reshape(-1, 3).astype(np.int64)


def _matrix_np(matrix: Any) -> np.ndarray:
    return np.array([[float(matrix[row][col]) for col in range(4)] for row in range(4)], dtype=np.float64)


def _apply_matrix(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homo = np.concatenate([points, np.ones((len(points), 1), dtype=np.float64)], axis=1)
    return np.einsum("ij,nj->ni", matrix, homo)[:, :3]


def _posed_object(mesh: Any, arm: Any, posed: np.ndarray, name: str) -> str:
    import blinder

    matrix = _matrix_np(mesh.matrix_world.inverted() @ arm.matrix_world)
    local = _apply_matrix(posed, matrix)
    faces = _mesh_triangles(mesh.data).tolist()
    obj = blinder.create_mesh(name, local.tolist(), faces)
    return obj.name


def _read_vectors(mesh: Any, name: str, count: int) -> np.ndarray:
    attr = mesh.attributes.get(name)
    if attr is None or getattr(attr, "data_type", "") != "FLOAT_VECTOR":
        _fail(
            "INVALID_PARAM",
            f"Mesh is missing FLOAT_VECTOR attribute {name!r}.",
            "action.to_rest.posed_deltas",
            {"hint": "write the posed edit as a point FLOAT_VECTOR"},
        )
    data = np.zeros((count, 3), dtype=np.float64)
    if count:
        flat = np.empty(count * 3, dtype=np.float32)
        attr.data.foreach_get("vector", flat)
        data = flat.reshape(-1, 3).astype(np.float64)
    return data


def _write_vectors(mesh: Any, name: str, values: np.ndarray) -> None:
    attr = mesh.attributes.get(name)
    if attr is not None:
        mesh.attributes.remove(attr)
    attr = mesh.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    if len(values):
        attr.data.foreach_set("vector", np.ascontiguousarray(values, dtype=np.float32).ravel())


def _thresholds(value: Any) -> tuple[float, float]:
    volume = VOLUME_LOSS_PCT
    stretch = STRETCH_P99_LIMIT
    if value is None:
        return volume, stretch
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", "thresholds must be an object.", "action.evaluate.thresholds", {})
    _keys(value, "action.evaluate.thresholds", ("volume_loss_pct", "stretch_p99"))
    if "volume_loss_pct" in value:
        volume = _positive(value["volume_loss_pct"], "thresholds.volume_loss_pct")
    if "stretch_p99" in value:
        stretch = _positive(value["stretch_p99"], "thresholds.stretch_p99")
    return volume, stretch


def _armature(name: str, path: str) -> Any:
    return _typed(name, "ARMATURE", path)


def _mesh(name: str, path: str) -> Any:
    return _typed(name, "MESH", path)


def _typed(name: str, kind: str, path: str) -> Any:
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None:
        _fail("OBJECT_NOT_FOUND", f"Object {name!r} was not found.", path, {"hint": "create the rig and mesh first"})
    if obj.type != kind:
        _fail("INVALID_PARAM", f"{name} is a {obj.type}, expected {kind}.", path, {})
    return obj


def _remember_template(arm: Any, template: str) -> None:
    arm["blinder_pose_template"] = template


def _template_name(given: Any, rig_name: str | None, path: str) -> str:
    if isinstance(given, str) and given:
        if not _NAME.match(given):
            _fail("INVALID_PARAM", "template must be letters, digits, '_' or '-'.", path, {})
        return given
    if rig_name:
        import blinder

        arm = blinder.data.objects.get(rig_name)
        if arm is not None:
            stored = arm.get("blinder_pose_template")
            if isinstance(stored, str) and stored:
                return stored
            state = _load_autorig(arm)
            if isinstance(state.get("template_name"), str) and state["template_name"]:
                return state["template_name"]
    _fail("INVALID_PARAM", "template is required when the rig has none stored.", path, {"hint": "pass template"})
    return ""


def _load_autorig(arm: Any) -> dict[str, Any]:
    raw = arm.get("blinder_autorig")
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _require_name(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail("INVALID_PARAM", f"{path} must be a non-empty string.", path, {})
    return value


def _unit(value: Any, path: str) -> float:
    number = _finite(value, path)
    if number < 0.0 or number > 1.0:
        _fail("INVALID_PARAM", f"{path} must be from 0 to 1.", path, {})
    return number


def _positive(value: Any, path: str) -> float:
    number = _finite(value, path)
    if number <= 0.0:
        _fail("INVALID_PARAM", f"{path} must be positive.", path, {})
    return number


def _finite(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    return float(value)


def _vec3(value: Any, path: str) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be a 3-vector.", path, {})
    return (_finite(value[0], path), _finite(value[1], path), _finite(value[2], path))


def _keys(value: dict[str, Any], path: str, allowed: tuple[str, ...]) -> None:
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )


def _checkpoint_name(checkpoint: Any) -> None:
    if checkpoint is None or isinstance(checkpoint, bool):
        return
    if not isinstance(checkpoint, str) or not checkpoint:
        _fail("INVALID_PARAM", "checkpoint must be a boolean or a non-empty string.", "checkpoint", {})
    if len(checkpoint.encode("utf-8")) > 63:
        _fail("INVALID_PARAM", "checkpoint must be at most 63 UTF-8 bytes.", "checkpoint", {})


def _undo(label: str) -> bool:
    import blinder

    try:
        blinder.ops.ed.undo_push(message=str(label)[:63])
    except (RuntimeError, AttributeError, TypeError):
        return False
    return True


def _envelope(result: dict[str, Any], request_id: str | None, seed: int, started: float, warnings: list[dict[str, str]]) -> dict[str, Any]:
    merged = list(warnings)
    for item in result.get("warnings") or []:
        if item not in merged:
            merged.append(item)
    result["ok"] = True
    result["request_id"] = request_id
    result["warnings"] = merged
    result["device"] = {
        "used": "cpu",
        "name": "numpy",
        "queued_ms": 0,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }
    result["determinism"] = {"seed": int(seed)}
    return result


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise PoseError(code, message, path, details)

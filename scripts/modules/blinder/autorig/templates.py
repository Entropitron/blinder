# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load built-in body templates from JSON data files and validate their shape."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DATA_DIR = Path(__file__).resolve().parent / "data"
BUILTIN_NAMES = ("biped", "quadruped", "bird", "custom")
REST_RULES = ("landmark", "between", "proportion", "offset", "medial")
UP_AXES = ("z", "y")
FORWARDS = ("+y", "-y", "+x", "-x")
SYMMETRIES = ("x", "y", "z", "none")

_UP = {"z": (0.0, 0.0, 1.0), "y": (0.0, 1.0, 0.0)}
_FORWARD = {
    "+y": (0.0, 1.0, 0.0),
    "-y": (0.0, -1.0, 0.0),
    "+x": (1.0, 0.0, 0.0),
    "-x": (-1.0, 0.0, 0.0),
}


class TemplateError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}


def axis_vector(name: str, kind: str) -> tuple[float, float, float]:
    table = _UP if kind == "up" else _FORWARD
    try:
        return table[name]
    except KeyError as exc:
        choices = sorted(table)
        raise TemplateError(
            "INVALID_PARAM",
            f"{kind} must be one of {choices}, got {name!r}.",
            kind,
            {"valid": choices},
        ) from exc


def list_builtin() -> list[dict[str, Any]]:
    found = []
    for name in BUILTIN_NAMES:
        document = load_builtin(name)
        found.append(_summary(document, "builtin"))
    return found


def load_builtin(name: str) -> dict[str, Any]:
    path = DATA_DIR / f"{name}.json"
    if not path.is_file():
        raise TemplateError(
            "TEMPLATE_NOT_FOUND",
            f"Template {name!r} was not found.",
            "template",
            {"templates": list(BUILTIN_NAMES)},
        )
    return _read_path(path)


def load_document(document: dict[str, Any], label: str = "custom") -> dict[str, Any]:
    if not isinstance(document, dict):
        raise TemplateError("INVALID_PARAM", f"{label} must be an object.", label, {})
    validate_template(document, label)
    return document


def _read_path(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TemplateError(
            "TEMPLATE_NOT_FOUND",
            f"Template file {path.name} could not be read.",
            "template",
            {"path": str(path)},
        ) from exc
    if not isinstance(document, dict):
        raise TemplateError("INVALID_PARAM", f"{path.name} must contain a template object.", "template", {})
    validate_template(document, path.stem)
    return document


def validate_template(document: dict[str, Any], label: str) -> None:
    name = document.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TemplateError("INVALID_PARAM", f"{label} needs a name.", f"{label}.name", {})
    version = document.get("version", 1)
    if type(version) is not int or version < 1:
        raise TemplateError("INVALID_PARAM", f"{label}.version must be an integer >= 1.", f"{label}.version", {})
    up = document.get("up", "z")
    forward = document.get("forward", "+y")
    symmetry = document.get("symmetry", "x")
    if up not in UP_AXES or forward not in FORWARDS or symmetry not in SYMMETRIES:
        raise TemplateError(
            "INVALID_PARAM",
            f"{label} up, forward, or symmetry is not a known value.",
            label,
            {"up": list(UP_AXES), "forward": list(FORWARDS), "symmetry": list(SYMMETRIES)},
        )
    joints = document.get("joints")
    if not isinstance(joints, list) or not joints:
        raise TemplateError("INVALID_PARAM", f"{label}.joints must be a non-empty list.", f"{label}.joints", {})
    names: list[str] = []
    for index, joint in enumerate(joints):
        if not isinstance(joint, dict):
            raise TemplateError("INVALID_PARAM", f"{label}.joints[{index}] must be an object.", f"{label}.joints[{index}]", {})
        joint_name = joint.get("name")
        if not isinstance(joint_name, str) or not joint_name.strip():
            raise TemplateError("INVALID_PARAM", f"{label}.joints[{index}] needs a name.", f"{label}.joints[{index}].name", {})
        names.append(joint_name)
        rest = joint.get("rest")
        if not isinstance(rest, dict) or rest.get("rule") not in REST_RULES:
            raise TemplateError(
                "INVALID_PARAM",
                f"{joint_name} rest.rule must be one of {list(REST_RULES)}.",
                f"{label}.joints[{index}].rest.rule",
                {"valid": list(REST_RULES)},
            )
    if len(names) != len(set(names)):
        raise TemplateError("INVALID_PARAM", f"{label} has duplicate joint names.", f"{label}.joints", {})
    known = set(names)
    for joint in joints:
        parent = joint.get("parent")
        if parent is not None and parent not in known:
            raise TemplateError(
                "INVALID_PARAM",
                f"Joint {joint['name']!r} parent {parent!r} is not in the template.",
                f"{label}.joints",
                {},
            )
        mirror = joint.get("mirror_of")
        if mirror is not None and mirror not in known:
            raise TemplateError(
                "INVALID_PARAM",
                f"Joint {joint['name']!r} mirror_of {mirror!r} is not in the template.",
                f"{label}.joints",
                {},
            )
    _reject_cycles(joints, label)
    for chain in document.get("chains") or []:
        if not isinstance(chain, dict) or not isinstance(chain.get("joints"), list):
            raise TemplateError("INVALID_PARAM", f"{label} chain is missing joints.", f"{label}.chains", {})
        for joint_name in chain["joints"]:
            if joint_name not in known:
                raise TemplateError(
                    "INVALID_PARAM",
                    f"Chain {chain.get('name')!r} names unknown joint {joint_name!r}.",
                    f"{label}.chains",
                    {},
                )


def _reject_cycles(joints: list[dict[str, Any]], label: str) -> None:
    parent = {joint["name"]: joint.get("parent") for joint in joints}
    for name in parent:
        seen: set[str] = set()
        cursor = name
        while cursor:
            if cursor in seen:
                raise TemplateError("INVALID_PARAM", f"{label} joint parent cycle involves {name!r}.", f"{label}.joints", {})
            seen.add(cursor)
            cursor = parent.get(cursor)


def _summary(document: dict[str, Any], source: str) -> dict[str, Any]:
    return {
        "name": document["name"],
        "version": int(document.get("version", 1)),
        "description": document.get("description") or "",
        "source": source,
        "joints": [joint["name"] for joint in document["joints"]],
        "symmetry": document.get("symmetry", "none"),
        "up": document.get("up", "z"),
        "forward": document.get("forward", "+y"),
    }


def joint_names(document: dict[str, Any]) -> list[str]:
    return [joint["name"] for joint in document["joints"]]


def mirror_map(document: dict[str, Any]) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for joint in document["joints"]:
        other = joint.get("mirror_of")
        if isinstance(other, str) and other:
            pairs[joint["name"]] = other
            pairs.setdefault(other, joint["name"])
    return pairs


def limits_payload(joint: dict[str, Any]) -> dict[str, Any] | None:
    raw = joint.get("limits")
    if not isinstance(raw, dict):
        return None
    lo = raw.get("rot_min_deg") or [0.0, 0.0, 0.0]
    hi = raw.get("rot_max_deg") or [0.0, 0.0, 0.0]
    if not isinstance(lo, (list, tuple)) or not isinstance(hi, (list, tuple)) or len(lo) != 3 or len(hi) != 3:
        raise TemplateError("INVALID_PARAM", f"{joint['name']} limits need rot_min_deg and rot_max_deg vectors.", "limits", {})
    payload: dict[str, Any] = {}
    for axis, start, end in zip("xyz", lo, hi):
        start_f = float(start)
        end_f = float(end)
        if start_f > end_f:
            raise TemplateError(
                "INVALID_PARAM",
                f"{joint['name']} limit {axis} min {start_f} is above max {end_f}.",
                "limits",
                {},
            )
        payload[f"use_limit_{axis}"] = True
        payload[f"min_{axis}_deg"] = start_f
        payload[f"max_{axis}_deg"] = end_f
    return payload


def _self_check() -> None:
    documents = [load_builtin(name) for name in BUILTIN_NAMES]
    biped = documents[0]
    expected = [
        "root", "pelvis", "spine", "chest", "neck", "head",
        "shoulder_l", "upper_arm_l", "forearm_l", "hand_l",
        "shoulder_r", "upper_arm_r", "forearm_r", "hand_r",
        "thigh_l", "shin_l", "foot_l",
        "thigh_r", "shin_r", "foot_r",
    ]
    if joint_names(biped) != expected:
        raise SystemExit(f"biped names changed: {joint_names(biped)}")
    for document in documents:
        validate_template(document, document["name"])
        if len(joint_names(document)) < 4:
            raise SystemExit(f"{document['name']} has too few joints")
    forearm = next(joint for joint in biped["joints"] if joint["name"] == "forearm_l")
    limits = limits_payload(forearm)
    allowed = {
        "use_limit_x", "min_x_deg", "max_x_deg",
        "use_limit_y", "min_y_deg", "max_y_deg",
        "use_limit_z", "min_z_deg", "max_z_deg",
    }
    if limits is None or set(limits) - allowed:
        raise SystemExit(f"limit keys {limits}")
    print(
        "templates ok: "
        + ", ".join(f"{doc['name']}={len(doc['joints'])}" for doc in documents)
    )


if __name__ == "__main__":
    _self_check()

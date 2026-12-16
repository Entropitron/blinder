# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_sculpt_recipe``: save, list, and run parametrised op lists.

A recipe file is a JSON list of ``blinder_sculpt`` ops. Any value in that
list may be ``{"$param": "<name>"}`` instead of a literal. ``run`` substitutes
those parameters and applies the expanded list through ``sculpt.run``.

Built-in recipes are JSON files in ``recipes/`` next to this module (under
``scripts/``). The caller's directory is an argument. This module does not
store a user path.
"""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import NoReturn

from .regions import InputError

DESCRIPTION = (
    "Save, list, and run parametrised sculpt recipes. "
    "A recipe is a JSON file: a non-empty list of blinder_sculpt ops. "
    "A value may be {\"$param\": \"<name>\"} instead of a literal. "
    "action save writes <directory>/<name>.json. The directory is the caller's; "
    "it is not a path inside the package. "
    "action list returns recipe names. It includes the caller's directory when one is given, "
    "and always includes the built-in names. "
    "Built-ins ship as JSON beside this module: "
    "ai_mesh_cleanup is detail_smooth with method frequency_split, cutoff 0.045 metres, and strength 1, "
    "then inflate with volume_pct 15. It takes no params. "
    "bulk_up is inflate whose volume_pct is {\"$param\": \"volume_pct\"}. "
    "symmetrize_and_clean is symmetrize whose plane is {\"$param\": \"plane\"}, "
    "then the same detail_smooth as ai_mesh_cleanup. "
    "action run expands the recipe, substitutes params, and applies the op list through blinder_sculpt (sculpt.run). "
    "The returned envelope is that sculpt result and includes determinism.result_hash. "
    "A missing required param is INVALID_PARAM and lists the required param names. The mesh is not written. "
    "An unknown recipe name is INVALID_PARAM and lists the available names. "
    "Unknown keys are INVALID_PARAM and list the valid keys. "
    "Lengths are metres."
)

_ACTIONS = ("save", "list", "run")
_TOOL_KEYS = (
    "action",
    "directory",
    "name",
    "ops",
    "params",
    "object",
    "guards",
    "dry_run",
    "checkpoint",
    "request_id",
    "on_error",
    "seed",
    "symmetry",
    "layer",
    "device",
    "async",
)
_RUN_KEYS = (
    "action",
    "name",
    "object",
    "directory",
    "params",
    "guards",
    "dry_run",
    "checkpoint",
    "request_id",
    "on_error",
    "seed",
    "symmetry",
    "layer",
    "device",
    "async",
)
_SAVE_KEYS = ("action", "directory", "name", "ops")
_LIST_KEYS = ("action", "directory")
_FORWARD = (
    "guards",
    "dry_run",
    "checkpoint",
    "request_id",
    "on_error",
    "seed",
    "symmetry",
    "layer",
    "device",
    "async",
)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_PARAM_KEY = "$param"


def _fail(message: str, path: str, details: dict | None = None) -> NoReturn:
    raise InputError("INVALID_PARAM", message, path, details or {})


def _builtin_dir() -> Path:
    return Path(__file__).resolve().parent / "recipes"


def _name(value, path: str) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        _fail(
            "Recipe name must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}.",
            path,
            {"pattern": "[A-Za-z0-9][A-Za-z0-9_-]{0,63}"},
        )
    return value


def _directory(value, path: str, *, create: bool) -> Path:
    if not isinstance(value, str) or not value:
        _fail("directory must be a non-empty path.", path, {})
    folder = Path(value)
    if create:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _fail(f"Could not create directory {value!r}: {exc}.", path, {})
    if not folder.is_dir():
        _fail(f"directory {value!r} is not a directory.", path, {})
    return folder


def _recipe_names(folder: Path) -> list[str]:
    names = []
    for path in sorted(folder.glob("*.json")):
        if path.is_file() and _NAME.fullmatch(path.stem):
            names.append(path.stem)
    return names


def _builtin_names() -> list[str]:
    """Built-in recipe names, sorted. Empty when the JSON directory is absent."""
    folder = _builtin_dir()
    if not folder.is_dir():
        return []
    return _recipe_names(folder)


def _param_name(value, path: str) -> str:
    if not isinstance(value, str) or _PARAM.fullmatch(value) is None:
        _fail(
            "$param must be a name of letters, digits, and underscore.",
            path,
            {"pattern": "[A-Za-z_][A-Za-z0-9_]{0,63}"},
        )
    return value


def _walk(value, path: str, required: list[str]) -> None:
    """Record ``$param`` names. A placeholder object has that one key."""
    if isinstance(value, dict):
        if _PARAM_KEY in value:
            unknown = sorted(set(value) - {_PARAM_KEY})
            if unknown:
                _fail(
                    f"Unknown key {unknown[0]!r}. Valid keys: [{_PARAM_KEY!r}].",
                    f"{path}.{unknown[0]}" if path else unknown[0],
                    {"valid_keys": [_PARAM_KEY], "unknown": unknown},
                )
            name = _param_name(value[_PARAM_KEY], f"{path}.{_PARAM_KEY}" if path else _PARAM_KEY)
            if name not in required:
                required.append(name)
            return
        for key, item in value.items():
            if not isinstance(key, str):
                _fail("Recipe object keys must be strings.", path, {})
            child = f"{path}.{key}" if path else key
            _walk(item, child, required)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{path}[{index}]", required)
        return
    if value is None or isinstance(value, str) or isinstance(value, bool):
        return
    if isinstance(value, int) and not isinstance(value, bool):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            _fail("Expected a finite number.", path, {})
        return
    _fail(
        "Recipe values must be JSON values or {\"$param\": name}.",
        path,
        {},
    )


def _validate_ops(ops, path: str = "ops") -> list[str]:
    if not isinstance(ops, list) or not ops:
        _fail("ops must be a non-empty list.", path, {})
    required: list[str] = []
    for index, item in enumerate(ops):
        item_path = f"{path}[{index}]"
        if not isinstance(item, dict):
            _fail("Each op must be an object.", item_path, {})
        if _PARAM_KEY not in item and "op" not in item:
            _fail(
                "Each op requires an op key, or must be a {\"$param\": name} object.",
                f"{item_path}.op",
                {"required": ["op"]},
            )
        _walk(item, item_path, required)
    return required


def _substitute(value, params: dict):
    if isinstance(value, dict):
        if set(value) == {_PARAM_KEY}:
            return copy.deepcopy(params[value[_PARAM_KEY]])
        return {key: _substitute(item, params) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, params) for item in value]
    return value


def _bind(required: list[str], params) -> dict:
    if params is None:
        provided = {}
    elif isinstance(params, dict):
        provided = params
    else:
        _fail("params must be an object.", "params", {})
    unknown = sorted(set(provided) - set(required))
    if unknown:
        _fail(
            f"Unknown param {unknown[0]!r}. Valid params: {required}.",
            f"params.{unknown[0]}",
            {"valid_keys": list(required), "unknown": unknown},
        )
    missing = [name for name in required if name not in provided]
    if missing:
        _fail(
            f"Missing required param {missing[0]!r}. Required params: {required}.",
            f"params.{missing[0]}",
            {"required": list(required), "missing": missing},
        )
    return provided


def _read_ops(path: Path, recipe_name: str) -> list:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail(f"Recipe {recipe_name!r} is not a JSON op list: {exc}.", "name", {"recipe": recipe_name})
    if not isinstance(payload, list):
        _fail(
            f"Recipe {recipe_name!r} must be a JSON list of ops.",
            "name",
            {"recipe": recipe_name},
        )
    return payload


def _resolve(recipe_name: str, directory) -> list:
    user_names: list[str] = []
    if directory is not None:
        folder = _directory(directory, "directory", create=False)
        user_names = _recipe_names(folder)
        file = folder / f"{recipe_name}.json"
        if file.is_file():
            return _read_ops(file, recipe_name)
    builtin = _builtin_dir() / f"{recipe_name}.json"
    if builtin.is_file():
        return _read_ops(builtin, recipe_name)
    available = sorted(set(_builtin_names()) | set(user_names))
    _fail(
        f"Unknown recipe {recipe_name!r}. Available: {available}.",
        "name",
        {"available": available, "builtins": _builtin_names()},
    )


def _write_recipe(folder: Path, recipe_name: str, ops: list) -> Path:
    file = folder / f"{recipe_name}.json"
    text = json.dumps(ops, indent=2, allow_nan=False) + "\n"
    temporary = file.with_suffix(".json.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(file)
    except (OSError, ValueError, TypeError) as exc:
        try:
            temporary.unlink()
        except OSError:
            pass
        _fail(f"Could not write recipe {str(file)!r}: {exc}.", "directory", {})
    return file


def _save(directory, name, ops) -> dict:
    recipe_name = _name(name, "name")
    required = _validate_ops(ops)
    folder = _directory(directory, "directory", create=True)
    file = _write_recipe(folder, recipe_name, ops)
    return {
        "ok": True,
        "action": "save",
        "name": recipe_name,
        "directory": str(folder),
        "path": str(file),
        "required": required,
    }


def _list(directory) -> dict:
    folder = None
    user_names: list[str] = []
    if directory is not None:
        folder = _directory(directory, "directory", create=False)
        user_names = _recipe_names(folder)
    builtins = _builtin_names()
    return {
        "ok": True,
        "action": "list",
        "names": sorted(set(builtins) | set(user_names)),
        "builtins": builtins,
        "directory": None if folder is None else str(folder),
    }


def _apply(worker, object_name: str, ops: list, forwarded: dict):
    from .run import run as sculpt_run

    return sculpt_run(worker, object=object_name, ops=ops, **forwarded)


def _run(worker, name, directory, params, object_name, forwarded: dict):
    recipe_name = _name(name, "name")
    if not isinstance(object_name, str) or not object_name:
        _fail("object must be a mesh name.", "object", {})
    template = _resolve(recipe_name, directory)
    required = _validate_ops(template)
    provided = _bind(required, params)
    expanded = _substitute(template, provided)
    if any(not isinstance(item, dict) for item in expanded):
        _fail("Each expanded op must be an object.", "ops", {"required": required})
    return _apply(worker, object_name, expanded, forwarded)


def _reject_unused(present: dict, allowed: tuple) -> None:
    extra = sorted(set(present) - set(allowed))
    if extra:
        _fail(
            f"Unknown key {extra[0]!r}. Valid keys: {list(allowed)}.",
            extra[0],
            {"valid_keys": list(allowed), "unknown": extra},
        )


def recipe(
    worker,
    action: str = "",
    directory=None,
    name=None,
    ops=None,
    params=None,
    object=None,
    **extra,
):
    """Save, list, or run a recipe. Returns the sculpt error object on failure.

    ``run`` returns the ``sculpt.run`` envelope, including ``determinism.result_hash``.
    """
    try:
        forwarded = {}
        for key in _FORWARD:
            if key in extra:
                forwarded[key] = extra.pop(key)
        if extra:
            unknown = sorted(extra)
            _fail(
                f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOOL_KEYS)}.",
                unknown[0],
                {"valid_keys": list(_TOOL_KEYS), "unknown": unknown},
            )
        if action not in _ACTIONS:
            _fail(
                f"action must be one of {list(_ACTIONS)}.",
                "action",
                {"valid": list(_ACTIONS)},
            )
        present = {
            "action": action,
            "directory": directory,
            "name": name,
            "ops": ops,
            "params": params,
            "object": object,
        }
        present = {key: value for key, value in present.items() if value is not None}
        present.update(forwarded)
        if action == "list":
            _reject_unused(present, _LIST_KEYS)
            return _list(directory)
        if action == "save":
            _reject_unused(present, _SAVE_KEYS)
            return _save(directory, name, ops)
        _reject_unused(present, _RUN_KEYS)
        return _run(worker, name, directory, params, object, forwarded)
    except InputError as exc:
        return exc.as_dict()

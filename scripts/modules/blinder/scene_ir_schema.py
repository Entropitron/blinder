# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""JSON Schema for the Scene IR and a validator for the keywords that schema uses."""

from __future__ import annotations

import json
import math
import os
from typing import Any

_SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "scene_ir.schema.json")
_SCHEMA: dict[str, Any] | None = None


class SceneIRSchemaError(ValueError):
    """A Scene IR document does not match the published JSON Schema."""


def load_scene_ir_schema() -> dict[str, Any]:
    """Return the Scene IR JSON Schema document."""
    global _SCHEMA
    if _SCHEMA is None:
        with open(_SCHEMA_PATH, encoding="utf-8") as fh:
            loaded = json.load(fh)
        if not isinstance(loaded, dict):
            raise TypeError("Scene IR schema must be a JSON object")
        _SCHEMA = loaded
    return _SCHEMA


def validate_instance(instance: Any, schema: dict[str, Any] | None = None) -> None:
    """Raise SceneIRSchemaError when `instance` does not match the Scene IR schema."""
    document = schema if schema is not None else load_scene_ir_schema()
    defs = document.get("$defs", {})
    _validate(instance, document, defs, "$")


def _fail(path: str, message: str) -> None:
    raise SceneIRSchemaError(f"{path}: {message}")


def _validate(instance: Any, schema: dict[str, Any], defs: dict[str, Any], path: str) -> None:
    if "$ref" in schema:
        ref = schema["$ref"]
        prefix = "#/$defs/"
        if not isinstance(ref, str) or not ref.startswith(prefix) or ref[len(prefix) :] not in defs:
            _fail(path, f"unknown $ref {ref!r}")
        _validate(instance, defs[ref[len(prefix) :]], defs, path)
        return

    if "allOf" in schema:
        for sub in schema["allOf"]:
            _validate(instance, sub, defs, path)
    if "anyOf" in schema:
        errors: list[str] = []
        for sub in schema["anyOf"]:
            try:
                _validate(instance, sub, defs, path)
                break
            except SceneIRSchemaError as exc:
                errors.append(str(exc))
        else:
            _fail(path, "anyOf failed: " + " | ".join(errors))
    if "oneOf" in schema:
        matches = 0
        errors = []
        for sub in schema["oneOf"]:
            try:
                _validate(instance, sub, defs, path)
                matches += 1
            except SceneIRSchemaError as exc:
                errors.append(str(exc))
        if matches != 1:
            _fail(path, f"oneOf matched {matches}: " + " | ".join(errors))
    if "not" in schema:
        try:
            _validate(instance, schema["not"], defs, path)
        except SceneIRSchemaError:
            pass
        else:
            _fail(path, "not-schema matched")
    if "if" in schema:
        try:
            _validate(instance, schema["if"], defs, path)
            matched = True
        except SceneIRSchemaError:
            matched = False
        if matched and "then" in schema:
            _validate(instance, schema["then"], defs, path)
        elif not matched and "else" in schema:
            _validate(instance, schema["else"], defs, path)

    if "const" in schema and instance != schema["const"]:
        _fail(path, f"expected {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        folded = (
            isinstance(instance, str)
            and any(isinstance(item, str) and item.lower() == instance.lower() for item in schema["enum"])
        )
        if not folded:
            _fail(path, f"{instance!r} is not one of {schema['enum']}")
    if "type" in schema:
        _check_type(instance, schema["type"], path)
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if isinstance(instance, float) and not math.isfinite(instance):
            _fail(path, "expected a finite number")
        if "minimum" in schema and instance < schema["minimum"]:
            _fail(path, f"below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            _fail(path, f"above maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            _fail(path, f"must be greater than {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            _fail(path, f"must be less than {schema['exclusiveMaximum']}")
    if isinstance(instance, str) and "minLength" in schema and len(instance) < int(schema["minLength"]):
        _fail(path, f"shorter than minLength {schema['minLength']}")

    if isinstance(instance, dict):
        props = schema.get("properties") or {}
        for key, sub in props.items():
            if key in instance:
                _validate(instance[key], sub, defs, f"{path}.{key}")
        missing = [key for key in schema.get("required") or [] if key not in instance]
        if missing:
            _fail(path, f"missing {missing}")
        additional = schema.get("additionalProperties", True)
        if additional is False:
            extra = sorted(set(instance) - set(props))
            if extra:
                _fail(path, f"unexpected properties {extra}; expected {sorted(props)}")
        elif isinstance(additional, dict):
            for key, value in instance.items():
                if key not in props:
                    _validate(value, additional, defs, f"{path}.{key}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < int(schema["minItems"]):
            _fail(path, f"fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
            _fail(path, f"more than maxItems {schema['maxItems']}")
        if "items" in schema:
            for index, item in enumerate(instance):
                _validate(item, schema["items"], defs, f"{path}[{index}]")


def _check_type(instance: Any, expected: Any, path: str) -> None:
    allowed = expected if isinstance(expected, list) else [expected]
    if any(_is_type(instance, name) for name in allowed):
        return
    _fail(path, f"expected type {expected}, got {type(instance).__name__}")


def _is_type(instance: Any, name: str) -> bool:
    if name == "object":
        return isinstance(instance, dict)
    if name == "array":
        return isinstance(instance, list)
    if name == "string":
        return isinstance(instance, str)
    if name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if name == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if name == "boolean":
        return isinstance(instance, bool)
    if name == "null":
        return instance is None
    _fail("$", f"unsupported JSON Schema type {name!r}")
    return False

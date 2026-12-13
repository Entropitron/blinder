# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only validation of a composed stage using the installed OpenUSD registry."""

from collections import Counter
from importlib.util import find_spec
from pathlib import Path


def registered_checks():
    if find_spec("pxr.UsdValidation") is None:
        return []
    from pxr import UsdValidation

    registry = UsdValidation.ValidationRegistry()
    return sorted(m.name for m in registry.GetAllValidatorMetadata() if not m.isSuite)


def _locations(error):
    paths = set()
    for site in error.GetSites():
        if site.IsProperty():
            paths.add(str(site.GetProperty().GetPath()))
        elif site.IsPrim():
            paths.add(str(site.GetPrim().GetPath()))
        elif layer := site.GetLayer():
            paths.add(layer.identifier)
    return sorted(paths)


def validate_stage(filepath, *, required_validators=(), max_issues=50, strict=False):
    """Validate authored data, not renderer/device fidelity or all variant combinations."""
    from pxr import Usd

    path = Path(filepath).resolve(strict=True)
    if path.suffix.lower() not in {".usd", ".usda", ".usdc", ".usdz"} or not path.is_file():
        raise ValueError("Expected a USD, USDA, USDC or USDZ file")
    stage = Usd.Stage.Open(str(path))
    result = {
        "ok": False, "openusd": list(Usd.GetVersion()), "validators": [],
        "scope": "Composed stage with payloads and current variant selections; not device playback.",
    }
    issues = []
    for error in stage.GetCompositionErrors():
        issues.append({"id": "composition", "severity": "error", "message": str(error), "sites": []})
    names = registered_checks()
    if not names:
        result["unavailable"] = "This installation has no registered OpenUSD validators."
    else:
        from pxr import UsdValidation

        registry = UsdValidation.ValidationRegistry()
        validators = registry.GetOrLoadValidatorsByName(names)
        if not validators or len(validators) != len(names):
            result["unavailable"] = "Could not load all registered OpenUSD validators."
        else:
            result["validators"] = names
            context = UsdValidation.ValidationContext(validators)
            for error in context.Validate(stage):
                issues.append({
                    "id": error.GetIdentifier(), "severity": error.GetType().name.lower(),
                    "message": error.GetMessage(), "sites": _locations(error),
                })
    missing = sorted(set(required_validators) - set(result["validators"]))
    counts = Counter(issue["severity"] for issue in issues)
    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda item: (order.get(item["severity"], 3), item["id"], item["sites"], item["message"]))
    result.update(
        ok=bool(result["validators"]) and not missing and not counts["error"] and not (strict and counts["warn"]),
        missing_validators=missing, counts=dict(counts), issues=issues[:max_issues],
        omitted=max(0, len(issues) - max_issues),
    )
    return result

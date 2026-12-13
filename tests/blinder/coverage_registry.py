# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Index fixture evidence by feature and operation. No network or installed readers needed."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from interchange_evidence import CHECKS, INVENTORY, OPERATIONS, catalog_digest


def subjects():
    gltf = INVENTORY["gltf"]
    entries = {f"gltf.{name}": {"group": "glTF schema"} for name in gltf["core"]}
    for group, names in gltf["extensions"].items():
        for name in names:
            entries[name] = {"group": f"glTF {group}"}
    for version, plugins in INVENTORY["usd"].items():
        for plugin, names in plugins.items():
            for name in names:
                subject = entries.setdefault(f"usd.{name}", {"group": "USD schema", "plugins": {}})
                subject["plugins"][version] = plugin

    # These test subjects aren't schema identifiers. Do not assign them a
    # revision, or imply a draft is an extension in the pinned Khronos tree.
    entries["gltf.morph-targets"] = {"group": "glTF behavior"}
    if "KHR_materials_diffuse_roughness" not in entries:
        entries["KHR_materials_diffuse_roughness"] = {"group": "outside glTF snapshot"}
    for name in ("sublayers", "references", "payloads", "variant-selection", "inherits", "specializes",
                 "layer-offsets", "package", "preview-surface", "displacement", "materialx"):
        entries[f"usd.{name}"] = {"group": "USD behavior"}
    return entries


def _observations(report, expected):
    """Only accept rows issued for this exact catalog. No substring joins or file-level passes."""
    if report.get("schema") != "blinder.interchange-evidence.v1" or report.get("catalog_sha256") != catalog_digest():
        raise ValueError("Missing or stale catalog identifier; rerun run_suite.py --evidence-out")
    if (not isinstance(report.get("suites_passed"), bool) or not isinstance(report.get("checks"), list)
            or not re.fullmatch("[0-9a-f]{64}", report.get("executable_sha256", ""))):
        raise ValueError("Invalid suite report or executable digest")
    seen = set()
    observed = defaultdict(list)
    for row in report["checks"]:
        if "feature" not in row:
            continue
        case = row["feature"], row["suite"], row["scope"]
        if case in seen or case not in expected:
            raise ValueError(f"Duplicate or undeclared fixture: {case}")
        seen.add(case)
        for operation, results in row["evidence"].items():
            if operation not in OPERATIONS or not isinstance(results, list):
                raise ValueError(f"Invalid evidence for {operation}")
            for result in results:
                reader = result["reader"]
                if (operation, reader) not in expected[case]:
                    raise ValueError(f"Undeclared reader or operation for {case}: {reader} {operation}")
                status = result["status"]
                if status not in {"passed", "failed", "skipped"} or (status == "failed" and report["suites_passed"]):
                    raise ValueError(f"Invalid status for {reader}")
                version = result.get("version")
                if version is not None and (reader == "blinder" or not isinstance(version, str) or not version.strip()):
                    raise ValueError(f"Invalid reader version: {reader}")
                if reader != "blinder" and status == "passed" and version is None:
                    raise ValueError(f"Missing independent reader version: {reader}")
                rows = observed[case, operation, reader]
                if any(r["status"] == status and r.get("version") == version for r in rows):
                    raise ValueError(f"Duplicate result for {case}: {reader} {operation}")
                rows.append({key: result[key] for key in ("reader", "status", "version") if key in result})
    return observed


def _status(rows, catalog):
    if not rows:
        return "unclaimed"
    if catalog:
        return "declared"
    states = {row["status"] for row in rows}
    if "failed" in states:
        return "mixed" if "passed" in states else "failed"
    if "passed" in states:
        return "recorded" if states == {"passed"} else "partial"
    return "skipped" if states == {"skipped"} else "missing"


def build(report=None):
    features = subjects()
    expected = {}
    for check in CHECKS:
        if not check.feature:
            continue
        case = check.feature, f"{check.suite}_test.py", check.scope
        if case in expected or check.feature not in features:
            raise ValueError(f"Duplicate or unregistered case: {case}")
        claims = expected[case] = {}
        for reader, ops in {"blinder": check.direct, **check.consumers}.items():
            flags = list(check.gate)
            if reader != "blinder":
                flag = {"usd-core": "--usd-python", "godot": "--godot"}.get(reader, "--consumers")
                if flag not in flags:
                    flags.append(flag)
            for op in ops.split():
                if op not in OPERATIONS or (op, reader) in claims:
                    raise ValueError(f"Unknown or duplicate operation for {case}: {reader} {op}")
                claims[op, reader] = flags

    catalog = report is None
    observed = {} if catalog else _observations(report, expected)
    slots = defaultdict(list)
    for case, claims in expected.items():
        feature, suite, scope = case
        for (op, reader), flags in claims.items():
            rows = observed.get((case, op, reader)) or [
                {"reader": reader, "status": "declared" if catalog else "missing"}
            ]
            for row in rows:
                slots[feature, op].append({**row, "suite": suite, "scope": scope, "required_flags": flags})

    counts = Counter()
    for feature, entry in features.items():
        entry["operations"] = {}
        for op in OPERATIONS:
            rows = slots.get((feature, op), [])
            state = _status(rows, catalog)
            counts[state] += 1
            entry["operations"][op] = {"status": state, "sources": rows} if rows else {"status": state}
    result = {
        "schema": "blinder.interchange-coverage.v1", "kind": "catalog" if catalog else "coverage",
        "scope": "Fixture results only. Inventory inclusion, a declaration or a passing file is not conformance.",
        "catalog_sha256": catalog_digest(), "gltf_revision": INVENTORY["gltf"]["revision"],
        "usd_versions": sorted(INVENTORY["usd"]), "features": features, "counts": dict(counts),
    }
    if not catalog:
        result.update(executable_sha256=report["executable_sha256"], suites_passed=report["suites_passed"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", nargs="?", type=Path, help="JSON from run_suite.py --evidence-out")
    parser.add_argument("--feature", help="Show one entry, e.g. usd.ClipsAPI or KHR_animation_pointer")
    parser.add_argument("--out", type=Path, help="Write JSON to this file and print a short summary")
    args = parser.parse_args()
    try:
        report = json.loads(args.evidence.read_text()) if args.evidence else None
        if args.evidence and not isinstance(report, dict):
            raise ValueError("Expected a JSON evidence object")
        result = build(report)
    except (KeyError, TypeError, ValueError, OSError, AttributeError) as error:
        parser.error(f"Cannot generate coverage: {error}")
    features = result["features"]
    if args.feature and args.feature not in features:
        parser.error(f"Unknown feature: {args.feature}")
    if args.feature:
        result["features"] = {args.feature: features[args.feature]}
        result["counts"] = dict(Counter(op["status"] for op in features[args.feature]["operations"].values()))
    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if not args.out:
        print(payload, end="")
        return
    args.out.write_text(payload)
    counts = ", ".join(f"{count} {name}" for name, count in sorted(result["counts"].items()))
    print(f"Interchange {result['kind']}: {len(result['features'])} subjects. Operations: {counts}.")
    print(result["scope"])


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Validate independent USDA fixtures, including a missing dependency, via MCP and a second reader."""

import argparse
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

from agent_e2e_test import McpClient


def check(validate, root, require_registry):
    plain = root / "minimal.usda"
    plain.write_text('#usda 1.0\ndef Xform "Root" {}\n')
    valid = root / "valid.usda"
    header = '#usda 1.0\n(\n    defaultPrim = "Root"\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n'
    valid.write_text(header + 'def Xform "Root" {}\n')
    missing = root / "missing.usda"
    missing.write_text(header + 'def Xform "Root" (references = @./absent.usda@) {}\n')
    name = "usdGeomValidators:StageMetadataChecker"
    good = validate(str(valid), required_validators=[name], strict=True)
    bad = validate(str(missing))
    assert not bad["ok"] and any(i["id"] == "composition" for i in bad["issues"]), bad
    assert any("absent.usda" in i["message"] for i in bad["issues"]), bad
    if "unavailable" in good:
        assert not require_registry and not good["ok"] and good["missing_validators"] == [name], good
        return
    assert good["ok"] and name in good["validators"], good
    assert not validate(str(valid), required_validators=["unknown:Check"])["ok"]
    report = validate(str(plain), max_issues=1)
    assert not report["ok"] and report["counts"]["error"] >= 3 and report["omitted"] >= 2, report
    assert len(report["issues"]) == 1 and report["issues"][0]["sites"] == ["/"]
    assert not validate(str(plain), max_issues=0)["ok"]
    print(json.dumps(good["openusd"]), len(good["validators"]), "validators")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", nargs="?")
    parser.add_argument("--usd-python")
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--require-registry", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.standalone:
            module = Path(__file__).resolve().parents[2] / "scripts/modules/blinder/stage_validation.py"
            check(runpy.run_path(str(module))["validate_stage"], Path(tmp), True)
        else:
            client = McpClient(args.binary, "--no-python")
            try:
                client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

                def validate(filepath, **options):
                    return client.tool("blinder_validate_stage", {"filepath": filepath, **options})[0]

                check(validate, Path(tmp), args.require_registry)
            finally:
                client.close()
            if args.usd_python:
                subprocess.run([args.usd_python, __file__, "--standalone"], check=True, timeout=60)

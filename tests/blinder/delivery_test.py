#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the same articulated asset over MCP and in a fresh USD reader."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient


def build_lamp(binary, root):
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        spec = json.loads((Path(__file__).parent / "fixtures/task_lamp.blinder.json").read_text())
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        request = {"profile": "usd_standard", "required": ["animation"]}
        plan, _ = client.tool("blinder_plan_delivery", request)
        assert plan["sources"]["animation"] == ["Hinge"], plan
        assert "export_animation" in plan["blocked"][0], plan

        def must_fail(arguments, reason):
            result = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": arguments})["result"]
            assert result["isError"] and reason in result["content"][0]["text"], result

        must_fail({**request, "output_dir": str(root / "bad")}, "export_animation")
        assert not list(root.iterdir())
        finish = {"Enamel": {"pbr": {"base_color": [0.01, 0.08, 0.5, 1], "roughness": .35}}}
        change = {"materials": finish, "preview": True}
        preview, _ = client.tool("blinder_revise_materials", change)
        assert preview["objects"] == ["Base", "Shade"], preview

        def identities():
            result, _ = client.tool("blinder_run_python", {"code": (
                "result = [blinder.data.objects['Shade'].data.as_pointer(), "
                "blinder.data.objects['Hinge'].animation_data.action.as_pointer()]"
            )})
            assert result["ok"], result
            return result["result"]

        before = identities()
        args = {"materials": finish, "expected_revision": preview["before"]}
        applied, _ = client.tool("blinder_revise_materials", args)
        assert applied["revision"] == preview["revision"] != preview["before"]
        assert identities() == before
        stale = client.call("tools/call", {"name": "blinder_revise_materials", "arguments": args})["result"]
        assert stale["isError"] and "Stale" in stale["content"][0]["text"]
        broken = {"Enamel": spec["materials"]["Enamel"], "Steel": {"pbr": {"normal_image": str(root / "missing.png")}}}
        rejected = client.call("tools/call", {
            "name": "blinder_revise_materials", "arguments": {"materials": broken},
        })["result"]
        assert rejected["isError"], rejected
        unchanged, _ = client.tool("blinder_revise_materials", change)
        assert unchanged["before"] == applied["revision"] and not unchanged["materials"]

        for profile in ("gltf_glb", "usd_standard", "gltf_separate", "usd_ascii", "usd_arkit"):
            directory = root / profile
            args = {**request, "profile": profile, "output_dir": str(directory)}
            if profile.startswith("usd"):
                args["options"] = {"export_animation": True}
            response = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": args})["result"]
            assert not response["isError"], response
            report = response["structuredContent"]
            assert report == json.loads(response["content"][0]["text"])
            assert report["features_written"]["animation"] > 0, report
            saved = json.loads((directory / "delivery.json").read_text())
            assert report["sha256"] == saved["sha256"]
            must_fail(args, "new directory")
            for name, digest in saved["sha256"].items():
                assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
    finally:
        client.close()


def check_usd(binary, root):
    script = f"""
import math
from pxr import Usd, UsdGeom
from pathlib import Path
paths = list(Path({str(root)!r}).glob("usd_*/asset.usd*"))
assert len(paths) == 3
for path in paths:
    stage = Usd.Stage.Open(str(path))
    assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 25
    socket, = [p for p in stage.Traverse() if p.GetName() == "BulbSocket"]
    for frame in range(1, 26):
        matrix = UsdGeom.Xformable(socket).ComputeLocalToWorldTransform(frame)
        x,y,z = matrix.ExtractTranslation()
        angle = math.radians((frame - 1) * 2.5)
        expected = (.075 * math.cos(angle) + .04 * math.sin(angle),
                    .36 + .04 * math.cos(angle) - .075 * math.sin(angle), 0)
        assert math.dist((x,y,z), expected) < .001, (path, frame, (x,y,z), expected)
"""
    subprocess.run([binary, "--python-expr", script], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--consumers", action="store_true", help="Requires npm ci --prefix tests/blinder/consumers")
    parser.add_argument("binary")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        build_lamp(args.binary, Path(tmp))
        check_usd(args.binary, Path(tmp))
        if args.consumers:
            subprocess.run(["node", Path(__file__).parent / "consumers/lamp.mjs", tmp], check=True, timeout=60)

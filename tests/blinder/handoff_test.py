#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Three independent compact MCP sessions: edit, rebuild elsewhere, verify delivery."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import struct
import tempfile

from agent_e2e_test import McpClient


@contextmanager
def session(binary):
    client = McpClient(binary, "--compact", "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.notify("notifications/initialized")
        tools = client.call("tools/list")["result"]["tools"]
        assert {t["name"] for t in tools} == {"blinder_discover", "blinder_invoke"}

        def invoke(operation, **arguments):
            return client.tool("blinder_invoke", {"operation": "blinder_" + operation, "arguments": arguments})[0]

        yield invoke
    finally:
        client.close()


def content(path):
    """Compare the entire binary payload, including maps and motion, not just object counts."""
    data = path.read_bytes()
    size, = struct.unpack_from("<I", data, 12)
    doc = json.loads(data[20:20 + size])
    # File stems change when the source images are addressed by content.
    for image in doc["images"]:
        image.pop("name", None)
    assert len(doc["images"]) >= 3 and doc["animations"][0]["channels"]
    return doc, hashlib.sha256(data[20 + size:]).hexdigest()


def handoff(binary, root):
    lamp = Path(__file__).resolve().parent / "fixtures/task_lamp.blinder.json"
    request = {"profile": "gltf_game", "required": ["animation"],
               "budgets": {"max_draws": 4, "max_visible_triangles": 12000, "max_resident_bytes": 16777216}}
    with tempfile.TemporaryDirectory(dir=root) as work, session(binary) as call:
        call("load_scene", filepath=str(lamp))
        maps = call("generate_surface", preset="chipped_enamel", resolution=64, seed=42,
                    color=[.01, .08, .5], output_dir=work + "/blue")
        change = {"Enamel": {"pbr": maps["pbr"]}}
        preview = call("revise_materials", materials=change, preview=True)
        assert preview["objects"] == ["Base", "Shade"]
        call("revise_materials", materials=change, expected_revision=preview["before"])
        recipe = work + "/source.blinder.json"
        call("save_scene", filepath=recipe)
        call("publish_asset", output_dir=work + "/original", **request)
        baseline = content(Path(work) / "original/asset.glb")
        snapshot = call("bundle_recipe", filepath=recipe, output_dir=work + "/snapshot",
                        expected_sha256=hashlib.sha256(Path(recipe).read_bytes()).hexdigest())
        Path(work, "snapshot").rename(root / "editable handoff")

    # No old files, cached image datablocks or live animation actions.
    with tempfile.TemporaryDirectory(dir=root) as work, session(binary) as call:
        relocated = root / "editable handoff" / snapshot["scene"]
        assert hashlib.sha256(relocated.read_bytes()).hexdigest() == snapshot["scene_sha256"]
        for entry in snapshot["resources"]:
            assert hashlib.sha256((relocated.parent / entry["path"]).read_bytes()).hexdigest() == entry["sha256"]
        call("load_scene", filepath=str(relocated))
        assert not call("plan_delivery", **request)["blocked"]
        result = call("publish_asset", output_dir=work + "/game", **request)
        assert content(Path(work) / "game/asset.glb") == baseline
        game = Path(work, "game").rename(root / "runtime handoff")

    with session(binary) as call:
        verification = call("verify_delivery", output_dir=str(game),
                            expected_manifest_sha256=result["manifest_sha256"], budgets=request["budgets"])
        assert verification["ok"], verification["errors"]
        assert verification["runtime"]["ok"] and verification["budgets"]["ok"]
        assert verification["features"]["actual"]["animation"] > 0
        metadata = call("verify_runtime", filepath=str(game / "asset.glb"))
        expected = json.loads(lamp.read_text())["runtime"]
        assert metadata["ok"], metadata["errors"]
        # glTF node order follows the exported hierarchy, not recipe order.
        for block in (expected, metadata["metadata"]):
            block["nodes"].sort(key=lambda item: item["id"])
        assert metadata["metadata"] == expected, (metadata["metadata"], expected)
        assert result["manifest_sha256"] == hashlib.sha256((game / "delivery.json").read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    with tempfile.TemporaryDirectory() as tmp:
        handoff(parser.parse_args().binary, Path(tmp))

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check provider isolation, cache integrity, replay, cancellation and recovery over MCP."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time

from agent_e2e_test import McpClient

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[1] / "scripts/blinder_agent_kit/providers/finish.py"


def run(binary, root):
    registry = root / "providers.json"
    example = {
        "version": "1.0",
        "tasks": ["finish"],
        "command": [sys.executable, str(EXAMPLE)],
        "outputs": ["scene_ir"],
        "deterministic": True,
        "parameters": {
            "type": "object", "additionalProperties": False,
            "properties": {"material": {"type": "string"}, "color": {
                "type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1},
            }},
            "required": ["material", "color"],
        },
    }
    registry.write_text(json.dumps({
        "version": 1, "cache_dir": str(root / "cache"),
        "providers": {
            "local": example,
            "slow": {**example, "command": [sys.executable, "-c", (
                "import time, pathlib; pathlib.Path('progress.json').write_text('{\"fraction\": 0.2}'); time.sleep(30)"
            )]},
            "bad": {**example, "command": [sys.executable, "-c", "raise SystemExit(2)"]},
        },
    }))
    os.environ["BLINDER_PROVIDERS"] = str(registry)
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, **kwargs):
            return client.tool("blinder_" + name, kwargs)[0]

        def launch(provider):
            return tool("submit_job", provider=provider, task="finish",
                        parameters={"material": "Enamel", "color": [0.02, 0.05, 0.5]},
                        inputs=[str(HERE / "fixtures/task_lamp.blinder.json")])["job_id"]

        def finish(job_id):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                data = tool("job_status", job_id=job_id)
                if data["state"] not in ("running", "queued"):
                    return data
                time.sleep(.02)
            raise AssertionError("MCP job never completed")

        catalog = tool("providers")["providers"]
        assert set(catalog) == {"local", "slow", "bad"} and "command" not in catalog["local"]
        invalid = client.call("tools/call", {"name": "blinder_submit_job", "arguments": {
            "provider": "local", "task": "finish", "parameters": {"material": "Enamel", "color": [-1, 0, 0]},
        }})["result"]
        assert invalid["isError"] and "minimum" in invalid["content"][0]["text"]
        slow = launch("slow")
        job = launch("local")
        result = finish(job)
        assert result["state"] == "completed" and not result["cached"], result
        assert tool("job_status", job_id=slow)["state"] == "running"
        deadline = time.monotonic() + 5
        while tool("job_status", job_id=slow).get("fraction") != .2:
            assert time.monotonic() < deadline
            time.sleep(.02)
        tool("cancel_job", job_id=slow)
        assert finish(slow)["state"] == "cancelled"
        assert finish(launch("bad"))["state"] == "failed"
        replay = finish(launch("local"))
        assert replay["cached"] and replay["job_id"] == job
        asset = Path(result["directory"]) / result["result"]["artifacts"][0]["path"]
        spec = json.loads(asset.read_text())
        assert spec["materials"]["Enamel"]["pbr"]["base_color"] == [.02, .05, .5, 1.]
        assert tool("compile_scene", spec=spec, clear=True)["object_count"] == 5
        client.close()
        config = json.loads(registry.read_text())
        config["providers"]["recorded"] = {
            **example, "command": [sys.executable, str(EXAMPLE.with_name("replay.py")), result["directory"]],
        }
        registry.write_text(json.dumps(config))
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        assert finish(job)["result"] == result["result"]
        recorded = finish(launch("recorded"))
        assert recorded["result"] == result["result"] and recorded["job_id"] != job, recorded
        asset.write_text("damaged")
        assert "Corrupt" in finish(launch("local"))["error"]
    finally:
        client.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(sys.argv[1], Path(tmp))

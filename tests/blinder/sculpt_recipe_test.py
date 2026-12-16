#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_sculpt_recipe.

Drives ``blinder -c mcp``. save writes a caller-directory JSON op list.
run substitutes ``{"$param": "<name>"}`` and applies the list through
blinder_sculpt. Built-in ai_mesh_cleanup is the lean-mesh op list from
sculpt_lean_test.py, measured with that test's band call on the ribbed torso.

Usage:
    python3 tests/blinder/sculpt_recipe_test.py /path/to/blinder
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

AMOUNT_M = 0.01
BUILTINS = ("ai_mesh_cleanup", "bulk_up", "symmetrize_and_clean")


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "300"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str, timeout_s: int = 180) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": timeout_s})
        assert payload["ok"] is True, payload
        return payload["result"]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)


def _load_lean():
    path = Path(__file__).resolve().parent / "sculpt_lean_test.py"
    spec = importlib.util.spec_from_file_location("sculpt_lean_for_recipe", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def _recipe_run(client: McpClient, **arguments: Any) -> dict[str, Any]:
    arguments["action"] = "run"
    arguments.setdefault("device", "cpu")
    arguments.setdefault("checkpoint", False)
    return client.tool("blinder_sculpt_recipe", arguments)


def _check_builtin_files(fixture) -> None:
    folder = Path(__file__).resolve().parents[2] / "scripts" / "modules" / "blinder" / "sculpt" / "recipes"
    cleanup = json.loads((folder / "ai_mesh_cleanup.json").read_text(encoding="utf-8"))
    assert cleanup == [
        {
            "op": "detail_smooth",
            "method": "frequency_split",
            "cutoff": fixture.DETAIL_CUTOFF_M,
            "strength": 1,
        },
        {"op": "inflate", "volume_pct": fixture.INFLATE_VOLUME_PCT},
    ], cleanup
    assert fixture.DETAIL_CUTOFF_M == 0.045
    assert fixture.INFLATE_VOLUME_PCT == 15
    bulk = json.loads((folder / "bulk_up.json").read_text(encoding="utf-8"))
    assert bulk == [{"op": "inflate", "volume_pct": {"$param": "volume_pct"}}], bulk
    symmetrize = json.loads((folder / "symmetrize_and_clean.json").read_text(encoding="utf-8"))
    assert symmetrize[0] == {"op": "symmetrize", "plane": {"$param": "plane"}}, symmetrize
    assert symmetrize[1]["op"] == "detail_smooth"
    assert symmetrize[1]["method"] == "frequency_split"
    assert symmetrize[1]["cutoff"] == fixture.DETAIL_CUTOFF_M
    assert symmetrize[1]["strength"] == 1


def _nudge(client: McpClient, folder: Path) -> None:
    client.python(
        "import blinder\n"
        "blinder.clear_scene()\n"
        "blinder.create_grid('NudgeA', x_segments=4, y_segments=4, size=2.0, calc_uvs=False)\n"
        "blinder.create_grid('NudgeB', x_segments=4, y_segments=4, size=2.0, calc_uvs=False)\n"
        "blinder.create_grid('NudgeDirect', x_segments=4, y_segments=4, size=2.0, calc_uvs=False)\n"
        "result = True\n"
    )
    before = digest(client, "NudgeA")
    ops = [{"op": "draw", "amount_m": {"$param": "amount_m"}}]
    saved = client.tool(
        "blinder_sculpt_recipe",
        {
            "action": "save",
            "directory": str(folder),
            "name": "nudge",
            "ops": ops,
        },
    )
    assert saved["ok"] is True and saved["action"] == "save", saved
    assert saved["name"] == "nudge"
    stored = json.loads(Path(saved["path"]).read_text(encoding="utf-8"))
    assert stored == ops, stored
    assert saved["required"] == ["amount_m"], saved

    bare = client.tool("blinder_sculpt_recipe", {"action": "list"})
    assert bare["ok"] is True, bare
    assert bare["names"] == list(BUILTINS), bare
    assert bare["builtins"] == list(BUILTINS), bare
    listed = client.tool(
        "blinder_sculpt_recipe",
        {"action": "list", "directory": str(folder)},
    )
    assert listed["ok"] is True, listed
    assert listed["names"] == sorted([*BUILTINS, "nudge"]), listed
    assert listed["builtins"] == list(BUILTINS), listed

    missing = _recipe_run(
        client,
        name="nudge",
        directory=str(folder),
        object="NudgeA",
    )
    assert missing["ok"] is False and missing["error"]["code"] == "INVALID_PARAM", missing
    assert "amount_m" in missing["error"]["message"], missing
    assert "amount_m" in missing["error"]["details"]["required"], missing
    assert digest(client, "NudgeA") == before

    unknown_param = _recipe_run(
        client,
        name="nudge",
        directory=str(folder),
        object="NudgeA",
        params={"nope": 1},
    )
    assert unknown_param["ok"] is False and unknown_param["error"]["code"] == "INVALID_PARAM", unknown_param
    assert "nope" in unknown_param["error"]["message"], unknown_param
    assert unknown_param["error"]["details"]["valid_keys"] == ["amount_m"], unknown_param
    assert digest(client, "NudgeA") == before

    bad = client.tool(
        "blinder_sculpt_recipe",
        {
            "action": "save",
            "directory": str(folder),
            "name": "bad_draw",
            "ops": [{"op": "draw", "amount_m": {"$param": "amount_m"}, "nope": 1}],
        },
    )
    assert bad["ok"] is True, bad
    rejected = _recipe_run(
        client,
        name="bad_draw",
        directory=str(folder),
        object="NudgeA",
        params={"amount_m": AMOUNT_M},
    )
    assert rejected["ok"] is False and rejected["error"]["code"] == "INVALID_PARAM", rejected
    assert "nope" in rejected["error"]["message"], rejected
    assert "amount_m" in rejected["error"]["details"]["valid_keys"], rejected
    assert digest(client, "NudgeA") == before

    expanded = [{"op": "draw", "amount_m": AMOUNT_M}]
    first = _recipe_run(
        client,
        name="nudge",
        directory=str(folder),
        object="NudgeA",
        params={"amount_m": AMOUNT_M},
    )
    assert first["ok"] is True and first["committed"] is True, first
    second = _recipe_run(
        client,
        name="nudge",
        directory=str(folder),
        object="NudgeB",
        params={"amount_m": AMOUNT_M},
    )
    assert second["ok"] is True and second["committed"] is True, second
    direct = client.tool(
        "blinder_sculpt",
        {
            "object": "NudgeDirect",
            "device": "cpu",
            "checkpoint": False,
            "ops": expanded,
        },
    )
    assert direct["ok"] is True and direct["committed"] is True, direct
    first_hash = first["determinism"]["result_hash"]
    assert isinstance(first_hash, str) and len(first_hash) == 64, first
    assert second["determinism"]["result_hash"] == first_hash, (first, second)
    assert direct["determinism"]["result_hash"] == first_hash, (first, direct)
    assert digest(client, "NudgeA") != before


def _cleanup(client: McpClient, lean, fixture) -> None:
    made = client.python(lean._setup_code(), timeout_s=240)
    triangles = int(made["triangles"])
    assert 0 < triangles < 200_000, triangles
    assert made["object"] == fixture.OBJECT_NAME, made
    measure_args = {
        "object": fixture.OBJECT_NAME,
        "list_fields": True,
        "measure": [{"volume": {"region": {"part": fixture.PART_NAME}}}],
        "band_energy": [{
            "region": {"part": fixture.PART_NAME},
            "cutoff_m": fixture.LONG_BAND_M[0],
            "bands_m": [list(fixture.RIB_BAND_M), list(fixture.LONG_BAND_M)],
        }],
    }
    before = client.tool("blinder_sculpt_measure", measure_args)
    assert before["ok"] is True, before
    assert before["mesh"]["closed"] is True, before["mesh"]
    rib_before = lean._band(before, 0)
    long_before = lean._band(before, 1)
    volume_before = float(before["measure"][0]["value"])
    assert before["measure"][0]["kind"] == "volume"
    assert before["measure"][0]["volume_valid"] is True, before["measure"]
    assert rib_before > 0.0 and long_before > 0.0, (rib_before, long_before)

    sculpted = _recipe_run(client, name="ai_mesh_cleanup", object=fixture.OBJECT_NAME)
    assert sculpted["ok"] is True and sculpted["committed"] is True, sculpted
    assert isinstance(sculpted["determinism"]["result_hash"], str) and sculpted["determinism"]["result_hash"]
    assert sculpted["stats"]["foldovers"]["new"] == 0, sculpted["stats"]["foldovers"]
    assert all(item["guard"] != "foldover" for item in sculpted["guards"]["tripped"]), sculpted["guards"]

    after = client.tool("blinder_sculpt_measure", measure_args)
    assert after["ok"] is True, after
    rib_after = lean._band(after, 0)
    long_after = lean._band(after, 1)
    volume_after = float(after["measure"][0]["value"])
    assert after["measure"][0]["volume_valid"] is True, after["measure"]
    rib_drop = 1.0 - rib_after / rib_before
    long_ratio = long_after / long_before
    volume_ratio = volume_after / volume_before
    assert rib_drop >= 0.80, (rib_before, rib_after, rib_drop)
    assert abs(long_ratio - 1.0) <= 0.05, (long_before, long_after, long_ratio)
    assert abs(volume_ratio - 1.15) <= 0.01, (volume_before, volume_after, volume_ratio)
    print(
        f"[PASS] sculpt_recipe rib_drop {rib_drop:.3f}"
        f" long_ratio {long_ratio:.3f}"
        f" volume_ratio {volume_ratio:.4f}"
    )


def run(binary: str) -> None:
    lean = _load_lean()
    fixture = lean._load_fixture()
    _check_builtin_files(fixture)
    client = McpClient(binary)
    folder = Path(tempfile.mkdtemp(prefix="sculpt-recipe-"))
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(item for item in tools if item["name"] == "blinder_sculpt_recipe")
        text = listed["description"]
        for phrase in (
            "save",
            "list",
            "run",
            "$param",
            "ai_mesh_cleanup",
            "bulk_up",
            "symmetrize_and_clean",
            "result_hash",
            "INVALID_PARAM",
            "metres",
        ):
            assert phrase in text, phrase
        schema = listed["inputSchema"]
        assert schema["additionalProperties"] is False
        assert schema["required"] == ["action"]
        for key in ("action", "directory", "name", "ops", "params", "object"):
            assert key in schema["properties"], key
        _nudge(client, folder)
        _cleanup(client, lean, fixture)
    finally:
        client.close()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_recipe_test.py <blinder>")
    run(sys.argv[1])

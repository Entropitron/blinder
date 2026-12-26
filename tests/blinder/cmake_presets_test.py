#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CMakePresets.json matches the agent CMake configs. Does not launch Blinder."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRESETS = ROOT / "CMakePresets.json"
AGENT_CMAKE = ROOT / "build_files" / "cmake" / "config" / "blinder_agent.cmake"


def _agent_cache() -> dict[str, str]:
    text = AGENT_CMAKE.read_text(encoding="utf-8")
    found = re.findall(r"^set\((\S+)\s+(\S+)\s+CACHE BOOL", text, re.M)
    assert found, f"no CACHE BOOL options in {AGENT_CMAKE}"
    return {name: value for name, value in found}


def _preset_map(data: dict) -> dict[str, dict]:
    presets = {item["name"]: item for item in data["configurePresets"]}
    return presets


def _resolved_cache(presets: dict[str, dict], name: str) -> dict[str, str]:
    item = presets[name]
    merged: dict[str, str] = {}
    inherits = item.get("inherits")
    if inherits:
        parents = inherits if isinstance(inherits, list) else [inherits]
        for parent in parents:
            merged.update(_resolved_cache(presets, parent))
    merged.update({k: str(v) for k, v in item.get("cacheVariables", {}).items()})
    return merged


def main() -> int:
    assert PRESETS.is_file(), f"missing {PRESETS}"
    data = json.loads(PRESETS.read_text(encoding="utf-8"))
    presets = _preset_map(data)
    for name in ("agent-lite", "agent-full", "macos-arm64"):
        assert name in presets, f"missing configure preset {name}"

    expected = _agent_cache()
    full = _resolved_cache(presets, "agent-full")
    for key, value in expected.items():
        assert full.get(key) == value, f"agent-full {key}={full.get(key)!r} != {value!r}"

    lite = _resolved_cache(presets, "agent-lite")
    assert lite.get("WITH_BLINDER_AGENT") == "ON"
    assert lite.get("WITH_HEADLESS") == "ON"
    assert lite.get("WITH_PYTHON") == "ON"
    assert lite.get("WITH_CYCLES") == "OFF"
    for key, value in expected.items():
        if key == "WITH_CYCLES":
            continue
        assert lite.get(key) == value, f"agent-lite {key}={lite.get(key)!r} != {value!r}"

    macos = _resolved_cache(presets, "macos-arm64")
    assert macos.get("CMAKE_OSX_ARCHITECTURES") == "arm64"
    for key, value in expected.items():
        assert macos.get(key) == value, f"macos-arm64 {key}={macos.get(key)!r} != {value!r}"

    print("cmake_presets_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

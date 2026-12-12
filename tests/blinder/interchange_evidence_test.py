#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Godot fixture-evidence reporting. A positional Blinder binary is optional."""

import argparse
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import interchange_evidence as evidence

HERE = Path(__file__).resolve().parent
GODOT, VERSION = "godot", "4.8.test"
SUITES = ("world_playback", "drafting_lamp", "delivery")


def run(script, flags, passed=True):
    return SimpleNamespace(spec=SimpleNamespace(script=HERE / script, extra_args=list(flags)), passed=passed)


def godot_rows(report, suite):
    name = f"{suite}_test.py"
    return [item for row in report["checks"] if row["suite"] == name
            for values in row["evidence"].values() for item in values if item["reader"] == "godot"]


def report(results, binary):
    with patch("interchange_evidence.subprocess.check_output", return_value=VERSION + "\nextra\n") as probe:
        return evidence.build(results, binary), probe


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", nargs="?")
    binary = parser.parse_args(argv).binary
    with tempfile.NamedTemporaryFile() as handle:
        if binary is None:
            handle.write(b"blinder")
            handle.flush()
            binary = handle.name
        headless_flags, render_flags = ["--godot", GODOT], ["--godot", GODOT, "--render"]
        headless, probe = report([run(f"{name}_test.py", headless_flags) for name in SUITES], binary)
        assert probe.call_count == 1 and probe.call_args.args[0] == [GODOT, "--version"]
        rendered, probe = report([run(f"{name}_test.py", render_flags) for name in SUITES], binary)
        assert probe.call_count == 1
        for name in SUITES:
            alone, wider = godot_rows(headless, name), godot_rows(rendered, name)
            assert alone and {item["status"] for item in alone} == {"passed"}
            assert {item["version"] for item in alone + wider} == {VERSION}
        assert len(godot_rows(rendered, "world_playback")) > len(godot_rows(headless, "world_playback"))
        assert len(godot_rows(rendered, "drafting_lamp")) > len(godot_rows(headless, "drafting_lamp"))
        assert len(godot_rows(rendered, "delivery")) == len(godot_rows(headless, "delivery"))
        absent, probe = report([
            run("world_playback_test.py", ["--render"]), run("world_playback_test.py", ["--godot"]),
            run("drafting_lamp_test.py", []), run("delivery_test.py", ["--consumers"]),
        ], binary)
        assert probe.call_count == 0 and not any(godot_rows(absent, name) for name in SUITES)
        failed, probe = report([
            run("world_playback_test.py", render_flags, False), run("delivery_test.py", headless_flags, False),
        ], binary)
        failed_rows = godot_rows(failed, "world_playback") + godot_rows(failed, "delivery")
        assert probe.call_count == 0 and failed["suites_passed"] is False and failed_rows
        assert {item["status"] for item in failed_rows} == {"failed"}
        assert all(item["version"] is None for item in failed_rows)
        assert len(godot_rows(failed, "world_playback")) == len(godot_rows(rendered, "world_playback"))
    print("[PASS] godot evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

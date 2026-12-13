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


def rows(report, suite, reader=None):
    name = f"{suite}_test.py"
    found = [item for row in report["checks"] if row["suite"] == name
             for values in row["evidence"].values() for item in values]
    return found if reader is None else [item for item in found if item["reader"] == reader]


def godot_rows(report, suite):
    return rows(report, suite, "godot")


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
        assert len(godot_rows(rendered, "delivery")) > len(godot_rows(headless, "delivery"))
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
        actor, _ = report([run("street_actor_test.py", ["--godot", GODOT])], binary)
        assert rows(actor, "street_actor", "blinder") and rows(actor, "street_actor", "godot")
        quiet, _ = report([run("street_actor_test.py", [])], binary)
        assert rows(quiet, "street_actor", "blinder") and not rows(quiet, "street_actor", "godot")
        # Two unrelated invocations cannot establish agreement between players.
        coat = "courier_coat_test.py"
        usd = ["--usd-python", "python"]
        separate, _ = report([run(coat, headless_flags), run(coat, usd), run(coat, ["--usd-python", *headless_flags])],
                             binary)
        assert rows(separate, "courier_coat", "usd-core") and not godot_rows(separate, "courier_coat")
        paired, _ = report([run(coat, headless_flags + usd)], binary)
        assert godot_rows(paired, "courier_coat")
        hlod, _ = report([run("world_hlod_test.py", [])], binary)
        assert rows(hlod, "world_hlod", "blinder") and not rows(hlod, "world_hlod", "three")
        hlod_fail, _ = report([run("world_hlod_test.py", ["--consumers"], False)], binary)
        assert {item["status"] for item in rows(hlod_fail, "world_hlod", "three")} == {"failed"}
        assert rows(hlod_fail, "world_hlod", "gltf-validator")
        optics, _ = report([run("gltf_animation_test.py", ["--consumers"], False)], binary)
        for label in ("perspective yfov", "cubic RGBA"):
            pointer, = [row for row in optics["checks"] if label in row["scope"]]
            failed = {item["reader"] for item in pointer["evidence"]["playback"] if item["status"] == "failed"}
            assert failed == {"blinder", "@babylonjs/core"}
        plain, _ = report([run("gltf_animation_test.py", [])], binary)
        assert not rows(plain, "gltf_animation", "@babylonjs/core")
        proof, _ = report([run("delivery_verify_test.py", [])], binary)
        assert rows(proof, "delivery_verify", "blinder")
        assert not any(item["reader"] != "blinder" for item in rows(proof, "delivery_verify"))
    print("[PASS] godot evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

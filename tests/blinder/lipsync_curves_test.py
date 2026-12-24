#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parse Audio2Face curves.json without a Blinder binary.

Usage:
    python3 tests/blinder/lipsync_curves_test.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_lipsync():
    modules = ROOT / "scripts" / "modules"
    sys.path.insert(0, str(modules))
    if "blinder" not in sys.modules:
        package = types.ModuleType("blinder")
        package.__path__ = [str(modules / "blinder")]
        package.__package__ = "blinder"
        sys.modules["blinder"] = package
    import importlib

    return importlib.import_module("blinder.gnm.lipsync")


def test_curves_from_file(lipsync) -> None:
    document = {
        "fps": 30,
        "frames": [
            {"shapes": {"jaw_drop": 0.2, "lower_lip_depressor_l": 0.1, "lower_lip_depressor_r": 0.1}, "nod": 0.01},
            {"shapes": {"jaw_drop": 0.4, "lip_funneler_lt": 0.3, "lip_funneler_rt": 0.3}, "nod": -0.01},
            {
                "shapes": {
                    "jaw_drop": 0.1,
                    "eyes_closed_l": 0.8,
                    "eyes_closed_r": 0.8,
                    "eyes_look_left_l": 0.25,
                    "eyes_look_left_r": 0.25,
                },
                "nod": 0.0,
            },
        ],
    }
    with tempfile.TemporaryDirectory(prefix="blinder_lipsync_curves_") as tmp:
        path = Path(tmp) / "curves.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        curves, fps = lipsync.curves_from_file(str(path))
        assert fps == 30
        assert len(curves) == 3
        assert curves[0]["shapes"]["jaw_drop"] == 0.2
        assert curves[0]["_has_nod"] is True
        blink, saccades, nods = lipsync._idle_flags(
            curves, blink=True, saccades=True, nods=True
        )
        assert blink is False
        assert saccades is False
        assert nods is False
        idle = lipsync.add_idle(curves, 30.0, blink=blink, saccades=saccades, nods=nods)
        assert idle[0]["nod"] == 0.01
        assert idle[2]["shapes"]["eyes_closed_l"] == 0.8

        speech = {
            "fps": 24,
            "frames": [
                {"shapes": {"jaw_drop": 0.3}},
                {"shapes": {"jaw_drop": 0.5}},
                {"shapes": {"jaw_drop": 0.2}},
                {"shapes": {}},
            ],
        }
        speech_path = Path(tmp) / "speech.json"
        speech_path.write_text(json.dumps(speech), encoding="utf-8")
        speech_curves, speech_fps = lipsync.curves_from_file(str(speech_path))
        assert speech_fps == 24
        blink, saccades, nods = lipsync._idle_flags(
            speech_curves, blink=True, saccades=True, nods=True
        )
        assert blink is True and saccades is True and nods is True
        overlaid = lipsync.add_idle(
            speech_curves * 20, 24.0, blink=True, saccades=True, nods=True
        )
        assert any(curve["shapes"].get("eyes_closed_l", 0.0) > 0.0 for curve in overlaid)
        assert any(abs(curve["nod"]) > 0.0 for curve in overlaid)

        bad = Path(tmp) / "bad.json"
        bad.write_text(json.dumps({"fps": 30}), encoding="utf-8")
        try:
            lipsync.curves_from_file(str(bad))
        except ValueError as exc:
            assert "frames" in str(exc)
        else:
            raise AssertionError("curves JSON without frames was accepted")


def main() -> int:
    if sys.modules.get("numpy") is None:
        try:
            import numpy  # noqa: F401
        except ModuleNotFoundError:
            print("lipsync_curves_test needs numpy", file=sys.stderr)
            return 1
    lipsync = load_lipsync()
    test_curves_from_file(lipsync)
    print("lipsync_curves_test: curves.json parsing and idle overlay flags passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"lipsync_curves_test FAILED: {exc}", file=sys.stderr)
        raise

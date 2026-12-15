#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Contact reports, frame obstruction, and in-place preview arcs.

Usage:
    python3 tests/blinder/spatial_obstruction_arc_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_SECTION2_JSON:"


def run_blinder_script(blinder_bin: str, source: str, timeout: int = 300) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_section2_")
    try:
        script_path = os.path.join(tmp, "test_script.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blinder script exited with {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        found = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER) :])
        if found is None:
            raise AssertionError(f"Missing {MARKER!r} in stdout.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return found
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _pair(record: dict[str, Any]) -> frozenset[str]:
    return frozenset((record["object_a"], record["object_b"]))


def test_contact_obstruction_and_arc(blinder_bin: str) -> None:
    out_dir = tempfile.mkdtemp(prefix="blinder_section2_arc_")
    script = f"""
    import json
    import blinder

    blinder.clear_scene()
    legacy_a = blinder.create_cube("LegacyA", size=1.0, location=(0.0, 0.0, 0.5))
    legacy_b = blinder.create_cube("LegacyB", size=1.0, location=(0.6, 0.0, 0.5))
    legacy = blinder.check_intersections(targets=[legacy_a, legacy_b])
    forced = blinder.check_intersections(targets=[legacy_a, legacy_b], include_contact_report=True)

    blinder.clear_scene()
    blinder.create_cube("Skull", size=1.0, location=(0.0, 0.0, 1.0))
    blinder.create_cube("ToothA", size=0.3, location=(0.45, 0.0, 0.7))
    blinder.create_cube("ToothB", size=0.3, location=(0.48, 0.05, 0.75))
    eye = blinder.create_uv_sphere("Eye", radius=0.12, segments=12, rings=6, location=(-0.45, 0.0, 1.0))
    eye["blinder_socket_parent"] = "Skull"
    blinder.create_cube("LooseTooth", size=0.2, location=(2.2, 0.0, 1.0))
    blinder.create_cube("Crate", size=1.0, location=(0.0, -5.0, 0.5))
    blinder.create_cube("Lid", size=0.6, location=(0.2, -5.0, 0.5))
    blinder.create_cube("HostA", size=1.0, location=(0.0, 8.0, 0.5))
    blinder.create_cube("InsertA", size=0.3, location=(0.55, 8.0, 0.5))
    blinder.create_cube("HostB", size=1.0, location=(2.2, 8.0, 0.5))
    blinder.create_cube("InsertB", size=0.3, location=(0.82, 8.0, 0.5))
    contacts = blinder.check_intersections(
        socket_pairs=[
            ["Skull", "ToothA"],
            ["Skull", "ToothB"],
            ["Skull", "LooseTooth"],
            ["HostA", "InsertA"],
            ["HostB", "InsertB"],
        ],
        include_touching=True,
    )

    blinder.clear_scene()
    hero = blinder.create_cube("Hero", size=1.0, location=(0.0, 0.0, 0.5))
    clear = blinder.check_frame_obstruction(
        targets=["Hero"],
        views=["front", "side", "three-quarter"],
        grid=6,
        resolution=(64, 64),
    )
    qa = blinder.validate_asset(targets=["Hero"], preset="raw_mesh", check_frame_obstruction=True)
    blinder.create_cube("Wall", size=1.0, location=(0.0, -1.15, 0.5), scale=(3.0, 0.15, 3.0))
    blocked = blinder.check_frame_obstruction(
        targets=["Hero"],
        views=["front"],
        grid=6,
        resolution=(64, 64),
    )
    clipped = blinder.check_frame_obstruction(
        targets=["Hero"],
        views=[{{
            "name": "away",
            "azimuth_deg": 0.0,
            "elevation_deg": 0.0,
            "look_at": [0.0, 30.0, 0.5],
            "distance": 2.0,
        }}],
        grid=4,
        resolution=(64, 64),
    )

    blinder.clear_scene()
    hero = blinder.create_cube("Hero", size=1.0, location=(0.0, 0.0, 0.5))
    bystander = blinder.create_cube("Bystander", size=1.0, location=(4.0, 0.0, 0.5))
    hidden = blinder.create_cube("AlreadyHidden", size=0.4, location=(6.0, 0.0, 0.5))
    bystander.hide_render = False
    hidden.hide_render = True
    hero.keyframe_insert(data_path="location", frame=1)
    before = {{
        "location": [round(float(v), 6) for v in hero.location],
        "rotation": [round(float(v), 6) for v in hero.rotation_euler],
        "scale": [round(float(v), 6) for v in hero.scale],
        "names": sorted(obj.name for obj in blinder.data.objects),
        "action": hero.animation_data.action.name,
        "bystander_hide": False,
        "hidden_hide": True,
    }}
    seen = {{}}

    def _pre(scene, *args):
        seen["Bystander"] = bool(blinder.data.objects["Bystander"].hide_render)
        seen["AlreadyHidden"] = bool(blinder.data.objects["AlreadyHidden"].hide_render)
        seen["Hero"] = bool(blinder.data.objects["Hero"].hide_render)

    blinder.app.handlers.render_pre.append(_pre)
    try:
        arc = blinder.render_preview_arc(
            {out_dir!r},
            targets=["Hero"],
            start_deg=0.0,
            end_deg=80.0,
            steps=3,
            elevation_deg=12.0,
            resolution=(32, 32),
            samples=1,
            isolate=True,
            contact_sheet=True,
            use_denoising=False,
            auto_light=True,
        )
    finally:
        blinder.app.handlers.render_pre.remove(_pre)

    after = {{
        "location": [round(float(v), 6) for v in hero.location],
        "rotation": [round(float(v), 6) for v in hero.rotation_euler],
        "scale": [round(float(v), 6) for v in hero.scale],
        "names": sorted(obj.name for obj in blinder.data.objects),
        "action": None if hero.animation_data is None or hero.animation_data.action is None else hero.animation_data.action.name,
        "bystander_hide": bool(bystander.hide_render),
        "hidden_hide": bool(hidden.hide_render),
        "hero_hide": bool(hero.hide_render),
    }}

    import blinder.render as render_mod
    original_view = render_mod.render_view

    def _boom(*args, **kwargs):
        raise RuntimeError("preview failed")

    render_mod.render_view = _boom
    boom_error = None
    try:
        blinder.render_preview_arc(
            {out_dir!r},
            targets=["Hero"],
            start_deg=10.0,
            end_deg=20.0,
            steps=2,
            resolution=(16, 16),
            samples=1,
            isolate=True,
            contact_sheet=False,
            use_denoising=False,
        )
    except RuntimeError as exc:
        boom_error = str(exc)
    finally:
        render_mod.render_view = original_view
    restored_after_error = {{
        "bystander_hide": bool(blinder.data.objects["Bystander"].hide_render),
        "hidden_hide": bool(blinder.data.objects["AlreadyHidden"].hide_render),
        "hero_hide": bool(blinder.data.objects["Hero"].hide_render),
        "location": [round(float(v), 6) for v in hero.location],
    }}

    print({MARKER!r} + json.dumps({{
        "legacy": legacy,
        "forced_keys": sorted(forced.keys()),
        "forced_summary": forced["contact_report"]["summary"],
        "forced_unclassified": [
            [item["object_a"], item["object_b"]] for item in forced["contact_report"]["unclassified_intersections"]
        ],
        "contacts": contacts,
        "clear": clear,
        "qa_keys": sorted(qa.keys()),
        "qa_obstruction_ok": qa["frame_obstruction"]["ok"],
        "qa_view_count": len(qa["frame_obstruction"]["views"]),
        "blocked": blocked,
        "clipped": clipped,
        "before": before,
        "during": seen,
        "after": after,
        "arc": arc,
        "boom_error": boom_error,
        "restored_after_error": restored_after_error,
    }}))
    """
    data = run_blinder_script(blinder_bin, script)
    try:
        legacy = data["legacy"]
        assert set(legacy.keys()) == {
            "checked_objects",
            "has_intersections",
            "intersection_count",
            "touching_count",
            "intersections",
        }, legacy
        assert legacy["has_intersections"] is True and legacy["intersection_count"] == 1
        assert "contact_report" not in legacy
        assert "contact_report" in data["forced_keys"]
        assert data["forced_summary"]["unclassified_intersections"] == 1
        assert data["forced_summary"]["insert_crossings"] == 0
        assert data["forced_summary"]["host_insert_seating"] == 0
        assert data["forced_unclassified"] == [["LegacyA", "LegacyB"]]

        contacts = data["contacts"]
        for key in (
            "checked_objects",
            "has_intersections",
            "intersection_count",
            "touching_count",
            "intersections",
            "socketed_count",
            "detached_socket_count",
            "socketed",
            "detached_sockets",
            "contact_report",
        ):
            assert key in contacts, key
        assert contacts["has_intersections"] is True
        assert contacts["intersection_count"] == 3, contacts["intersections"]
        assert contacts["socketed_count"] == 4, contacts["socketed"]
        assert contacts["detached_socket_count"] == 2, contacts["detached_sockets"]
        intersection_pairs = {_pair(item) for item in contacts["intersections"]}
        assert intersection_pairs == {
            frozenset(("ToothA", "ToothB")),
            frozenset(("InsertA", "InsertB")),
            frozenset(("Crate", "Lid")),
        }, contacts["intersections"]
        tooth_ix = next(item for item in contacts["intersections"] if _pair(item) == frozenset(("ToothA", "ToothB")))
        assert "hosts" not in tooth_ix and "shared_host" not in tooth_ix

        report = contacts["contact_report"]
        summary = report["summary"]
        assert summary["insert_crossings"] == 2, summary
        assert summary["unclassified_intersections"] == 1, summary
        assert summary["seated"] == 4, summary
        assert summary["detached"] == 2, summary
        assert summary["host_insert_seating"] == 6, summary
        seating = {item["insert"]: item for item in report["host_insert_seating"]}
        assert set(seating) == {"ToothA", "ToothB", "Eye", "LooseTooth", "InsertA", "InsertB"}, seating
        for name in ("ToothA", "ToothB", "Eye", "InsertA"):
            seated = seating[name]
            assert seated["status"] == "seated", seated
            assert seated["overlap_depth"] > 0, seated
            assert seated["overlapping_triangle_pairs"] > 0, seated
            assert isinstance(seated["contact_center"], list) and len(seated["contact_center"]) == 3, seated
        assert seating["ToothA"]["host"] == "Skull"
        assert seating["Eye"]["host"] == "Skull"
        assert seating["InsertA"]["host"] == "HostA"
        for name in ("LooseTooth", "InsertB"):
            detached = seating[name]
            assert detached["status"] == "detached", detached
            assert detached["overlap_depth"] == 0
            assert detached["overlapping_triangle_pairs"] == 0
            assert detached["contact_center"] is None
            assert detached["min_distance"] > 0, detached
        assert seating["LooseTooth"]["host"] == "Skull"
        assert seating["InsertB"]["host"] == "HostB"

        crossings = report["insert_crossings"]
        assert {_pair(item) for item in crossings} == intersection_pairs - {frozenset(("Crate", "Lid"))}
        sibling = next(item for item in crossings if item["shared_host"] == "Skull")
        assert _pair(sibling) == frozenset(("ToothA", "ToothB"))
        assert sibling["shared_hosts"] == ["Skull"]
        assert sibling["hosts"]["ToothA"] == ["Skull"] and sibling["hosts"]["ToothB"] == ["Skull"]
        assert sibling["overlapping_triangle_pairs"] > 0
        foreign = next(item for item in crossings if item["shared_host"] is None)
        assert _pair(foreign) == frozenset(("InsertA", "InsertB")), foreign
        assert foreign["shared_hosts"] == []
        assert foreign["hosts"]["InsertA"] == ["HostA"], foreign
        assert foreign["hosts"]["InsertB"] == ["HostB"], foreign
        unclassified = report["unclassified_intersections"]
        assert [_pair(item) for item in unclassified] == [frozenset(("Crate", "Lid"))]

        clear = data["clear"]
        assert clear["ok"] is True, clear
        assert len(clear["views"]) == 3, clear
        assert [view["name"] for view in clear["views"]] == ["front", "right", "iso"]
        for view in clear["views"]:
            assert view["ok"] is True, view
            assert view["obstructed_fraction"] == 0, view
            assert view["blocking_objects"] == [], view
            assert view["out_of_frame_corners"] == [], view
            assert view["clipped_corners"] == [], view
            assert view["corner_count"] == 8
            assert view["target_hits"] > 0, view
        assert data["qa_obstruction_ok"] is True, data["qa_keys"]
        assert data["qa_view_count"] == 3
        assert "frame_obstruction" in data["qa_keys"]
        assert "passed" in data["qa_keys"]

        blocked = data["blocked"]["views"][0]
        assert blocked["obstructed_fraction"] > 0, blocked
        assert blocked["ok"] is False, blocked
        assert blocked["blocking_objects"][0]["name"] == "Wall", blocked
        assert blocked["blocking_objects"][0]["hit_count"] > 0
        assert blocked["out_of_frame_corners"] == [], blocked

        clipped = data["clipped"]
        assert clipped["ok"] is False, clipped
        away = clipped["views"][0]
        assert away["name"] == "away"
        assert len(away["out_of_frame_corners"]) == 8, away
        assert len(away["clipped_corners"]) == 8, away
        assert away["ok"] is False

        before = data["before"]
        after = data["after"]
        arc = data["arc"]
        assert arc["frame_count"] == 3, arc
        assert [frame["azimuth_deg"] for frame in arc["frames"]] == [0.0, 40.0, 80.0], arc
        assert arc["isolate"] is True
        assert arc["isolated_objects"] == ["AlreadyHidden", "Bystander"], arc
        for frame in arc["frames"]:
            assert os.path.isfile(frame["filepath"]), frame
            assert os.path.getsize(frame["filepath"]) > 32, frame
        assert arc["contact_sheet"] and os.path.isfile(arc["contact_sheet"])
        assert after["location"] == before["location"], (before, after)
        assert after["rotation"] == before["rotation"], (before, after)
        assert after["scale"] == before["scale"], (before, after)
        assert after["names"] == before["names"], (before, after)
        assert after["action"] == before["action"] and after["action"]
        assert data["during"] == {"Bystander": True, "AlreadyHidden": True, "Hero": False}, data["during"]
        assert after["bystander_hide"] is False
        assert after["hidden_hide"] is True
        assert after["hero_hide"] is False
        assert data["boom_error"] == "preview failed", data["boom_error"]
        assert data["restored_after_error"]["bystander_hide"] is False
        assert data["restored_after_error"]["hidden_hide"] is True
        assert data["restored_after_error"]["hero_hide"] is False
        assert data["restored_after_error"]["location"] == before["location"]
        print("[PASS] test_contact_obstruction_and_arc")
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Section 2 contact, obstruction, and preview-arc tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_contact_obstruction_and_arc(args.blinder_bin)
    print("[PASS] spatial_obstruction_arc_test")


if __name__ == "__main__":
    main()

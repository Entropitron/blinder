#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for fastener seat-plane origin and finish OCCT diagnostics/fallback (PR S1).

    python3 tests/blinder/solid_fasteners_finish_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_s1_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "solid_fasteners_finish_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _close(actual: float, expected: float, tol: float, label: str) -> None:
    if abs(actual - expected) > tol:
        raise AssertionError(f"{label}: {actual} != {expected} (tol={tol})")


def test_fasteners_and_finish() -> None:
    from blinder import solid
    from blinder.solid import boolean, create, fastener, finish, inspect

    solid.clear()

    # 1. hex_bolt default origin="seat": bearing seat at Z=0, shank in [-length, 0], head in [0, k]
    bolt_seat = fastener("hex_bolt", name="BoltSeat", size="M6", length_mm=16.0)
    assert bolt_seat["origin"] == "seat", bolt_seat
    bbox = bolt_seat["bbox_mm"]
    _close(bbox[2], -16.0, 1e-3, "hex_bolt seat z_min")
    _close(bbox[5], 4.0, 1e-3, "hex_bolt seat z_max")
    seat_datum = bolt_seat["datums"]["seat_plane"]
    _close(seat_datum["origin_mm"][2], 0.0, 1e-6, "hex_bolt seat_plane z")
    _close(seat_datum["normal"][2], -1.0, 1e-6, "hex_bolt seat_plane normal")

    # 2. hex_bolt explicit origin="tip": shank in [0, length], head in [length, length + k], seat_plane at Z=length
    bolt_tip = fastener("hex_bolt", name="BoltTip", size="M6", length_mm=16.0, origin="tip")
    assert bolt_tip["origin"] == "tip", bolt_tip
    bbox_tip = bolt_tip["bbox_mm"]
    _close(bbox_tip[2], 0.0, 1e-3, "hex_bolt tip z_min")
    _close(bbox_tip[5], 20.0, 1e-3, "hex_bolt tip z_max")
    tip_seat_datum = bolt_tip["datums"]["seat_plane"]
    _close(tip_seat_datum["origin_mm"][2], 16.0, 1e-6, "hex_bolt tip seat_plane z")

    # 3. hex_bolt with non-zero placement shifts seat_plane accordingly
    bolt_placed = fastener("hex_bolt", name="BoltPlaced", size="M4", length_mm=10.0, origin_mm=[5.0, -3.0, 12.0])
    _close(bolt_placed["datums"]["seat_plane"]["origin_mm"][0], 5.0, 1e-6, "placed seat x")
    _close(bolt_placed["datums"]["seat_plane"]["origin_mm"][1], -3.0, 1e-6, "placed seat y")
    _close(bolt_placed["datums"]["seat_plane"]["origin_mm"][2], 12.0, 1e-6, "placed seat z")

    # 4. slotted_screw supports both origin="seat" (default) and origin="tip"
    screw_seat = fastener(
        "slotted_screw",
        name="ScrewSeat",
        head_radius_mm=1.0,
        head_height_mm=0.5,
        shank_radius_mm=0.5,
        shank_length_mm=3.0,
        slot_width_mm=0.25,
        slot_depth_mm=0.2,
    )
    _close(screw_seat["bbox_mm"][2], -3.0, 1e-3, "slotted_screw seat z_min")
    _close(screw_seat["bbox_mm"][5], 0.5, 1e-3, "slotted_screw seat z_max")
    _close(screw_seat["datums"]["seat_plane"]["origin_mm"][2], 0.0, 1e-6, "slotted_screw seat_plane z")

    screw_tip = fastener(
        "slotted_screw",
        name="ScrewTip",
        head_radius_mm=1.0,
        head_height_mm=0.5,
        shank_radius_mm=0.5,
        shank_length_mm=3.0,
        slot_width_mm=0.25,
        slot_depth_mm=0.2,
        origin="tip",
    )
    _close(screw_tip["bbox_mm"][2], 0.0, 1e-3, "slotted_screw tip z_min")
    _close(screw_tip["bbox_mm"][5], 3.5, 1e-3, "slotted_screw tip z_max")
    _close(screw_tip["datums"]["seat_plane"]["origin_mm"][2], 3.0, 1e-6, "slotted_screw tip seat_plane z")

    try:
        fastener("hex_bolt", name="BadOrigin", size="M6", length_mm=10.0, origin="center")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid origin must raise ValueError")

    # 5. Multi-cut boolean plate chamfer with selector="outer_perimeter" (touches ONLY outer boundary loops)
    create("BasePlate", "box", size_mm=[30.0, 20.0, 4.0])
    for idx, (hx, hy) in enumerate([(6.0, 6.0), (24.0, 6.0), (6.0, 14.0), (24.0, 14.0), (15.0, 10.0)]):
        create(f"Bore{idx}", "cylinder", radius_mm=2.0, height_mm=6.0, origin_mm=[hx, hy, -1.0])
    holed = boolean(
        "cut",
        name="BasePlate",
        tools=[f"Bore{idx}" for idx in range(5)],
        output_name="HoledPlate",
        keep_tools=False,
    )
    assert holed["valid"], holed

    # outer_perimeter on rectangular plate with 5 through-bores should match ONLY the 8 outer perimeter edges
    # (4 top outer + 4 bottom outer), zero internal bore circles or vertical bore seams.
    perim = finish(
        "chamfer",
        name="HoledPlate",
        selector="outer_perimeter",
        distance_mm=0.4,
        output_name="HoledPlateChamfered",
    )
    assert perim["valid"], perim
    assert perim["matched_edges"] == 8, f"expected 8 outer perimeter edges, got {perim['matched_edges']}"
    assert perim["skipped_count"] == 0, perim
    assert perim["volume_mm3"] < holed["volume_mm3"], "outer_perimeter chamfer must remove material"

    # Also verify circular plate with boolean holes: outer_perimeter picks top + bottom outer circles (2 edges)
    create("DiskPlate", "cylinder", radius_mm=15.0, height_mm=4.0)
    for idx, (hx, hy) in enumerate([(6.0, 0.0), (-6.0, 0.0), (0.0, 6.0), (0.0, -6.0)]):
        create(f"DiskBore{idx}", "cylinder", radius_mm=2.0, height_mm=6.0, origin_mm=[hx, hy, -1.0])
    boolean("cut", name="DiskPlate", tools=[f"DiskBore{idx}" for idx in range(4)], output_name="HoledDisk", keep_tools=False)
    disk_perim = finish(
        "chamfer",
        name="HoledDisk",
        selector="outer_perimeter",
        distance_mm=0.3,
        output_name="HoledDiskChamfered",
    )
    assert disk_perim["valid"], disk_perim
    assert disk_perim["matched_edges"] == 2, f"expected 2 outer circular perimeter edges, got {disk_perim['matched_edges']}"

    # 6. Informative OCCT diagnostics when skip_failed_edges=False (never bare "chamfer failed"/"fillet failed")
    create("ThinBox", "box", size_mm=[10.0, 10.0, 1.0])
    for op, kwargs in (
        ("fillet", {"radius_mm": 5.0}),
        ("chamfer", {"distance_mm": 5.0}),
    ):
        try:
            finish(op, name="ThinBox", selector="top", output_name="ShouldFail", **kwargs)
        except ValueError as exc:
            msg = str(exc)
            assert msg != f"{op} failed", f"bare error message must be replaced with diagnostics: {msg!r}"
            assert "edge(s)" in msg and "[" in msg, f"error must include failing edge count and indices: {msg!r}"
        else:
            raise AssertionError(f"oversized {op} should fail")

    # 7. skip_failed_edges=True best-effort fallback on a stepped solid containing both
    # valid edges (4 mm wall) and failing edges (0.3 mm thin lip) at distance_mm=0.6.
    create("StepBase", "box", size_mm=[20.0, 20.0, 4.0])
    create("ThinLip", "box", size_mm=[8.0, 8.0, 0.3], origin_mm=[6.0, 6.0, 4.0])
    boolean("union", name="StepBase", tool="ThinLip", output_name="SteppedPlate", keep_tools=False)
    try:
        finish(
            "chamfer",
            name="SteppedPlate",
            selector="horizontal",
            distance_mm=0.6,
            skip_failed_edges=False,
            output_name="SteppedFail",
        )
    except ValueError as exc:
        assert "edge(s)" in str(exc) and "[" in str(exc), str(exc)
    else:
        raise AssertionError("horizontal chamfer at 0.6mm on 0.3mm lip must fail when skip_failed_edges=False")

    best_effort = finish(
        "chamfer",
        name="SteppedPlate",
        selector="horizontal",
        distance_mm=0.6,
        skip_failed_edges=True,
        output_name="SteppedBestEffort",
    )
    assert best_effort["valid"], best_effort
    assert len(best_effort["applied_edges"]) > 0, best_effort
    assert best_effort["skipped_count"] > 0, f"expected thin-lip edges to be skipped: {best_effort}"
    assert len(best_effort["skipped_edges"]) == best_effort["skipped_count"]
    assert best_effort.get("failed_reasons"), "expected per-edge failure reasons for skipped edges"


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("solid_fasteners_finish_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    test_fasteners_and_finish()
    print("solid_fasteners_finish_test: seat-plane origin, outer_perimeter, diagnostics, and skip_failed_edges passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"solid_fasteners_finish_test FAILED: {exc}", file=sys.stderr)
        raise

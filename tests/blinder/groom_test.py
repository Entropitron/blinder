#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Groom attribute inputs on a small plane.

A point-float density gradient is 0 on the left half and 1 on the right.
Strand counts follow that gradient within 10%. Calling blinder_groom without
the three attribute names keeps the scalar strand count for a fixed seed.

Usage:
    python3 tests/blinder/groom_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_GROOM_ATTR_JSON:"
COUNT = 24
SEED = 7
LENGTH = 0.04


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_groom_attr_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _share_error(observed: int, expected: float, total: int) -> float:
    if total <= 0:
        return 1.0
    if expected == 0:
        return observed / total
    return abs(observed - expected) / expected


def test_groom_attributes(blinder_bin: str) -> None:
    start = time.monotonic()
    result = launch_script(
        blinder_bin,
        f"""
        import json
        import time
        import blinder
        from blinder.api import create_mesh
        from blinder.groom import groom_on_surface, groom_state, groom_update

        COUNT = {COUNT}
        SEED = {SEED}
        LENGTH = {LENGTH}

        def set_point_float(mesh, name, values):
            attr = mesh.attributes.new(name, "FLOAT", "POINT")
            attr.data.foreach_set("value", [float(value) for value in values])

        def set_point_vector(mesh, name, values):
            attr = mesh.attributes.new(name, "FLOAT_VECTOR", "POINT")
            flat = []
            for value in values:
                flat.extend((float(value[0]), float(value[1]), float(value[2])))
            attr.data.foreach_set("vector", flat)

        def strands(obj):
            obj.update_tag()
            blinder.context.view_layer.update()
            data = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
            found = []
            for curve in data.curves:
                root = curve.points[0].position
                tip = curve.points[-1].position
                found.append((
                    (float(root.x), float(root.y), float(root.z)),
                    (float(tip.x), float(tip.y), float(tip.z)),
                ))
            return found

        def summarize(pairs):
            left = 0
            right = 0
            lengths = []
            along_x = 0
            along_z = 0
            for root, tip in pairs:
                if root[0] < -1.0e-4:
                    left += 1
                else:
                    right += 1
                offset = (tip[0] - root[0], tip[1] - root[1], tip[2] - root[2])
                lengths.append((offset[0] ** 2 + offset[1] ** 2 + offset[2] ** 2) ** 0.5)
                if offset[0] > abs(offset[1]) and offset[0] > abs(offset[2]) and offset[0] > 0.0:
                    along_x += 1
                if offset[2] > abs(offset[0]) and offset[2] > abs(offset[1]) and offset[2] > 0.0:
                    along_z += 1
            return {{
                "count": len(pairs),
                "left": left,
                "right": right,
                "mean_length": sum(lengths) / len(lengths) if lengths else 0.0,
                "along_x": along_x,
                "along_z": along_z,
            }}

        blinder.ops.wm.read_factory_settings(use_empty=True)
        # Separate vertices so each half can hold its own point value.
        plane = create_mesh(
            "GradientPlane",
            [(-1.0, -0.5, 0.0), (0.0, -0.5, 0.0), (0.0, 0.5, 0.0), (-1.0, 0.5, 0.0),
             (0.0, -0.5, 0.0), (1.0, -0.5, 0.0), (1.0, 0.5, 0.0), (0.0, 0.5, 0.0)],
            [(0, 1, 2, 3), (4, 5, 6, 7)],
        )
        set_point_float(plane.data, "fur_density", [0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0])
        set_point_float(plane.data, "fur_length", [0.0, 0.0, 0.0, 0.0, 2.0, 2.0, 2.0, 2.0])
        set_point_vector(
            plane.data,
            "fur_direction",
            [(0.0, 0.0, 0.0)] * 4 + [(1.0, 0.0, 0.0)] * 4,
        )

        plain = groom_on_surface(
            plane.name, count=COUNT, length=LENGTH, seed=SEED, points=2, groom_name="PlainGroom"
        )
        plain_state = groom_state(plain["groom"])
        plain_summary = summarize(strands(blinder.data.objects[plain["groom"]]))
        plain_nodes = sorted(
            node.name for node in blinder.data.objects[plain["groom"]].modifiers["BlinderGroom"].node_group.nodes
        )

        graded = groom_update(
            plain["groom"],
            density_attribute="fur_density",
            length_attribute="fur_length",
            direction_attribute="fur_direction",
        )
        graded_state = groom_state(graded["groom"])
        graded_summary = summarize(strands(blinder.data.objects[graded["groom"]]))
        kept = groom_update(graded["groom"], fall=0.0)
        kept_state = groom_state(kept["groom"])
        kept_summary = summarize(strands(blinder.data.objects[kept["groom"]]))

        # 250x250 quads and 1024 strands. Rebuilding the area table per strand
        # is tens of seconds; one table stays under a few seconds.
        side = 250
        span = side + 1
        grid_verts = [(i / side, j / side, 0.0) for j in range(span) for i in range(span)]
        grid_faces = []
        for row_index in range(side):
            row = row_index * span
            nxt = row + span
            for col_index in range(side):
                corner = row + col_index
                grid_faces.append((corner, corner + 1, nxt + col_index + 1, nxt + col_index))
        grid = create_mesh("DenseGrid", grid_verts, grid_faces)
        scatter_started = time.perf_counter()
        dense = groom_on_surface(grid.name, count=1024, length=0.01, seed=1, points=2, groom_name="DenseGroom")
        scatter_s = time.perf_counter() - scatter_started

        wide = groom_on_surface(
            plane.name, count=5000, length=LENGTH, seed=SEED, points=2, groom_name="WideGroom"
        )
        updated = groom_update(wide["groom"], count=6000)
        over_message = ""
        try:
            groom_on_surface(
                plane.name, count=500001, length=LENGTH, seed=SEED, points=2, groom_name="TooMany"
            )
        except ValueError as exc:
            over_message = str(exc)

        # The hair material is already on this groom. A Count above the limit
        # used to be clamped to 500000, and shading that many strands crashed
        # Cycles. The node must keep the request and emit nothing.
        limited = blinder.data.objects[plain["groom"]]
        generate = limited.modifiers["BlinderGroom"].node_group.nodes["generate"]
        stored_count = int(generate.inputs["Count"].default_value)
        generate.inputs["Count"].default_value = 500001

        def evaluated_count(obj):
            obj.update_tag()
            blinder.context.view_layer.update()
            data = obj.evaluated_get(blinder.context.evaluated_depsgraph_get()).data
            return len(data.curves)

        node_held = int(generate.inputs["Count"].default_value)
        node_over_curves = evaluated_count(limited)
        node_warning = " ".join(
            warning.message for warning in limited.modifiers["BlinderGroom"].node_warnings
        )
        generate.inputs["Count"].default_value = stored_count
        node_restored = evaluated_count(limited)

        print({MARKER!r} + json.dumps({{
            "plain": plain_summary,
            "plain_attributes": {{
                "density_attribute": plain_state.get("density_attribute"),
                "length_attribute": plain_state.get("length_attribute"),
                "direction_attribute": plain_state.get("direction_attribute"),
            }},
            "plain_nodes": plain_nodes,
            "plain_result_keys": sorted(plain),
            "graded": graded_summary,
            "graded_attributes": {{
                "density_attribute": graded_state.get("density_attribute"),
                "length_attribute": graded_state.get("length_attribute"),
                "direction_attribute": graded_state.get("direction_attribute"),
                "density": graded_state.get("density"),
                "length": graded_state.get("length"),
            }},
            "kept": kept_summary,
            "kept_attributes": {{
                "density_attribute": kept_state.get("density_attribute"),
                "length_attribute": kept_state.get("length_attribute"),
                "direction_attribute": kept_state.get("direction_attribute"),
                "density": kept_state.get("density"),
                "length": kept_state.get("length"),
            }},
            "datablock_curves": len(blinder.data.objects[plain["groom"]].data.curves),
            "scatter_s": scatter_s,
            "scatter_curves": dense["curve_id_count"],
            "scatter_count": dense["curves"],
            "scatter_faces": len(grid.data.polygons),
            "wide_curves": wide["curve_id_count"],
            "wide_count": wide["curves"],
            "updated_count": updated["curves"],
            "updated_curves": updated["curve_id_count"],
            "over_message": over_message,
            "node_held": node_held,
            "node_over_curves": node_over_curves,
            "node_warning": node_warning,
            "node_restored": node_restored,
            "node_has_material": bool(limited.data.materials),
        }}))
        """,
    )

    plain = result["plain"]
    graded = result["graded"]
    kept = result["kept"]
    assert plain["count"] == COUNT, result
    assert graded["count"] == COUNT, result
    assert kept["count"] == COUNT, result
    assert result["datablock_curves"] == COUNT, result
    assert result["scatter_faces"] == 250 * 250, result
    assert result["scatter_curves"] == 1024 and result["scatter_count"] == 1024, result
    assert result["scatter_s"] < 8.0, result
    assert result["wide_count"] == 5000 and result["wide_curves"] == 5000, result
    assert result["updated_count"] == 6000 and result["updated_curves"] == 5000, result
    assert "500000" in result["over_message"], result
    assert result["node_has_material"] is True, result
    assert result["node_held"] == 500001, result
    assert result["node_over_curves"] == 0, result
    assert "500000" in result["node_warning"], result
    assert result["node_restored"] == COUNT, result
    assert plain["left"] > 0 and plain["right"] > 0, result
    assert plain["along_z"] == COUNT, result
    assert all(result["plain_attributes"][key] in (None, "") for key in (
        "density_attribute",
        "length_attribute",
        "direction_attribute",
    )), result
    assert "density_attr" not in result["plain_nodes"], result
    for key in ("density_attribute", "length_attribute", "direction_attribute"):
        assert key not in result["plain_result_keys"], result

    assert _share_error(graded["left"], 0.0, graded["count"]) <= 0.10, result
    assert _share_error(graded["right"], float(graded["count"]), graded["count"]) <= 0.10, result
    assert graded["along_x"] == COUNT, result
    assert abs(graded["mean_length"] - LENGTH * 2.0) / (LENGTH * 2.0) <= 0.10, result
    assert result["graded_attributes"] == {
        "density_attribute": "fur_density",
        "length_attribute": "fur_length",
        "direction_attribute": "fur_direction",
        "density": 1.0,
        "length": LENGTH,
    }, result
    assert kept["left"] == graded["left"] and kept["right"] == graded["right"], result
    assert result["kept_attributes"] == result["graded_attributes"], result

    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_groom_attributes ({elapsed:.3f}s): "
        f"plain {plain['count']} strands, gradient left {graded['left']} right {graded['right']}, "
        f"dense scatter {result['scatter_s']:.3f}s"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_groom_attributes(args.blinder)


if __name__ == "__main__":
    main()

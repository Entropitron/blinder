#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""HLR drawings, BOM, exploded views, ISO fasteners, and sketch constraints."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_DRAWINGS_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math
    import os
    import tempfile

    from blinder.solid import store
    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    def solid_ok(result, label):
        if not result.get("valid") or result["counts"]["solids"] < 1 or result["volume_mm3"] <= 0.0:
            raise SystemExit(f"{label}: {result}")

    worker.dispatch("solid.create", {
        "name": "Plate", "kind": "box", "size_mm": [20.0, 12.0, 3.0], "material": "steel",
    })
    worker.dispatch("solid.fastener", {
        "kind": "hex_bolt", "name": "Bolt", "size": "M6", "length_mm": 16.0,
        "origin_mm": [10.0, 6.0, 3.0],
    })
    bolt = worker.dispatch("solid.inspect", {"name": "Bolt"})
    solid_ok(bolt, "hex bolt")
    worker.dispatch("solid.fastener", {
        "kind": "hex_nut", "name": "Nut", "size": "M6",
        "origin_mm": [10.0, 6.0, 19.0],
    })
    nut = worker.dispatch("solid.inspect", {"name": "Nut"})
    solid_ok(nut, "hex nut")
    worker.dispatch("solid.fastener", {
        "kind": "washer", "name": "Washer", "size": "M6",
        "origin_mm": [10.0, 6.0, 3.0],
    })
    washer = worker.dispatch("solid.inspect", {"name": "Washer"})
    solid_ok(washer, "washer")
    close(washer["recipe"]["outer_diameter_mm"], 12.0, 1e-9, "washer od")

    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "axis", "datum_kind": "axis",
        "origin_mm": [10.0, 6.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Bolt", "target": "Plate",
        "moving_datum": "axis", "target_datum": "axis",
    })

    tmp = tempfile.mkdtemp(prefix="blinder_draw_")
    svg_path = os.path.join(tmp, "assembly.svg")
    drawing = worker.dispatch("solid.drawing", {
        "filepath": svg_path, "names": ["Plate", "Bolt", "Nut", "Washer"],
    })
    if not drawing.get("hlr") or drawing["file_size_bytes"] <= 0:
        raise SystemExit(drawing)
    svg = open(svg_path, encoding="utf-8").read()
    if "<svg" not in svg or "polyline" not in svg or "iso" not in svg:
        raise SystemExit(svg[:400])
    if drawing["edge_counts"]["front"]["visible"] <= 0:
        raise SystemExit(drawing)

    json_path = os.path.join(tmp, "bom.json")
    csv_path = os.path.join(tmp, "bom.csv")
    bom_json = worker.dispatch("solid.bom", {"filepath": json_path, "format": "json"})
    bom_csv = worker.dispatch("solid.bom", {"filepath": csv_path, "format": "csv"})
    if bom_json["count"] != 4 or bom_csv["count"] != 4:
        raise SystemExit((bom_json, bom_csv))
    loaded = json.load(open(json_path, encoding="utf-8"))
    if loaded["count"] != 4:
        raise SystemExit(loaded)
    csv_text = open(csv_path, encoding="utf-8").read()
    if "Bolt" not in csv_text or "volume_mm3" not in csv_text:
        raise SystemExit(csv_text)

    exploded = worker.dispatch("solid.explode", {
        "names": ["Plate", "Bolt", "Nut", "Washer"],
        "distance_mm": 8.0,
        "filepath": os.path.join(tmp, "exploded.step"),
    })
    if len(exploded["names"]) != 4 or "step" not in exploded:
        raise SystemExit(exploded)
    bolt_offset = next(item for item in exploded["parts"] if item["source"] == "Bolt")
    if abs(bolt_offset["offset_mm"][2]) < 1.0:
        raise SystemExit(exploded)

    coincident = worker.dispatch("solid.sketch", {
        "action": "constrain",
        "points": {"p": [0.0, 0.0], "q": [2.0, 3.0]},
        "constraints": [{"kind": "coincident", "a": "p", "b": "q"}],
    })
    if not coincident.get("solved"):
        raise SystemExit(coincident)
    close(coincident["points"]["p"][0], coincident["points"]["q"][0], 1e-9, "coincident u")
    close(coincident["points"]["p"][1], coincident["points"]["q"][1], 1e-9, "coincident v")

    print("BLINDER_SOLID_DRAWINGS_JSON:" + json.dumps({
        "bolt_volume": bolt["volume_mm3"],
        "nut_volume": nut["volume_mm3"],
        "washer_volume": washer["volume_mm3"],
        "svg_bytes": drawing["file_size_bytes"],
        "bom_count": bom_json["count"],
        "exploded": exploded["names"],
        "front_visible": drawing["edge_counts"]["front"]["visible"],
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_drawings_") as tmp:
        script = os.path.join(tmp, "solid_drawings.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=240,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid drawings test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_drawings bolt={payload['bolt_volume']:.3f} "
        f"svg={payload['svg_bytes']} bom={payload['bom_count']} "
        f"front={payload['front_visible']}"
    )


if __name__ == "__main__":
    main()

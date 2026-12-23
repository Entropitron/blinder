#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checkpoint restore for the solid store and the reference registry."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_CHECKPOINT_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import os
    import struct
    import tempfile
    import zlib

    import blinder
    from blinder.solid import store
    from blinder.worker import BlinderWorker, WorkerConfig
    from blinder import render

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def write_png(path, width, height, rgba):
        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        raw = b"".join(b"\\x00" + (bytes(rgba) * width) for _ in range(height))
        payload = b"".join([
            b"\\x89PNG\\r\\n\\x1a\\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(raw, 9)),
            chunk(b"IEND", b""),
        ])
        with open(path, "wb") as handle:
            handle.write(payload)

    worker.dispatch("solid.create", {
        "name": "Plate", "kind": "box", "size_mm": [16.0, 12.0, 2.0],
    })
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Pad",
        "plane": "XY",
        "profile": {"kind": "rectangle", "width_mm": 8.0, "height_mm": 4.0},
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "top_plane", "datum_kind": "plane",
        "origin_mm": [8.0, 6.0, 2.0], "normal": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "bore_axis", "datum_kind": "axis",
        "origin_mm": [8.0, 6.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.create", {
        "name": "Pin", "kind": "cylinder", "radius_mm": 1.0, "height_mm": 4.0,
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Pin", "datum": "axis", "datum_kind": "axis",
        "origin_mm": [0.0, 0.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Pin", "target": "Plate",
        "moving_datum": "axis", "target_datum": "bore_axis",
    })

    before_solids = store.names()
    before_sketches = store.sketch_names()
    before_mates = store.mates()
    before_datum = dict(store.get("Plate").datums["top_plane"])
    if before_solids != ["Pin", "Plate"] or before_sketches != ["Pad"] or not before_mates:
        raise SystemExit({
            "solids": before_solids,
            "sketches": before_sketches,
            "mates": before_mates,
        })

    worker.dispatch("checkpoint.create", {"name": "solids_ready"})

    store.get("Plate").datums["top_plane"]["origin_mm"] = [0.0, 0.0, 0.0]
    store.delete("Pin")
    worker.dispatch("solid.sketch", {"action": "delete", "name": "Pad"})
    worker.dispatch("solid.create", {
        "name": "Later", "kind": "sphere", "radius_mm": 3.0,
    })
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "LaterSketch",
        "plane": "XY",
        "profile": {"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 2.0},
    })
    if "Later" not in store.names() or "Pin" in store.names():
        raise SystemExit({"after_edit": store.names()})

    restored = worker.dispatch("checkpoint.restore", {"name": "solids_ready"})
    if store.names() != before_solids:
        raise SystemExit({"restored_solids": store.names(), "expected": before_solids, "restore": restored})
    if store.sketch_names() != before_sketches:
        raise SystemExit({"restored_sketches": store.sketch_names()})
    if store.mates() != before_mates:
        raise SystemExit({"restored_mates": store.mates(), "expected": before_mates})
    datum = store.get("Plate").datums.get("top_plane")
    if datum != before_datum:
        raise SystemExit({"restored_datum": datum, "expected": before_datum})
    if "Later" in store.names() or "LaterSketch" in store.sketch_names():
        raise SystemExit("post-checkpoint solids or sketches survived restore")

    worker.dispatch("checkpoint.create", {"name": "__blinder_tx_test"})
    store.delete("Plate")
    worker.dispatch("solid.create", {
        "name": "RollbackGhost", "kind": "box", "size_mm": [1.0, 1.0, 1.0],
    })
    worker._restore_checkpoint(name="__blinder_tx_test")
    if store.names() != before_solids or "RollbackGhost" in store.names():
        raise SystemExit({"rollback_solids": store.names()})

    blinder.ops.mesh.primitive_cube_add(size=1.0)
    cube = blinder.context.active_object
    cube.name = "RefCube"
    with tempfile.TemporaryDirectory(prefix="solid_ckpt_ref_") as tmp:
        png = os.path.join(tmp, "front.png")
        write_png(png, 8, 8, (220, 40, 40, 255))
        registered = worker.dispatch("reference.register", {
            "object": "RefCube", "view": "front", "filepath": png,
        })
        if registered.get("object") != "RefCube" or ("RefCube", "front") not in render._REFERENCES:
            raise SystemExit(registered)
        worker.dispatch("checkpoint.create", {"name": "with_reference"})
        worker.dispatch("reference.register", {
            "object": "RefCube", "view": "right", "filepath": png,
        })
        if ("RefCube", "right") not in render._REFERENCES:
            raise SystemExit(sorted(render._REFERENCES))
        worker.dispatch("checkpoint.restore", {"name": "with_reference"})
        if ("RefCube", "front") not in render._REFERENCES:
            raise SystemExit({"missing_front": sorted(render._REFERENCES)})
        if ("RefCube", "right") in render._REFERENCES:
            raise SystemExit({"kept_right": sorted(render._REFERENCES)})
        worker.dispatch("scene.reset", {})
        if render._REFERENCES:
            raise SystemExit({"references_after_reset": sorted(render._REFERENCES)})
        if store.names() or store.sketch_names() or store.mates():
            raise SystemExit({
                "solids_after_reset": store.names(),
                "sketches_after_reset": store.sketch_names(),
                "mates_after_reset": store.mates(),
            })
        try:
            render.compare_to_reference(png, object_name="RefCube", view="front")
        except KeyError:
            cleared = True
        else:
            raise SystemExit("compare_to_reference still found a reference after scene reset")

    print("BLINDER_SOLID_CHECKPOINT_JSON:" + json.dumps({
        "solids": before_solids,
        "sketches": before_sketches,
        "mates": len(before_mates),
        "references_cleared": cleared,
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_checkpoint_") as tmp:
        script = os.path.join(tmp, "solid_checkpoint.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid checkpoint test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_checkpoint solids={payload['solids']} "
        f"mates={payload['mates']} references_cleared={payload['references_cleared']}"
    )


if __name__ == "__main__":
    main()

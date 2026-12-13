#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check device evidence without requiring a display or GPU."""

import hashlib
import json
from pathlib import Path
import struct
import tempfile

from drafting_lamp_test import glb_fingerprints, image_failures


def check_images():
    # Identical unlit sequences have perfect loop and cross-tier agreement.
    images = {
        "variants": {key: {"ambient": .125, "directional_lift": 0, "loop_mae": 0} for key in ("game", "mobile")},
        "cross_tier_mae": {f"{clip}{i}.png": 0 for clip in ("Reach", "Return") for i in (0, 12, 24)},
    }
    assert image_failures(images) == ["game: missing direct lighting", "mobile: missing direct lighting"]
    for row in images["variants"].values():
        row["directional_lift"] = .05
    assert not image_failures(images)
    images["variants"]["mobile"]["directional_lift"] = .0125
    images["variants"]["game"]["loop_mae"] = .005
    images["cross_tier_mae"]["Return12.png"] = .005
    failures = image_failures(images)
    assert len(failures) == 3 and all(any(row.startswith(key) for row in failures)
                                      for key in ("game:", "mobile:", "Return12.png:"))


def check_streams(path):
    # Hash the padded chunks but exclude alignment bytes from individual views.
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 7}],
           "bufferViews": [{"buffer": 0, "byteLength": 2}, {"buffer": 0, "byteOffset": 4, "byteLength": 3}]}
    chunk = json.dumps(doc).encode()
    chunk += b" " * (-len(chunk) % 4)
    blob = b"ab\0\0cde\0"
    path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(chunk) + len(blob), len(chunk), b"JSON")
                     + chunk + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    assert glb_fingerprints(path) == {
        "json_sha256": hashlib.sha256(chunk).hexdigest(),
        "bin_sha256": hashlib.sha256(blob).hexdigest(),
        "buffer_view_sha256": [hashlib.sha256(view).hexdigest() for view in (b"ab", b"cde")],
    }


if __name__ == "__main__":
    check_images()
    with tempfile.TemporaryDirectory() as tmp:
        check_streams(Path(tmp) / "test.glb")

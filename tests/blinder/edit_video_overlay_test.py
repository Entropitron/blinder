#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Overlay timing, alpha, unknown fields, and image-sequence clips.

    python3 tests/blinder/edit_video_overlay_test.py /path/to/blinder
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


def _binary(path: Path) -> Path:
    binary = path / "blinder" if path.is_dir() else path
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    return binary


SCRIPT = r'''
import os
import struct
import zlib

from blinder.movie import MovieWriter, edit, ffmpeg_available, probe, read_frame

root = ROOT
assert ffmpeg_available(), "edit video overlay test needs FFmpeg"


def solid_frame(width, height, color):
    return bytes(color) * (width * height)


def write_movie(path, width, height, fps, frames, color):
    with MovieWriter(path, width, height, fps) as writer:
        for _index in range(frames):
            writer.write_frame(solid_frame(width, height, color))


def write_png(path, width, height, rgba):
    raw = b"".join(
        b"\x00" + bytes(rgba) * width
        for _row in range(height)
    )

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(payload)


def pixel(frame, x, y):
    offset = (y * frame["width"] + x) * 3
    return list(frame["pixels"][offset:offset + 3])


fps = 8.0
base = os.path.join(root, "base.mp4")
write_movie(base, 32, 32, fps, 8, (200, 20, 20))

green = os.path.join(root, "green.png")
write_png(green, 16, 16, (20, 210, 20, 255))
timed = edit(
    [{"path": base}],
    os.path.join(root, "timed.mp4"),
    overlays=[
        {"type": "image", "path": green, "x": 0, "y": 0, "width": 16, "height": 16, "start": 0.25, "end": 0.5},
        {"type": "pip", "path": green, "x": 16, "y": 16, "width": 8, "height": 8, "duration": 0.25},
    ],
)
before = pixel(read_frame(timed["output_path"], 0), 2, 2)
during = pixel(read_frame(timed["output_path"], 2), 2, 2)
after = pixel(read_frame(timed["output_path"], 6), 2, 2)
assert before[0] > 140 and before[1] < 80, before
assert during[1] > 140 and during[0] < 80, during
assert after[0] > 140 and after[1] < 80, after
pip_early = pixel(read_frame(timed["output_path"], 0), 18, 18)
pip_late = pixel(read_frame(timed["output_path"], 4), 18, 18)
assert pip_early[1] > 140, pip_early
assert pip_late[0] > 140 and pip_late[1] < 80, pip_late

single = edit(
    [{"path": base, "duration": 0.25}],
    os.path.join(root, "single.mp4"),
    overlay={"type": "image", "path": green, "x": 0, "y": 0, "width": 16, "height": 16},
)
single_px = pixel(read_frame(single["output_path"], 0), 2, 2)
assert single_px[1] > 140, single_px

half = os.path.join(root, "half.png")
write_png(half, 16, 16, (20, 210, 20, 128))
blended = edit(
    [{"path": base, "duration": 0.25}],
    os.path.join(root, "half.mp4"),
    overlay={"type": "image", "path": half, "x": 0, "y": 0, "width": 16, "height": 16},
)
half_px = pixel(read_frame(blended["output_path"], 0), 2, 2)
assert 60 < half_px[0] < 160, half_px
assert 60 < half_px[1] < 180, half_px
assert half_px[0] > 40 and half_px[1] > 40, half_px

try:
    edit(
        [{"path": base, "duration": 0.25}],
        os.path.join(root, "unknown.mp4"),
        overlay={"type": "image", "path": green, "blend": "add"},
    )
except ValueError as exc:
    assert "unknown overlay fields" in str(exc), exc
    assert "blend" in str(exc), exc
else:
    raise AssertionError("unknown overlay field was accepted")

seq_dir = os.path.join(root, "seq")
os.makedirs(seq_dir)
colors = [(210, 20, 20, 255), (20, 210, 20, 255), (20, 20, 210, 255), (210, 210, 40, 255)]
for index, color in enumerate(colors, start=1):
    write_png(os.path.join(seq_dir, f"frame_{index:04d}.png"), 32, 32, color)
sequence = edit(
    [{"path": seq_dir, "fps": 4.0}],
    os.path.join(root, "sequence.mp4"),
)
info = probe(sequence["output_path"])
assert info["frame_count"] == 4, info
samples = [pixel(read_frame(sequence["output_path"], index), 8, 8) for index in range(4)]
assert samples[0][0] > samples[0][1] and samples[0][0] > samples[0][2], samples[0]
assert samples[1][1] > samples[1][0] and samples[1][1] > samples[1][2], samples[1]
assert samples[2][2] > samples[2][0] and samples[2][2] > samples[2][1], samples[2]
assert samples[3][0] > 140 and samples[3][1] > 140, samples[3]

pattern = edit(
    [{"path": os.path.join(seq_dir, "frame_%04d.png"), "fps": 4.0}],
    os.path.join(root, "pattern.mp4"),
)
assert probe(pattern["output_path"])["frame_count"] == 4, pattern

print("BLINDER_EDIT_OVERLAY_JSON:ok")
'''


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: edit_video_overlay_test.py /path/to/blinder")
    binary = _binary(Path(sys.argv[1]))
    with tempfile.TemporaryDirectory(prefix="blinder_edit_overlay_") as tmp:
        script = Path(tmp) / "edit_video_overlay_inner.py"
        script.write_text("ROOT = " + repr(tmp) + "\n" + SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "BLINDER_EDIT_OVERLAY_JSON:ok" not in proc.stdout:
            raise SystemExit(
                f"edit video overlay test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print("edit_video_overlay_test: timing, alpha, unknown fields, and image sequences passed")


if __name__ == "__main__":
    main()

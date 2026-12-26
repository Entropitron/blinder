#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native multi-clip video edit and stitch.

    python3 tests/blinder/edit_video_test.py /path/to/blinder
"""

from __future__ import annotations

import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path


def _binary(path: Path) -> Path:
    binary = path / "blinder" if path.is_dir() else path
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    return binary


def write_tone(path: Path, *, freq: float, seconds: float, rate: int = 48000) -> None:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(0.4 * 32767.0 * math.sin(2.0 * math.pi * freq * index / rate))
            samples.extend(struct.pack("<h", value))
        handle.writeframes(samples)


SCRIPT = r'''
import json
import os
import struct
import zlib

import blinder
from blinder.movie import MovieWriter, edit, extract_audio, ffmpeg_available, mux_audio, probe, read_frame

root = ROOT
assert ffmpeg_available(), "edit_video needs FFmpeg"


def solid_frame(width, height, color):
    return bytes(color) * (width * height)


def write_movie(path, width, height, fps, frames, color):
    with MovieWriter(path, width, height, fps) as writer:
        for _index in range(frames):
            writer.write_frame(solid_frame(width, height, color))


def write_png(path, width, height, color):
    raw = b"".join(b"\x00" + solid_frame(width, height, color)[row * width * 3:(row + 1) * width * 3] for row in range(height))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(payload)


def mean_rgb(frame):
    pixels = frame["pixels"]
    count = frame["width"] * frame["height"]
    totals = [0, 0, 0]
    for index in range(count):
        totals[0] += pixels[index * 3]
        totals[1] += pixels[index * 3 + 1]
        totals[2] += pixels[index * 3 + 2]
    return [value / count for value in totals]


def expect_error(label, callback):
    try:
        callback()
    except (ValueError, RuntimeError) as exc:
        message = str(exc)
        assert message, label
        errors[label] = message
        return
    raise AssertionError(f"{label} did not fail")


errors = {}
fps = 24.0
red = os.path.join(root, "red.mp4")
blue = os.path.join(root, "blue.mp4")
small = os.path.join(root, "small.mp4")
write_movie(red, 64, 48, fps, 24, (220, 16, 16))
write_movie(blue, 64, 48, fps, 24, (16, 16, 220))
write_movie(small, 32, 32, fps, 12, (16, 200, 16))

concat = edit(
    [{"path": red}, {"path": blue}],
    os.path.join(root, "concat.mp4"),
)
assert concat["clip_count"] == 2
assert concat["width"] == 64 and concat["height"] == 48
assert abs(concat["duration"] - 2.0) < 0.12, concat
assert concat["frames"] >= 46, concat

trimmed = edit(
    [{"path": red, "trim_start": 0.25, "duration": 0.5}, {"path": blue, "trim_start": 0.0, "trim_end": 0.5}],
    os.path.join(root, "trim.mp4"),
)
assert abs(trimmed["duration"] - 1.0) < 0.12, trimmed

fade = edit(
    [
        {"path": red},
        {"path": blue, "transition": "crossfade", "transition_duration": 0.5},
    ],
    os.path.join(root, "crossfade.mp4"),
)
assert abs(fade["duration"] - 1.5) < 0.12, fade
mid = read_frame(fade["output_path"], int(round(0.75 * fps)))
mid_rgb = mean_rgb(mid)
assert 70 < mid_rgb[0] < 180, mid_rgb
assert 70 < mid_rgb[2] < 180, mid_rgb
assert mid_rgb[1] < 80, mid_rgb

black = edit(
    [
        {"path": red},
        {"path": blue, "transition": "fade_black", "transition_duration": 0.5},
    ],
    os.path.join(root, "fade_black.mp4"),
)
assert abs(black["duration"] - 1.5) < 0.12, black
dark = mean_rgb(read_frame(black["output_path"], int(round(0.75 * fps))))
assert max(dark) < 40, dark

mixed = edit(
    [{"path": red}, {"path": small}],
    os.path.join(root, "mixed.mp4"),
)
assert mixed["width"] == 64 and mixed["height"] == 48
assert abs(mixed["duration"] - 1.5) < 0.12, mixed
mixed_frame = mean_rgb(read_frame(mixed["output_path"], mixed["frames"] - 2))
assert mixed_frame[1] > mixed_frame[0] and mixed_frame[1] > mixed_frame[2], mixed_frame

still = os.path.join(root, "still.png")
write_png(still, 64, 48, (240, 220, 16))
stilled = edit(
    [{"path": still, "duration": 0.5}, {"path": blue, "duration": 0.5}],
    os.path.join(root, "still.mp4"),
)
assert stilled["fps"] == 24.0, stilled
assert abs(stilled["duration"] - 1.0) < 0.12, stilled
still_rgb = mean_rgb(read_frame(stilled["output_path"], 2))
assert still_rgb[0] > 150 and still_rgb[1] > 140, still_rgb

tone = os.path.join(root, "tone.wav")
master = os.path.join(root, "master.wav")
# The outer test writes these wav files before Blinder starts.
assert os.path.isfile(tone) and os.path.isfile(master)
voiced = os.path.join(root, "voiced.mp4")
mux_audio(red, voiced, {"path": tone, "duration_s": 1.0})
heard = edit(
    [{"path": voiced, "duration": 1.0, "audio_volume": 0.8}],
    os.path.join(root, "heard.mp4"),
    audio=[{"path": master, "start": 0.0, "duration": 1.0, "volume": 0.5}],
)
assert heard["has_audio"] is True, heard
assert heard["audio_sample_rate"] == 48000, heard
assert heard["audio_channels"] == 2, heard
wav = os.path.join(root, "heard.wav")
extract_audio(heard["output_path"], wav)
import wave
with wave.open(wav, "rb") as handle:
    raw = handle.readframes(handle.getnframes())
    rate = handle.getframerate()
    channels = handle.getnchannels()
samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
energy = sum(sample * sample for sample in samples) / max(1, len(samples))
assert rate == 48000 and channels == 2
assert energy > 1000.0, energy

webm = edit(
    [{"path": red, "duration": 0.25}, {"path": blue, "duration": 0.25}],
    os.path.join(root, "concat.webm"),
    format="webm",
)
assert webm["format"] == "webm"
assert probe(webm["output_path"])["width"] == 64

overlay_png = os.path.join(root, "stamp.png")
write_png(overlay_png, 16, 16, (16, 220, 16))
overlaid = edit(
    [{"path": red, "duration": 0.4}],
    os.path.join(root, "overlay.mp4"),
    overlay={"type": "pip", "path": overlay_png, "x": 4, "y": 4, "width": 16, "height": 16},
)
pip_frame = read_frame(overlaid["output_path"], 1)
pip_pixels = pip_frame["pixels"]
# Sample the overlay corner; the stamp is green on a red clip.
stamp = pip_pixels[(4 * pip_frame["width"] + 4) * 3:(4 * pip_frame["width"] + 4) * 3 + 3]
assert stamp[1] > stamp[0], stamp
assert overlaid["frames"] >= 8, overlaid

slated = edit(
    [{"path": blue, "duration": 0.3}],
    os.path.join(root, "slate.mp4"),
    slate={"text": "BLINDER", "subtitle": "LOOKDEV", "duration": 0.2},
)
assert slated["frames"] > overlaid["frames"] - 20

srt = os.path.join(root, "cues.srt")
with open(srt, "w", encoding="utf-8") as handle:
    handle.write("1\n00:00:00,000 --> 00:00:00,400\nHELLO PLATE\n")
burned = edit(
    [{"path": red, "duration": 0.4}],
    os.path.join(root, "burn.mp4"),
    subtitles={"path": srt, "mode": "burn"},
)
assert burned["frames"] >= 8, burned
assert burned.get("subtitles", {}).get("burned") is True, burned

from blinder.movie import probe_encoders
encoders = probe_encoders()
assert encoders["software"]["available"] is True
hw = edit(
    [{"path": red, "duration": 0.25}],
    os.path.join(root, "hw.mp4"),
    encoder="nvenc",
)
assert hw["encoder"]["requested"] == "nvenc", hw["encoder"]
assert hw["encoder"]["used"] == "software", hw["encoder"]
assert hw["encoder"]["codec"] == "h264", hw["encoder"]
assert hw["encoder"]["used"] not in {"nvenc", "videotoolbox"}, hw["encoder"]
vt = edit(
    [{"path": red, "duration": 0.25}],
    os.path.join(root, "vt.mp4"),
    encoder="videotoolbox",
)
assert vt["encoder"]["requested"] == "videotoolbox", vt["encoder"]
assert vt["encoder"]["used"] == "software", vt["encoder"]
assert vt["encoder"]["codec"] == "h264", vt["encoder"]
assert vt["encoder"]["used"] not in {"nvenc", "videotoolbox"}, vt["encoder"]

expect_error("empty", lambda: edit([], os.path.join(root, "empty.mp4")))
expect_error("missing", lambda: edit([{"path": os.path.join(root, "nope.mp4")}], os.path.join(root, "missing.mp4")))
expect_error("trim", lambda: edit([{"path": red, "trim_start": 0.8, "trim_end": 0.2}], os.path.join(root, "bad_trim.mp4")))
expect_error("transition", lambda: edit([{"path": red}, {"path": blue, "transition": "wipe"}], os.path.join(root, "bad_transition.mp4")))
expect_error("transition_duration", lambda: edit([{"path": red}, {"path": blue, "transition": "crossfade", "transition_duration": 0}], os.path.join(root, "bad_td.mp4")))
expect_error("format", lambda: edit([{"path": red}], os.path.join(root, "bad.avi"), format="avi"))
expect_error("still_duration", lambda: edit([{"path": still}], os.path.join(root, "still_bad.mp4")))

print("BLINDER_EDIT_JSON:" + json.dumps({
    "concat": concat,
    "trim": trimmed,
    "crossfade": fade,
    "fade_black": black,
    "mixed": mixed,
    "still": stilled,
    "audio": heard,
    "webm": webm,
    "overlay": overlaid,
    "slate": slated,
    "burned": burned,
    "encoder": hw["encoder"],
    "errors": errors,
    "crossfade_mid": mid_rgb,
    "fade_mid": dark,
}))
'''


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: edit_video_test.py /path/to/blinder")
    binary = _binary(Path(sys.argv[1]))
    with tempfile.TemporaryDirectory(prefix="blinder_edit_video_") as tmp:
        write_tone(Path(tmp) / "tone.wav", freq=440.0, seconds=1.0)
        write_tone(Path(tmp) / "master.wav", freq=660.0, seconds=1.0)
        script = Path(tmp) / "edit_video_inner.py"
        script.write_text("ROOT = " + repr(tmp) + "\n" + SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if proc.returncode != 0:
            raise SystemExit(
                f"edit video test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "BLINDER_EDIT_JSON:"
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(marker):
                payload = line[len(marker) :]
        if payload is None:
            raise SystemExit(f"edit video test printed no result\n{proc.stdout}\n{proc.stderr}")
        print(proc.stdout.strip())


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native movie audio mix, mux, extract, and lipsync handoff.

    python3 tests/blinder/movie_audio_test.py /path/to/blinder
"""

from __future__ import annotations

import math
import os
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


def write_tone(path: Path, *, freq: float, seconds: float, rate: int = 48000, amplitude: float = 0.4) -> None:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(amplitude * 32767.0 * math.sin(2.0 * math.pi * freq * index / rate))
            samples.extend(struct.pack("<h", value))
        handle.writeframes(samples)


def read_wav_mono(path: Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    samples = list(struct.unpack("<" + "h" * (len(raw) // 2), raw))
    if channels > 1:
        mono = [
            sum(samples[index : index + channels]) / channels / 32768.0
            for index in range(0, len(samples), channels)
        ]
    else:
        mono = [sample / 32768.0 for sample in samples]
    return mono, rate


def rms(samples: list[float], rate: int, start_s: float, end_s: float) -> float:
    begin = max(0, int(start_s * rate))
    end = min(len(samples), int(end_s * rate))
    window = samples[begin:end]
    if not window:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in window) / len(window))


SCRIPT = r'''
import json
import math
import os
import struct
import sys
import wave

import blinder
from blinder.movie import MovieWriter, extract_audio, ffmpeg_available, mux_audio, probe
from blinder.render import render_video

root = ROOT

def write_tone(path, freq, seconds, rate=48000, amplitude=0.4):
    frames = int(seconds * rate)
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(amplitude * 32767.0 * math.sin(2.0 * math.pi * freq * index / rate))
            samples.extend(struct.pack("<h", value))
        handle.writeframes(samples)

def read_mono(path):
    with wave.open(path, "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    samples = list(struct.unpack("<" + "h" * (len(raw) // 2), raw))
    mono = []
    for index in range(0, len(samples), channels):
        mono.append(sum(samples[index:index + channels]) / channels / 32768.0)
    return mono, rate

def rms(samples, rate, start_s, end_s):
    begin = max(0, int(start_s * rate))
    end = min(len(samples), int(end_s * rate))
    window = samples[begin:end]
    if not window:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in window) / len(window))

def rgb_frame(width, height, index):
    data = bytearray(width * height * 3)
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 3
            data[i] = (index * 30) & 255
            data[i + 1] = (x * 4) & 255
            data[i + 2] = (y * 4) & 255
    return bytes(data)

if not ffmpeg_available():
    raise SystemExit("full preset should link FFmpeg")

blinder.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))

tone = os.path.join(root, "tone.wav")
write_tone(tone, 440.0, 1.0)
silent = os.path.join(root, "silent.mp4")
with MovieWriter(silent, 64, 64, 24.0) as writer:
    for index in range(24):
        writer.write_frame(rgb_frame(64, 64, index))
silent_probe = probe(silent)
assert silent_probe["has_audio"] is False, silent_probe
assert silent_probe["codec"] == "h264", silent_probe

mp4 = os.path.join(root, "with_audio.mp4")
mov = os.path.join(root, "with_audio.mov")
for path, fmt in ((mp4, "mp4"), (mov, "mov")):
    result = render_video(
        path,
        frames=12,
        fps=24.0,
        format=fmt,
        resolution=(64, 64),
        samples=1,
        device="CPU",
        audio=tone,
    )
    info = result["probe"]
    assert info["has_audio"] is True, info
    assert info["audio_codec"] == "aac", info
    assert info["audio_sample_rate"] == 48000, info
    assert info["audio_channels"] == 2, info
    assert abs(info["audio_duration"] - info["duration"]) < 0.15, info
    assert info["color_primaries"] == "bt709", info

source_tone = os.path.join(root, "source_22k_mono.wav")
write_tone(source_tone, 330.0, 0.2, rate=22050)
source_wav = os.path.join(root, "source_22k_mono_extract.wav")
source_extract = extract_audio(source_tone, source_wav)
assert source_extract["sample_rate"] == 22050, source_extract
assert source_extract["channels"] == 1, source_extract
with wave.open(source_wav, "rb") as handle:
    assert handle.getframerate() == 48000, handle.getframerate()
    assert handle.getnchannels() == 2, handle.getnchannels()

mixed = os.path.join(root, "mixed.mp4")
bed = os.path.join(root, "bed.wav")
sfx = os.path.join(root, "sfx.wav")
write_tone(bed, 220.0, 0.25, amplitude=0.3)
write_tone(sfx, 880.0, 0.2, amplitude=0.5)
render_video(mixed, frames=24, fps=24.0, resolution=(64, 64), samples=1, device="CPU", audio=[
    {"path": bed, "loop": True, "volume": 0.5, "fade_in_s": 0.05, "fade_out_s": 0.05},
    {
        "path": sfx,
        "start_s": 0.4,
        "source_start_s": 0.0,
        "duration_s": 0.15,
        "gain_db": -6.0,
        "fade_in_s": 0.02,
        "fade_out_s": 0.02,
    },
])
extracted = os.path.join(root, "mixed.wav")
mixed_extract = extract_audio(mixed, extracted)
assert mixed_extract["sample_rate"] == 48000, mixed_extract
assert mixed_extract["channels"] == 2, mixed_extract
samples, rate = read_mono(extracted)
assert rate == 48000
early = rms(samples, rate, 0.0, 0.03)
mid = rms(samples, rate, 0.12, 0.22)
late = rms(samples, rate, 0.42, 0.52)
assert mid > early, (early, mid)
assert late > 0.01, late
assert rms(samples, rate, 0.7, 0.9) > 0.01

lipsync_mp4 = os.path.join(root, "lipsync_src.mp4")
render_video(lipsync_mp4, frames=12, fps=24.0, resolution=(64, 64), samples=1, device="CPU", audio=tone)
from_video = os.path.join(root, "from_video.wav")
extract_audio(lipsync_mp4, from_video)
reused = os.path.join(root, "reused.mp4")
render_video(reused, frames=12, fps=24.0, resolution=(64, 64), samples=1, device="CPU", audio=lipsync_mp4)
assert probe(reused)["has_audio"] is True

mesh = blinder.data.meshes.new("LipMesh")
mesh.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
mesh.update()
obj = blinder.data.objects.new("LipFace", mesh)
blinder.context.scene.collection.objects.link(obj)
obj.shape_key_add(name="Basis", from_mix=False)
for name in ("jaw_drop", "lip_pressor_l", "lip_pressor_r"):
    key = obj.shape_key_add(name=name, from_mix=False)
    key.data[0].co.z += 0.01
from blinder.gnm.lipsync import lipsync
synced = lipsync(name="LipFace", audio=lipsync_mp4, fps=24.0, blink=False, saccades=False, nods=False)
assert synced["ok"] is True and synced["frames"] > 2, synced

muxed = os.path.join(root, "muxed.mp4")
mux_audio(silent, muxed, tone)
assert probe(muxed)["has_audio"] is True
assert probe(muxed)["codec"] == "h264"
kept = os.path.join(root, "kept.mp4")
mux_audio(muxed, kept, {"path": sfx, "start_s": 0.2, "volume": 0.4}, keep_existing_audio=True)
kept_wav = os.path.join(root, "kept.wav")
extract_audio(kept, kept_wav)
kept_samples, kept_rate = read_mono(kept_wav)
assert rms(kept_samples, kept_rate, 0.0, 0.15) > 0.01
assert rms(kept_samples, kept_rate, 0.22, 0.35) > 0.01

errors = []
def expect_error(label, fn):
    try:
        fn()
    except (ValueError, RuntimeError) as exc:
        errors.append(label)
        return str(exc)
    raise SystemExit(f"{label} did not fail")

expect_error("missing", lambda: mux_audio(silent, os.path.join(root, "missing.mp4"), os.path.join(root, "nope.wav")))
silent_video = os.path.join(root, "picture.mp4")
with MovieWriter(silent_video, 64, 64, 24.0) as writer:
    for index in range(4):
        writer.write_frame(rgb_frame(64, 64, index))
expect_error("no-audio", lambda: extract_audio(silent_video, os.path.join(root, "none.wav")))
expect_error("apng", lambda: render_video(os.path.join(root, "x.apng"), frames=2, resolution=(64, 64), samples=1, device="CPU", format="apng", audio=tone))
expect_error("negative", lambda: mux_audio(silent, os.path.join(root, "bad.mp4"), {"path": tone, "start_s": -0.1}))
expect_error("duration", lambda: mux_audio(silent, os.path.join(root, "bad2.mp4"), {"path": tone, "duration_s": -1}))

from blinder.movie import mux_subtitles, probe_encoders
srt = os.path.join(root, "line.srt")
with open(srt, "w", encoding="utf-8") as handle:
    handle.write("1\n00:00:00,000 --> 00:00:00,400\nAUDIO CUE\n")
subbed = mux_subtitles(silent, srt, os.path.join(root, "subbed.mp4"), burn=True)
assert os.path.isfile(subbed["output_path"]), subbed
encoders = probe_encoders()
assert encoders["ffmpeg"] is True

print("BLINDER_AUDIO_JSON:" + json.dumps({
    "mp4": probe(mp4),
    "mov": probe(mov),
    "errors": errors,
    "lipsync_frames": synced["frames"],
    "subtitles": subbed.get("subtitles"),
    "encoders": encoders,
}))
'''


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: movie_audio_test.py /path/to/blinder")
    binary = _binary(Path(sys.argv[1]))
    with tempfile.TemporaryDirectory(prefix="blinder_movie_audio_") as tmp:
        script = Path(tmp) / "movie_audio_inner.py"
        script.write_text("ROOT = " + repr(tmp) + "\n" + SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if proc.returncode != 0:
            raise SystemExit(
                f"movie audio test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "BLINDER_AUDIO_JSON:"
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(marker):
                payload = line[len(marker) :]
        if payload is None:
            raise SystemExit(f"movie audio test printed no result\n{proc.stdout}\n{proc.stderr}")
        print(proc.stdout.strip())


if __name__ == "__main__":
    main()

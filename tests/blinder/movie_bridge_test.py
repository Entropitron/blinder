#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write a few frames through blinder.movie and probe them back.

The probe uses the linked movie reader inside the blinder binary. This test
does not call ffprobe.

    python3 tests/blinder/movie_bridge_test.py /path/to/install_agent
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path


def _binary(path: Path) -> Path:
    binary = path / "blinder" if path.is_dir() else path
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    return binary


def _top_level_boxes(path: Path) -> list[tuple[str, int]]:
    boxes: list[tuple[str, int]] = []
    with path.open("rb") as handle:
        while True:
            offset = handle.tell()
            header = handle.read(8)
            if len(header) < 8:
                break
            size, kind = struct.unpack(">I4s", header)
            name = kind.decode("latin1")
            if size == 1:
                large = handle.read(8)
                if len(large) < 8:
                    break
                size = struct.unpack(">Q", large)[0]
            elif size == 0:
                handle.seek(0, os.SEEK_END)
                size = handle.tell() - offset
            boxes.append((name, offset))
            if size < 8:
                break
            handle.seek(offset + size)
    return boxes


def _assert_faststart(path: Path) -> None:
    boxes = _top_level_boxes(path)
    print("mp4_boxes=" + ",".join(f"{name}@{offset}" for name, offset in boxes))
    offsets = {name: offset for name, offset in boxes}
    if "moov" not in offsets or "mdat" not in offsets:
        raise SystemExit(f"{path.name} is missing moov or mdat: {boxes}")
    if offsets["moov"] > offsets["mdat"]:
        raise SystemExit(f"moov follows mdat in {path.name}: {boxes}")


def _run(blinder_bin: Path, mp4: Path, apng: Path, p3: Path) -> dict:
    script = textwrap.dedent(
        f"""\
        import json
        import time

        from blinder.movie import MovieWriter, ffmpeg_available, probe

        width = 32
        height = 32
        frames = 4
        fps = 24.0

        def rgb(index):
            data = bytearray(width * height * 3)
            for y in range(height):
                for x in range(width):
                    i = (y * width + x) * 3
                    data[i] = (index * 40) & 255
                    data[i + 1] = (x * 8) & 255
                    data[i + 2] = (y * 8) & 255
            return bytes(data)

        def rgba(index):
            data = bytearray(width * height * 4)
            for y in range(height):
                for x in range(width):
                    i = (y * width + x) * 4
                    data[i] = (index * 40) & 255
                    data[i + 1] = (x * 8) & 255
                    data[i + 2] = (y * 8) & 255
                    data[i + 3] = 255 if index % 2 == 0 else 128
            return bytes(data)

        if not ffmpeg_available():
            raise SystemExit("full preset should link FFmpeg")

        started = time.perf_counter()
        with MovieWriter({json.dumps(str(mp4))}, width, height, fps) as writer:
            if writer.format != "mp4":
                raise SystemExit(f"default format is {{writer.format}}, expected mp4")
            for index in range(frames):
                writer.write_frame(rgb(index))
        write_s = time.perf_counter() - started

        started = time.perf_counter()
        info = probe({json.dumps(str(mp4))})
        probe_s = time.perf_counter() - started

        started = time.perf_counter()
        with MovieWriter({json.dumps(str(apng))}, width, height, fps, format="apng") as writer:
            if writer.format != "apng":
                raise SystemExit(f"apng format is {{writer.format}}")
            for index in range(frames):
                writer.write_frame(rgba(index))
        apng_write_s = time.perf_counter() - started
        started = time.perf_counter()
        apng_info = probe({json.dumps(str(apng))})
        apng_probe_s = time.perf_counter() - started

        started = time.perf_counter()
        with MovieWriter(
            {json.dumps(str(p3))},
            width,
            height,
            fps,
            colorspace="Display P3",
        ) as writer:
            for index in range(frames):
                writer.write_frame(rgb(index))
        p3_write_s = time.perf_counter() - started
        p3_info = probe({json.dumps(str(p3))})

        payload = {{
            "ffmpeg_available": True,
            "write_seconds": write_s,
            "probe_seconds": probe_s,
            "mp4": info,
            "apng_write_seconds": apng_write_s,
            "apng_probe_seconds": apng_probe_s,
            "apng": apng_info,
            "p3_write_seconds": p3_write_s,
            "p3": p3_info,
        }}
        print("BLINDER_MOVIE_JSON:" + json.dumps(payload))
        print(
            "movie_write_seconds={{:.6f}} movie_probe_seconds={{:.6f}} "
            "apng_write_seconds={{:.6f}} apng_probe_seconds={{:.6f}}".format(
                write_s, probe_s, apng_write_s, apng_probe_s
            )
        )
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_movie_script_") as tmp:
        script_path = Path(tmp) / "movie_bridge.py"
        script_path.write_text(script, encoding="utf-8")
        started = time.monotonic()
        proc = subprocess.run(
            [str(blinder_bin), "--python", str(script_path)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        elapsed = time.monotonic() - started
    if proc.returncode != 0:
        raise SystemExit(
            f"movie bridge failed ({proc.returncode}) in {elapsed:.3f}s\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    marker = "BLINDER_MOVIE_JSON:"
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(marker):
            payload = json.loads(line[len(marker) :])
    if payload is None:
        raise SystemExit(f"movie script did not report a result\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    print(proc.stdout.strip())
    return payload


def _expect_tags(info: dict, *, primaries: str, transfer: str, matrix: str, codec: str, format_name: str) -> None:
    if info.get("codec") != codec:
        raise SystemExit(f"codec is {info.get('codec')!r}, expected {codec}")
    if info.get("format") != format_name:
        raise SystemExit(f"format is {info.get('format')!r}, expected {format_name}")
    for key, expected in (
        ("color_primaries", primaries),
        ("color_transfer", transfer),
        ("color_matrix", matrix),
    ):
        if info.get(key) != expected:
            raise SystemExit(f"{key} is {info.get(key)!r}, expected {expected}")


def _expect_geometry(info: dict) -> None:
    if info.get("width") != 32 or info.get("height") != 32:
        raise SystemExit(f"size is {info.get('width')}x{info.get('height')}, expected 32x32")
    if info.get("frame_count") != 4:
        raise SystemExit(f"frame_count is {info.get('frame_count')}, expected 4")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("install", type=Path, help="blinder binary or install directory")
    args = parser.parse_args()
    binary = _binary(args.install)
    with tempfile.TemporaryDirectory(prefix="blinder_movie_") as tmp:
        root = Path(tmp)
        mp4 = root / "clip.mp4"
        apng = root / "clip.apng"
        p3 = root / "p3.mp4"
        payload = _run(binary, mp4, apng, p3)
        if not mp4.is_file() or mp4.stat().st_size <= 0:
            raise SystemExit(f"missing mp4 at {mp4}")
        _assert_faststart(mp4)
        _assert_faststart(p3)
        _expect_geometry(payload["mp4"])
        _expect_tags(
            payload["mp4"],
            primaries="bt709",
            transfer="bt709",
            matrix="bt709",
            codec="h264",
            format_name="mp4",
        )
        _expect_geometry(payload["apng"])
        # OpenImageIO tags the PNG as sRGB (primaries BT.709, IEC transfer, RGB matrix).
        _expect_tags(
            payload["apng"],
            primaries="bt709",
            transfer="iec61966-2-1",
            matrix="rgb",
            codec="apng",
            format_name="apng",
        )
        apng_bytes = apng.read_bytes()
        if not apng_bytes.startswith(b"\x89PNG\r\n\x1a\n") or b"acTL" not in apng_bytes:
            raise SystemExit("apng file is not an APNG")
        _expect_geometry(payload["p3"])
        _expect_tags(
            payload["p3"],
            primaries="smpte432",
            transfer="iec61966-2-1",
            matrix="bt709",
            codec="h264",
            format_name="mp4",
        )
        print(
            "movie_write_seconds={write_seconds:.6f} movie_probe_seconds={probe_seconds:.6f} "
            "apng_write_seconds={apng_write_seconds:.6f} apng_probe_seconds={apng_probe_seconds:.6f} "
            "mp4_bytes={mp4_bytes}".format(
                mp4_bytes=mp4.stat().st_size,
                **payload,
            )
        )


if __name__ == "__main__":
    main()

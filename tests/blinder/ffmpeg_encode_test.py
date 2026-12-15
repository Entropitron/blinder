#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check the agent movie writer and that FFmpeg is not a host library.

Linkage only (used by CI after install and after the tarball is unpacked):

    python3 tests/blinder/ffmpeg_encode_test.py --linkage-only /path/to/install_agent

Encode a few default frames and check faststart plus BT.709:

    python3 tests/blinder/ffmpeg_encode_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

_FFMPEG_SONAME_PREFIXES = (
    "libavcodec",
    "libavdevice",
    "libavfilter",
    "libavformat",
    "libavutil",
    "libswresample",
    "libswscale",
)


def _install_root(path: Path) -> tuple[Path, Path]:
    if path.is_dir():
        binary = path / "blinder"
        lib_dir = path / "lib"
    else:
        binary = path
        lib_dir = path.parent / "lib"
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    if not lib_dir.is_dir():
        raise SystemExit(f"install lib directory not found at {lib_dir}")
    return binary, lib_dir


def _is_ffmpeg_soname(name: str) -> bool:
    stem = name.split(".so", 1)[0]
    stem = stem.split(".dylib", 1)[0]
    return any(stem == prefix or stem.startswith(prefix + ".") for prefix in _FFMPEG_SONAME_PREFIXES)


def _assert_inside_install(lib_dir: Path, resolved: Path, label: str) -> None:
    try:
        resolved.resolve().relative_to(lib_dir.resolve())
    except ValueError as exc:
        raise SystemExit(
            f"{label} is outside {lib_dir}. The agent install must ship the FFmpeg "
            f"libraries it links, not a host copy."
        ) from exc


def check_linkage(install: Path) -> None:
    binary, lib_dir = _install_root(install)
    if sys.platform == "darwin":
        proc = subprocess.run(["otool", "-L", str(binary)], check=True, capture_output=True, text=True)
        hosted: list[str] = []
        for line in proc.stdout.splitlines()[1:]:
            dep = line.strip().split(" (", 1)[0]
            name = Path(dep).name
            if not _is_ffmpeg_soname(name):
                continue
            if dep.startswith(("@rpath/", "@loader_path/", "@executable_path/")):
                continue
            hosted.append(dep)
        if hosted:
            raise SystemExit("host FFmpeg libraries linked by blinder:\n" + "\n".join(hosted))
    else:
        proc = subprocess.run(["ldd", str(binary)], check=True, capture_output=True, text=True)
        for line in proc.stdout.splitlines():
            if "=>" not in line:
                continue
            soname, right = line.strip().split("=>", 1)
            soname = soname.strip()
            if not _is_ffmpeg_soname(soname):
                continue
            if right.strip().startswith("not found"):
                raise SystemExit(f"{soname} is required by blinder and was not found")
            resolved = Path(right.split("(", 1)[0].strip())
            _assert_inside_install(lib_dir, resolved, soname)

    # Static archives are linked with hidden visibility, so the encoder symbols
    # are local. `nm -g` only shows global symbols and would miss them.
    nm = subprocess.run(["nm", "--defined-only", str(binary)], capture_output=True, text=True)
    if nm.returncode != 0:
        nm = subprocess.run(["nm", "-g", "--defined-only", str(binary)], capture_output=True, text=True)
    symbols = nm.stdout if nm.returncode == 0 else ""
    linked = "avcodec_find_encoder" in symbols or "avformat_write_header" in symbols
    if symbols and not linked:
        raise SystemExit("blinder does not define FFmpeg encoder symbols")
    if linked:
        print(f"ffmpeg_linkage=static binary={binary}")
    else:
        print(f"ffmpeg_linkage=no_host_shared_ffmpeg binary={binary} symbols=stripped")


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


def _encode(blinder_bin: Path, output: Path) -> float:
    script = textwrap.dedent(
        f"""\
        import json
        import blinder

        scene = blinder.context.scene
        if scene.camera is None:
            cam = blinder.data.objects.new("Cam", blinder.data.cameras.new("Cam"))
            scene.collection.objects.link(cam)
            scene.camera = cam
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.render.resolution_x = 64
        scene.render.resolution_y = 64
        scene.render.resolution_percentage = 100
        scene.frame_start = 1
        scene.frame_end = 4
        scene.render.fps = 24
        scene.render.image_settings.media_type = "VIDEO"
        scene.render.image_settings.file_format = "FFMPEG"
        scene.render.ffmpeg.audio_codec = "NONE"
        scene.render.filepath = {json.dumps(str(output))}
        print("BLINDER_FFMPEG_JSON:" + json.dumps({{
            "format": scene.render.ffmpeg.format,
            "codec": scene.render.ffmpeg.codec,
            "audio_codec": scene.render.ffmpeg.audio_codec,
            "display": scene.render.image_settings.display_settings.display_device,
        }}))
        blinder.ops.render.render(animation=True)
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_ffmpeg_script_") as tmp:
        script_path = Path(tmp) / "encode.py"
        script_path.write_text(script, encoding="utf-8")
        start = time.monotonic()
        proc = subprocess.run(
            [str(blinder_bin), "--python", str(script_path)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        elapsed = time.monotonic() - start
    if proc.returncode != 0:
        raise SystemExit(
            f"encode failed ({proc.returncode}) in {elapsed:.3f}s\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    marker = "BLINDER_FFMPEG_JSON:"
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(marker):
            payload = json.loads(line[len(marker):])
    if payload is None:
        raise SystemExit(f"encode script did not report settings\nSTDOUT:\n{proc.stdout}")
    if payload["format"] != "MPEG4":
        raise SystemExit(f"default container is {payload['format']}, expected MPEG4")
    if payload["codec"] != "H264":
        raise SystemExit(f"default codec is {payload['codec']}, expected H264")
    if payload["audio_codec"] != "NONE":
        raise SystemExit(f"default audio codec is {payload['audio_codec']}, expected NONE")
    print(
        f"encode_seconds={elapsed:.3f} format={payload['format']} "
        f"codec={payload['codec']} display={payload['display']!r}"
    )
    return elapsed


def _ffprobe(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise SystemExit("ffprobe is not on PATH")
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_type,codec_name,color_primaries,color_transfer,color_space",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print(proc.stdout.strip())
    payload = json.loads(proc.stdout)
    streams = payload.get("streams") or []
    if len(streams) != 1 or streams[0].get("codec_type") != "video":
        raise SystemExit(f"expected one video stream, got {payload}")
    stream = streams[0]
    for key in ("color_primaries", "color_transfer", "color_space"):
        if stream.get(key) != "bt709":
            raise SystemExit(f"{key} is {stream.get(key)!r}, expected bt709")
    return stream


def check_encode(blinder_bin: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_ffmpeg_mp4_") as tmp:
        output = Path(tmp) / "clip.mp4"
        _encode(blinder_bin, output)
        if not output.is_file():
            raise SystemExit(f"expected {output}")
        boxes = _top_level_boxes(output)
        print("mp4_boxes=" + ",".join(f"{name}@{offset}" for name, offset in boxes))
        offsets = {name: offset for name, offset in boxes}
        if "moov" not in offsets or "mdat" not in offsets:
            raise SystemExit(f"mp4 is missing moov or mdat: {boxes}")
        if offsets["moov"] > offsets["mdat"]:
            raise SystemExit(f"moov follows mdat (faststart missing): {boxes}")
        _ffprobe(output)
        print(f"mp4_bytes={output.stat().st_size}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("install", type=Path, help="blinder binary or install directory")
    parser.add_argument("--linkage-only", action="store_true")
    args = parser.parse_args()
    check_linkage(args.install)
    if args.linkage_only:
        return
    binary, _lib_dir = _install_root(args.install)
    check_encode(binary)


if __name__ == "__main__":
    main()

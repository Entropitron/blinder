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


# ISO/IEC 23091-2. BT.709 is 1 for primaries, transfer, and matrix.
_BT709 = 1
_H264_ENTRIES = {b"avc1", b"avc3"}
_CONTAINERS = {
    b"moov",
    b"trak",
    b"mdia",
    b"minf",
    b"stbl",
    b"dinf",
    b"edts",
    b"udta",
    b"mvex",
}


def _box(buf: bytes, offset: int, end: int) -> tuple[bytes, int, int] | None:
    if offset + 8 > end:
        return None
    size, kind = struct.unpack_from(">I4s", buf, offset)
    header = 8
    if size == 1:
        if offset + 16 > end:
            return None
        size = struct.unpack_from(">Q", buf, offset + 8)[0]
        header = 16
    elif size == 0:
        size = end - offset
    if size < header or offset + size > end:
        return None
    return kind, offset + header, offset + size


def _walk_color(buf: bytes, start: int, end: int, found: dict) -> None:
    offset = start
    while offset < end:
        box = _box(buf, offset, end)
        if box is None:
            return
        kind, payload, stop = box
        if kind in _CONTAINERS:
            _walk_color(buf, payload, stop, found)
        elif kind == b"stsd" and payload + 8 <= stop:
            count = struct.unpack_from(">I", buf, payload + 4)[0]
            entry = payload + 8
            for _ in range(count):
                sample = _box(buf, entry, stop)
                if sample is None:
                    break
                sample_kind, sample_payload, sample_stop = sample
                found.setdefault("entries", []).append(sample_kind)
                # VisualSampleEntry children start after the 78-byte fixed header.
                child = sample_payload + 78
                if child < sample_stop:
                    _walk_color(buf, child, sample_stop, found)
                entry = sample_stop
        elif kind == b"colr" and payload + 10 <= stop and buf[payload:payload + 4] == b"nclx":
            found["nclx"] = struct.unpack_from(">HHH", buf, payload + 4)
        offset = stop


def _assert_bt709(path: Path) -> None:
    """Read the nclx colr box. CI does not install the ffmpeg CLI."""
    found: dict = {}
    _walk_color(path.read_bytes(), 0, path.stat().st_size, found)
    entries = found.get("entries") or []
    if len(entries) != 1 or entries[0] not in _H264_ENTRIES:
        raise SystemExit(f"expected one H264 sample entry, got {entries}")
    nclx = found.get("nclx")
    if nclx != (_BT709, _BT709, _BT709):
        raise SystemExit(f"nclx primaries/transfer/matrix is {nclx}, expected BT.709 (1, 1, 1)")
    print("color_primaries=bt709 color_transfer=bt709 color_space=bt709")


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
        _assert_bt709(output)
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
    check_hardware_encoders(binary)


def check_hardware_encoders(blinder_bin: Path) -> None:
    script = textwrap.dedent(
        """\
        import json
        from blinder.movie import probe_encoders
        print("BLINDER_ENCODER_JSON:" + json.dumps(probe_encoders()))
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_encoder_probe_") as tmp:
        script_path = Path(tmp) / "probe.py"
        script_path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            [str(blinder_bin), "--python", str(script_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if proc.returncode != 0:
        raise SystemExit(f"encoder probe failed\n{proc.stdout}\n{proc.stderr}")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith("BLINDER_ENCODER_JSON:"):
            payload = json.loads(line[len("BLINDER_ENCODER_JSON:") :])
    if payload is None:
        raise SystemExit(f"encoder probe printed no result\n{proc.stdout}")
    if not payload.get("software", {}).get("available"):
        raise SystemExit(f"software encoder missing: {payload}")
    skipped = []
    if not payload.get("nvenc", {}).get("available"):
        skipped.append("nvenc")
        print("[SKIP] NVENC encoder is absent")
    if not payload.get("videotoolbox", {}).get("available"):
        skipped.append("videotoolbox")
        print("[SKIP] VideoToolbox encoder is absent")
    print("hardware_skipped=" + ",".join(skipped) if skipped else "hardware_available")


if __name__ == "__main__":
    main()

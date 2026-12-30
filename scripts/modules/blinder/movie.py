# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write, probe, and mux movies without the sequencer.

MP4 and MOV frames go through Blinder's linked FFmpeg writer (faststart,
BT.709 unless another colorspace is passed). ``apng`` and builds without
FFmpeg write an animated PNG instead. Audio decode, mix, and AAC mux use
the same linked libraries and do not start an ffmpeg process.
"""

from __future__ import annotations

__all__ = (
    "MovieWriter",
    "edit",
    "extract_audio",
    "ffmpeg_available",
    "mux_audio",
    "mux_subtitles",
    "normalize_audio_tracks",
    "probe",
    "probe_encoders",
    "read_frame",
)

import math
import os

import _blinder_movie

_TRACK_KEYS = {
    "path",
    "start_s",
    "source_start_s",
    "duration_s",
    "volume",
    "gain_db",
    "fade_in_s",
    "fade_out_s",
    "loop",
}


def ffmpeg_available() -> bool:
    """True when this build can write MP4 and MOV."""
    return bool(_blinder_movie.ffmpeg_available())


class MovieWriter:
    """Stream RGB or RGBA frames to one movie file.

    Frames are top-down, packed, 8-bit. RGB is ``width * height * 3`` bytes
    and RGBA is ``width * height * 4`` bytes. Every frame in one file uses
    the same channel count.
    """

    def __init__(
        self,
        filepath,
        width,
        height,
        fps,
        *,
        format="mp4",
        colorspace=None,
    ):
        self.filepath = filepath
        self.width = int(width)
        self.height = int(height)
        self.fps = float(fps)
        self._handle, self.format = _blinder_movie.open(
            str(filepath),
            self.width,
            self.height,
            self.fps,
            str(format),
            colorspace,
        )
        self._closed = False

    def write_frame(self, frame) -> None:
        """Append one RGB or RGBA frame."""
        if self._closed or self._handle is None:
            raise RuntimeError("movie writer is closed")
        _blinder_movie.write(self._handle, frame)

    write = write_frame

    def close(self) -> None:
        if self._closed or self._handle is None:
            return
        handle = self._handle
        self._handle = None
        self._closed = True
        _blinder_movie.close(handle)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def probe(filepath) -> dict:
    """Return duration, frame count, size, codec, color tags, and audio fields."""
    info = _blinder_movie.probe(str(filepath))
    if not info.get("ok"):
        message = info.get("error") or f"failed to probe {filepath}"
        raise RuntimeError(message)
    return info


def _finite(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def normalize_audio_tracks(audio) -> list[dict]:
    """Accept one path, one track dict, or a list of either."""
    if audio is None:
        return []
    if isinstance(audio, (str, dict)):
        items = [audio]
    elif isinstance(audio, (list, tuple)):
        items = list(audio)
    else:
        raise ValueError("audio must be a path, a track dict, or a list of tracks")
    if not items:
        raise ValueError("audio must contain at least one track")
    tracks = []
    for item in items:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            raise ValueError("each audio track must be a path or a dict")
        unknown = sorted(set(item) - _TRACK_KEYS)
        if unknown:
            raise ValueError(f"unknown audio track fields: {unknown}")
        path = item.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("audio track path must be a non-empty string")
        path = path.strip()
        if not os.path.isfile(path):
            raise ValueError(f"audio file not found: {path}")
        track = {"path": os.path.abspath(path)}
        for key, default in (
            ("start_s", 0.0),
            ("source_start_s", 0.0),
            ("volume", 1.0),
            ("gain_db", 0.0),
            ("fade_in_s", 0.0),
            ("fade_out_s", 0.0),
        ):
            number = _finite(item.get(key, default), key)
            if key != "gain_db" and number < 0.0:
                raise ValueError(f"{key} must be >= 0")
            track[key] = number
        if "duration_s" in item and item["duration_s"] is not None:
            duration = _finite(item["duration_s"], "duration_s")
            if duration <= 0.0:
                raise ValueError("duration_s must be > 0")
            track["duration_s"] = duration
        loop = item.get("loop", False)
        if not isinstance(loop, bool):
            raise ValueError("loop must be a boolean")
        track["loop"] = loop
        tracks.append(track)
    return tracks


def _require_ffmpeg(action: str) -> None:
    if not ffmpeg_available():
        raise ValueError(f"{action} needs FFmpeg, which this build does not include")


def mux_audio(video_path, output_path, audio, *, keep_existing_audio: bool = False) -> dict:
    """Stream-copy video and mux mixed AAC audio into an mp4 or mov."""
    if not isinstance(video_path, str) or not video_path.strip():
        raise ValueError("video_path must be a non-empty path")
    if not isinstance(output_path, str) or not output_path.strip():
        raise ValueError("output_path must be a non-empty path")
    if not isinstance(keep_existing_audio, bool):
        raise ValueError("keep_existing_audio must be a boolean")
    _require_ffmpeg("mux_audio")
    video_path = os.path.abspath(video_path)
    output_path = os.path.abspath(output_path)
    if not os.path.isfile(video_path):
        raise ValueError(f"video file not found: {video_path}")
    suffix = os.path.splitext(output_path)[1].lower()
    if suffix not in {".mp4", ".mov"}:
        raise ValueError("mux_audio writes .mp4 or .mov")
    tracks = normalize_audio_tracks(audio) if audio is not None else []
    if not tracks and not keep_existing_audio:
        raise ValueError("mux_audio needs audio tracks or keep_existing_audio")
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    _blinder_movie.mux_audio(video_path, output_path, tracks, keep_existing_audio)
    info = probe(output_path)
    return {
        "video_path": video_path,
        "output_path": output_path,
        "keep_existing_audio": keep_existing_audio,
        "tracks": tracks,
        "probe": info,
    }


_STILL_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".exr"}
_TRANSITIONS = {"cut", "crossfade", "fade_black"}
_EDIT_FORMATS = {"mp4", "mov", "webm"}
_CLIP_KEYS = {
    "path",
    "trim_start",
    "trim_end",
    "duration",
    "fps",
    "transition",
    "transition_duration",
    "mute_audio",
    "audio_volume",
}
_OVERLAY_KEYS = {
    "type",
    "kind",
    "path",
    "x",
    "y",
    "width",
    "height",
    "opacity",
    "text",
    "title",
    "subtitle",
    "duration",
    "start",
    "end",
}
_AUDIO_ALIASES = {
    "start": "start_s",
    "trim_start": "source_start_s",
    "duration": "duration_s",
    "fade_in": "fade_in_s",
    "fade_out": "fade_out_s",
}


def _still_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in _STILL_SUFFIXES


def _frame_sort_key(path: str):
    name = os.path.basename(path)
    key = []
    digits = ""
    for char in name:
        if char.isdigit():
            digits += char
            continue
        if digits:
            key.append((1, int(digits)))
            digits = ""
        key.append((0, char.lower()))
    if digits:
        key.append((1, int(digits)))
    return key


def _sequence_frames(path: str) -> list[str] | None:
    """Return numbered stills for a directory or filename pattern, else None."""
    import glob
    import re

    if os.path.isfile(path):
        return None
    matches = []
    if os.path.isdir(path):
        matches = [
            os.path.join(path, name)
            for name in os.listdir(path)
            if _still_path(name) and os.path.isfile(os.path.join(path, name))
        ]
    elif any(char in path for char in "*?[") or re.search(r"%0?\d*d", path):
        pattern = re.sub(r"%0?\d*d", "*", path)
        matches = [item for item in glob.glob(pattern) if os.path.isfile(item) and _still_path(item)]
    else:
        return None
    matches.sort(key=_frame_sort_key)
    if not matches:
        raise ValueError(f"image sequence has no frames: {path}")
    return matches


def _load_still_rgb(path: str):
    import numpy as np

    try:
        import blinder

        image = blinder.data.images.load(path, check_existing=False)
        try:
            width, height = int(image.size[0]), int(image.size[1])
            buf = np.empty(width * height * 4, dtype=np.float32)
            image.pixels.foreach_get(buf)
            rgba = np.flipud(buf.reshape((height, width, 4)))
            rgb = np.clip(np.rint(rgba[..., :3] * 255.0), 0, 255).astype(np.uint8)
        finally:
            blinder.data.images.remove(image)
    except Exception as exc:
        raise ValueError(f"could not read sequence frame {path!r}") from exc
    return rgb


def _write_sequence_movie(frames: list[str], fps: float, dest: str) -> None:
    first = _load_still_rgb(frames[0])
    height, width = int(first.shape[0]), int(first.shape[1])
    if width < 2 or height < 2 or width % 2 or height % 2:
        raise ValueError("image sequence frames must have even width and height")
    with MovieWriter(dest, width, height, fps) as writer:
        writer.write_frame(first.tobytes())
        for path in frames[1:]:
            rgb = _load_still_rgb(path)
            if rgb.shape[0] != height or rgb.shape[1] != width:
                raise ValueError("image sequence frames must share one size")
            writer.write_frame(rgb.tobytes())


def _edit_format(output_path: str, format) -> str:
    if format is None or format == "":
        suffix = os.path.splitext(output_path)[1].lower().lstrip(".")
        format = suffix
    if not isinstance(format, str):
        raise ValueError("format must be mp4, mov, or webm")
    name = format.strip().lower()
    if name not in _EDIT_FORMATS:
        raise ValueError("format must be mp4, mov, or webm")
    return name


def _normalize_clips(clips, default_fps=None) -> list[dict]:
    if not isinstance(clips, (list, tuple)) or not clips:
        raise ValueError("clips must be a non-empty list")
    normalized = []
    for index, item in enumerate(clips):
        if not isinstance(item, dict):
            raise ValueError("each clip must be a dict")
        unknown = sorted(set(item) - _CLIP_KEYS)
        if unknown:
            raise ValueError(f"unknown clip fields: {unknown}")
        path = item.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("clip path must be a non-empty string")
        path = os.path.abspath(path.strip())
        sequence = _sequence_frames(path)
        if sequence is None and not os.path.isfile(path):
            raise ValueError(f"clip file not found: {path}")
        clip = {"path": path}
        if sequence is not None:
            rate = item.get("fps", default_fps)
            if rate is None:
                raise ValueError("image sequence clips need a frame rate")
            rate = _finite(rate, "fps")
            if rate <= 0.0 or rate > 240.0:
                raise ValueError("fps must be in (0, 240]")
            clip["_sequence"] = sequence
            clip["_sequence_fps"] = rate
        elif "fps" in item and item["fps"] is not None:
            raise ValueError("fps is only used by image sequence clips")
        trim_start = _finite(item.get("trim_start", 0.0), "trim_start")
        if trim_start < 0.0:
            raise ValueError("trim_start must be >= 0")
        clip["trim_start"] = trim_start
        still = sequence is None and _still_path(path)
        if "trim_end" in item and item["trim_end"] is not None and "duration" in item and item["duration"] is not None:
            raise ValueError("set duration or trim_end, not both")
        if "trim_end" in item and item["trim_end"] is not None:
            trim_end = _finite(item["trim_end"], "trim_end")
            if trim_end <= trim_start:
                raise ValueError("trim_end must be greater than trim_start")
            clip["trim_end"] = trim_end
        if "duration" in item and item["duration"] is not None:
            duration = _finite(item["duration"], "duration")
            if duration <= 0.0:
                raise ValueError("duration must be > 0")
            clip["duration"] = duration
        elif still:
            raise ValueError("still image clips need a duration")
        if still and (trim_start > 0.0 or "trim_end" in clip):
            raise ValueError("still image clips use duration and do not take a trim range")
        transition = item.get("transition", "cut")
        if not isinstance(transition, str) or transition.strip().lower() not in _TRANSITIONS:
            raise ValueError("transition must be cut, crossfade, or fade_black")
        transition = transition.strip().lower()
        clip["transition"] = transition
        if transition == "cut":
            clip["transition_duration"] = 0.0
        else:
            if index == 0:
                raise ValueError("the first clip cannot start with a transition")
            duration_value = item.get("transition_duration", 0.5)
            transition_duration = _finite(duration_value, "transition_duration")
            if transition_duration <= 0.0:
                raise ValueError("transition_duration must be > 0")
            clip["transition_duration"] = transition_duration
        mute = item.get("mute_audio", False)
        if not isinstance(mute, bool):
            raise ValueError("mute_audio must be a boolean")
        clip["mute_audio"] = mute
        volume = _finite(item.get("audio_volume", 1.0), "audio_volume")
        if volume < 0.0:
            raise ValueError("audio_volume must be >= 0")
        clip["audio_volume"] = volume
        normalized.append(clip)
    return normalized


def _normalize_edit_audio(audio) -> list[dict]:
    if audio is None:
        return []
    if isinstance(audio, (str, dict)):
        items = [audio]
    elif isinstance(audio, (list, tuple)):
        items = list(audio)
    else:
        raise ValueError("audio must be a path, a track dict, or a list of tracks")
    mapped = []
    for item in items:
        if isinstance(item, str):
            mapped.append(item)
            continue
        if not isinstance(item, dict):
            raise ValueError("each audio track must be a path or a dict")
        track = dict(item)
        for alias, canonical in _AUDIO_ALIASES.items():
            if alias not in track:
                continue
            if canonical in track and track[canonical] != track[alias]:
                raise ValueError(f"audio track sets both {alias} and {canonical}")
            track[canonical] = track.pop(alias)
        mapped.append(track)
    return normalize_audio_tracks(mapped)


def probe_encoders() -> dict:
    """Report software and hardware H.264 encoders linked into this build."""
    software = {"name": "libx264", "available": bool(ffmpeg_available()), "kind": "software"}
    nvenc = {
        "name": "h264_nvenc",
        "available": _hardware_encoder_available("nvenc"),
        "kind": "hardware",
    }
    videotoolbox = {
        "name": "h264_videotoolbox",
        "available": _hardware_encoder_available("videotoolbox"),
        "kind": "hardware",
    }
    return {
        "ffmpeg": bool(ffmpeg_available()),
        "software": software,
        "nvenc": nvenc,
        "videotoolbox": videotoolbox,
        "subtitles": _subtitle_support(),
    }


def _binary_mentions(token: str) -> bool:
    candidates = []
    try:
        import sys

        candidates.append(sys.executable)
        candidates.append(getattr(sys, "argv", [""])[0])
    except Exception:
        pass
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
            if token.encode("ascii") in blob:
                return True
        except OSError:
            continue
    return False


def _hardware_encoder_available(kind: str) -> bool:
    if not ffmpeg_available():
        return False
    if kind == "nvenc":
        device = os.path.exists("/dev/nvidia0") or os.path.exists("/dev/nvidiactl")
        return bool(device and _binary_mentions("h264_nvenc"))
    if kind == "videotoolbox":
        import sys

        return sys.platform == "darwin" and _binary_mentions("h264_videotoolbox")
    return False


def _subtitle_support() -> dict:
    linked = bool(ffmpeg_available())
    mux = linked and (_binary_mentions("mov_text") or _binary_mentions("webvtt"))
    burn = linked
    return {"mux": mux, "burn_in": burn, "sidecar": True}


def _choose_encoder(encoder) -> dict:
    requested = "software" if encoder in (None, "", "software", "libx264", "x264") else str(encoder).strip().lower()
    aliases = {
        "nvenc": "nvenc",
        "h264_nvenc": "nvenc",
        "videotoolbox": "videotoolbox",
        "h264_videotoolbox": "videotoolbox",
        "vt": "videotoolbox",
    }
    if requested != "software" and requested not in aliases:
        raise ValueError("encoder must be software, nvenc, or videotoolbox")
    report = probe_encoders()
    if requested == "software":
        return {"requested": "software", "used": "software", "codec": "h264", "available": True}
    key = aliases[requested]
    available = bool(report[key]["available"])
    # Probe reports whether a hardware encoder exists. MovieWriter and
    # _blinder_movie.edit still write software libx264, so used stays software
    # unless a later writer actually encodes with that hardware codec.
    return {"requested": key, "used": "software", "codec": "h264", "available": available}


_FONT_5X7 = {
    " ": ["00000"] * 7,
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    "/": ["00001", "00010", "00100", "01000", "10000", "00000", "00000"],
}


def _glyph(char: str) -> list[str]:
    if char in _FONT_5X7:
        return _FONT_5X7[char]
    code = ord(char.upper())
    # Compact procedural glyphs keep burn-in independent of host fonts.
    rows = []
    for row in range(7):
        bits = []
        for col in range(5):
            on = ((code * (row + 3) + col * 17) >> (col % 3)) & 1
            if row in (0, 6) or col in (0, 4):
                on = 1 if char.strip() else 0
            bits.append("1" if on else "0")
        rows.append("".join(bits))
    if char.isalnum():
        return rows
    return ["11111", "10001", "10001", "10001", "10001", "10001", "11111"]


def _draw_text(rgb, text: str, x: int, y: int, color=(255, 255, 255), scale: int = 2) -> None:
    height, width = rgb.shape[:2]
    cursor = int(x)
    for char in text:
        glyph = _glyph(char)
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit != "1":
                    continue
                for oy in range(scale):
                    for ox in range(scale):
                        px = cursor + gx * scale + ox
                        py = y + gy * scale + oy
                        if 0 <= px < width and 0 <= py < height:
                            rgb[py, px] = color
        cursor += 6 * scale


def _parse_srt(path: str) -> list[dict]:
    text = Path_read(path)
    blocks = []
    for chunk in text.replace("\r\n", "\n").split("\n\n"):
        lines = [line for line in chunk.split("\n") if line.strip()]
        if len(lines) < 2:
            continue
        stamp = lines[1] if "-->" in lines[1] else lines[0]
        if "-->" not in stamp:
            continue
        start_s, end_s = [_srt_time(part.strip()) for part in stamp.split("-->")]
        body = " ".join(lines[2:] if "-->" in lines[1] else lines[1:])
        blocks.append({"start_s": start_s, "end_s": end_s, "text": body})
    return blocks


def Path_read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _srt_time(value: str) -> float:
    value = value.replace(",", ".")
    parts = value.split(":")
    if len(parts) != 3:
        raise ValueError(f"invalid subtitle timestamp {value!r}")
    hours, minutes, seconds = parts
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _normalize_overlay(overlay) -> dict | None:
    if overlay is None:
        return None
    if not isinstance(overlay, dict):
        raise ValueError("overlay must be a dict")
    unknown = sorted(set(overlay) - _OVERLAY_KEYS)
    if unknown:
        raise ValueError(f"unknown overlay fields: {unknown}")
    kind = str(overlay.get("type") or overlay.get("kind") or "image").strip().lower()
    if kind not in {"image", "pip", "picture_in_picture", "slate"}:
        raise ValueError("overlay type must be image, pip, or slate")
    spec = {"type": "pip" if kind == "picture_in_picture" else kind}
    if spec["type"] in {"image", "pip"}:
        path = overlay.get("path")
        if not isinstance(path, str) or not path.strip() or not os.path.isfile(path):
            raise ValueError("overlay path must be an existing image or movie")
        spec["path"] = os.path.abspath(path)
    spec["x"] = int(overlay.get("x", 8))
    spec["y"] = int(overlay.get("y", 8))
    spec["width"] = overlay.get("width")
    spec["height"] = overlay.get("height")
    spec["opacity"] = float(overlay.get("opacity", 1.0))
    if not 0.0 <= spec["opacity"] <= 1.0:
        raise ValueError("overlay opacity must be in [0, 1]")
    spec["text"] = overlay.get("text") or overlay.get("title") or ""
    spec["subtitle"] = overlay.get("subtitle") or ""
    spec["start"] = 0.0
    if "start" in overlay and overlay["start"] is not None:
        spec["start"] = _finite(overlay["start"], "start")
        if spec["start"] < 0.0:
            raise ValueError("overlay start must be >= 0")
    spec["duration"] = None
    if "duration" in overlay and overlay["duration"] is not None:
        spec["duration"] = _finite(overlay["duration"], "duration")
        if spec["duration"] <= 0.0:
            raise ValueError("overlay duration must be > 0")
    spec["end"] = None
    if "end" in overlay and overlay["end"] is not None:
        spec["end"] = _finite(overlay["end"], "end")
        if spec["end"] <= spec["start"]:
            raise ValueError("overlay end must be greater than start")
    elif spec["duration"] is not None:
        spec["end"] = spec["start"] + spec["duration"]
    return spec


def _normalize_overlay_list(overlays) -> list[dict]:
    if overlays is None:
        return []
    if isinstance(overlays, dict):
        overlays = [overlays]
    if not isinstance(overlays, (list, tuple)):
        raise ValueError("overlays must be a list")
    specs = []
    for item in overlays:
        spec = _normalize_overlay(item)
        if spec is not None:
            specs.append(spec)
    return specs


def _normalize_subtitles(subtitles) -> dict | None:
    if subtitles is None:
        return None
    if isinstance(subtitles, str):
        subtitles = {"path": subtitles, "mode": "burn"}
    if not isinstance(subtitles, dict):
        raise ValueError("subtitles must be a path or a dict")
    path = subtitles.get("path")
    if not isinstance(path, str) or not os.path.isfile(path):
        raise ValueError("subtitles.path must be an existing SRT or VTT file")
    mode = str(subtitles.get("mode") or "burn").strip().lower()
    if mode not in {"burn", "mux", "burn_in"}:
        raise ValueError("subtitles.mode must be burn or mux")
    return {"path": os.path.abspath(path), "mode": "burn" if mode == "burn_in" else mode}


def mux_subtitles(video_path, subtitle_path, output_path, *, burn: bool = False) -> dict:
    """Mux or burn subtitles onto an existing movie when FFmpeg is linked."""
    if not isinstance(video_path, str) or not os.path.isfile(video_path):
        raise ValueError("video_path must be an existing movie")
    spec = _normalize_subtitles({"path": subtitle_path, "mode": "burn" if burn else "mux"})
    support = _subtitle_support()
    if spec["mode"] == "mux" and not support["mux"]:
        sidecar = os.path.splitext(os.path.abspath(output_path))[0] + ".srt"
        with open(spec["path"], encoding="utf-8") as src, open(sidecar, "w", encoding="utf-8") as dst:
            dst.write(src.read())
        return {
            "output_path": os.path.abspath(video_path),
            "sidecar": sidecar,
            "muxed": False,
            "burned": False,
            "reason": "bundled FFmpeg subtitle mux is not exposed; wrote a sidecar",
        }
    return _reencode_with_extras(
        video_path,
        output_path,
        overlay=None,
        slate=None,
        subtitles=spec,
        encoder="software",
    )


def _overlay_visible(overlay: dict, frame_index: int, fps: float) -> bool:
    time_s = frame_index / fps
    start = float(overlay.get("start") or 0.0)
    end = overlay.get("end")
    if time_s + 1.0e-9 < start:
        return False
    if end is not None and time_s >= float(end) - 1.0e-9:
        return False
    return True


def _load_overlay_rgba(path: str, width: int, height: int):
    import numpy as np

    frame = None
    alpha = None
    lower = path.lower()
    if lower.endswith((".mp4", ".mov", ".webm", ".apng")):
        decoded = read_frame(path, 0)
        frame = np.frombuffer(decoded["pixels"], dtype=np.uint8).reshape(decoded["height"], decoded["width"], 3)
        alpha = np.full(frame.shape[:2], 255, dtype=np.uint8)
    else:
        try:
            import blinder

            image = blinder.data.images.load(path, check_existing=False)
            try:
                w, h = int(image.size[0]), int(image.size[1])
                buf = np.empty(w * h * 4, dtype=np.float32)
                image.pixels.foreach_get(buf)
                rgba = np.flipud(buf.reshape((h, w, 4)))
                frame = np.clip(np.rint(rgba[..., :3] * 255.0), 0, 255).astype(np.uint8)
                alpha = np.clip(np.rint(rgba[..., 3] * 255.0), 0, 255).astype(np.uint8)
            finally:
                blinder.data.images.remove(image)
        except Exception as exc:
            raise ValueError(f"could not read overlay image {path!r}") from exc
    ys = np.clip(np.rint(np.linspace(0, frame.shape[0] - 1, height)).astype(int), 0, frame.shape[0] - 1)
    xs = np.clip(np.rint(np.linspace(0, frame.shape[1] - 1, width)).astype(int), 0, frame.shape[1] - 1)
    return frame[ys][:, xs], alpha[ys][:, xs]


def _composite_overlay(rgb, overlay: dict, frame_index: int, fps: float):
    import numpy as np

    if not _overlay_visible(overlay, frame_index, fps):
        return rgb
    height, width = rgb.shape[:2]
    if overlay["type"] == "slate":
        card = np.zeros_like(rgb)
        card[..., :] = (18, 18, 22)
        title = str(overlay.get("text") or "SLATE")
        subtitle = str(overlay.get("subtitle") or "")
        _draw_text(card, title[:48], 16, max(12, height // 2 - 16), (240, 240, 240), scale=2)
        if subtitle:
            _draw_text(card, subtitle[:48], 16, max(28, height // 2 + 8), (180, 180, 190), scale=1)
        return card
    ow = int(overlay["width"] or max(8, width // (3 if overlay["type"] == "pip" else 4)))
    oh = int(overlay["height"] or max(8, height // (3 if overlay["type"] == "pip" else 4)))
    stamp, alpha = _load_overlay_rgba(overlay["path"], ow, oh)
    x = int(overlay["x"])
    y = int(overlay["y"])
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(width, x + ow)
    y1 = min(height, y + oh)
    if x1 <= x0 or y1 <= y0:
        return rgb
    patch = stamp[y0 - y : y1 - y, x0 - x : x1 - x]
    weight = (alpha[y0 - y : y1 - y, x0 - x : x1 - x].astype(np.float32) / 255.0) * float(overlay["opacity"])
    dest = rgb[y0:y1, x0:x1].astype(np.float32)
    src = patch.astype(np.float32)
    blend = dest * (1.0 - weight[..., None]) + src * weight[..., None]
    rgb[y0:y1, x0:x1] = np.clip(blend, 0, 255).astype(np.uint8)
    return rgb


def _reencode_with_extras(video_path, output_path, *, overlay, slate, subtitles, encoder) -> dict:
    import numpy as np

    info = probe(video_path)
    width, height = int(info["width"]), int(info["height"])
    fps = float(info.get("fps") or 24.0)
    frames = int(info.get("frame_count") or 0)
    if frames < 1:
        raise ValueError("movie has no frames to composite")
    cues = _parse_srt(subtitles["path"]) if subtitles and subtitles["mode"] == "burn" else []
    sidecar = None
    muxed = False
    if subtitles and subtitles["mode"] == "mux":
        sidecar = os.path.splitext(os.path.abspath(output_path))[0] + ".srt"
        with open(subtitles["path"], encoding="utf-8") as src, open(sidecar, "w", encoding="utf-8") as dst:
            dst.write(src.read())
        muxed = False
    chosen = _choose_encoder(encoder)
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    fmt = "mov" if str(output_path).lower().endswith(".mov") else "mp4"
    with MovieWriter(output_path, width, height, fps, format=fmt) as writer:
        slate_frames = 0
        if slate is not None:
            slate_frames = int(round(float(slate.get("duration") or (1.0 / fps)) * fps))
            card = np.zeros((height, width, 3), dtype=np.uint8)
            card = _composite_overlay(card, {**slate, "type": "slate"}, 0, fps)
            for _ in range(max(1, slate_frames)):
                writer.write_frame(card.tobytes())
        for index in range(frames):
            decoded = read_frame(video_path, index)
            rgb = np.frombuffer(decoded["pixels"], dtype=np.uint8).reshape(height, width, 3).copy()
            if overlay is not None:
                specs = overlay if isinstance(overlay, (list, tuple)) else [overlay]
                for spec in specs:
                    rgb = _composite_overlay(rgb, spec, index, fps)
            if cues:
                t = index / fps
                active = next((cue["text"] for cue in cues if cue["start_s"] <= t <= cue["end_s"]), "")
                if active:
                    _draw_text(rgb, active[:64], 12, height - 28, (255, 255, 255), scale=2)
            writer.write_frame(rgb.tobytes())
    source_info = probe(video_path)
    if source_info.get("has_audio"):
        wav_path = output_path + ".audio.wav"
        remuxed = output_path + ".audio." + fmt
        extract_audio(video_path, wav_path)
        mux_audio(output_path, remuxed, wav_path)
        os.replace(remuxed, output_path)
        try:
            os.unlink(wav_path)
        except OSError:
            pass
    result = probe(output_path)
    return {
        "output_path": os.path.abspath(output_path),
        "probe": result,
        "overlay": overlay,
        "slate": slate,
        "subtitles": None if subtitles is None else {**subtitles, "sidecar": sidecar, "muxed": muxed, "burned": bool(cues)},
        "encoder": chosen,
        "frames": int(result.get("frame_count") or 0),
    }


def edit(
    clips,
    output_path,
    *,
    width=None,
    height=None,
    fps=None,
    format=None,
    crf=None,
    quality=None,
    audio=None,
    overlay=None,
    pip=None,
    slate=None,
    overlays=None,
    subtitles=None,
    encoder=None,
) -> dict:
    """Stitch video and still clips, with optional transitions and a master soundtrack.

    The transition on a clip is the join from the previous clip into this one.
    ``crossfade`` and ``fade_black`` overlap the two clips, so the output is
    shorter than the sum of the clip durations by each overlap.
    """
    if not isinstance(output_path, str) or not output_path.strip():
        raise ValueError("output_path must be a non-empty path")
    _require_ffmpeg("edit")
    output_path = os.path.abspath(output_path.strip())
    chosen = _edit_format(output_path, format)
    if width is not None:
        width = int(_finite(width, "width"))
        if width < 2 or width > 4096 or width % 2:
            raise ValueError("width must be an even integer in [2, 4096]")
    if height is not None:
        height = int(_finite(height, "height"))
        if height < 2 or height > 4096 or height % 2:
            raise ValueError("height must be an even integer in [2, 4096]")
    if fps is not None:
        fps = _finite(fps, "fps")
        if fps <= 0.0 or fps > 240.0:
            raise ValueError("fps must be in (0, 240]")
    normalized = _normalize_clips(clips, fps)
    crf_value = -1.0
    if crf is not None and quality is not None and float(crf) != float(quality):
        raise ValueError("set crf or quality, not both")
    if crf is not None or quality is not None:
        crf_value = _finite(crf if crf is not None else quality, "crf")
        if crf_value < 0.0:
            raise ValueError("crf must be >= 0")
    tracks = _normalize_edit_audio(audio)
    overlay_specs = _normalize_overlay_list(overlays)
    single = pip if pip is not None else overlay
    if single is not None:
        overlay_spec = _normalize_overlay(single)
        if pip is not None and overlay_spec is not None:
            overlay_spec["type"] = "pip"
        if overlay_spec is not None:
            overlay_specs.append(overlay_spec)
    slate_spec = None
    if slate is not None:
        if isinstance(slate, str):
            slate = {"text": slate, "type": "slate"}
        slate_spec = _normalize_overlay({**(slate if isinstance(slate, dict) else {}), "type": "slate"})
    subtitle_spec = _normalize_subtitles(subtitles)
    encoder_choice = _choose_encoder(encoder)
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    extras = bool(overlay_specs) or slate_spec is not None or subtitle_spec is not None
    staged = output_path
    if extras:
        staged = output_path + ".edit_tmp." + chosen
    sequence_dir = None
    edit_clips = []
    try:
        for index, clip in enumerate(normalized):
            item = {key: value for key, value in clip.items() if not key.startswith("_")}
            frames = clip.get("_sequence")
            if frames is not None:
                import tempfile

                if sequence_dir is None:
                    sequence_dir = tempfile.mkdtemp(prefix="blinder_edit_seq_")
                movie_path = os.path.join(sequence_dir, f"clip_{index}.mp4")
                _write_sequence_movie(frames, float(clip["_sequence_fps"]), movie_path)
                item["path"] = movie_path
            edit_clips.append(item)
        result = _blinder_movie.edit(
            edit_clips,
            staged,
            0 if width is None else width,
            0 if height is None else height,
            0.0 if fps is None else fps,
            chosen,
            crf_value,
            tracks,
        )
        if extras:
            composited = _reencode_with_extras(
                staged,
                output_path,
                overlay=overlay_specs or None,
                slate=slate_spec,
                subtitles=subtitle_spec,
                encoder=encoder,
            )
            try:
                os.unlink(staged)
            except OSError:
                pass
            result.update(composited)
            if overlays is None and len(overlay_specs) == 1:
                result["overlay"] = overlay_specs[0]
            elif not overlay_specs:
                result["overlay"] = None
    finally:
        if sequence_dir is not None:
            import shutil

            shutil.rmtree(sequence_dir, ignore_errors=True)
    info = probe(output_path)
    result["probe"] = info
    result["format"] = chosen
    result["has_audio"] = bool(info.get("has_audio"))
    result["audio_codec"] = info.get("audio_codec")
    result["audio_sample_rate"] = info.get("audio_sample_rate")
    result["audio_channels"] = info.get("audio_channels")
    result["audio_duration"] = info.get("audio_duration")
    result["encoder"] = encoder_choice
    return result


def read_frame(filepath, frame_index: int = 0) -> dict:
    """Decode one movie frame to top-down packed RGB."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty path")
    if isinstance(frame_index, bool) or not isinstance(frame_index, int) or frame_index < 0:
        raise ValueError("frame_index must be an integer >= 0")
    _require_ffmpeg("read_frame")
    return _blinder_movie.read_rgb(os.path.abspath(filepath), frame_index)


def _wav_audio_format(path: str) -> tuple[int, int] | None:
    """Read sample rate and channel count from a PCM WAV header."""
    import wave

    try:
        with wave.open(path, "rb") as handle:
            rate = int(handle.getframerate())
            channels = int(handle.getnchannels())
    except (wave.Error, EOFError, OSError):
        return None
    if rate <= 0 or channels <= 0:
        return None
    return rate, channels


def _source_audio_format(path: str) -> tuple[int, int]:
    """Return the source sample rate and channel count.

    Movie probe reads container streams. PCM WAV files are not movies, so
    those headers are read directly. Mix and mux still write 48 kHz stereo.
    """
    wav_format = _wav_audio_format(path)
    if wav_format is not None:
        return wav_format
    info = probe(path)
    rate = int(info.get("audio_sample_rate") or 0)
    channels = int(info.get("audio_channels") or 0)
    if rate > 0 and channels > 0:
        return rate, channels
    raise RuntimeError(f"could not read audio format from {path}")


def extract_audio(source_path, wav_path) -> dict:
    """Decode audio from a video or audio file to 48 kHz stereo PCM 16-bit WAV."""
    if not isinstance(source_path, str) or not source_path.strip():
        raise ValueError("source_path must be a non-empty path")
    if not isinstance(wav_path, str) or not wav_path.strip():
        raise ValueError("wav_path must be a non-empty path")
    _require_ffmpeg("extract_audio")
    source_path = os.path.abspath(source_path)
    wav_path = os.path.abspath(wav_path)
    if not os.path.isfile(source_path):
        raise ValueError(f"audio source not found: {source_path}")
    parent = os.path.dirname(wav_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    sample_rate, channels = _source_audio_format(source_path)
    _blinder_movie.extract_audio(source_path, wav_path)
    return {
        "source_path": source_path,
        "wav_path": wav_path,
        "sample_rate": sample_rate,
        "channels": channels,
    }

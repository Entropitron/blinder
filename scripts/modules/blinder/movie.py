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
    "normalize_audio_tracks",
    "probe",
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
    "transition",
    "transition_duration",
    "mute_audio",
    "audio_volume",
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


def _normalize_clips(clips) -> list[dict]:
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
        if not os.path.isfile(path):
            raise ValueError(f"clip file not found: {path}")
        clip = {"path": path}
        trim_start = _finite(item.get("trim_start", 0.0), "trim_start")
        if trim_start < 0.0:
            raise ValueError("trim_start must be >= 0")
        clip["trim_start"] = trim_start
        still = _still_path(path)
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
    normalized = _normalize_clips(clips)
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
    crf_value = -1.0
    if crf is not None and quality is not None and float(crf) != float(quality):
        raise ValueError("set crf or quality, not both")
    if crf is not None or quality is not None:
        crf_value = _finite(crf if crf is not None else quality, "crf")
        if crf_value < 0.0:
            raise ValueError("crf must be >= 0")
    tracks = _normalize_edit_audio(audio)
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    result = _blinder_movie.edit(
        normalized,
        output_path,
        0 if width is None else width,
        0 if height is None else height,
        0.0 if fps is None else fps,
        chosen,
        crf_value,
        tracks,
    )
    info = probe(output_path)
    result["probe"] = info
    result["format"] = chosen
    result["has_audio"] = bool(info.get("has_audio"))
    result["audio_codec"] = info.get("audio_codec")
    result["audio_sample_rate"] = info.get("audio_sample_rate")
    result["audio_channels"] = info.get("audio_channels")
    result["audio_duration"] = info.get("audio_duration")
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

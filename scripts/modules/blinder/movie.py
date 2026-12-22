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
    "extract_audio",
    "ffmpeg_available",
    "mux_audio",
    "normalize_audio_tracks",
    "probe",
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
    _blinder_movie.extract_audio(source_path, wav_path)
    return {"source_path": source_path, "wav_path": wav_path, "sample_rate": 48000, "channels": 2}

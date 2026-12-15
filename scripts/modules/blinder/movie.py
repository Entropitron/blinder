# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Write and probe movies without the sequencer.

MP4 and MOV frames go through Blinder's linked FFmpeg writer (faststart,
BT.709 unless another colorspace is passed). ``apng`` and builds without
FFmpeg write an animated PNG instead.
"""

from __future__ import annotations

__all__ = ("MovieWriter", "ffmpeg_available", "probe")

import _blinder_movie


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
    """Return duration, frame count, size, codec, and color tags for ``filepath``."""
    info = _blinder_movie.probe(str(filepath))
    if not info.get("ok"):
        message = info.get("error") or f"failed to probe {filepath}"
        raise RuntimeError(message)
    return info

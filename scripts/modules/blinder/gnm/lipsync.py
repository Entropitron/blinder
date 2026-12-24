# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake OpenXR lip-sync and idle motion onto a GNM or retargeted face.

Audio is read as PCM WAV. Envelope and spectral-band energy drive jaw and lip
curves. A timed phoneme, viseme, or text transcript can drive the same curves
without audio. A curves.json file from the Audio2Face provider can bake those
frames directly. Blinks, saccades, and small head nods are added on top
unless the supplied curves already contain those keys.
"""

from __future__ import annotations

import json
import os
import tempfile
import wave

import numpy as np

_VISEMES = {
    "sil": {},
    "aa": {"jaw_drop": 0.75, "lower_lip_depressor_l": 0.35, "lower_lip_depressor_r": 0.35},
    "e": {"jaw_drop": 0.35, "lip_stretcher_l": 0.45, "lip_stretcher_r": 0.45},
    "i": {"jaw_drop": 0.2, "lip_stretcher_l": 0.7, "lip_stretcher_r": 0.7},
    "o": {"jaw_drop": 0.45, "lip_funneler_lt": 0.55, "lip_funneler_rt": 0.55, "lip_pucker_l": 0.3, "lip_pucker_r": 0.3},
    "u": {"jaw_drop": 0.25, "lip_pucker_l": 0.75, "lip_pucker_r": 0.75, "lip_funneler_lb": 0.4, "lip_funneler_rb": 0.4},
    "fv": {"jaw_drop": 0.12, "upper_lip_raiser_l": 0.2, "upper_lip_raiser_r": 0.2, "lower_lip_depressor_l": 0.25},
    "mbp": {"jaw_drop": 0.0, "lip_pressor_l": 0.7, "lip_pressor_r": 0.7, "lips_toward": 0.4},
    "l": {"jaw_drop": 0.3, "tongue_up": 0.45},
    "wq": {"jaw_drop": 0.2, "lip_pucker_l": 0.5, "lip_pucker_r": 0.5},
}

_PHONEME = {
    "aa": "aa", "ae": "aa", "ah": "aa", "ao": "o", "aw": "o", "ay": "aa",
    "eh": "e", "er": "e", "ey": "e", "ih": "i", "iy": "i",
    "ow": "o", "oy": "o", "uh": "u", "uw": "u",
    "b": "mbp", "p": "mbp", "m": "mbp",
    "f": "fv", "v": "fv",
    "l": "l", "w": "wq",
    "sil": "sil", "sp": "sil", "pau": "sil",
}

_TEXT = {
    "a": "aa", "e": "e", "i": "i", "o": "o", "u": "u",
    "b": "mbp", "p": "mbp", "m": "mbp",
    "f": "fv", "v": "fv", "w": "wq", "l": "l",
}


_BLINK_KEYS = ("eyes_closed_l", "eyes_closed_r")
_SACCADE_KEYS = (
    "eyes_look_left_l",
    "eyes_look_right_l",
    "eyes_look_up_l",
    "eyes_look_down_l",
    "eyes_look_left_r",
    "eyes_look_right_r",
    "eyes_look_up_r",
    "eyes_look_down_r",
)


def lipsync(
    name: str,
    audio: str | None = None,
    transcript: list | str | None = None,
    fps: float = 24.0,
    blink: bool = True,
    saccades: bool = True,
    nods: bool = True,
    start_frame: int = 1,
    curves: str | None = None,
) -> dict:
    """Bake lip-sync and idle curves onto ``name``."""
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("name must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"face mesh {name!r} was not found")
    rate = float(fps)
    if not np.isfinite(rate) or rate <= 0.0:
        raise ValueError("fps must be a positive number")
    extracted = None
    loaded = None
    if curves:
        loaded, file_fps = curves_from_file(curves)
        if file_fps is not None:
            rate = float(file_fps)
            if not np.isfinite(rate) or rate <= 0.0:
                raise ValueError("fps must be a positive number")
    elif audio:
        audio_path, extracted = _audio_as_wav(audio)
        try:
            loaded = curves_from_wav(audio_path, rate)
        finally:
            if extracted:
                try:
                    os.remove(extracted)
                except OSError:
                    pass
    elif transcript is not None:
        loaded = curves_from_transcript(transcript, rate)
    else:
        raise ValueError("pass audio, transcript, or curves")
    blink, saccades, nods = _idle_flags(loaded, blink=blink, saccades=saccades, nods=nods)
    loaded = add_idle(loaded, rate, blink=blink, saccades=saccades, nods=nods)
    frames = bake(obj, loaded, rate, int(start_frame))
    return {
        "ok": True,
        "name": obj.name,
        "frames": frames,
        "fps": rate,
        "shapes": sorted({key for curve in loaded for key in curve["shapes"]}),
        "jaw": bool(curve_has_jaw(obj)),
    }


def _audio_as_wav(path: str) -> tuple[str, str | None]:
    """Return a PCM WAV path, extracting one when the source is not WAV."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("audio must be a non-empty path")
    if path.lower().endswith(".wav"):
        return path, None
    from blinder.movie import extract_audio, ffmpeg_available

    if not ffmpeg_available():
        raise ValueError("non-WAV audio needs FFmpeg, which this build does not include")
    handle = tempfile.NamedTemporaryFile(prefix="blinder_lipsync_", suffix=".wav", delete=False)
    handle.close()
    try:
        extract_audio(path, handle.name)
    except Exception:
        try:
            os.remove(handle.name)
        except OSError:
            pass
        raise
    return handle.name, handle.name


def curves_from_wav(path: str, fps: float) -> list[dict]:
    """Turn PCM WAV energy into per-frame OpenXR weights."""
    samples, sample_rate = read_wav(path)
    if samples.size == 0:
        raise ValueError("audio file is empty")
    hop = max(1, int(round(sample_rate / fps)))
    window = max(hop, int(round(0.04 * sample_rate)))
    curves = []
    peak = float(np.max(np.abs(samples))) or 1.0
    for start in range(0, samples.size, hop):
        chunk = samples[start : start + window]
        if chunk.size < 8:
            chunk = np.pad(chunk, (0, 8 - chunk.size))
        envelope = float(np.sqrt(np.mean(chunk * chunk))) / peak
        spectrum = np.abs(np.fft.rfft(chunk * np.hanning(chunk.size)))
        freqs = np.fft.rfftfreq(chunk.size, 1.0 / sample_rate)
        low = _band(spectrum, freqs, 80.0, 500.0)
        mid = _band(spectrum, freqs, 500.0, 2000.0)
        high = _band(spectrum, freqs, 2000.0, 6000.0)
        total = low + mid + high + 1e-8
        shapes = {}
        if envelope > 0.04:
            shapes["jaw_drop"] = float(np.clip(envelope * (0.35 + 0.65 * low / total), 0.0, 1.0))
            shapes["lower_lip_depressor_l"] = float(np.clip(0.4 * envelope, 0.0, 1.0))
            shapes["lower_lip_depressor_r"] = shapes["lower_lip_depressor_l"]
            if mid / total > 0.4:
                shapes["lip_funneler_lt"] = float(np.clip(mid / total, 0.0, 1.0))
                shapes["lip_funneler_rt"] = shapes["lip_funneler_lt"]
            if high / total > 0.35:
                shapes["lip_tightener_l"] = float(np.clip(high / total, 0.0, 1.0))
                shapes["lip_tightener_r"] = shapes["lip_tightener_l"]
                shapes["jaw_drop"] *= 0.45
        curves.append({"shapes": shapes, "nod": 0.0})
    return curves


def curves_from_file(path: str) -> tuple[list[dict], float | None]:
    """Load Audio2Face-style curves.json. Does not import blinder."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("curves must be a non-empty path")
    source = path
    try:
        with open(source, encoding="utf-8") as handle:
            document = json.load(handle)
    except OSError as exc:
        raise ValueError(f"curves file {path!r} could not be read") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"curves file {path!r} is not JSON") from exc
    if not isinstance(document, dict) or not isinstance(document.get("frames"), list):
        raise ValueError("curves JSON needs a frames list")
    frames = document["frames"]
    if not frames:
        raise ValueError("curves JSON frames list is empty")
    curves = []
    for index, frame in enumerate(frames):
        if not isinstance(frame, dict):
            raise ValueError(f"curves frame {index} must be an object")
        raw_shapes = frame.get("shapes") or {}
        if not isinstance(raw_shapes, dict):
            raise ValueError(f"curves frame {index} shapes must be an object")
        shapes = {}
        for key, value in raw_shapes.items():
            if not isinstance(key, str) or not key:
                raise ValueError(f"curves frame {index} has an invalid shape name")
            try:
                weight = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"curves frame {index} shape {key!r} must be a number") from exc
            if not np.isfinite(weight):
                raise ValueError(f"curves frame {index} shape {key!r} must be finite")
            shapes[key] = weight
        nod = frame.get("nod", 0.0)
        try:
            nod_value = float(nod)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"curves frame {index} nod must be a number") from exc
        curves.append({"shapes": shapes, "nod": nod_value, "_has_nod": "nod" in frame})
    file_fps = document.get("fps")
    rate = None
    if file_fps is not None:
        try:
            rate = float(file_fps)
        except (TypeError, ValueError) as exc:
            raise ValueError("curves JSON fps must be a number") from exc
    return curves, rate


def _curve_has_keys(curves: list[dict], keys: tuple[str, ...]) -> bool:
    return any(any(key in curve.get("shapes", {}) for key in keys) for curve in curves)


def _idle_flags(curves: list[dict], *, blink: bool, saccades: bool, nods: bool) -> tuple[bool, bool, bool]:
    if blink and _curve_has_keys(curves, _BLINK_KEYS):
        blink = False
    if saccades and _curve_has_keys(curves, _SACCADE_KEYS):
        saccades = False
    # File curves keep the nod they already store. WAV/transcript curves
    # always include nod 0.0 from this module, so only skip when the
    # loader marked the key as present on the source frame.
    if nods and any(curve.get("_has_nod") for curve in curves):
        nods = False
    cleaned = []
    for curve in curves:
        item = {"shapes": dict(curve["shapes"]), "nod": float(curve.get("nod", 0.0))}
        cleaned.append(item)
    curves[:] = cleaned
    return blink, saccades, nods


def curves_from_transcript(transcript: list | str, fps: float) -> list[dict]:
    """Turn a phoneme list, viseme list, or text string into frame curves."""
    events = _events(transcript)
    if not events:
        raise ValueError("transcript is empty")
    duration = max(event["end"] for event in events)
    count = max(1, int(np.ceil(duration * fps)))
    curves = []
    for frame in range(count):
        time = (frame + 0.5) / fps
        viseme = "sil"
        for event in events:
            if event["start"] <= time < event["end"]:
                viseme = event["viseme"]
                break
        curves.append({"shapes": dict(_VISEMES.get(viseme, {})), "nod": 0.0})
    return curves


def add_idle(curves: list[dict], fps: float, *, blink: bool, saccades: bool, nods: bool) -> list[dict]:
    """Add blink pulses, eye saccades, and small head nods."""
    out = []
    for index, curve in enumerate(curves):
        shapes = dict(curve["shapes"])
        time = index / fps
        if blink:
            phase = time % 3.2
            if phase < 0.12:
                weight = float(np.sin(np.pi * phase / 0.12))
                shapes["eyes_closed_l"] = weight
                shapes["eyes_closed_r"] = weight
        if saccades:
            step = int(time / 0.7)
            look = ("eyes_look_left_l", "eyes_look_right_l", "eyes_look_up_l", "eyes_look_down_l")[step % 4]
            shapes[look] = 0.25
            shapes[look[:-1] + "r"] = 0.25
        nod = float(curve.get("nod", 0.0))
        if nods:
            nod = 0.035 * float(np.sin(2.0 * np.pi * time / 2.4))
        out.append({"shapes": shapes, "nod": nod})
    return out


def bake(obj, curves: list[dict], fps: float, start_frame: int) -> int:
    """Write shape-key and bone keyframes for the generated curves."""
    import blinder

    scene = blinder.context.scene
    scene.render.fps = max(1, int(round(fps)))
    scene.frame_start = start_frame
    scene.frame_end = start_frame + len(curves) - 1
    keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys is not None else None
    arm = _armature(obj)
    jaw_angle = _jaw_angle(obj)
    for offset, curve in enumerate(curves):
        frame = start_frame + offset
        scene.frame_set(frame)
        if keys is not None:
            for block in keys:
                if block.name == "Basis":
                    continue
                block.value = float(curve["shapes"].get(block.name, 0.0))
                block.keyframe_insert(data_path="value", frame=frame)
        if arm is not None:
            jaw = arm.pose.bones.get("jaw")
            if jaw is not None:
                jaw.rotation_mode = "XYZ"
                jaw.rotation_euler = (jaw_angle * float(curve["shapes"].get("jaw_drop", 0.0)), 0.0, 0.0)
                jaw.keyframe_insert(data_path="rotation_euler", frame=frame)
            head = arm.pose.bones.get("head")
            if head is not None:
                head.rotation_mode = "XYZ"
                head.rotation_euler = (float(curve["nod"]), 0.0, 0.0)
                head.keyframe_insert(data_path="rotation_euler", frame=frame)
    scene.frame_set(start_frame)
    return len(curves)


def read_wav(path: str) -> tuple[np.ndarray, int]:
    """Read a PCM WAV as mono float samples in [-1, 1]."""
    with wave.open(path, "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        data = (data - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"unsupported WAV sample width {width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, int(rate)


def curve_has_jaw(obj) -> bool:
    arm = _armature(obj)
    return arm is not None and "jaw" in arm.pose.bones


def _band(spectrum, freqs, low, high) -> float:
    mask = (freqs >= low) & (freqs < high)
    if not np.any(mask):
        return 0.0
    return float(np.mean(spectrum[mask]))


def _events(transcript: list | str) -> list[dict]:
    if isinstance(transcript, str):
        events = []
        time = 0.0
        for char in transcript.lower():
            if char.isspace():
                events.append({"start": time, "end": time + 0.08, "viseme": "sil"})
                time += 0.08
                continue
            viseme = _TEXT.get(char, "e")
            events.append({"start": time, "end": time + 0.09, "viseme": viseme})
            time += 0.09
        return events
    if not isinstance(transcript, list):
        raise ValueError("transcript must be a string or a list of timed events")
    events = []
    for item in transcript:
        if not isinstance(item, dict):
            raise ValueError("transcript events must be objects")
        start = float(item.get("start", item.get("time", 0.0)))
        end = float(item.get("end", start + float(item.get("duration", 0.1))))
        label = str(item.get("viseme") or item.get("phoneme") or item.get("text") or "sil").lower()
        viseme = label if label in _VISEMES else _PHONEME.get(label, _TEXT.get(label[:1], "e"))
        events.append({"start": start, "end": end, "viseme": viseme})
    return events


def _armature(obj):
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            return modifier.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def _jaw_angle(obj) -> float:
    raw = obj.get("blinder_gnm_retarget")
    if isinstance(raw, str):
        state = json.loads(raw)
        jaw = state.get("jaw") if isinstance(state.get("jaw"), dict) else {}
        angles = jaw.get("angles") if isinstance(jaw.get("angles"), dict) else {}
        drop = angles.get("jaw_drop") if isinstance(angles.get("jaw_drop"), dict) else {}
        if "angle" in drop:
            return float(drop["angle"])
        return float(np.deg2rad(state.get("jaw_max_angle_deg", 25.0)))
    return float(np.deg2rad(25.0))

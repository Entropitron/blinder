# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate motion from text and retarget it onto an autorig.

The provider returns BVH or joint JSON. The clip is retargeted with foot
locking, then scored with ``motion_qa``.
"""

from __future__ import annotations

import math
import tempfile
from pathlib import Path


def generate(
    target: str,
    prompt: str,
    *,
    provider: str = "mock",
    frames: int = 24,
    fps: float = 24.0,
    seed: int = 0,
    endpoint: str | None = None,
    foot_lock: bool = True,
) -> dict:
    """Generate a clip, retarget it onto ``target``, and return the QA report."""
    from .motion_qa import inspect_motion
    from .providers import motion_provider
    from .retarget import retarget

    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a nonempty string")
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 2:
        raise ValueError("frames must be an integer >= 2")
    fps = float(fps)
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError("fps must be a positive number")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    backend = motion_provider(provider)
    clip = backend.generate(prompt, frames=frames, fps=fps, seed=seed, endpoint=endpoint)
    bvh = _as_bvh(clip, fps)
    with tempfile.TemporaryDirectory(prefix="blinder_motion_gen_") as tmp:
        path = Path(tmp) / "generated.bvh"
        path.write_text(bvh, encoding="utf-8")
        baked = retarget(target, filepath=str(path), foot_lock=foot_lock, fps=fps)
    qa = inspect_motion(armature=target, frames={"start": baked["frames"][0], "end": baked["frames"][1]})
    return {
        "ok": True,
        "target": target,
        "prompt": prompt,
        "provider": clip.get("provider", provider),
        "frames": baked["frames"],
        "fps": fps,
        "mapping": baked["mapping"],
        "foot_lock": baked["foot_lock"],
        "foot_skate_m": baked["foot_skate_m"],
        "qa_ok": bool(qa.get("ok", True)),
        "qa_findings": len(qa.get("findings") or []),
    }


def _as_bvh(clip: dict, fps: float) -> str:
    if not isinstance(clip, dict):
        raise ValueError("motion provider must return an object")
    if clip.get("format") == "bvh" and isinstance(clip.get("bvh"), str) and clip["bvh"].lstrip().startswith("HIERARCHY"):
        return clip["bvh"]
    if clip.get("format") == "json" and isinstance(clip.get("joints"), list):
        return _json_to_bvh(clip["joints"], float(clip.get("fps", fps)))
    raise ValueError("motion provider must return BVH text or joint JSON")


def _json_to_bvh(joints: list, fps: float) -> str:
    if not joints:
        raise ValueError("joint JSON is empty")
    by_name = {}
    for joint in joints:
        if not isinstance(joint, dict) or not isinstance(joint.get("name"), str):
            raise ValueError("each joint needs a name")
        by_name[joint["name"]] = joint
    roots = [joint for joint in joints if not joint.get("parent")]
    if len(roots) != 1:
        raise ValueError("joint JSON needs one root")
    children = {name: [] for name in by_name}
    for joint in joints:
        parent = joint.get("parent")
        if parent:
            if parent not in children:
                raise ValueError(f"joint parent {parent!r} is missing")
            children[parent].append(joint["name"])
    frame_count = len(roots[0].get("rotations") or [])
    if frame_count < 2:
        raise ValueError("joint JSON needs at least two rotation frames")

    lines = ["HIERARCHY"]

    def emit(name: str, indent: int, root: bool) -> None:
        joint = by_name[name]
        pad = "  " * indent
        lines.append(f"{pad}{'ROOT' if root else 'JOINT'} {name}")
        lines.append(pad + "{")
        offset = joint.get("offset") or [0.0, 0.1, 0.0]
        lines.append(f"{pad}  OFFSET {float(offset[0])} {float(offset[1])} {float(offset[2])}")
        if root:
            lines.append(f"{pad}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
        else:
            lines.append(f"{pad}  CHANNELS 3 Zrotation Xrotation Yrotation")
        kids = children[name]
        if not kids:
            lines.append(f"{pad}  End Site")
            lines.append(f"{pad}  {{")
            lines.append(f"{pad}    OFFSET 0.0 0.05 0.0")
            lines.append(f"{pad}  }}")
        for child in kids:
            emit(child, indent + 1, False)
        lines.append(pad + "}")

    emit(roots[0]["name"], 0, True)
    lines.append("MOTION")
    lines.append(f"Frames: {frame_count}")
    lines.append(f"Frame Time: {1.0 / fps:.7f}")
    order = []

    def walk(name: str) -> None:
        order.append(name)
        for child in children[name]:
            walk(child)

    walk(roots[0]["name"])
    for frame in range(frame_count):
        values = []
        for name in order:
            joint = by_name[name]
            rotations = joint.get("rotations") or []
            if frame >= len(rotations):
                raise ValueError(f"joint {name!r} is missing rotation frame {frame}")
            rot = rotations[frame]
            if name == roots[0]["name"]:
                positions = joint.get("positions") or [[0.0, 0.9, 0.0]] * frame_count
                pos = positions[frame]
                values.extend([float(pos[0]), float(pos[1]), float(pos[2])])
            values.extend([float(rot[2]), float(rot[0]), float(rot[1])])
        lines.append(" ".join(f"{value:.5f}" for value in values))
    lines.append("")
    return "\n".join(lines)

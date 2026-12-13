# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Edit named UsdSkel animation components in a stronger, non-flattened layer."""

from bisect import bisect_left
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from . import stage_edits, usd_package
from .worker import check_request_timeout


def _order(anim, joint):
    order = anim.GetJointsAttr() if joint else anim.GetBlendShapesAttr()
    names = list(order.Get() or [])
    if order.GetNumTimeSamples() or len(set(names)) != len(names):
        raise ValueError(f"Expected unique static tokens in {order.GetPath()}")
    return names


def sample_motion(filepath, animation_path, time_codes, *, joints=None, blend_shapes=None):
    """Seek animation arrays by local channel name, not skeleton or mesh order."""
    from pxr import UsdSkel

    stage = stage_edits._open_stage(stage_edits._existing_stage_path(filepath))
    anim = UsdSkel.Animation.Get(stage, stage_edits._canonical_prim(animation_path, "animation_path"))
    if not anim or stage.GetCompositionErrors():
        raise ValueError(f"Expected a fully composed SkelAnimation at {animation_path}")
    if not np.isfinite(time_codes).all():
        raise ValueError("Expected finite time codes")
    all_joints = _order(anim, True)
    all_shapes = _order(anim, False)
    if joints is None and blend_shapes is None:
        joints, blend_shapes = all_joints, all_shapes
    joints, blend_shapes = joints or [], blend_shapes or []
    pairs = (len(joints) + len(blend_shapes)) * len(time_codes)
    if not 1 <= pairs <= 16384:
        raise ValueError("Select 1 to 16384 channel-time pairs")

    def select(names, requested):
        indices = {name: i for i, name in enumerate(names)}
        if len(set(requested)) != len(requested) or not set(requested) <= indices.keys():
            raise ValueError("Expected distinct names present on the selected animation")
        return [indices[name] for name in requested]

    joint_indices = select(all_joints, joints)
    shape_indices = select(all_shapes, blend_shapes)
    attrs = []
    if joints:
        attrs.extend([(anim.GetTranslationsAttr(), "translation", joint_indices, len(all_joints)),
                      (anim.GetRotationsAttr(), "rotation_xyzw", joint_indices, len(all_joints)),
                      (anim.GetScalesAttr(), "scale", joint_indices, len(all_joints))])
    if blend_shapes:
        attrs.append((anim.GetBlendShapeWeightsAttr(), "weight", shape_indices, len(all_shapes)))
    rows = []
    for time in time_codes:
        check_request_timeout()
        row = {"time": time}
        for attr, field, selection, count in attrs:
            data = attr.Get(time)
            if data is None or len(data) != count:
                raise ValueError(f"Missing, blocked or malformed {attr.GetPath()} at {time}")
            if field == "rotation_xyzw":
                values = [[*data[i].GetImaginary(), data[i].GetReal()] for i in selection]
            elif field == "weight":
                values = [data[i] for i in selection]
            else:
                values = [list(data[i]) for i in selection]
            if not np.isfinite(values).all():
                raise ValueError(f"Nonfinite {attr.GetPath()} at {time}")
            row[field] = values
        rows.append(row)
    return {"animation_path": animation_path, "joints": joints, "blend_shapes": blend_shapes,
            "time_codes_per_second": stage.GetTimeCodesPerSecond(), "samples": rows}


def _value(field, value):
    from pxr import Gf

    if not np.isfinite(value).all():
        raise ValueError(f"Nonfinite {field}")
    if field == "rotation_xyzw":
        if abs(math.hypot(*value) - 1) > 1e-5:
            raise ValueError("Expected a unit XYZW quaternion")
        x, y, z, w = value
        return Gf.Quatf(w, x, y, z).GetNormalized()
    if field == "scale":
        if max(map(abs, value)) > 65504:
            raise ValueError("Scale exceeds USD half precision")
        return Gf.Vec3h(*value)
    if np.max(np.abs(value)) > np.finfo(np.float32).max:
        raise ValueError(f"{field} exceeds USD float precision")
    return Gf.Vec3f(*value) if field == "translation" else float(value)


def _new_takes(stage, takes, edits, time_range):
    """Bind alternate actions to existing rigs without changing their original actions."""
    from pxr import Gf, Usd, UsdSkel, Vt

    edited = {edit["animation_path"] for edit in edits}
    if time_range is not None:
        if not takes or not np.isfinite(time_range).all() or time_range[0] >= time_range[1]:
            raise ValueError("Set an increasing time_range only when creating takes")
        stage.SetStartTimeCode(time_range[0])
        stage.SetEndTimeCode(time_range[1])
    if takes and not stage.HasAuthoredTimeCodeRange():
        raise ValueError("Provide a time_range for a stage without a playback range")
    bindings = {}
    for spec in takes:
        check_request_timeout()
        target = stage_edits._canonical_prim(spec["skeleton_path"], "skeleton_path")
        path = stage_edits._canonical_prim(spec["animation_path"], "animation_path")
        skeleton = UsdSkel.Skeleton.Get(stage, target)
        if not skeleton or skeleton.GetPrim().IsInstanceProxy() or target in bindings:
            raise ValueError(f"Expected one new take per editable skeleton: {target}")
        if path not in edited or stage.GetPrimAtPath(path) or path.rsplit("/", 1)[0] != target:
            raise ValueError(f"Expected a new keyed action directly under {target}: {path}")
        root = UsdSkel.Root.Find(skeleton.GetPrim())
        cache = UsdSkel.Cache()
        if not root or not cache.Populate(root, Usd.PrimDefaultPredicate):
            raise ValueError(f"Expected a SkelRoot for {target}")
        names = skeleton.GetJointsAttr().Get()
        rest = skeleton.GetRestTransformsAttr().Get()
        if not names or not rest or len(rest) != len(names) or not np.isfinite(rest).all():
            raise ValueError(f"Missing or invalid rest transforms on {target}")
        translations, rotations, scales = UsdSkel.DecomposeTransforms(rest)
        rebuilt = UsdSkel.MakeTransforms(translations, rotations, scales)
        if len(rebuilt) != len(rest) or not all(Gf.IsClose(a, b, 1e-5) for a, b in zip(rest, rebuilt)):
            raise ValueError(f"Rest transforms cannot be represented by UsdSkel TRS on {target}")
        targets = cache.ComputeSkelBinding(root, skeleton, Usd.PrimDefaultPredicate).GetSkinningTargets()
        shapes = sorted({token for mesh in targets for token in mesh.GetBlendShapeOrder() or ()})
        action = UsdSkel.Animation.Define(stage, path)
        action.CreateJointsAttr(names)
        action.CreateTranslationsAttr(translations)
        action.CreateRotationsAttr(rotations)
        action.CreateScalesAttr(scales)
        if shapes:
            action.CreateBlendShapesAttr(shapes)
            action.CreateBlendShapeWeightsAttr(Vt.FloatArray(len(shapes), 0))
        link = UsdSkel.BindingAPI.Apply(skeleton.GetPrim()).CreateAnimationSourceRel()
        if not link.SetTargets([action.GetPath()]) or link.GetForwardedTargets() != [action.GetPath()]:
            raise ValueError(f"Unable to bind {path} to {target}")
        bindings[target] = path
    return bindings


def _group(stage, edits):
    from pxr import UsdSkel

    groups = {}
    fields = {"translation": "translations", "rotation_xyzw": "rotations",
              "scale": "scales", "weight": "blendShapeWeights"}
    for edit in edits:
        path = stage_edits._canonical_prim(edit["animation_path"], "animation_path")
        anim = UsdSkel.Animation.Get(stage, path)
        if not anim or anim.GetPrim().IsInstanceProxy():
            raise ValueError(f"Expected an editable SkelAnimation at {path}")
        time = edit["time"]
        if not math.isfinite(time) or (stage.HasAuthoredTimeCodeRange()
                                      and not stage.GetStartTimeCode() <= time <= stage.GetEndTimeCode()):
            raise ValueError(f"Time {time} outside the stage playback range")
        joint = "joint" in edit
        has_trs = bool({"translation", "rotation_xyzw", "scale"}.intersection(edit))
        if joint:
            valid = has_trs and "weight" not in edit and "blend_shape" not in edit
        else:
            valid = not has_trs and "weight" in edit and "blend_shape" in edit
        if not valid:
            raise ValueError("Supply a joint with local TRS fields or a blend_shape with weight")
        name = edit["joint"] if joint else edit["blend_shape"]
        for field, attr_name in fields.items():
            if field not in edit:
                continue
            attr = anim.GetPrim().GetAttribute(attr_name)
            if attr not in groups:
                names = _order(anim, joint)
                groups[attr] = ({token: i for i, token in enumerate(names)}, {})
            indices, channels = groups[attr]
            if name not in indices:
                raise ValueError(f"Unknown channel {name} in {attr.GetPath()}")
            keys = channels.setdefault(indices[name], {})
            if time in keys:
                raise ValueError(f"Duplicate edit at {time} for {name} in {attr.GetPath()}")
            keys[time] = _value(field, edit[field])
    return groups


def _interpolate(knots, values, time):
    from pxr import Gf

    i = bisect_left(knots, time)
    if i == 0 or i == len(knots) or knots[i] == time:
        return values[knots[min(i, len(knots) - 1)]]
    left, right = knots[i - 1:i + 1]
    f = (time - left) / (right - left)
    a, b = values[left], values[right]
    if isinstance(a, Gf.Quatf):
        return Gf.Slerp(f, a, b)
    if isinstance(a, Gf.Vec3h):
        return Gf.Vec3h(*(x + (y - x) * f for x, y in zip(a, b)))
    return a * (1 - f) + b * f


def _patch(stage, attr, indices, channels, remaining):
    # A single strong key hides *all* weaker samples for an array, including
    # other joints. Read the whole composed property before the first write.
    if attr.HasSpline() or attr.GetNumTimeSamples() > 65536:
        raise ValueError(f"Expected a sampled array with at most 65536 keys: {attr.GetPath()}")
    original = attr.GetTimeSamples()
    base = original
    if not base and stage.HasAuthoredTimeCodeRange():
        base = sorted({stage.GetStartTimeCode(), stage.GetEndTimeCode()})
    times = sorted(set(base).union(*channels.values()))
    cost = len(times) * len(indices)
    if cost > remaining:
        raise ValueError("Split the take: at most one million array elements across edited samples")
    rows = {}
    for i, time in enumerate(times):
        if i % 128 == 0:
            check_request_timeout()
        row = attr.Get(time)
        if row is None or len(row) != len(indices) or not np.isfinite(row).all():
            raise ValueError(f"Missing, blocked or malformed {attr.GetPath()} at {time}")
        rows[time] = row
    for index, changes in channels.items():
        # Keys inserted for one joint must not pin another edited joint to
        # the unmodified curve. Evaluate each track on its own knot grid.
        values = {t: rows[t][index] for t in base}
        values.update(changes)
        knots = sorted(values)
        for time in times:
            rows[time][index] = _interpolate(knots, values, time)
    for i, (time, row) in enumerate(rows.items()):
        if i % 128 == 0:
            check_request_timeout()
        if not np.isfinite(row).all() or not attr.Set(row, time):
            raise ValueError(f"Could not author {attr.GetPath()} at {time}")
    return cost, {"path": str(attr.GetPath()), "source_samples": len(original), "written_samples": len(times),
                  "channels": [name for name, index in indices.items() if index in channels],
                  "edited_keys": sum(map(len, channels.values()))}


def _revision(filepath, output_layer, author):
    """Publish a stronger rig layer only once all its opinions compose."""
    src = stage_edits._existing_stage_path(filepath)
    dst = Path(stage_edits._prepare_output(output_layer, create_dirs=True))
    if dst.exists():
        raise FileExistsError(f"USD layer already exists: {dst}")
    # OpenUSD can interpolate across a missing value clip without raising
    # a composition error. Never promote that approximation into authored keys.
    usd_package._dependencies(src)
    fd, tmp = tempfile.mkstemp(dir=dst.parent, suffix=dst.suffix)
    os.close(fd)
    os.unlink(tmp)
    try:
        stage, layer, _ = stage_edits._open_edit_stage(src, tmp, create_dirs=False, relative_paths=True)
        if stage.GetCompositionErrors():
            raise ValueError("Resolve composition errors before editing motion")
        report = author(stage)
        if not layer.Save() or stage.GetCompositionErrors():
            raise ValueError("Failed to compose the new rig layer")
        digest = stage_edits._file_sha256(tmp)
        check_request_timeout()
        os.link(tmp, dst)
        return {**report, "filepath": str(dst), "sha256": digest, "flattened": False,
                "time_codes_per_second": stage.GetTimeCodesPerSecond(),
                "limitations": ("Only listed SkelRoot bounds updated, at sampled poses only. Recheck runtime metadata."
                                if report.get("bounds") else
                                "Recheck baked extents and runtime metadata separately after changing motion.")}
    finally:
        Path(tmp).unlink(missing_ok=True)


def edit_motion(filepath, output_layer, edits, *, new_takes=(), time_range=None, bounds=None):
    """Keep weaker layers intact; publish only once the entire take composes."""
    from . import usd_rig_bounds

    def author(stage):
        bindings = _new_takes(stage, new_takes, edits, time_range)
        groups = _group(stage, edits)
        remaining = 1_000_000
        properties = []
        for attr, (indices, channels) in groups.items():
            cost, report = _patch(stage, attr, indices, channels, remaining)
            remaining -= cost
            properties.append(report)
        report = {"properties": properties, "new_bindings": bindings}
        if bounds is not None:
            report["bounds"] = usd_rig_bounds.bake(stage, **bounds)
        return report

    return _revision(filepath, output_layer, author)

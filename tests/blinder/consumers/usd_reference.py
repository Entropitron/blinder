#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recompute a relocated reference from its knots and composed layer offset.

The native fixture hardcodes the sample table. This reader derives the same
times from the authored knots, the reference offset and scale, and the ratio
of timeCodesPerSecond. framesPerSecond does not move the samples.

    python usd_reference.py relocated/shot.usda
"""

from pathlib import Path
import sys

from pxr import Sdf, Usd


OFFSET = 6.0
SCALE = 0.5
STAGE_CODES = 24.0
LAYER_CODES = 48.0
HEIGHT = ((0.0, 2.0), (48.0, 14.0))
TRANSLATE_Y = ((0.0, 1.0), (48.0, 5.0))
SPIN = ((0.0, 100.0), (24.0, 124.0))
TIMES = (0, 6, 9, 12, 15, 18, 21, 24)


def fail(message):
    raise SystemExit(message)


def hold(keys, time):
    (start, start_value), (end, end_value) = keys
    if time <= start:
        return start_value
    if time >= end:
        return end_value
    return start_value + (end_value - start_value) * ((time - start) / (end - start))


def layer_time(stage_time):
    """Map one stage time code through the inverse reference offset, then time-code rates."""
    shifted = Sdf.LayerOffset(OFFSET, SCALE).GetInverse() * stage_time
    if abs(shifted - ((stage_time - OFFSET) / SCALE)) > 1e-12:
        fail(f"layer-offset inverse disagrees with arithmetic at {stage_time}")
    return shifted * (LAYER_CODES / STAGE_CODES)


def close(got, expected):
    if isinstance(expected, (list, tuple)):
        return len(got) == len(expected) and all(close(item, other) for item, other in zip(got, expected))
    if isinstance(expected, str):
        return str(got) == expected
    return abs(float(got) - float(expected)) <= 1e-9


def require_reference(stage, shot):
    prim = stage.GetPrimAtPath("/Shot/Prop")
    if not prim or not prim.HasAuthoredReferences():
        fail("missing referenced prim /Shot/Prop")
    spec = stage.GetRootLayer().GetPrimAtPath("/Shot/Prop")
    items = list(spec.referenceList.prependedItems) if spec else []
    if len(items) != 1:
        fail(f"expected one prepended reference, found {len(items)}")
    ref = items[0]
    if ref.assetPath != "./reel.usda" or str(ref.primPath) != "/Prop":
        fail(f"unexpected reference {ref.assetPath} {ref.primPath}")
    if ref.layerOffset.offset != OFFSET or ref.layerOffset.scale != SCALE:
        fail(f"authored layer offset is {ref.layerOffset}")
    composed = None
    for arc in Usd.PrimCompositionQuery(prim).GetCompositionArcs():
        if "Reference" not in str(arc.GetArcType()):
            continue
        if composed is not None:
            fail("more than one reference arc")
        target = arc.GetTargetLayer()
        if Path(target.realPath).resolve() != (shot.parent / "reel.usda").resolve():
            fail(f"reference resolved outside the shot directory: {target.realPath}")
        if target.timeCodesPerSecond != LAYER_CODES or target.framesPerSecond != 24:
            fail(f"referenced clocks are {target.timeCodesPerSecond} tcps / {target.framesPerSecond} fps")
        composed = arc.GetTargetNode().mapToRoot.timeOffset
    if composed is None:
        fail("reference arc is missing after relocation")
    # Root time = offset + scale * layer time, with scale adjusted by the time-code rates.
    expected_scale = SCALE * (STAGE_CODES / LAYER_CODES)
    if abs(composed.offset - OFFSET) > 1e-12 or abs(composed.scale - expected_scale) > 1e-12:
        fail(f"composed time offset is {composed}, expected offset {OFFSET} scale {expected_scale}")
    return prim


def main():
    if len(sys.argv) != 2:
        fail("usage: usd_reference.py relocated/shot.usda")
    shot = Path(sys.argv[1])
    stage = Usd.Stage.Open(str(shot))
    if not stage or stage.GetCompositionErrors():
        fail("could not open the relocated stage")
    if stage.GetTimeCodesPerSecond() != STAGE_CODES or stage.GetFramesPerSecond() != 48:
        fail(f"stage clocks are {stage.GetTimeCodesPerSecond()} tcps / {stage.GetFramesPerSecond()} fps")
    prim = require_reference(stage, shot)
    master = Usd.Stage.Open(str(shot.with_name("master.usdc")), load=Usd.Stage.LoadNone)
    root = master.GetPrimAtPath("/Root")
    assert not root.IsLoaded() and not master.GetPrimAtPath("/Root/Prop")
    payload, = master.GetRootLayer().GetPrimAtPath("/Root").payloadList.prependedItems
    assert payload.assetPath == "./shot.usda" and payload.primPath == Sdf.Path.emptyPath
    assert payload.layerOffset == Sdf.LayerOffset(3, 2)
    assert (master.GetStartTimeCode(), master.GetEndTimeCode()) == (3, 123)
    root.Load()
    nested = master.GetPrimAtPath("/Root/Prop")
    assert not master.GetCompositionErrors() and nested.GetAttribute("height").GetTimeSamples() == [33, 93]
    height = prim.GetAttribute("height")
    translate = prim.GetAttribute("xformOp:translate")
    spin = prim.GetAttribute("spin")
    if list(height.GetTimeSamples()) != [6.0, 18.0] or list(spin.GetTimeSamples()) != [0.0, 24.0]:
        fail(f"knots were not moved by the offset: height {height.GetTimeSamples()} spin {spin.GetTimeSamples()}")
    for time in TIMES:
        mapped = layer_time(time)
        expected = {
            "height": hold(HEIGHT, mapped),
            "translate": (0.0, hold(TRANSLATE_Y, mapped), 0.0),
            "spin": hold(SPIN, time),
            "code": 9,
            "role": "extra",
        }
        got = {
            "height": height.Get(time),
            "translate": tuple(translate.Get(time)),
            "spin": spin.Get(time),
            "code": prim.GetAttribute("code").Get(time),
            "role": str(prim.GetAttribute("role").Get(time)),
        }
        for name, value in expected.items():
            if not close(got[name], value):
                fail(f"{name} at stage {time} (layer {mapped}) is {got[name]}, expected {value}")
            attr = "xformOp:translate" if name == "translate" else name
            assert close(nested.GetAttribute(attr).Get(3 + 5 * time), value), (name, time)
    print("OpenUSD", ".".join(map(str, Usd.GetVersion())), "reference offset", len(TIMES), "times")


if __name__ == "__main__":
    main()

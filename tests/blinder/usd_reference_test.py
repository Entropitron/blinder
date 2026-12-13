#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sample one referenced prim through a native MCP seek.

The referenced layer runs at a different timeCodesPerSecond from the shot,
and its reference carries a nonzero offset and scale. framesPerSecond is
crossed with those clocks. Sample values below are ground truth for that
stage. Pass --usd-python to recompute them with an external OpenUSD.
"""

import argparse
from pathlib import Path
import subprocess
import tempfile

from agent_e2e_test import McpClient


HERE = Path(__file__).resolve().parent
TIMES = [0, 6, 9, 12, 15, 18, 21, 24]
# Stage times 0 and 24 are held outside the moved knots. Translate Y steps by 1
# from 6 through 18; height steps by 3. Spin is the local stage-time line.
SAMPLES = {
    "/Shot/Prop.height": ("timeSamples", {0: 2, 6: 2, 9: 5, 12: 8, 15: 11, 18: 14, 21: 14, 24: 14}),
    "/Shot/Prop.xformOp:translate": ("timeSamples", {
        0: [0, 1, 0], 6: [0, 1, 0], 9: [0, 2, 0], 12: [0, 3, 0],
        15: [0, 4, 0], 18: [0, 5, 0], 21: [0, 5, 0], 24: [0, 5, 0],
    }),
    "/Shot/Prop.spin": ("timeSamples", {0: 100, 6: 106, 9: 109, 12: 112, 15: 115, 18: 118, 21: 121, 24: 124}),
    "/Shot/Prop.code": ("default", {time: 9 for time in TIMES}),
    "/Shot/Prop.role": ("default", {time: "extra" for time in TIMES}),
}
REEL = """#usda 1.0
(
    defaultPrim = "Prop"
    metersPerUnit = 1
    upAxis = "Y"
    timeCodesPerSecond = 48
    framesPerSecond = 24
    startTimeCode = 0
    endTimeCode = 48
)
def Xform "Prop" {
    custom double height.timeSamples = {
        0: 2,
        48: 14
    }
    double3 xformOp:translate.timeSamples = {
        0: (0, 1, 0),
        48: (0, 5, 0)
    }
    uniform token[] xformOpOrder = ["xformOp:translate"]
    custom int code = 41
    custom token role = "extra"
    custom double spin.timeSamples = {
        0: 1,
        48: 3
    }
}
"""


def write_stage(client, root):
    folder = root / "authored"
    folder.mkdir()
    (folder / "reel.usda").write_text(REEL)
    prop = {
        "path": "/Shot/Prop", "type": "Reference", "asset_path": str(folder / "reel.usda"),
        "target_prim": "/Prop", "offset": 6, "scale": 0.5,
        "attributes": [{"name": "code", "type": "int", "value": 9},
                       {"name": "spin", "type": "double", "time_samples": [
                           {"time": 0, "value": 100}, {"time": 24, "value": 124}]}],
    }
    shot = folder / "shot.usda"
    args = {"output_path": str(shot), "default_prim": "/Shot", "fps": 48, "time_codes_per_second": 24,
            "prims": [{"path": "/Shot", "type": "Xform"}, prop]}
    for bad in ({"scale": 0}, {"scale": -1}, {"target_prim": "/Missing"}, {"asset_path": "missing.usda"},
                {"attributes": [{"name": "code", "type": "string", "value": "bad"}]},
                {"attributes": [{"name": "visibility", "type": "token", "value": "inherited"}]}):
        invalid = {**args, "prims": [args["prims"][0], {**prop, **bad}]}
        reply = client.call("tools/call", {"name": "blinder_create_stage", "arguments": invalid})
        assert reply.get("error") or reply["result"]["isError"], reply
        assert not shot.exists() and not list(folder.glob(".stage-*"))
    result, _ = client.tool("blinder_create_stage", args)
    assert (result["start_time_code"], result["end_time_code"]) == (0, 24)
    master, _ = client.tool("blinder_create_stage", {
        "output_path": str(folder / "master.usdc"), "default_prim": "/Root", "fps": 60,
        "prims": [{"path": "/Root", "type": "Payload", "asset_path": "shot.usda", "offset": 3, "scale": 2}],
    })
    assert (master["start_time_code"], master["end_time_code"]) == (3, 123)
    assert (folder / "reel.usda").read_text() == REEL
    return folder


def check_stage(client, folder, nested):
    stage = folder / ("master.usdc" if nested else "shot.usda")
    root = "/Root" if nested else "/Shot"
    report, _ = client.tool("blinder_inspect_stage", {"filepath": str(stage), "prim_path": root + "/Prop"})
    assert (report["time_codes_per_second"], report["frames_per_second"]) == ((60, 60) if nested else (24, 48))
    composition = report["prims"][0]["composition"]
    assert composition["has_authored_references"]
    arcs = composition["arcs"]
    if nested:
        payload, ref = arcs
        assert payload["type"] == "payload" and payload["asset_path"] == "./shot.usda"
        assert payload["layer_offset"] == {"offset": 3, "scale": 2}
        assert payload["time_to_stage"] == {"offset": 3, "scale": 5}
    else:
        ref, = arcs
    assert ref["type"] == "reference" and ref["asset_path"] == "./reel.usda"
    assert ref["introducing_prim"] == "/Shot/Prop" and ref["target_prim"] == "/Prop"
    assert Path(ref["target_layer"]).resolve() == (folder / "reel.usda").resolve()
    assert ref["layer_offset"] == {"offset": 6, "scale": 0.5}
    expected = {"offset": 33, "scale": 1.25} if nested else {"offset": 6, "scale": 0.25}
    assert ref["time_to_stage"] == expected, ref

    paths = [path.replace("/Shot", root) for path in SAMPLES]
    times = [3 + 5 * t for t in TIMES] if nested else TIMES
    result, _ = client.tool("blinder_sample_usd_attributes", {
        "filepath": str(stage), "paths": paths, "time_codes": times,
    })
    if result["clip_layers"]:
        raise AssertionError(f"reference seek opened clip layers: {result['clip_layers']}")
    by_path = {row["path"]: row for row in result["attributes"]}
    if list(by_path) != paths:
        raise AssertionError(f"sample order changed: {list(by_path)}")
    for path, (source, values) in zip(paths, SAMPLES.values(), strict=True):
        samples = by_path[path]["samples"]
        assert [row["time"] for row in samples] == times
        for got, time in zip(samples, TIMES, strict=True):
            assert got["source"] == source and got["value"] == values[time], (path, time, got)


def exercise(args, root):
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        folder = write_stage(client, root)
        for nested in (False, True):
            check_stage(client, folder, nested)
        moved = folder.rename(root / "relocated")
        for nested in (False, True):
            check_stage(client, moved, nested)
    finally:
        client.close()
    consumer = HERE / "consumers" / "usd_reference.py"
    for reader in args.usd_python:
        subprocess.run([reader, str(consumer), str(moved / "shot.usda")], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--usd-python", action="append", default=[])
    with tempfile.TemporaryDirectory() as temp:
        exercise(parser.parse_args(), Path(temp))
    print("usd_reference ok")

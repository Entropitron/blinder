#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise native point keys and conservative extents before and after segmentation."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile


def fixture():
    mesh = {"path": "/Shot/Sheet", "type": "Mesh", "points": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
            "face_vertex_counts": [3], "face_vertex_indices": [0, 1, 2], "subdivision_scheme": "none",
            "primvars": [{"name": "st", "type": "texCoord2f", "interpolation": "vertex",
                          "values": [[0, 0], [1, 0], [0, 1]]}]}
    cloud = {"path": "/Shot/Spray", "type": "Points", "points": [[0, 0, 0], [1, 0, 0]],
             "ids": [71, 93], "widths": [0.25, 0.5]}
    curve = {"path": "/Shot/Wire", "type": "BasisCurves", "curve_type": "cubic", "basis": "catmullRom",
             "points": [[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 1, 0]], "curve_vertex_counts": [4],
             "widths": [0.5]}
    for prim in (mesh, cloud, curve):
        prim["point_samples"] = [
            {"time": time, "value": [[x, y, x * height] for x, y, _ in prim["points"]]}
            for time, height in ((-1.5, -1), (0, 0), (3.25, 2))
        ]
    return [{"type": "Xform", "path": "/Shot"}, mesh, cloud, curve]


def read_back(source, streamed):
    from pxr import Usd

    for file in (source, streamed):
        stage = Usd.Stage.Open(file)
        assert not stage.GetCompositionErrors()
        assert (stage.GetStartTimeCode(), stage.GetEndTimeCode()) == (-1.5, 3.25)
        for spec in fixture()[1:]:
            prim = stage.GetPrimAtPath(spec["path"])
            points = prim.GetAttribute("points")
            extent = prim.GetAttribute("extent")
            assert [list(p) for p in points.Get()] == spec["points"]
            assert points.GetTimeSamples() == extent.GetTimeSamples() == [-1.5, 0, 3.25]
            for time, height in ((-1.5, -1), (-0.75, -0.5), (0, 0), (1.625, 1), (3.25, 2)):
                expected = [[x, y, x * height] for x, y, _ in spec["points"]]
                assert [list(p) for p in points.Get(time)] == expected
                low, high = extent.Get(time)
                radius = max(spec.get("widths", [0])) / 2
                for axis, coords in enumerate(zip(*expected)):
                    assert low[axis] <= min(coords) - radius and high[axis] >= max(coords) + radius
                if spec["type"] == "BasisCurves":
                    # The cubic dips below all controls at u=0.5.
                    assert low[1] <= -0.0625 - radius
                if file == streamed:
                    for attr in (points, extent):
                        assert attr.GetResolveInfo(time).GetSource() == Usd.ResolveInfoSourceValueClips


def pack_finish(client, root, streamed):
    maps = root / "maps"
    finish = root / "looks" / "copper.usda"
    surface, _ = client.tool("blinder_generate_surface", {
        "preset": "brushed_metal", "resolution": 64, "output_dir": str(maps),
    })
    before = {f: f.read_bytes() for f in Path(streamed).parent.iterdir()}
    client.tool("blinder_bind_usd_finish", {
        "filepath": streamed, "output_layer": str(finish), "targets": ["/Shot/Sheet"],
        "material_path": "/Shot/Looks/Copper", "pbr": surface["pbr"], "height_scale": .001,
    })
    assert all(f.read_bytes() == data for f, data in before.items())
    output = root.parent / "pack"
    request = {"filepath": str(finish), "output_dir": str(output)}

    def refuse(reason):
        result = client.call("tools/call", {"name": "blinder_package_usdz", "arguments": request})["result"]
        assert result["isError"] and reason in result["content"][0]["text"], result
        assert not list(output.parent.glob(".usdz-*"))

    refuse("project_root")
    request["project_root"] = str(root)
    for missing in (maps / "normal.png", root / "clips/clip-0000.usdc"):
        hidden = missing.rename(missing.with_suffix(".bak"))
        refuse("Unresolved")
        assert not output.exists()
        hidden.rename(missing)
    report, _ = client.tool("blinder_package_usdz", request)
    assert report["members"] == 12 and not report["flattened"] and not report["runtime_sidecar"]
    refuse("exists")
    package = output.rename(root.parent / "moved package") / "asset.usdz"
    assert hashlib.sha256(package.read_bytes()).hexdigest() == report["sha256"]
    with zipfile.ZipFile(package) as archive:
        assert archive.testzip() is None and len(archive.namelist()) == 12
        assert all(item.compress_type == zipfile.ZIP_STORED for item in archive.infolist())
    hashes = root.parent / "hashes.json"
    hashes.write_text(json.dumps({p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in maps.glob("*.png")}))
    return package, hashes


def check(args, root):
    from agent_e2e_test import McpClient

    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        prims = fixture()
        source = root / "shot.usdc"
        request = {"output_path": str(source), "default_prim": "/Shot", "prims": prims}
        keys = prims[1]["point_samples"]
        for edit in ({"point_samples": [keys[0], keys[0]]}, {"point_samples": keys[::-1]},
                     {"point_samples": [{"time": 1, "value": [[0, 0, 0]]}]},
                     {"normals": [[0, 0, 1]] * 3}, {"extent": [[0, 0, -1], [1, 1, 1]]}):
            bad = {**request, "prims": [prims[0], {**prims[1], **edit}]}
            result = client.call("tools/call", {"name": "blinder_create_stage", "arguments": bad})["result"]
            assert result["isError"] and not source.exists(), result
        client.tool("blinder_create_stage", request)
        report, _ = client.tool("blinder_build_usd_clips", {
            "filepath": str(source), "output_dir": str(root / "clips"), "samples_per_clip": 1,
        })
        assert report["clip_count"] == 2 and report["channel_count"] == 6
        streamed = report["filepath"]
        sample, _ = client.tool("blinder_sample_usd_attributes", {
            "filepath": streamed, "paths": ["/Shot/Sheet.points", "/Shot/Spray.extent", "/Shot/Wire.extent"],
            "time_codes": [1.625],
        })
        mesh, cloud, wire = [a["samples"][0]["value"] for a in sample["attributes"]]
        assert mesh[1] == [1, 0, 1] and cloud[1] == [1.25, 0.25, 1.25] and wire[0][1] <= -0.3125
        package, hashes = pack_finish(client, root, streamed)
    finally:
        client.close()
    if args.usd_python:
        code = "import sys, runpy; runpy.run_path(sys.argv[1])['read_back'](*sys.argv[2:])"
        subprocess.run([args.usd_python, "-c", code, __file__, source, streamed], check=True, timeout=60)
    root.rename(root.with_name("unavailable at original paths"))
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        validation, _ = client.tool("blinder_validate_stage", {"filepath": str(package)})
        assert validation["ok"], validation["issues"]
        sample, _ = client.tool("blinder_sample_usd_attributes", {
            "filepath": str(package), "paths": ["/Shot/Sheet.points"], "time_codes": [1.625],
        })
        assert sample["attributes"][0]["samples"][0]["value"] == mesh
    finally:
        client.close()
    if args.usd_python:
        reader = Path(__file__).parent / "consumers/usdz_finish.py"
        subprocess.run([args.usd_python, reader, package, hashes], check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--usd-python")
    with tempfile.TemporaryDirectory() as temp:
        project = Path(temp) / "source files"
        project.mkdir()
        check(parser.parse_args(), project)

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generic rigid-assembly reduction: ratios, refusals, and a missed budget.

    python3 tests/blinder/rigid_lod_test.py /path/to/blinder
"""

import json
import math
from pathlib import Path
import tempfile

from agent_e2e_test import McpClient


def grid(nx, ny, z=0.0):
    verts = [[x * 0.25, y * 0.25, z] for y in range(ny + 1) for x in range(nx + 1)]
    faces = []
    stride = nx + 1
    for y in range(ny):
        for x in range(nx):
            i = y * stride + x
            faces.append([i, i + 1, i + stride + 1, i + stride])
    return verts, faces


def loops(verts, faces, sentinel):
    uvs = []
    for face in faces:
        for vertex in face:
            uvs.append(list(sentinel) if vertex == 0 else [verts[vertex][0], verts[vertex][1]])
    return uvs


def assembly():
    panel_verts, panel_faces = grid(8, 8)
    hatch_verts, hatch_faces = grid(4, 4, z=0.0)
    # A loose anchor in the middle of the index domain forces a second
    # remap of surviving faces when the protected vertex is put back.
    panel_verts.insert(12, [0, 0, 3])
    panel_faces = [[v + 1 if v >= 12 else v for v in face] for face in panel_faces]
    stud = len(panel_faces) - 1
    return {
        "schema_version": "1.0",
        "name": "panel_assembly",
        "units": "meters",
        "auto_uv": False,
        "materials": {
            "Cloth": {"pbr": {"base_color": [0.25, 0.5, 0.75, 1], "roughness": 0.5}},
            "Stud": {"pbr": {"base_color": [0.75, 0.5, 0.25, 1], "metallic": 1, "roughness": 0.25}},
            "Hinge": {"pbr": {"base_color": [0.5, 0.5, 0.5, 1], "roughness": 0.4}},
        },
        "objects": [
            {"name": "Root", "kind": "empty"},
            {
                "name": "Panel", "kind": "mesh", "parent": "Root",
                "material": "Cloth", "material_slots": ["Cloth", "Stud"],
                "verts": panel_verts, "faces": panel_faces,
                "face_materials": [0] * stud + [1],
                "groups": {"seam": list(reversed(range(8)))},
                "sharp_edges": [[0, 1]],
                "uvs": loops(panel_verts, panel_faces, [0.125, 0.375]),
            },
            {
                "name": "Hatch", "kind": "mesh", "parent": "Panel", "location": [0, 0, 1],
                "material": "Hinge", "verts": hatch_verts, "faces": hatch_faces,
                "morph_targets": [{
                    "name": "Lift",
                    "deltas": [
                        {"vertex": 0, "offset": [0, 0, 0.5]},
                        {"vertex": 6, "offset": [0, 0, 0.25]},
                    ],
                    "interpolation": "LINEAR",
                    "keyframes": [{"frame": 1, "value": 0}, {"frame": 5, "value": 1}],
                }],
            },
            {"name": "Bolt", "kind": "mesh", "parent": "Root", "material": "Hinge",
             "verts": [[0, 0, 0], [0.25, 0, 0], [0.25, 0.25, 0], [0, 0.25, 0]], "faces": [[0, 1, 2, 3]]},
            {"name": "Socket", "kind": "empty", "parent": "Panel", "location": [0.25, 0.25, 0.25]},
        ],
        "animation": [{
            "type": "keyframes", "target": "Root", "interpolation": "LINEAR",
            "keyframes": [{"frame": 1, "location": [0, 0, 0]}, {"frame": 9, "location": [0.25, 0, 0]}],
        }],
        "exports": [{"filepath": "exports/panel.glb"}],
    }


def by_name(document):
    return {obj["name"]: obj for obj in document["objects"]}


def positions(part, indices):
    return {tuple(part["verts"][index]) for index in indices}


def session(binary):
    client = McpClient(binary, "--no-python")
    client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    return client


def refused(client, arguments, path):
    reply = client.call("tools/call", {"name": "blinder_derive_rigid_lod", "arguments": arguments})
    text = reply["result"]["content"][0]["text"]
    assert reply["result"]["isError"] and not path.exists(), text
    return text


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        root = args.output.resolve() if args.output else Path(temporary)
        if args.output:
            root.mkdir(parents=True, exist_ok=True)
        document = assembly()
        source = root / "assembly.blinder.json"
        reduced = root / "assembly-low.blinder.json"
        original = json.dumps(document)
        source.write_text(original)
        parts = [
            {"name": "Panel", "ratio": 0.5, "error_limit": 0.08, "protect": [0, 12]},
            {"name": "Hatch", "ratio": 0.7, "error_limit": 0.08, "protect": [0, 6]},
        ]
        frames = [1, 5, 9]
        request = {"filepath": str(source), "output": str(reduced), "frames": frames, "parts": parts,
                   "small_material_triangles": 24}
        client = session(args.binary)
        try:
            listed = client.call("tools/list")["result"]["tools"]
            schema = next(tool for tool in listed if tool["name"] == "blinder_derive_rigid_lod")
            assert schema["inputSchema"]["additionalProperties"] is False
            assert schema["inputSchema"]["required"] == ["filepath", "output", "frames", "parts"]
            part_schema = schema["inputSchema"]["properties"]["parts"]["items"]
            assert part_schema["required"] == ["name", "ratio", "error_limit"]
            assert set(part_schema["properties"]) == {"name", "ratio", "error_limit", "max_deviation", "protect"}
            refused(client, request, reduced)
            client.tool("blinder_load_scene", {"filepath": str(source)})
            nested = root / "nested"
            nested.mkdir()
            refused(client, {**request, "output": str(nested / "out.blinder.json")}, nested / "out.blinder.json")
            existing = root / "existing.blinder.json"
            existing.write_bytes(b"x")
            reply = client.call("tools/call", {"name": "blinder_derive_rigid_lod",
                                               "arguments": {**request, "output": str(existing)}})
            assert reply["result"]["isError"] and existing.read_bytes() == b"x"
            for bad in (
                {"frames": [1, 1]},
                {"parts": [{**parts[0], "name": "Missing"}]},
                {"parts": [{**parts[0], "name": "Socket"}]},
                {"parts": [parts[0], parts[0]]},
                {"parts": [{**parts[0], "max_deviation": 0}]},
                {"parts": [{**parts[0], "protect": [-1]}]},
                {"parts": [{**parts[0], "protect": [0, 0]}]},
                {"parts": [{**parts[0], "protect": [999]}]},
            ):
                refused(client, {**request, **bad}, reduced)
            report, _ = client.tool("blinder_derive_rigid_lod", request)
            print(report)
            assert source.read_text() == original and reduced.exists()
            low = json.loads(reduced.read_text())
            assert low["animation"] == document["animation"]
            assert low["exports"] == document["exports"]
            assert low["materials"] == document["materials"]
            src_obj, low_obj = by_name(document), by_name(low)
            for name in ("Root", "Bolt", "Socket"):
                assert low_obj[name] == src_obj[name]
            panel, hatch = low_obj["Panel"], low_obj["Hatch"]
            anchor = panel["verts"].index([0, 0, 3])
            assert not any(anchor in face for face in panel["faces"])
            assert panel["parent"] == "Root" and hatch["morph_targets"][0]["keyframes"] == \
                src_obj["Hatch"]["morph_targets"][0]["keyframes"]
            stud_verts = positions(src_obj["Panel"], src_obj["Panel"]["faces"][-1])
            assert stud_verts <= {tuple(vert) for vert in panel["verts"]}
            assert tuple(src_obj["Panel"]["verts"][0]) in {tuple(vert) for vert in panel["verts"]}
            assert any(abs(u - 0.125) < 1e-6 and abs(v - 0.375) < 1e-6 for u, v in panel["uvs"])
            assert len(panel["uvs"]) == 3 * len(panel["faces"])
            seam = {tuple(panel["verts"][index]) for face in panel["groups"]["seam"] for index in panel["faces"][face]}
            original_seam = positions(src_obj["Panel"], [i for face in src_obj["Panel"]["groups"]["seam"]
                                                         for i in src_obj["Panel"]["faces"][face]])
            assert seam <= original_seam and seam
            sharp = [tuple(panel["verts"][index]) for index in panel["sharp_edges"][0]]
            assert sharp == [tuple(src_obj["Panel"]["verts"][index]) for index in (0, 1)]
            original_deltas = {tuple(src_obj["Hatch"]["verts"][delta["vertex"]]): delta["offset"]
                               for delta in src_obj["Hatch"]["morph_targets"][0]["deltas"]}
            for delta in hatch["morph_targets"][0]["deltas"]:
                assert delta["vertex"] < len(hatch["verts"])
                assert original_deltas[tuple(hatch["verts"][delta["vertex"]])] == delta["offset"]
            assert {tuple(src_obj["Hatch"]["verts"][index]) for index in (0, 6)} <= {tuple(vert) for vert in hatch["verts"]}
            assert report["shrunk"] and report["target_met"] == all(row["target_met"] for row in report["parts"])
            for row in report["parts"]:
                assert row["target_met"] == (row["triangles"] <= row["budget_triangles"])
                assert row["budget_triangles"] == math.ceil(row["ratio"] * row["triangles_before"])
                assert row["shrunk"] == (row["triangles"] < row["triangles_before"])
            assert report["parts"][0]["shrunk"] and report["parts"][0]["protected_vertices"] > 1
            miss_path = root / "assembly-miss.blinder.json"
            panel_count = len(src_obj["Panel"]["verts"])
            miss, _ = client.tool("blinder_derive_rigid_lod", {
                **request, "output": str(miss_path),
                "parts": [{"name": "Panel", "ratio": 0.25, "error_limit": 0.02,
                           "protect": [index for index in range(panel_count) if index % 5]}],
            })
            print(miss)
            assert miss["shrunk"] and miss["target_met"] is False
            assert miss["parts"][0]["target_met"] is False
            assert miss["parts"][0]["triangles"] > miss["parts"][0]["budget_triangles"]
            # The base surface is flat. Only sampling Lift at its peak reveals
            # the interior ridge; loose attribute error alone can collapse it.
            counts = []
            for limit in (None, 0.001):
                out = root / f"hatch-{limit}.blinder.json"
                policy = {"name": "Hatch", "ratio": .1, "error_limit": 1, "protect": [0]}
                if limit:
                    policy["max_deviation"] = limit
                tier, _ = client.tool("blinder_derive_rigid_lod", {**request, "output": str(out), "parts": [policy]})
                assert tier["source_triangles"] == 32 and tier["parts"][0]["max_deviation"] == limit
                counts.append(tier["triangles"])
                if limit:
                    shape = by_name(json.loads(out.read_text()))["Hatch"]
                    assert len(shape["morph_targets"][0]["deltas"]) == 2
            assert counts[1] > counts[0], counts
            source.write_text(original.replace("panel_assembly", "stale_assembly"))
            refused(client, {**request, "output": str(root / "stale.blinder.json")}, root / "stale.blinder.json")
            source.write_text(original)
            client.tool("blinder_shape_key", {"name": "Hatch", "action": "set", "shape_key": "Lift",
                                              "positions": src_obj["Hatch"]["verts"]})
            edited = root / "edited.blinder.json"
            refused(client, {**request, "output": str(edited)}, edited)
            broken = json.loads(original)
            broken["objects"][1]["edges"] = [[0, 1]]
            edged = root / "edged.blinder.json"
            edged.write_text(json.dumps(broken))
            client.tool("blinder_load_scene", {"filepath": str(edged)})
            refused(client, {**request, "filepath": str(edged), "output": str(root / "edged-low.blinder.json"),
                             "parts": [parts[0]]}, root / "edged-low.blinder.json")
            layered = json.loads(original)
            panel_src = layered["objects"][1]
            atlas = panel_src.pop("uvs")
            panel_src["uv_layers"] = [
                {"name": "Atlas", "uvs": atlas, "active_render": True},
                {"name": "Light", "uvs": [[u + 1, v + 2] for u, v in atlas], "active": True},
            ]
            layer_path = root / "layers.blinder.json"
            layer_low = root / "layers-low.blinder.json"
            layer_path.write_text(json.dumps(layered))
            client.tool("blinder_load_scene", {"filepath": str(layer_path)})
            layer_report, _ = client.tool("blinder_derive_rigid_lod", {
                **request, "filepath": str(layer_path), "output": str(layer_low), "parts": [parts[0]],
            })
            assert layer_report["parts"][0]["shrunk"]
            reduced_panel = by_name(json.loads(layer_low.read_text()))["Panel"]
            assert "uvs" not in reduced_panel
            kept_layers = reduced_panel["uv_layers"]
            assert [item["name"] for item in kept_layers] == ["Atlas", "Light"]
            assert kept_layers[0].get("active", False) is False and kept_layers[0]["active_render"] is True
            assert kept_layers[1]["active"] is True and kept_layers[1].get("active_render", False) is False
            assert all(len(item["uvs"]) == 3 * len(reduced_panel["faces"]) for item in kept_layers)
            assert any(abs(u - 0.125) < 1e-6 and abs(v - 0.375) < 1e-6 for u, v in kept_layers[0]["uvs"])
            assert any(abs(u - 1.125) < 1e-6 and abs(v - 2.375) < 1e-6 for u, v in kept_layers[1]["uvs"])
            editor = McpClient(args.binary)
            try:
                editor.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
                editor.tool("blinder_load_scene", {"filepath": str(layer_path)})
                editor.tool("blinder_run_python", {"code":
                    "blinder.data.objects['Panel'].data.uv_layers['Atlas'].data[0].uv = (9.0, 9.0)\n"
                    "result = 'shifted'\n"})
                stale_out = root / "layers-stale.blinder.json"
                text = refused(editor, {**request, "filepath": str(layer_path), "output": str(stale_out),
                                        "parts": [parts[0]]}, stale_out)
                assert "UV" in text, text
            finally:
                editor.close()
            short = json.loads(original)
            short["objects"][1]["uvs"] = [[0, 0]]
            uv_path = root / "short-uv.blinder.json"
            uv_path.write_text(json.dumps(short))
            reply = client.call("tools/call", {"name": "blinder_load_scene",
                                               "arguments": {"filepath": str(uv_path)}})
            text = reply["result"]["content"][0]["text"]
            assert reply["result"]["isError"] and "UV" in text, text
            assert not (root / "short-low.blinder.json").exists()
        finally:
            client.close()
        print("RIGID_LOD_OK")


if __name__ == "__main__":
    main()

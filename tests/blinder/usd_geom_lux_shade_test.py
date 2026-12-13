#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author Core, Geom, Shade, Lux, and Volume schemas and reopen them in OpenUSD.

One invocation accepts repeated --usd-python readers. USDA and USDC are written
by blinder_create_stage, sparse edits by blinder_override_stage, and schema
facts by blinder_inspect_stage. Each reader validates the three layers and
calls the base-schema APIs on the concrete prims.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

NURBS_POINTS = [[0, 0, 0], [1, 0.5, 0], [2, -0.2, 0], [3, 0, 0]]
HERMITE_POINTS = [[0, 0, 0], [1, 1, 0], [2, 0, 0]]
HERMITE_TANGENTS = [
    [1, 0, 0], [1, 1, 0],
    [1, 1, 0], [1, -1, 0],
    [1, -1, 0], [1, 0, 0],
]
PATCH_POINTS = [[0, 0, 0], [1, 0, 0], [0, 0, 1], [1, 0.25, 1]]
TET_POINTS = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]
CARD_POINTS = [[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0]]
CHROMA = {
    "red_chroma": [0.64, 0.33],
    "green_chroma": [0.30, 0.60],
    "blue_chroma": [0.15, 0.06],
    "white_point": [0.3127, 0.3290],
}
GEOM = "/World/Layout/Prop"
CARD = "/World/Layout/Card"
NURBS = "/World/Layout/Prop/Nurbs"
HERMITE = "/World/Layout/Prop/Hermite"
PATCH = "/World/Layout/Prop/Patch"
TETS = "/World/Layout/Prop/Tets"
DETAIL = "/World/Layout/Prop/Detail"
GEO = "/World/Lights/Geo"
PORTAL = "/World/Lights/Portal"
PLUGIN = "/World/Lights/Plugin"
DENSITY = "/World/Volumes/Density"
FLAME = "/World/Volumes/Flame"
CLOUD = "/World/Volumes/Cloud"
SURFACE = "/World/Looks/Mat/Surface"
READER = "/World/Looks/Mat/Graph/Reader"


def exercise(binary: str, usd_pythons: list[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("plate.exr", "cloud.vdb", "flame.f3d"):
            (root / name).write_bytes(b"")
        from agent_e2e_test import McpClient

        client = McpClient(binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            _reject(client, root)
            usda, usdc = root / "geom.usda", root / "geom.usdc"
            prims = _scene()
            _author(client, usda, prims)
            _author(client, usdc, prims)
            text = usda.read_text(encoding="utf-8")
            assert text.startswith("#usda")
            for token in ("NurbsCurves", "HermiteCurves", "NurbsPatch", "TetMesh", "GeometryLight",
                          "PortalLight", "PluginLight", "OpenVDBAsset", "Field3DAsset", "UsdPreviewSurface",
                          "lin_rec709_scene", "expandPrims", "fogvolume"):
                assert token in text, token
            assert not usdc.read_bytes().startswith(b"#usda")
            original = usda.read_bytes()
            usda_facts = _facts(client, usda)
            usdc_facts = _facts(client, usdc)
            assert set(usda_facts) == set(usdc_facts) == {prim["path"] for prim in prims}
            for path, facts in usda_facts.items():
                _same(facts, usdc_facts[path], path)
            _expect(usda_facts, overridden=False)
            override = root / "geom_override.usda"
            report, _ = client.tool("blinder_override_stage", {
                "filepath": str(usda),
                "output_layer": str(override),
                "edits": [
                    {
                        "prim_path": GEOM,
                        "attributes": [
                            {"name": "motion:blurScale", "value": 0.25},
                            {"name": "guideVisibility", "value": "inherited"},
                        ],
                        "relationships": [{
                            "name": "collection:geom:includes",
                            "targets": [CARD],
                            "mode": "set",
                        }],
                    },
                    {
                        "prim_path": GEO,
                        "attributes": [{"name": "inputs:intensity", "value": 9}],
                    },
                ],
            })
            assert report["source_unchanged"] is True
            assert usda.read_bytes() == original
            edited = _facts(client, override)
            _expect(edited, overridden=True)
            _same(usda_facts[NURBS], _facts(client, usda)[NURBS], NURBS)
        finally:
            client.close()
        code = f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['read_back']({str(root)!r})"
        for usd_python in usd_pythons:
            subprocess.run([usd_python, "-c", code], check=True, timeout=180)
    print("usd_geom_lux_shade ok")


def _author(client, path: Path, prims: list[dict]) -> None:
    report, _ = client.tool("blinder_create_stage", {
        "output_path": str(path),
        "prims": prims,
        "default_prim": "/World",
        "up_axis": "Y",
        "meters_per_unit": 1,
        "fps": 24,
    })
    assert report["flattened"] is False
    assert report["format"] == path.suffix[1:]
    assert report["prims"] == [prim["path"] for prim in prims]
    assert path.is_file() and path.stat().st_size > 0


def _facts(client, path: Path) -> dict[str, dict]:
    inspected, _ = client.tool("blinder_inspect_stage", {
        "filepath": str(path),
        "max_array_items": 64,
        "include_composition": False,
        "include_variants": False,
    })
    assert inspected["flattened"] is False
    assert inspected["default_prim"] == "/World"
    assert inspected["prim_count"] == 25
    found = {}
    for prim in inspected["prims"]:
        assert "schemas" in prim, prim["path"]
        found[prim["path"]] = prim["schemas"]
    return found


def _expect(found: dict[str, dict], *, overridden: bool) -> None:
    world, prop, detail, lights = found["/World"], found[GEOM], found[DETAIL], found["/World/Lights"]
    assert world["typed"] and world["model_api"] and world["kind"] == "assembly"
    assert world["xform_common_api"] is True
    _close(world["xform_common"]["translation"], [1, 2, 3])
    _close(world["xform_common"]["rotation"], [10, 0, 0])
    _close(world["xform_common"]["scale"], [1, 1, 1])
    _close(world["xform_common"]["pivot"], [0, 0, 0])
    assert world["xform_common"]["rotation_order"] == "XYZ"
    _close(world["local_to_world"][12:15], [1, 2, 3])
    assert world["lux_list"] == [GEO, PORTAL]
    assert "ListAPI" in world["applied_api"] and "LightListAPI" not in world["applied_api"]
    assert prop["kind"] == "component" and prop["model_api"] is True
    assert prop["api_schema_base"] is True
    assert prop["draw_mode"] == "cards" and prop["card_geometry"] == "box"
    assert prop["motion_blur_scale"] == (0.25 if overridden else 0.5)
    assert prop["velocity_scale"] == 1.25 and prop["nonlinear_sample_count"] == 4
    assert prop["guide_visibility"] == ("inherited" if overridden else "invisible")
    assert prop["proxy_visibility"] == "inherited" and prop["render_visibility"] == "inherited"
    assert prop["visibility"] == "inherited"
    assert prop["collection"]["expansion_rule"] == "expandPrims"
    assert prop["collection"]["include_root"] is True
    assert prop["collection"]["includes"] == ([CARD] if overridden else [CARD, NURBS])
    assert prop["collection"]["excludes"] == [DETAIL]
    assert prop["color_space"] == "lin_rec709_scene"
    definition = prop["color_space_definition"]
    assert definition["instance"] == "studio" and definition["name"] == "studio"
    for key, value in CHROMA.items():
        _close(definition[key], value)
    assert definition["gamma"] == 1 and definition["linear_bias"] == 0
    assert detail["kind"] == "subcomponent" and detail["model_api"] is True and detail["typed"]
    for path in ("/World/Layout", "/World/Looks", "/World/Volumes"):
        scope = found[path]
        assert scope["type_name"] == "Scope" and "Scope" in scope["is_a"] and "Typed" in scope["is_a"]
        assert scope["visibility"] == "inherited" and "local_to_world" not in scope
    plate = found["/World/Layout/Cam"]["back_plate"]
    assert plate["image"].endswith("plate.exr") and plate["plate_visibility"] == "solo"
    _close(plate["scale"], [1, 1])
    _bases(found[NURBS], "NurbsCurves", "Curves", "PointBased", "Gprim", "Boundable", "Xformable", "Imageable", "Typed")
    assert found[NURBS]["order"] == [4] and found[NURBS]["curve_vertex_counts"] == [4]
    assert found[NURBS]["point_count"] == 4 and len(found[NURBS]["knots"]) == 8
    _close(found[NURBS]["local_to_world"][12:15], [1, 2, 3])
    _covers(found[NURBS]["extent"], [[-0.1, -0.3, -0.1], [3.1, 0.6, 0.1]])
    _bases(found[HERMITE], "HermiteCurves", "Curves", "PointBased", "Gprim", "Boundable")
    assert found[HERMITE]["tangent_count"] == 6 and found[HERMITE]["point_count"] == 3
    _bases(found[PATCH], "NurbsPatch", "PointBased", "Gprim", "Boundable")
    assert "Curves" not in found[PATCH]["is_a"]
    assert found[PATCH]["u_order"] == found[PATCH]["v_order"] == 2
    assert found[PATCH]["u_vertex_count"] == found[PATCH]["v_vertex_count"] == 2
    _covers(found[PATCH]["extent"], [[0, 0, 0], [1, 0.25, 1]])
    _bases(found[TETS], "TetMesh", "PointBased", "Gprim", "Boundable")
    assert found[TETS]["tet_count"] == 1 and found[TETS]["surface_face_count"] == 4
    _covers(found[TETS]["extent"], [[0, 0, 0], [1, 1, 1]])
    card = found[CARD]
    _bases(card, "Mesh", "PointBased", "Gprim", "Boundable")
    assert card["mesh_light"] is True and card["has_light_api"] is True and card["intensity"] == 2
    assert card["light_shader_id"] == "MeshLight"
    _covers(card["extent"], [[0, 0, 0], [2, 1, 0]])
    material, shader, graph, reader = (found["/World/Looks/Mat"], found[SURFACE],
                                        found["/World/Looks/Mat/Graph"], found[READER])
    assert material["connectable"] is True and material["surface"] == SURFACE
    assert material["coord_sys"]["name"] == "model" and material["coord_sys"]["binding"] == [GEOM]
    assert "surface" in material["outputs"]
    assert shader["connectable"] is True and shader["node_def"] is True and shader["node_id"] == "UsdPreviewSurface"
    assert "surface" in shader["outputs"]
    assert graph["connectable"] is True and "result" in graph["outputs"]
    assert reader["node_id"] == "UsdPrimvarReader_float" and "result" in reader["outputs"]
    assert lights["kind"] == "group" and lights["light_list"] == [GEO, PORTAL, PLUGIN, CARD, CLOUD]
    assert "LightListAPI" in lights["applied_api"] and "ListAPI" not in lights["applied_api"]
    geo, portal, plugin = found[GEO], found[PORTAL], found[PLUGIN]
    _bases(geo, "GeometryLight", "NonboundableLightBase")
    assert "BoundableLightBase" not in geo["is_a"]
    assert geo["geometry"] == [CARD] and geo["shadow_enable"] is True and geo["cone_angle"] == 40
    assert geo["intensity"] == (9 if overridden else 5) and geo["light_shader_id"] == "GeometryLight"
    assert geo["has_light_api"] is True
    _bases(portal, "PortalLight", "BoundableLightBase")
    assert "NonboundableLightBase" not in portal["is_a"]
    assert portal["width"] == 2 and portal["height"] == 1
    _covers(portal["extent"], [[-1, -0.5, 0], [1, 0.5, 0]])
    _bases(plugin, "PluginLight", "Xformable", "Imageable")
    assert "NonboundableLightBase" not in plugin["is_a"] and "BoundableLightBase" not in plugin["is_a"]
    assert plugin["node_id"] == "CustomSpot" and plugin["node_def"] is True and plugin["intensity"] == 1.5
    assert found["/World/Lights/Geo/Barn"]["filter_shader_id"] == "Barn"
    soft = found["/World/Lights/Plugin/Soft"]
    assert soft["filter_shader_id"] == "Soft" and soft["node_id"] == "SoftFilter"
    _bases(found[DENSITY], "OpenVDBAsset", "FieldAsset", "FieldBase", "VolumeFieldAsset", "VolumeFieldBase")
    assert found[DENSITY]["file_path"].endswith("cloud.vdb")
    assert found[DENSITY]["field_name"] == "density" and found[DENSITY]["field_data_type"] == "float"
    assert found[DENSITY]["field_class"] == "fogvolume"
    _bases(found[FLAME], "Field3DAsset", "FieldAsset", "FieldBase", "VolumeFieldAsset", "VolumeFieldBase")
    assert found[FLAME]["file_path"].endswith("flame.f3d")
    assert found[FLAME]["field_name"] == "heat" and found[FLAME]["field_purpose"] == "scalar"
    cloud = found[CLOUD]
    _bases(cloud, "Volume", "Gprim", "Boundable", "Imageable", "Typed")
    assert "PointBased" not in cloud["is_a"]
    assert cloud["volume_light"] is True and cloud["intensity"] == 0.75 and cloud["light_shader_id"] == "VolumeLight"
    assert cloud["fields"] == {"density": DENSITY, "temperature": FLAME}
    _covers(cloud["extent"], [[-1, -1, -1], [1, 1, 1]])


def _bases(facts: dict, *names: str) -> None:
    for name in names:
        assert name in facts["is_a"], (name, facts["is_a"])
    assert facts["typed"] is True


def _scene() -> list[dict]:
    return [
        {
            "path": "/World", "type": "Xform", "kind": "assembly",
            "xform_common": {"translation": [1, 2, 3], "rotation": [10, 0, 0], "scale": [1, 1, 1], "pivot": [0, 0, 0],
                             "rotation_order": "XYZ"},
            "lux_list": {"lights": [GEO, PORTAL], "cache_behavior": "ignore"},
        },
        {"path": "/World/Layout", "type": "Scope"},
        {
            "path": GEOM, "type": "Xform", "kind": "component",
            "geom_model": {"draw_mode": "cards", "card_geometry": "box", "apply_draw_mode": False},
            "motion": {"blur_scale": 0.5, "velocity_scale": 1.25, "nonlinear_sample_count": 4},
            "visibility_api": {"guide": "invisible", "proxy": "inherited", "render": "inherited"},
            "collection": {
                "name": "geom", "expansion_rule": "expandPrims", "include_root": True,
                "includes": [CARD, NURBS], "excludes": [DETAIL],
            },
            "color_space": "lin_rec709_scene",
            "color_space_definition": {"name": "studio", "instance": "studio", "gamma": 1, "linear_bias": 0, **CHROMA},
        },
        {"path": DETAIL, "type": "Xform", "kind": "subcomponent"},
        {
            "path": "/World/Layout/Cam", "type": "Camera",
            "back_plate": {"instance": "main", "image": "./plate.exr", "plate_visibility": "solo",
                           "scale": [1, 1], "rotate_xyz": [0, 0, 0], "translate": [0, 0, 0]},
        },
        {
            "path": NURBS, "type": "NurbsCurves", "points": NURBS_POINTS, "curve_vertex_counts": [4],
            "order": [4], "knots": [0, 0, 0, 0, 1, 1, 1, 1], "ranges": [[0, 1]], "width": 0.2,
        },
        {
            "path": HERMITE, "type": "HermiteCurves", "points": HERMITE_POINTS, "curve_vertex_counts": [3],
            "tangents": HERMITE_TANGENTS, "width": 0.05,
        },
        {
            "path": PATCH, "type": "NurbsPatch", "points": PATCH_POINTS,
            "u_vertex_count": 2, "v_vertex_count": 2, "u_order": 2, "v_order": 2,
            "u_knots": [0, 0, 1, 1], "v_knots": [0, 0, 1, 1],
        },
        {
            "path": TETS, "type": "TetMesh", "points": TET_POINTS,
            "tet_vertex_indices": [[0, 1, 2, 3]],
            "surface_face_vertex_indices": [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]],
        },
        {
            "path": CARD, "type": "Mesh", "points": CARD_POINTS,
            "face_vertex_counts": [4], "face_vertex_indices": [0, 1, 2, 3],
            "mesh_light": {"intensity": 2, "color": [1, 1, 1], "shader_id": "MeshLight"},
        },
        {"path": "/World/Looks", "type": "Scope"},
        {
            "path": "/World/Looks/Mat", "type": "Material", "surface": SURFACE,
            "coord_sys": {"name": "model", "binding": GEOM},
        },
        {
            "path": SURFACE, "type": "Shader", "shader_id": "UsdPreviewSurface",
            "inputs": [
                {"name": "diffuseColor", "type": "color3f", "value": [0.2, 0.3, 0.4]},
                {"name": "roughness", "type": "float", "value": 0.4},
                {"name": "metallic", "type": "float", "value": 0.0},
            ],
            "outputs": [{"name": "surface", "type": "token"}],
        },
        {
            "path": "/World/Looks/Mat/Graph", "type": "NodeGraph",
            "outputs": [{"name": "result", "type": "float", "source": READER + ".outputs:result"}],
        },
        {
            "path": READER, "type": "Shader", "shader_id": "UsdPrimvarReader_float",
            "inputs": [{"name": "varname", "type": "string", "value": "st"}],
            "outputs": [{"name": "result", "type": "float"}],
        },
        {
            "path": "/World/Lights", "type": "Xform", "kind": "group",
            "light_list": {"lights": [GEO, PORTAL, PLUGIN, CARD, CLOUD], "cache_behavior": "ignore"},
        },
        {
            "path": GEO, "type": "GeometryLight", "geometry": CARD, "intensity": 5,
            "color": [1, 0.95, 0.9], "shader_id": "GeometryLight", "filters": ["/World/Lights/Geo/Barn"],
            "shadow": {"enable": True, "color": [0, 0, 0], "distance": 0, "falloff": 0, "falloff_gamma": 1},
            "shaping": {"focus": 0.2, "focus_tint": [1, 1, 1], "cone_angle": 40, "cone_softness": 0.1,
                        "ies_normalize": False},
        },
        {"path": "/World/Lights/Geo/Barn", "type": "LightFilter", "shader_id": "Barn"},
        {"path": PORTAL, "type": "PortalLight", "width": 2, "height": 1, "intensity": 1, "shader_id": "PortalLight"},
        {
            "path": PLUGIN, "type": "PluginLight", "node_id": "CustomSpot", "intensity": 1.5,
            "shader_id": "CustomSpot", "filters": ["/World/Lights/Plugin/Soft"],
        },
        {"path": "/World/Lights/Plugin/Soft", "type": "PluginLightFilter", "shader_id": "Soft", "node_id": "SoftFilter"},
        {"path": "/World/Volumes", "type": "Scope"},
        {
            "path": DENSITY, "type": "OpenVDBAsset", "file_path": "./cloud.vdb",
            "field_name": "density", "field_data_type": "float", "field_class": "fogvolume",
        },
        {
            "path": FLAME, "type": "Field3DAsset", "file_path": "./flame.f3d",
            "field_name": "heat", "field_data_type": "float", "field_purpose": "scalar",
        },
        {
            "path": CLOUD, "type": "Volume", "extent": [[-1, -1, -1], [1, 1, 1]],
            "fields": [{"name": "density", "prim": DENSITY}, {"name": "temperature", "prim": FLAME}],
            "volume_light": {"intensity": 0.75, "color": [1, 1, 1], "shader_id": "VolumeLight"},
        },
    ]


def _reject(client, root: Path) -> None:
    nurbs = {
        "path": "/World/Nurbs", "type": "NurbsCurves", "points": NURBS_POINTS, "curve_vertex_counts": [4],
        "order": [4], "knots": [0, 0, 0, 0, 1, 1, 1, 1], "ranges": [[0, 1]], "width": 0.2,
    }
    card = {
        "path": "/World/Card", "type": "Mesh", "points": CARD_POINTS,
        "face_vertex_counts": [4], "face_vertex_indices": [0, 1, 2, 3],
    }
    cases = (
        ([{**nurbs, "knots": [0, 0, 0, 0]}], "knots length must be order plus the point count"),
        ([{**nurbs, "extent": [[0, 0, 0], [0.1, 0.1, 0.1]]}], "extent must enclose the geometry"),
        ([{"path": "/World/Surface", "type": "Shader", "shader_id": "UsdPreviewSurface",
           "outputs": [{"name": "surface", "type": "token"}]}], "must be inside a Material or NodeGraph"),
        ([{"path": "/World/Tets", "type": "TetMesh", "points": TET_POINTS,
           "tet_vertex_indices": [[0, 1, 2, 9]],
           "surface_face_vertex_indices": [[0, 1, 2]]}], "tet vertex index out of range"),
        ([{"path": "/World/Pivot", "type": "Xform",
           "xform_common": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
           "xform_ops": [{"op": "translate", "value": [0, 0, 0]}]}], "xform_common replaces xform_ops"),
        ([card, {"path": "/World/Cloud", "type": "Volume", "extent": [[-1, -1, -1], [1, 1, 1]],
                 "fields": [{"name": "density", "prim": "/World/Card"}]}], "is not a FieldBase"),
    )
    world = {"path": "/World", "type": "Xform"}
    for prims, text in cases:
        path = root / "refused.usda"
        response = client.call("tools/call", {
            "name": "blinder_create_stage",
            "arguments": {"output_path": str(path), "prims": [world, *prims], "default_prim": "/World"},
        })
        result = response["result"]
        assert result["isError"] is True, prims
        message = result["content"][0]["text"]
        assert text in message, (text, message)
        assert not path.exists(), text


def _same(left, right, label) -> None:
    assert type(left) is type(right), label
    if isinstance(left, dict):
        assert left.keys() == right.keys(), label
        for key in left:
            _same(left[key], right[key], f"{label}.{key}")
    elif isinstance(left, list):
        assert len(left) == len(right), label
        for index, (item, other) in enumerate(zip(left, right)):
            _same(item, other, f"{label}[{index}]")
    elif isinstance(left, float):
        assert abs(left - right) < 1e-4, (label, left, right)
    else:
        assert left == right, (label, left, right)


def _close(got, want, tol: float = 1e-4) -> None:
    assert len(got) == len(want), (got, want)
    for coord, expected in zip(got, want):
        assert abs(float(coord) - expected) < tol, (got, want)


def _covers(extent, box, tol: float = 1e-3) -> None:
    assert len(extent) == 2 and len(extent[0]) == 3, extent
    for axis in range(3):
        assert extent[0][axis] <= box[0][axis] + tol, (extent, box)
        assert extent[1][axis] >= box[1][axis] - tol, (extent, box)
        assert extent[1][axis] - extent[0][axis] < 20, extent


def read_back(directory: str) -> None:
    from pxr import Kind, Usd, UsdGeom, UsdLux, UsdShade, UsdVol

    root = Path(directory)
    for name in ("geom.usda", "geom.usdc", "geom_override.usda"):
        stage = Usd.Stage.Open(str(root / name))
        assert stage, name
        _read(stage, Kind, Usd, UsdGeom, UsdLux, UsdShade, UsdVol, overridden=name.endswith("override.usda"))
        count = _validate(stage)
        print("OpenUSD", Usd.GetVersion(), name, "validators", count, "issues 0")


def _read(stage, Kind, Usd, UsdGeom, UsdLux, UsdShade, UsdVol, *, overridden: bool) -> None:
    world = stage.GetPrimAtPath("/World")
    assert world.IsA(Usd.Typed) and Usd.Typed(world)
    assert str(Usd.ModelAPI(world).GetKind()) == Kind.Tokens.assembly
    assert Usd.ModelAPI(world) and not Usd.ModelAPI(world).IsAppliedAPISchema()
    assert not world.HasAPI(Usd.ModelAPI)
    common = UsdGeom.XformCommonAPI(world)
    assert common and common.IsAPISchema() and not common.IsAppliedAPISchema()
    assert not world.HasAPI(UsdGeom.XformCommonAPI)
    translation, rotation, scale, pivot, order = common.GetXformVectors(Usd.TimeCode.Default())
    _close(translation, [1, 2, 3])
    _close(rotation, [10, 0, 0])
    _close(scale, [1, 1, 1])
    _close(pivot, [0, 0, 0])
    assert str(order).endswith("XYZ")
    matrix = UsdGeom.Xformable(world).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    _close([matrix[3][0], matrix[3][1], matrix[3][2]], [1, 2, 3])
    assert world.HasAPI(UsdLux.ListAPI) and not world.HasAPI(UsdLux.LightListAPI)
    assert [str(path) for path in UsdLux.ListAPI(world).GetLightListRel().GetTargets()] == [GEO, PORTAL]
    assert str(UsdLux.ListAPI(world).GetLightListCacheBehaviorAttr().Get()) == "ignore"

    prop = stage.GetPrimAtPath(GEOM)
    assert str(Usd.ModelAPI(prop).GetKind()) == Kind.Tokens.component
    assert prop.HasAPI(UsdGeom.ModelAPI)
    assert str(UsdGeom.ModelAPI(prop).GetModelDrawModeAttr().Get()) == "cards"
    assert str(UsdGeom.ModelAPI(prop).GetModelCardGeometryAttr().Get()) == "box"
    assert not UsdGeom.ModelAPI(prop).GetModelApplyDrawModeAttr().Get()
    motion = UsdGeom.MotionAPI(prop)
    assert prop.HasAPI(UsdGeom.MotionAPI)
    assert motion.GetMotionBlurScaleAttr().Get() == (0.25 if overridden else 0.5)
    assert motion.GetVelocityScaleAttr().Get() == 1.25
    assert motion.GetNonlinearSampleCountAttr().Get() == 4
    visibility = UsdGeom.VisibilityAPI(prop)
    assert prop.HasAPI(UsdGeom.VisibilityAPI)
    assert str(visibility.GetGuideVisibilityAttr().Get()) == ("inherited" if overridden else "invisible")
    assert str(visibility.GetProxyVisibilityAttr().Get()) == "inherited"
    assert str(visibility.GetRenderVisibilityAttr().Get()) == "inherited"
    assert str(UsdGeom.Imageable(prop).ComputeVisibility(Usd.TimeCode.Default())) == "inherited"
    collection = Usd.CollectionAPI(prop, "geom")
    assert collection.IsAPISchema() and collection.IsAppliedAPISchema() and collection.IsMultipleApplyAPISchema()
    assert prop.HasAPI(Usd.CollectionAPI, "geom")
    assert str(collection.GetExpansionRuleAttr().Get()) == "expandPrims"
    assert collection.GetIncludeRootAttr().Get()
    includes = [str(path) for path in collection.GetIncludesRel().GetTargets()]
    assert includes == ([CARD] if overridden else [CARD, NURBS])
    assert [str(path) for path in collection.GetExcludesRel().GetTargets()] == [DETAIL]
    assert prop.HasAPI(Usd.ColorSpaceAPI)
    assert str(Usd.ColorSpaceAPI(prop).GetColorSpaceNameAttr().Get()) == "lin_rec709_scene"
    defined = Usd.ColorSpaceDefinitionAPI(prop, "studio")
    assert defined.IsMultipleApplyAPISchema() and prop.HasAPI(Usd.ColorSpaceDefinitionAPI, "studio")
    _close(defined.GetRedChromaAttr().Get(), CHROMA["red_chroma"])
    _close(defined.GetGreenChromaAttr().Get(), CHROMA["green_chroma"])
    _close(defined.GetBlueChromaAttr().Get(), CHROMA["blue_chroma"])
    _close(defined.GetWhitePointAttr().Get(), CHROMA["white_point"])
    assert defined.GetGammaAttr().Get() == 1
    assert defined.GetLinearBiasAttr().Get() == 0
    detail = stage.GetPrimAtPath(DETAIL)
    assert detail.IsA(UsdGeom.Xform) and str(Usd.ModelAPI(detail).GetKind()) == Kind.Tokens.subcomponent
    for path in ("/World/Layout", "/World/Looks", "/World/Volumes"):
        scope = stage.GetPrimAtPath(path)
        assert scope.IsA(UsdGeom.Scope) and scope.IsA(UsdGeom.Imageable) and not scope.IsA(UsdGeom.Xformable)
        assert str(UsdGeom.Imageable(scope).ComputeVisibility(Usd.TimeCode.Default())) == "inherited"

    camera = stage.GetPrimAtPath("/World/Layout/Cam")
    plate = UsdGeom.BackPlateAPI(camera, "main")
    assert camera.HasAPI(UsdGeom.BackPlateAPI, "main") and plate.IsAppliedAPISchema()
    assert plate.GetImageAttr().Get().path.endswith("plate.exr")
    assert str(plate.GetPlateVisibilityAttr().Get()) == "solo"
    _close(plate.GetScaleTweakAttr().Get(), [1, 1])

    nurbs = UsdGeom.NurbsCurves(stage.GetPrimAtPath(NURBS))
    assert nurbs.GetPrim().IsA(UsdGeom.Curves) and nurbs.GetPrim().IsA(UsdGeom.PointBased)
    assert [int(value) for value in nurbs.GetCurveVertexCountsAttr().Get()] == [4]
    assert [int(value) for value in nurbs.GetOrderAttr().Get()] == [4]
    assert len(nurbs.GetKnotsAttr().Get()) == 8 and len(nurbs.GetPointsAttr().Get()) == 4
    assert abs(float(nurbs.GetWidthsAttr().Get()[0]) - 0.2) < 1e-5
    _extent_matches(UsdGeom, nurbs.GetPrim(), [[-0.1, -0.3, -0.1], [3.1, 0.6, 0.1]])
    child = UsdGeom.Xformable(nurbs.GetPrim()).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    _close([child[3][0], child[3][1], child[3][2]], [1, 2, 3])
    hermite = UsdGeom.HermiteCurves(stage.GetPrimAtPath(HERMITE))
    assert hermite.GetPrim().IsA(UsdGeom.Curves)
    assert len(hermite.GetTangentsAttr().Get()) == 6 and len(hermite.GetPointsAttr().Get()) == 3
    patch = UsdGeom.NurbsPatch(stage.GetPrimAtPath(PATCH))
    assert patch.GetPrim().IsA(UsdGeom.PointBased) and not patch.GetPrim().IsA(UsdGeom.Curves)
    assert patch.GetUOrderAttr().Get() == 2 and patch.GetVVertexCountAttr().Get() == 2
    assert len(patch.GetPointsAttr().Get()) == 4
    _extent_matches(UsdGeom, patch.GetPrim(), [[0, 0, 0], [1, 0.25, 1]])
    tet = UsdGeom.TetMesh(stage.GetPrimAtPath(TETS))
    assert tet.GetPrim().IsA(UsdGeom.Gprim) and len(tet.GetPointsAttr().Get()) == 4
    assert len(tet.GetTetVertexIndicesAttr().Get()) == 1
    assert len(tet.GetSurfaceFaceVertexIndicesAttr().Get()) == 4
    _extent_matches(UsdGeom, tet.GetPrim(), [[0, 0, 0], [1, 1, 1]])
    mesh = stage.GetPrimAtPath(CARD)
    assert mesh.IsA(UsdGeom.Gprim) and mesh.HasAPI(UsdLux.MeshLightAPI) and mesh.HasAPI(UsdLux.LightAPI)
    assert UsdLux.LightAPI(mesh).GetIntensityAttr().Get() == 2
    assert str(UsdLux.LightAPI(mesh).GetShaderIdAttr().Get()) == "MeshLight"
    _extent_matches(UsdGeom, mesh, [[0, 0, 0], [2, 1, 0]])

    material = UsdShade.Material(stage.GetPrimAtPath("/World/Looks/Mat"))
    connectable = UsdShade.ConnectableAPI(material.GetPrim())
    assert connectable and connectable.IsAPISchema() and not connectable.IsAppliedAPISchema()
    assert not material.GetPrim().HasAPI(UsdShade.ConnectableAPI)
    surface = material.GetSurfaceOutput().GetConnectedSource()
    assert _connected(surface) == SURFACE
    binding = UsdShade.CoordSysAPI(material.GetPrim(), "model")
    assert material.GetPrim().HasAPI(UsdShade.CoordSysAPI, "model")
    assert [str(path) for path in binding.GetBindingRel().GetTargets()] == [GEOM]
    shader = UsdShade.Shader(stage.GetPrimAtPath(SURFACE))
    assert shader.GetPrim().HasAPI(UsdShade.NodeDefAPI)
    assert str(UsdShade.NodeDefAPI(shader.GetPrim()).GetIdAttr().Get()) == "UsdPreviewSurface"
    assert str(UsdShade.NodeDefAPI(shader.GetPrim()).GetImplementationSourceAttr().Get()) == "id"
    assert str(shader.GetInput("diffuseColor").GetTypeName()) == "color3f"
    assert str(shader.GetInput("roughness").GetTypeName()) == "float"
    graph = UsdShade.NodeGraph(stage.GetPrimAtPath("/World/Looks/Mat/Graph"))
    assert UsdShade.ConnectableAPI(graph.GetPrim())
    assert _connected(graph.GetOutput("result").GetConnectedSource()) == READER
    reader = UsdShade.Shader(stage.GetPrimAtPath(READER))
    assert str(reader.GetInput("varname").GetTypeName()) == "string"
    assert reader.GetInput("varname").Get() == "st"
    assert str(UsdShade.NodeDefAPI(reader.GetPrim()).GetIdAttr().Get()) == "UsdPrimvarReader_float"

    lights = stage.GetPrimAtPath("/World/Lights")
    assert str(Usd.ModelAPI(lights).GetKind()) == Kind.Tokens.group
    assert lights.HasAPI(UsdLux.LightListAPI) and not lights.HasAPI(UsdLux.ListAPI)
    assert [str(path) for path in UsdLux.LightListAPI(lights).GetLightListRel().GetTargets()] == [GEO, PORTAL, PLUGIN, CARD, CLOUD]
    geo = stage.GetPrimAtPath(GEO)
    assert geo.IsA(UsdLux.GeometryLight) and geo.IsA(UsdLux.NonboundableLightBase) and not geo.IsA(UsdLux.BoundableLightBase)
    assert geo.HasAPI(UsdLux.LightAPI) and geo.HasAPI(UsdLux.ShadowAPI) and geo.HasAPI(UsdLux.ShapingAPI)
    assert [str(path) for path in UsdLux.GeometryLight(geo).GetGeometryRel().GetTargets()] == [CARD]
    assert UsdLux.LightAPI(geo).GetIntensityAttr().Get() == (9 if overridden else 5)
    assert [str(path) for path in UsdLux.LightAPI(geo).GetFiltersRel().GetTargets()] == ["/World/Lights/Geo/Barn"]
    assert UsdLux.ShadowAPI(geo).GetShadowEnableAttr().Get()
    _close(UsdLux.ShadowAPI(geo).GetShadowColorAttr().Get(), [0, 0, 0])
    assert UsdLux.ShadowAPI(geo).GetShadowDistanceAttr().Get() == 0
    assert UsdLux.ShapingAPI(geo).GetShapingConeAngleAttr().Get() == 40
    assert abs(float(UsdLux.ShapingAPI(geo).GetShapingFocusAttr().Get()) - 0.2) < 1e-5
    assert not UsdLux.ShapingAPI(geo).GetShapingIesNormalizeAttr().Get()
    portal = stage.GetPrimAtPath(PORTAL)
    assert portal.IsA(UsdLux.PortalLight) and portal.IsA(UsdLux.BoundableLightBase)
    assert not portal.IsA(UsdLux.NonboundableLightBase)
    assert UsdLux.PortalLight(portal).GetWidthAttr().Get() == 2
    assert UsdLux.PortalLight(portal).GetHeightAttr().Get() == 1
    _extent_matches(UsdGeom, portal, [[-1, -0.5, 0], [1, 0.5, 0]])
    plugin = stage.GetPrimAtPath(PLUGIN)
    assert plugin.IsA(UsdLux.PluginLight) and plugin.IsA(UsdGeom.Xformable) and not plugin.IsA(UsdLux.NonboundableLightBase)
    assert plugin.HasAPI(UsdLux.LightAPI) and plugin.HasAPI(UsdShade.NodeDefAPI)
    assert str(UsdShade.NodeDefAPI(plugin).GetIdAttr().Get()) == "CustomSpot"
    assert [str(path) for path in UsdLux.LightAPI(plugin).GetFiltersRel().GetTargets()] == ["/World/Lights/Plugin/Soft"]
    barn = stage.GetPrimAtPath("/World/Lights/Geo/Barn")
    assert barn.IsA(UsdLux.LightFilter)
    assert str(UsdLux.LightFilter(barn).GetShaderIdAttr().Get()) == "Barn"
    soft = stage.GetPrimAtPath("/World/Lights/Plugin/Soft")
    assert soft.IsA(UsdLux.PluginLightFilter)
    assert str(UsdLux.PluginLightFilter(soft).GetShaderIdAttr().Get()) == "Soft"
    assert str(UsdShade.NodeDefAPI(soft).GetIdAttr().Get()) == "SoftFilter"

    density = stage.GetPrimAtPath(DENSITY)
    assert density.IsA(UsdVol.OpenVDBAsset) and density.IsA(UsdVol.FieldAsset) and density.IsA(UsdVol.FieldBase)
    assert density.IsA(UsdVol.VolumeFieldAsset) and density.IsA(UsdVol.VolumeFieldBase)
    assert UsdVol.FieldAsset(density).GetFilePathAttr().Get().path.endswith("cloud.vdb")
    assert str(UsdVol.FieldAsset(density).GetFieldNameAttr().Get()) == "density"
    assert str(UsdVol.OpenVDBAsset(density).GetFieldDataTypeAttr().Get()) == "float"
    assert str(UsdVol.OpenVDBAsset(density).GetFieldClassAttr().Get()) == "fogvolume"
    flame = stage.GetPrimAtPath(FLAME)
    assert flame.IsA(UsdVol.Field3DAsset) and flame.IsA(UsdVol.FieldBase) and flame.IsA(UsdVol.VolumeFieldAsset)
    assert UsdVol.FieldAsset(flame).GetFilePathAttr().Get().path.endswith("flame.f3d")
    assert str(UsdVol.FieldAsset(flame).GetFieldNameAttr().Get()) == "heat"
    assert str(UsdVol.Field3DAsset(flame).GetFieldPurposeAttr().Get()) == "scalar"
    volume = UsdVol.Volume(stage.GetPrimAtPath(CLOUD))
    assert volume.GetPrim().IsA(UsdGeom.Gprim) and volume.GetPrim().IsA(UsdGeom.Boundable)
    assert not volume.GetPrim().IsA(UsdGeom.PointBased)
    assert volume.GetPrim().HasAPI(UsdLux.VolumeLightAPI)
    assert UsdLux.LightAPI(volume.GetPrim()).GetIntensityAttr().Get() == 0.75
    fields = {str(name): str(path) for name, path in dict(volume.GetFieldPaths()).items()}
    assert fields == {"density": DENSITY, "temperature": FLAME}
    _extent_matches(UsdGeom, volume.GetPrim(), [[-1, -1, -1], [1, 1, 1]])


def _connected(source) -> str:
    assert source, source
    head = source[0]
    if hasattr(head, "GetPrim"):
        return str(head.GetPrim().GetPath())
    info = source[1]
    prim = info.source.GetPrim() if hasattr(info, "source") else info.GetPrim()
    return str(prim.GetPath())


def _extent_matches(UsdGeom, prim, box) -> None:
    from pxr import Usd

    authored = [[float(coord) for coord in corner] for corner in UsdGeom.Boundable(prim).GetExtentAttr().Get()]
    computed = UsdGeom.Boundable(prim).ComputeExtent(Usd.TimeCode.Default())
    assert computed is not None and len(computed) == 2
    got = [[float(coord) for coord in corner] for corner in computed]
    _close(got[0] + got[1], authored[0] + authored[1], tol=1e-4)
    _covers(authored, box)


def _validate(stage) -> int:
    from pxr import UsdValidation

    registry = UsdValidation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    assert validators and len(validators) == len(names)
    issues = UsdValidation.ValidationContext(validators).Validate(stage)
    assert not issues, [error.GetErrorAsString() for error in issues]
    return len(names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python", action="append", default=[])
    args = parser.parse_args()
    exercise(args.binary, args.usd_python)

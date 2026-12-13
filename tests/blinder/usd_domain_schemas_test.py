#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Author physics, volumes, render, media, UI, LOD, procedurals and Ri schemas.

``--usd-python`` is repeatable. Each interpreter validates the same USDA, USDC
and sparse override. OpenUSD 26.08 keeps AuthorshipAPI and HydraPrimAPI as
list-ops. OpenUSD 26.11 resolves those list-ops to schema classes.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

SCHEMAS = (
    "PhysicsArticulationRootAPI",
    "PhysicsCollisionGroup",
    "PhysicsDistanceJoint",
    "PhysicsDriveAPI",
    "PhysicsFilteredPairsAPI",
    "PhysicsFixedJoint",
    "PhysicsJoint",
    "PhysicsLimitAPI",
    "PhysicsMassAPI",
    "PhysicsMaterialAPI",
    "PhysicsMeshCollisionAPI",
    "PhysicsPrismaticJoint",
    "PhysicsRevoluteJoint",
    "PhysicsRigidBodyAPI",
    "PhysicsScene",
    "PhysicsSphericalJoint",
    "ParticleField",
    "ParticleField3DGaussianSplat",
    "ParticleFieldKernelBaseAPI",
    "ParticleFieldKernelConstantSurfletAPI",
    "ParticleFieldKernelGaussianEllipsoidAPI",
    "ParticleFieldKernelGaussianSurfletAPI",
    "ParticleFieldOpacityAttributeAPI",
    "ParticleFieldOrientationAttributeAPI",
    "ParticleFieldPositionAttributeAPI",
    "ParticleFieldPositionBaseAPI",
    "ParticleFieldRadianceBaseAPI",
    "ParticleFieldScaleAttributeAPI",
    "ParticleFieldSphericalHarmonicsAttributeAPI",
    "RenderPass",
    "RenderProduct",
    "RenderSettings",
    "RenderSettingsBase",
    "RenderVar",
    "AssetPreviewsAPI",
    "AuthorshipAPI",
    "SpatialAudio",
    "AccessibilityAPI",
    "Backdrop",
    "NodeGraphNodeAPI",
    "SceneGraphPrimAPI",
    "LODDistanceHeuristic",
    "LODHeuristic",
    "LODOverrideAPI",
    "LODRootAPI",
    "LODScreenSizeHeuristic",
    "GenerativeProcedural",
    "HydraGenerativeProceduralAPI",
    "HydraPrimAPI",
    "HydraRenderPassAPI",
    "RiMaterialAPI",
    "RiSplineAPI",
    "StatementsAPI",
    "SemanticsLabelsAPI",
    "ClaimsAPI",
)

BOX = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
COUNTS = [4, 4, 4, 4, 4, 4]
INDICES = [0, 1, 2, 3, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7]
IDENT = [1, 0, 0, 0]
EXTENT = [[-1, -1, -1], [1, 1, 1]]
POINTS = [[0, 0, 0], [1, 0, 0]]
QUATS = [IDENT, IDENT]
SCALES = [[1, 1, 1], [0.5, 0.5, 0.5]]
OPACITIES = [1, 0.5]
SH = [[1, 0, 0], [0, 1, 0]]
LINKS = ("A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L")


def exercise() -> None:
    from blinder.stage_edits import _EDIT_KEYS
    from blinder.usd_author import PRIM_TYPES, _COMMON
    from blinder.usd_domain_schemas import COVERED

    assert set(COVERED) == set(SCHEMAS) and len(SCHEMAS) == 55
    assert "PhysicsScene" in PRIM_TYPES and "DomainMaterial" in PRIM_TYPES
    assert "domain" in _COMMON and "domain" in _EDIT_KEYS
    with tempfile.TemporaryDirectory() as tmp:
        _failures(Path(tmp))
    print("usd_domain_schemas ok")


def _failures(root: Path) -> None:
    from blinder.stage_edits import apply_sparse_overrides
    from blinder.usd_author import create_stage

    world = {"path": "/World", "type": "Xform"}
    target = root / "bad.usda"

    def call(prims, message):
        _expect(lambda: create_stage(str(target), prims, default_prim="/World"), message)
        assert not target.exists()

    call([{"path": "/World", "type": "PhysicsScene"}], "missing ['gravity_direction', 'gravity_magnitude']")
    call(
        [world, {"path": "/World/Hinge", "type": "PhysicsJoint", "body0": "/World/A", "body1": "/World/A"}],
        "must differ",
    )
    call([world, {"path": "/World/Hinge", "type": "PhysicsJoint"}], "missing ['body0', 'body1']")
    call(
        [{"path": "/World", "type": "ParticleField", "extent": EXTENT, "kernels": ["nope"]}],
        "kernel must be one of",
    )
    call(
        [world, {"path": "/World/Body", "type": "Xform", "domain": {"mesh_collision": {"approximation": "triangles"}}}],
        "approximation must be one of",
    )
    call([{
        "path": "/World",
        "type": "ParticleField3DGaussianSplat",
        "positions": POINTS,
        "orientations": QUATS,
        "scales": SCALES,
        "opacities": OPACITIES,
        "sh_degree": 0,
        "sh_coefficients": [SH[0]],
        "extent": EXTENT,
    }], "sh_coefficients")
    call([world, {"path": "/World/Credits", "type": "Xform", "domain": {"authorship": {"creator": ["Studio"]}}}],
         "authorship requires instance")
    call([{"path": "/World", "type": "Xform", "domain": {}}], "at least one API")
    call([{"path": "/World", "type": "Xform", "domain": {"bogus": True}}], "unknown domain field")

    good = root / "tiny.usda"
    create_stage(str(good), [{
        "path": "/World",
        "type": "Xform",
        "domain": {"claims": {"capability_usages": {"usd.geom.mesh": "hard"}}},
    }], default_prim="/World")
    over = root / "tiny-over.usda"
    _expect(
        lambda: apply_sparse_overrides(
            str(good), [{"prim_path": "/World", "domain": {"bogus": True}}], output_layer=str(over),
        ),
        "unknown domain field",
    )
    assert not over.exists()


def _scene(client, root: Path) -> None:
    for name in ("thumb.png", "thumb-b.png", "tone.wav", "beauty.exr"):
        (root / name).write_bytes(b"")
    prims = _prims()
    usda = root / "domain.usda"
    usdc = root / "domain.usdc"
    client.tool("blinder_create_stage", {
        "output_path": str(usda), "default_prim": "/World", "up_axis": "Y", "meters_per_unit": 1,
        "fps": 24, "prims": prims,
    })
    client.tool("blinder_create_stage", {
        "output_path": str(usdc), "default_prim": "/World", "up_axis": "Y", "meters_per_unit": 1,
        "fps": 24, "prims": prims,
    })
    for path in (usda, usdc):
        report, _ = client.tool("blinder_inspect_stage", {"filepath": str(path)})
        _assert_inspect(report, overridden=False)
    before = usda.read_bytes()
    over = root / "domain-over.usda"
    client.tool("blinder_override_stage", {
        "filepath": str(usda), "output_layer": str(over), "relative_paths": True, "edits": _edits(),
    })
    assert usda.read_bytes() == before
    report, _ = client.tool("blinder_inspect_stage", {"filepath": str(over)})
    _assert_inspect(report, overridden=True)


def _prims() -> list[dict]:
    prims: list[dict] = [{
        "path": "/World",
        "type": "Xform",
        "kind": "assembly",
        "domain": {
            "asset_previews": {"default_image": "./thumb.png"},
            "claims": {"capability_usages": {"usd.geom.mesh": "hard", "usd.physics.collision": "soft"}},
            "authorship": {
                "instance": "primary",
                "creator": ["Studio"],
                "description": "Domain schema stage",
                "created": "2026-12-13T00:00:00Z",
                "copyright_owner": ["Studio"],
                "software_package": "Blinder",
                "software_version": "0.3.0",
            },
        },
    }, {
        "path": "/World/Scene",
        "type": "PhysicsScene",
        "gravity_direction": [0, -1, 0],
        "gravity_magnitude": 9.81,
        "kilograms_per_unit": 1,
    }]
    for name in LINKS:
        domain = {
            "rigid_body": {
                "enabled": True,
                "kinematic": False,
                "velocity": [0, 0, 0],
                "angular_velocity": [0, 0, 0],
                "simulation_owner": "/World/Scene",
            },
            "mass": {
                "mass": 2,
                "density": 0,
                "center_of_mass": [0.5, 0.5, 0.5],
                "diagonal_inertia": [0.2, 0.2, 0.2],
                "principal_axes": IDENT,
            },
        }
        if name == "A":
            domain["articulation_root"] = True
            domain["filtered_pairs"] = ["/World/LinkB"]
        prims.append({"path": f"/World/Link{name}", "type": "Xform", "domain": domain})
        prims.append({
            "path": f"/World/Link{name}/Body",
            "type": "Mesh",
            "points": BOX,
            "face_vertex_counts": COUNTS,
            "face_vertex_indices": INDICES,
            "domain": {"collision": {"enabled": True}, "mesh_collision": {"approximation": "convexHull"}},
        })
    prims.extend([
        _joint("/World/Hinge", "PhysicsRevoluteJoint", "/World/LinkA", "/World/LinkB", axis="X",
               lower_limit=-45, upper_limit=45,
               drives=[{
                   "instance": "angular", "type": "force", "stiffness": 20, "damping": 2,
                   "max_force": 50, "target_position": 0, "target_velocity": 0,
               }],
               limits=[{"instance": "angular", "low": -0.8, "high": 0.8}]),
        _joint("/World/Slide", "PhysicsPrismaticJoint", "/World/LinkC", "/World/LinkD", axis="Z",
               lower_limit=-0.2, upper_limit=0.5,
               drives=[{
                   "instance": "linear", "type": "acceleration", "stiffness": 5, "damping": 1,
                   "max_force": 10, "target_position": 0.1, "target_velocity": 0,
               }],
               limits=[{"instance": "linear", "low": -0.2, "high": 0.5}]),
        _joint("/World/Ball", "PhysicsSphericalJoint", "/World/LinkE", "/World/LinkF", axis="Y",
               cone_angle0_limit=30, cone_angle1_limit=40),
        _joint("/World/Span", "PhysicsDistanceJoint", "/World/LinkG", "/World/LinkH",
               min_distance=0.2, max_distance=1.5),
        _joint("/World/Weld", "PhysicsFixedJoint", "/World/LinkI", "/World/LinkJ"),
        _joint("/World/CustomJoint", "PhysicsJoint", "/World/LinkK", "/World/LinkL"),
        {
            "path": "/World/GroupA",
            "type": "PhysicsCollisionGroup",
            "includes": ["/World/LinkA/Body", "/World/LinkC/Body"],
            "filtered_groups": ["/World/GroupB"],
            "merge_group": "dynamic",
            "invert_filtered_groups": False,
        },
        {
            "path": "/World/GroupB",
            "type": "PhysicsCollisionGroup",
            "includes": ["/World/LinkB/Body"],
            "merge_group": "dynamic",
        },
        {
            "path": "/World/PhysicsMaterial",
            "type": "DomainMaterial",
            "domain": {"physics_material": {
                "dynamic_friction": 0.4, "static_friction": 0.5, "restitution": 0.2, "density": 800,
            }},
        },
        _particles("/World/Field", "ParticleField", kernels=["gaussianSurflet"]),
        {"path": "/World/ConstantField", "type": "ParticleField", "extent": EXTENT, "kernels": ["constantSurflet"]},
        {"path": "/World/EllipsoidField", "type": "ParticleField", "extent": EXTENT, "kernels": ["gaussianEllipsoid"]},
        _particles("/World/Splat", "ParticleField3DGaussianSplat", projection_mode="perspective", sorting_mode="zDepth"),
        {"path": "/World/Cam", "type": "Camera", "focal_length": 35, "clipping_range": [0.1, 1000]},
        {
            "path": "/World/Settings",
            "type": "RenderSettings",
            "resolution": [640, 360],
            "camera": "/World/Cam",
            "products": ["/World/Product"],
            "pixel_aspect_ratio": 1,
            "aspect_ratio_conform_policy": "expandAperture",
            "included_purposes": ["default", "render"],
        },
        {
            "path": "/World/Product",
            "type": "RenderProduct",
            "product_name": "beauty",
            "product_type": "raster",
            "camera": "/World/Cam",
            "ordered_vars": ["/World/Var"],
            "resolution": [640, 360],
        },
        {"path": "/World/Var", "type": "RenderVar", "source_name": "C", "source_type": "raw", "data_type": "color3f"},
        {"path": "/World/Prep", "type": "RenderPass", "pass_type": "prep", "render_source": "/World/Settings"},
        {
            "path": "/World/Pass",
            "type": "RenderPass",
            "pass_type": "color",
            "render_source": "/World/Product",
            "input_passes": ["/World/Prep"],
            "file_name": "./beauty.exr",
            "command": ["render", "{fileName}"],
            "hydra_renderer": "HdStorm",
        },
        {
            "path": "/World/Audio",
            "type": "SpatialAudio",
            "file_path": "./tone.wav",
            "gain": 0.8,
            "aural_mode": "spatial",
            "playback_mode": "onceFromStart",
            "media_offset": 0,
            "start_time": 0,
            "end_time": 24,
        },
        {"path": "/World/Notes", "type": "Backdrop", "description": "Physics and splat notes"},
        {
            "path": "/World/Graph",
            "type": "DomainMaterial",
            "domain": {"node_graph": {
                "pos": [12, 24], "size": [160, 90], "display_color": [0.2, 0.35, 0.5],
                "stacking_order": 1, "expansion_state": "open", "doc_uri": "schema://node",
            }},
        },
        {
            "path": "/World/Crate",
            "type": "Xform",
            "domain": {
                "scene_graph": {"display_name": "Crate", "display_group": "Props"},
                "accessibility": {
                    "instance": "default", "label": "Crate", "description": "A rigid crate", "priority": "standard",
                },
                "semantics": {"instance": "class", "labels": ["crate", "prop"]},
            },
        },
        {
            "path": "/World/LodRoot",
            "type": "Xform",
            "domain": {"lod_root": {
                "default_index": 0,
                "heuristics": ["/World/LodRoot/Distance", "/World/LodRoot/Screen"],
            }},
        },
        {
            "path": "/World/LodRoot/Distance",
            "type": "LODDistanceHeuristic",
            "thresholds": [10, 40, 80],
            "blend_thresholds": [1, 2, 4],
            "center": [0, 1, 0],
            "lod_domain": "imaging",
        },
        {
            "path": "/World/LodRoot/Screen",
            "type": "LODScreenSizeHeuristic",
            "thresholds": [0.05, 0.2, 0.5],
            "blend_thresholds": [0.01, 0.02, 0.04],
            "extent": EXTENT,
            "projection_method": "projectedSphere",
            "lod_domain": "imaging",
        },
        {
            "path": "/World/LodRoot/Proxy",
            "type": "Xform",
            "domain": {"lod_override": {"mode": "indexedLOD", "index": 1}},
        },
        {
            "path": "/World/Procedural",
            "type": "GenerativeProcedural",
            "procedural_type": "pointInstancer",
            "procedural_system": "hydraGenerativeProcedural",
            "extent": EXTENT,
            "expand_instances": True,
        },
        {
            "path": "/World/Look",
            "type": "DomainMaterial",
            "domain": {
                "ri_material": {"surface": "PxrSurface", "displacement": "PxrDisplace", "volume": "PxrVolume"},
                "ri_spline": {
                    "name": "falloff", "interpolation": "linear", "positions": [0, 1], "values": [0.2, 0.8],
                },
                "ri_statements": {
                    "attributes": [{"name": "visibility:camera", "type": "int", "value": 1}],
                    "coordinate_system": "world",
                },
            },
        },
    ])
    return prims


def _joint(path: str, kind: str, body0: str, body1: str, **extra) -> dict:
    item = {
        "path": path,
        "type": kind,
        "body0": body0,
        "body1": body1,
        "local_pos0": [0, 0, 0],
        "local_pos1": [1, 0, 0],
        "local_rot0": IDENT,
        "local_rot1": IDENT,
        "collision_enabled": False,
        "joint_enabled": True,
        "break_force": 1.0e6,
        "break_torque": 1.0e6,
        "exclude_from_articulation": False,
    }
    item.update(extra)
    return item


def _particles(path: str, kind: str, **extra) -> dict:
    return {
        "path": path,
        "type": kind,
        "extent": EXTENT,
        "positions": POINTS,
        "orientations": QUATS,
        "scales": SCALES,
        "opacities": OPACITIES,
        "sh_degree": 0,
        "sh_coefficients": SH,
        **extra,
    }


def _edits() -> list[dict]:
    def attrs(path: str, **names: object) -> dict:
        return {"prim_path": path, "attributes": [{"name": name, "value": value} for name, value in names.items()]}

    return [
        {
            "prim_path": "/World",
            "attributes": [{"name": "authorship:primary:description", "value": "Revised credits"}],
            "domain": {
                "claims": {"capability_usages": {"usd.physics.rigidBody": "enhancement"}},
                "asset_previews": {"default_image": "./thumb-b.png"},
            },
        },
        attrs("/World/Scene", **{"physics:gravityMagnitude": 1.62}),
        {
            "prim_path": "/World/LinkA",
            "attributes": [
                {"name": "physics:mass", "value": 4},
                {"name": "physics:velocity", "value": [0, 1, 0]},
            ],
            "relationships": [{
                "name": "physics:filteredPairs", "targets": ["/World/LinkC"], "mode": "set",
            }],
        },
        attrs("/World/LinkA/Body", **{"physics:approximation": "boundingCube"}),
        attrs("/World/PhysicsMaterial", **{"physics:dynamicFriction": 0.9}),
        attrs("/World/GroupA", **{"physics:mergeGroup": "static"}),
        attrs(
            "/World/Hinge",
            **{
                "drive:angular:physics:stiffness": 40,
                "limit:angular:physics:high": 1.2,
                "physics:lowerLimit": -30,
            },
        ),
        attrs("/World/Slide", **{"physics:upperLimit": 0.8, "drive:linear:physics:targetPosition": 0.2}),
        attrs("/World/Ball", **{"physics:coneAngle0Limit": 25}),
        attrs("/World/Span", **{"physics:maxDistance": 2}),
        attrs("/World/Weld", **{"physics:breakForce": 2.0e6}),
        attrs("/World/CustomJoint", **{"physics:breakForce": 2.0e6}),
        attrs("/World/Field", **{
            "opacities": [0.25, 0.5],
            "positions": [[0, 0, 0], [0.2, 0, 0]],
            "scales": [[1, 1, 1], [0.4, 0.4, 0.4]],
            "orientations": [IDENT, IDENT],
            "radiance:sphericalHarmonicsCoefficients": [[0.2, 0, 0], [0, 0.2, 0]],
        }),
        attrs("/World/ConstantField", **{"extent": [[-2, -2, -2], [2, 2, 2]]}),
        attrs("/World/EllipsoidField", **{"extent": [[-2, -2, -2], [2, 2, 2]]}),
        attrs("/World/Splat", **{"opacities": [0.25, 0.5], "projectionModeHint": "tangential"}),
        attrs("/World/Settings", **{"pixelAspectRatio": 1.5}),
        attrs("/World/Product", **{"productName": "diffuse", "pixelAspectRatio": 2}),
        attrs("/World/Var", **{"sourceName": "Diffuse"}),
        attrs("/World/Pass", **{"passType": "beauty", "hydra:rendererName": "Storm"}),
        attrs("/World/Audio", **{"gain": 0.2}),
        attrs("/World/Notes", **{"ui:description": "Revised notes"}),
        attrs("/World/Graph", **{"ui:nodegraph:node:pos": [20, 40]}),
        attrs(
            "/World/Crate",
            **{
                "ui:displayName": "Box",
                "accessibility:default:label": "Box",
                "semantics:labels:class": ["crate", "hero"],
            },
        ),
        attrs("/World/LodRoot", **{"lod:default:index": 1}),
        attrs("/World/LodRoot/Distance", **{"thresholds": [12, 40, 90], "lod:domain": "physics"}),
        attrs("/World/LodRoot/Screen", **{"thresholds": [0.08, 0.2, 0.6]}),
        attrs("/World/LodRoot/Proxy", **{"lod:override:index": 2}),
        attrs(
            "/World/Procedural",
            **{"primvars:hdGp:proceduralType": "volume", "hydra:expandInstances": False},
        ),
        attrs(
            "/World/Look",
            **{
                "outputs:ri:surface": "PxrDiffuse",
                "falloff:spline:values": [0.4, 0.6],
                "primvars:ri:attributes:user:visibility:camera": 0,
            },
        ),
    ]


def _assert_inspect(report: dict, *, overridden: bool) -> None:
    found = set()
    for prim in report["prims"]:
        domain = prim.get("domain")
        if domain:
            found.update(domain["schemas"])
    assert found == set(SCHEMAS), sorted(set(SCHEMAS) - found)
    values = _values(report, "/World")
    assert values["capability_usages"]["usd.geom.mesh"] == "hard"
    assert values["capability_usages"]["usd.physics.collision"] == "soft"
    if overridden:
        assert values["capability_usages"]["usd.physics.rigidBody"] == "enhancement"
        assert values["default_image"].endswith("thumb-b.png")
        assert values["authorship_description"] == "Revised credits"
        _near(_values(report, "/World/Scene")["gravity_magnitude"], 1.62)
        _near(_values(report, "/World/LinkA")["mass"], 4)
        _near(_values(report, "/World/Splat")["opacities"], [0.25, 0.5])
        assert _values(report, "/World/Product")["product_name"] == "diffuse"
        _near(_values(report, "/World/Audio")["gain"], 0.2)
        assert _values(report, "/World/Notes")["description"] == "Revised notes"
        _near(_values(report, "/World/LodRoot/Proxy")["lod_index"], 2)
        assert _values(report, "/World/Procedural")["procedural_type"] == "volume"
        assert _values(report, "/World/Procedural")["expand_instances"] is False
        assert _values(report, "/World/Pass")["renderer"] == "Storm"
        assert _values(report, "/World/Look")["surface"] == "PxrDiffuse"
        _near(_values(report, "/World/Look")["spline_values"], [0.4, 0.6])
        assert _values(report, "/World/Crate")["semantics_labels"] == ["crate", "hero"]
        _near(_values(report, "/World/PhysicsMaterial")["dynamic_friction"], 0.9)
        assert _values(report, "/World/LinkA/Body")["approximation"] == "boundingCube"
    else:
        assert "usd.physics.rigidBody" not in values["capability_usages"]
        assert values["default_image"].endswith("thumb.png")
        assert values["creator"] == ["Studio"]
        _near(_values(report, "/World/Scene")["gravity_magnitude"], 9.81)
        assert _values(report, "/World/Field")["kernels"] == ["gaussianSurflet"]
        assert _values(report, "/World/ConstantField")["kernels"] == ["constantSurflet"]
        assert _values(report, "/World/EllipsoidField")["kernels"] == ["gaussianEllipsoid"]
        assert "gaussianEllipsoid" in _values(report, "/World/Splat")["kernels"]
        assert _values(report, "/World/Procedural")["expand_instances"] is True
    creator = _attribute(report, "/World", "authorship:primary:creator")
    expand = _attribute(report, "/World/Procedural", "hydra:expandInstances")
    assert creator["custom"] is False and creator["variability"] == "uniform"
    assert expand["custom"] is False and expand["variability"] == "uniform"


def _near(got, want, tol: float = 1e-4) -> None:
    if isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), (got, want)
        for item, expected in zip(got, want):
            _near(item, expected, tol)
        return
    assert abs(float(got) - float(want)) < tol, (got, want)


def _values(report: dict, path: str) -> dict:
    return _prim(report, path)["domain"]["values"]


def _prim(report: dict, path: str) -> dict:
    return next(prim for prim in report["prims"] if prim["path"] == path)


def _attribute(report: dict, path: str, name: str) -> dict:
    return next(attr for attr in _prim(report, path)["attributes"] if attr["name"] == name)


def read_back(root: str) -> None:
    from pxr import Sdf, Usd, UsdGeom, UsdHydra, UsdLod, UsdMedia, UsdPhysics, UsdProc, UsdProfiles
    from pxr import UsdRender, UsdRi, UsdSemantics, UsdShade, UsdUI, UsdValidation, UsdVol

    directory = Path(root)
    version = tuple(int(part) for part in Usd.GetVersion())
    modern = version >= (0, 26, 11)
    assert hasattr(UsdMedia, "AuthorshipAPI") is modern, version
    assert hasattr(UsdHydra, "PrimAPI") is modern, version
    for name in ("domain.usda", "domain.usdc"):
        _validate_stage(directory / name, Usd, UsdValidation, overridden=False, modern=modern, pxr=_pxr(
            Sdf, UsdGeom, UsdHydra, UsdLod, UsdMedia, UsdPhysics, UsdProc, UsdProfiles, UsdRender, UsdRi,
            UsdSemantics, UsdShade, UsdUI, UsdVol,
        ))
    _validate_stage(directory / "domain-over.usda", Usd, UsdValidation, overridden=True, modern=modern, pxr=_pxr(
        Sdf, UsdGeom, UsdHydra, UsdLod, UsdMedia, UsdPhysics, UsdProc, UsdProfiles, UsdRender, UsdRi,
        UsdSemantics, UsdShade, UsdUI, UsdVol,
    ))
    source = Usd.Stage.Open(str(directory / "domain.usda"))
    _close(source.GetPrimAtPath("/World/Scene").GetAttribute("physics:gravityMagnitude").Get(), 9.81)
    usages = UsdProfiles.ClaimsAPI(source.GetPrimAtPath("/World")).GetProfilesInfo()["capabilityUsages"]
    assert "usd.physics.rigidBody" not in {str(key) for key in usages}
    print(f"usd_domain_schemas read {'.'.join(map(str, version))}")


def _pxr(*modules):
    return modules


def _validate_stage(path: Path, usd, validation, *, overridden: bool, modern: bool, pxr) -> None:
    (sdf, geom, hydra, lod, media, physics, proc, profiles, render, ri, semantics, shade, ui, vol) = pxr
    stage = usd.Stage.Open(str(path))
    assert stage and not stage.GetCompositionErrors()
    assert str(geom.GetStageUpAxis(stage)) == "Y"
    _close(geom.GetStageMetersPerUnit(stage), 1)
    _close(physics.GetStageKilogramsPerUnit(stage), 1)
    registry = validation.ValidationRegistry()
    names = [item.name for item in registry.GetAllValidatorMetadata() if not item.isSuite]
    validators = registry.GetOrLoadValidatorsByName(names)
    issues = validation.ValidationContext(validators).Validate(stage)
    assert not issues, [issue.GetErrorAsString() for issue in issues]
    _query(stage, overridden, modern, sdf, hydra, lod, media, physics, proc, profiles, render, ri, semantics, shade, ui, vol)


def _query(stage, overridden, modern, sdf, hydra, lod, media, physics, proc, profiles, render, ri, semantics, shade, ui, vol) -> None:
    world = stage.GetPrimAtPath("/World")
    scene = physics.Scene(stage.GetPrimAtPath("/World/Scene"))
    link = stage.GetPrimAtPath("/World/LinkA")
    body = stage.GetPrimAtPath("/World/LinkA/Body")
    _close(scene.GetGravityDirectionAttr().Get(), [0, -1, 0])
    _close(scene.GetGravityMagnitudeAttr().Get(), 1.62 if overridden else 9.81)
    assert physics.RigidBodyAPI(link).GetRigidBodyEnabledAttr().Get() is True
    _close(physics.RigidBodyAPI(link).GetVelocityAttr().Get(), [0, 1, 0] if overridden else [0, 0, 0])
    assert [str(path) for path in physics.RigidBodyAPI(link).GetSimulationOwnerRel().GetTargets()] == ["/World/Scene"]
    _close(physics.MassAPI(link).GetMassAttr().Get(), 4 if overridden else 2)
    _close(physics.MassAPI(link).GetPrincipalAxesAttr().Get().GetReal(), 1)
    assert link.HasAPI("PhysicsArticulationRootAPI")
    pairs = [str(path) for path in physics.FilteredPairsAPI(link).GetFilteredPairsRel().GetTargets()]
    assert pairs == ["/World/LinkC"] if overridden else pairs == ["/World/LinkB"]
    assert str(physics.MeshCollisionAPI(body).GetApproximationAttr().Get()) == (
        "boundingCube" if overridden else "convexHull"
    )
    assert body.HasAPI("PhysicsCollisionAPI")
    group = physics.CollisionGroup(stage.GetPrimAtPath("/World/GroupA"))
    includes = [str(path) for path in usd_collection_targets(stage, "/World/GroupA")]
    assert includes == ["/World/LinkA/Body", "/World/LinkC/Body"]
    assert [str(path) for path in group.GetFilteredGroupsRel().GetTargets()] == ["/World/GroupB"]
    assert str(group.GetMergeGroupNameAttr().Get()) == ("static" if overridden else "dynamic")
    hinge = stage.GetPrimAtPath("/World/Hinge")
    assert hinge.GetTypeName() == "PhysicsRevoluteJoint"
    assert str(physics.RevoluteJoint(hinge).GetAxisAttr().Get()) == "X"
    _close(physics.RevoluteJoint(hinge).GetLowerLimitAttr().Get(), -30 if overridden else -45)
    drive = physics.DriveAPI(hinge, "angular")
    assert str(drive.GetTypeAttr().Get()) == "force"
    _close(drive.GetStiffnessAttr().Get(), 40 if overridden else 20)
    _close(physics.LimitAPI(hinge, "angular").GetHighAttr().Get(), 1.2 if overridden else 0.8)
    slide = physics.PrismaticJoint(stage.GetPrimAtPath("/World/Slide"))
    assert str(slide.GetAxisAttr().Get()) == "Z"
    _close(slide.GetUpperLimitAttr().Get(), 0.8 if overridden else 0.5)
    _close(physics.DriveAPI(slide.GetPrim(), "linear").GetTargetPositionAttr().Get(), 0.2 if overridden else 0.1)
    ball = physics.SphericalJoint(stage.GetPrimAtPath("/World/Ball"))
    _close(ball.GetConeAngle0LimitAttr().Get(), 25 if overridden else 30)
    _close(ball.GetConeAngle1LimitAttr().Get(), 40)
    span = physics.DistanceJoint(stage.GetPrimAtPath("/World/Span"))
    _close(span.GetMinDistanceAttr().Get(), 0.2)
    _close(span.GetMaxDistanceAttr().Get(), 2 if overridden else 1.5)
    assert stage.GetPrimAtPath("/World/Weld").GetTypeName() == "PhysicsFixedJoint"
    assert stage.GetPrimAtPath("/World/CustomJoint").GetTypeName() == "PhysicsJoint"
    _close(stage.GetPrimAtPath("/World/CustomJoint").GetAttribute("physics:breakForce").Get(), 2.0e6 if overridden else 1.0e6)
    material = physics.MaterialAPI(stage.GetPrimAtPath("/World/PhysicsMaterial"))
    assert stage.GetPrimAtPath("/World/PhysicsMaterial").GetTypeName() == "Material"
    _close(material.GetDynamicFrictionAttr().Get(), 0.9 if overridden else 0.4)
    _particles_api(stage, vol, overridden)
    settings = render.Settings(stage.GetPrimAtPath("/World/Settings"))
    product = render.Product(stage.GetPrimAtPath("/World/Product"))
    assert settings.GetPrim().IsA(render.SettingsBase) and product.GetPrim().IsA(render.SettingsBase)
    assert [str(path) for path in settings.GetCameraRel().GetTargets()] == ["/World/Cam"]
    assert [str(path) for path in settings.GetProductsRel().GetTargets()] == ["/World/Product"]
    _close(settings.GetPixelAspectRatioAttr().Get(), 1.5 if overridden else 1)
    assert str(product.GetProductNameAttr().Get()) == ("diffuse" if overridden else "beauty")
    assert [str(path) for path in product.GetOrderedVarsRel().GetTargets()] == ["/World/Var"]
    var = render.Var(stage.GetPrimAtPath("/World/Var"))
    assert str(var.GetSourceNameAttr().Get()) == ("Diffuse" if overridden else "C")
    assert str(var.GetDataTypeAttr().Get()) == "color3f"
    prep = stage.GetPrimAtPath("/World/Prep")
    render_pass = render.Pass(stage.GetPrimAtPath("/World/Pass"))
    assert [str(path) for path in render_pass.GetInputPassesRel().GetTargets()] == ["/World/Prep"]
    assert [str(path) for path in render_pass.GetRenderSourceRel().GetTargets()] == ["/World/Product"]
    assert str(render_pass.GetPassTypeAttr().Get()) == ("beauty" if overridden else "color")
    assert render_pass.GetPrim().HasAPI(hydra.RenderPassAPI)
    assert str(hydra.RenderPassAPI(render_pass.GetPrim()).GetHydraRendererNameAttr().Get()) == (
        "Storm" if overridden else "HdStorm"
    )
    assert prep.GetTypeName() == "RenderPass"
    audio = media.SpatialAudio(stage.GetPrimAtPath("/World/Audio"))
    assert audio.GetFilePathAttr().Get().path == "./tone.wav"
    _close(audio.GetGainAttr().Get(), 0.2 if overridden else 0.8)
    assert str(audio.GetAuralModeAttr().Get()) == "spatial"
    _close(float(audio.GetEndTimeAttr().Get()), 24)
    assert world.HasAPI(media.AssetPreviewsAPI)
    thumbs = media.AssetPreviewsAPI(world).GetDefaultThumbnails()
    assert thumbs.defaultImage.path == ("./thumb-b.png" if overridden else "./thumb.png")
    _credits(world, media, modern, overridden, sdf)
    notes = ui.Backdrop(stage.GetPrimAtPath("/World/Notes"))
    assert str(notes.GetDescriptionAttr().Get()) == ("Revised notes" if overridden else "Physics and splat notes")
    graph = stage.GetPrimAtPath("/World/Graph")
    assert graph.IsA(shade.Material) and graph.HasAPI(ui.NodeGraphNodeAPI)
    _close(ui.NodeGraphNodeAPI(graph).GetPosAttr().Get(), [20, 40] if overridden else [12, 24])
    crate = stage.GetPrimAtPath("/World/Crate")
    assert str(ui.SceneGraphPrimAPI(crate).GetDisplayNameAttr().Get()) == ("Box" if overridden else "Crate")
    access = ui.AccessibilityAPI(crate, "default")
    assert access.GetLabelAttr().Get() == ("Box" if overridden else "Crate")
    assert str(access.GetPriorityAttr().Get()) == "standard"
    labels = semantics.LabelsAPI(crate, "class")
    assert [str(item) for item in labels.GetLabelsAttr().Get()] == (["crate", "hero"] if overridden else ["crate", "prop"])
    root = stage.GetPrimAtPath("/World/LodRoot")
    assert root.HasAPI(lod.RootAPI)
    assert lod.RootAPI(root).GetLodDefaultIndexAttr().Get() == (1 if overridden else 0)
    distance = lod.DistanceHeuristic(stage.GetPrimAtPath("/World/LodRoot/Distance"))
    screen = lod.ScreenSizeHeuristic(stage.GetPrimAtPath("/World/LodRoot/Screen"))
    assert distance.GetPrim().IsA(lod.Heuristic) and screen.GetPrim().IsA(lod.Heuristic)
    assert str(distance.GetLodDomainAttr().Get()) == ("physics" if overridden else "imaging")
    _close(list(distance.GetThresholdsAttr().Get()), [12, 40, 90] if overridden else [10, 40, 80])
    assert str(screen.GetProjectionMethodAttr().Get()) == "projectedSphere"
    proxy = stage.GetPrimAtPath("/World/LodRoot/Proxy")
    assert str(lod.OverrideAPI(proxy).GetLodOverrideModeAttr().Get()) == "indexedLOD"
    _close(lod.OverrideAPI(proxy).GetLodOverrideIndexAttr().Get(), 2 if overridden else 1)
    procedural = proc.GenerativeProcedural(stage.GetPrimAtPath("/World/Procedural"))
    assert procedural.GetPrim().HasAPI(hydra.GenerativeProceduralAPI)
    assert str(hydra.GenerativeProceduralAPI(procedural.GetPrim()).GetProceduralTypeAttr().Get()) == (
        "volume" if overridden else "pointInstancer"
    )
    expand = procedural.GetPrim().GetAttribute("hydra:expandInstances")
    assert expand.IsCustom() is False and expand.GetVariability() == sdf.VariabilityUniform
    assert expand.Get() is (False if overridden else True)
    assert "HydraPrimAPI" in _schema_tokens(procedural.GetPrim())
    if modern:
        assert hydra.PrimAPI(procedural.GetPrim()).GetHydraExpandInstancesAttr().Get() is expand.Get()
    look = stage.GetPrimAtPath("/World/Look")
    assert str(ri.MaterialAPI(look).GetSurfaceAttr().Get()) == ("PxrDiffuse" if overridden else "PxrSurface")
    assert str(ri.MaterialAPI(look).GetDisplacementAttr().Get()) == "PxrDisplace"
    spline = ri.SplineAPI(look, "falloff", sdf.ValueTypeNames.FloatArray, False)
    valid, reason = spline.Validate()
    assert valid, reason
    _close(list(spline.GetValuesAttr().Get()), [0.4, 0.6] if overridden else [0.2, 0.8])
    statements = ri.StatementsAPI(look)
    assert statements.GetCoordinateSystem() == "world" or look.GetAttribute("ri:coordinateSystem").Get() == "world"
    camera_attr = look.GetAttribute("primvars:ri:attributes:user:visibility:camera")
    assert camera_attr.Get() == (0 if overridden else 1)
    claims = profiles.ClaimsAPI(world)
    usages = {str(key): str(value) for key, value in claims.GetProfilesInfo()["capabilityUsages"].items()}
    assert usages["usd.geom.mesh"] == "hard" and usages["usd.physics.collision"] == "soft"
    if overridden:
        assert usages["usd.physics.rigidBody"] == "enhancement"
    else:
        assert "usd.physics.rigidBody" not in usages


def _particles_api(stage, vol, overridden: bool) -> None:
    field = stage.GetPrimAtPath("/World/Field")
    constant = stage.GetPrimAtPath("/World/ConstantField")
    ellipsoid = stage.GetPrimAtPath("/World/EllipsoidField")
    splat = vol.ParticleField3DGaussianSplat(stage.GetPrimAtPath("/World/Splat"))
    assert field.GetTypeName() == "ParticleField"
    assert field.HasAPI(vol.ParticleFieldKernelGaussianSurfletAPI)
    assert field.HasAPI(vol.ParticleFieldKernelBaseAPI)
    assert field.HasAPI(vol.ParticleFieldPositionAttributeAPI)
    assert field.HasAPI(vol.ParticleFieldPositionBaseAPI)
    assert field.HasAPI(vol.ParticleFieldOrientationAttributeAPI)
    assert field.HasAPI(vol.ParticleFieldScaleAttributeAPI)
    assert field.HasAPI(vol.ParticleFieldOpacityAttributeAPI)
    assert field.HasAPI(vol.ParticleFieldSphericalHarmonicsAttributeAPI)
    assert field.HasAPI(vol.ParticleFieldRadianceBaseAPI)
    assert constant.HasAPI(vol.ParticleFieldKernelConstantSurfletAPI)
    assert constant.HasAPI(vol.ParticleFieldKernelBaseAPI)
    assert ellipsoid.HasAPI(vol.ParticleFieldKernelGaussianEllipsoidAPI)
    assert ellipsoid.HasAPI(vol.ParticleFieldKernelBaseAPI)
    assert splat.GetPrim().HasAPI(vol.ParticleFieldKernelGaussianEllipsoidAPI)
    assert splat.GetPrim().HasAPI(vol.ParticleFieldPositionAttributeAPI)
    assert splat.GetPrim().HasAPI(vol.ParticleFieldRadianceBaseAPI)
    _close(list(vol.ParticleFieldOpacityAttributeAPI(field).GetOpacitiesAttr().Get()), [0.25, 0.5] if overridden else [1, 0.5])
    assert vol.ParticleFieldSphericalHarmonicsAttributeAPI(field).GetRadianceSphericalHarmonicsDegreeAttr().Get() == 0
    assert str(splat.GetProjectionModeHintAttr().Get()) == ("tangential" if overridden else "perspective")
    assert str(splat.GetSortingModeHintAttr().Get()) == "zDepth"


def _credits(world, media, modern: bool, overridden: bool, sdf) -> None:
    creator = world.GetAttribute("authorship:primary:creator")
    description = world.GetAttribute("authorship:primary:description")
    assert creator.IsCustom() is False and creator.GetVariability() == sdf.VariabilityUniform
    assert list(creator.Get()) == ["Studio"]
    assert description.Get() == ("Revised credits" if overridden else "Domain schema stage")
    assert "AuthorshipAPI:primary" in _schema_tokens(world)
    if modern:
        authored = media.AuthorshipAPI(world, "primary")
        assert list(authored.GetCreatorAttr().Get()) == ["Studio"]
        assert authored.GetDescriptionAttr().Get() == description.Get()
        assert authored.GetSoftwarePackageAttr().Get() == "Blinder"


def _schema_tokens(prim) -> set[str]:
    opinion = prim.GetMetadata("apiSchemas")
    tokens = {str(item) for item in prim.GetAppliedSchemas()}
    prepended = getattr(opinion, "prependedItems", None)
    explicit = getattr(opinion, "explicitItems", None)
    if prepended is None and explicit is None:
        tokens.update(str(item) for item in opinion)
        return tokens
    for values in (prepended, explicit, getattr(opinion, "appendedItems", None)):
        if values:
            tokens.update(str(item) for item in values)
    return tokens


def usd_collection_targets(stage, path: str):
    from pxr import Usd

    return Usd.CollectionAPI(stage.GetPrimAtPath(path), "colliders").GetIncludesRel().GetTargets()


def _expect(fn, text: str) -> None:
    try:
        fn()
    except ValueError as exc:
        if text not in str(exc):
            raise AssertionError(f"{exc} does not contain {text!r}") from exc
        return
    raise AssertionError(f"expected ValueError containing {text!r}")


def _close(got, want, tol: float = 1e-5) -> None:
    if isinstance(want, (list, tuple)):
        got_items = list(got)
        assert len(got_items) == len(want), (got_items, want)
        for item, expected in zip(got_items, want):
            _close(item, expected, tol)
        return
    assert abs(float(got) - float(want)) < tol, (got, want)


if __name__ == "__main__":
    from agent_e2e_test import McpClient

    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--usd-python", action="append", default=[])
    args = parser.parse_args()
    code = f"import runpy; tests = runpy.run_path({str(Path(__file__).resolve())!r});"
    runtime = [args.binary, "--python-exit-code", "1", "--python-expr"]
    subprocess.run([*runtime, code + "tests['exercise']()"], check=True, timeout=120)
    with tempfile.TemporaryDirectory() as tmp:
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            _scene(client, Path(tmp))
        finally:
            client.close()
        readers = [[python, "-c"] for python in args.usd_python] or [runtime]
        for reader in readers:
            subprocess.run([*reader, code + f"tests['read_back']({tmp!r})"], check=True, timeout=180)

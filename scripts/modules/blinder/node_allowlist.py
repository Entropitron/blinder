# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Node types the agent compiler and introspect will accept.

Shader nodes are an explicit set: the materials, lighting, and USD paths
Blinder builds, plus the procedural presets and preview shaders the tests
already compile. Geometry and function nodes stay available except the
hair and curves, volume, grease-pencil, and simulation-zone groups.
Texture and compositor nodes are not part of the agent path.
"""

from __future__ import annotations

_STRUCTURAL_NODE_TYPES = frozenset(
    {
        "NodeFrame",
        "NodeGroupInput",
        "NodeGroupOutput",
        "NodeReroute",
        "ShaderNodeGroup",
        "GeometryNodeGroup",
    }
)

_ALLOWED_SHADER_NODES = frozenset(
    {
        "ShaderNodeAmbientOcclusion",
        "ShaderNodeBackground",
        "ShaderNodeBsdfDiffuse",
        "ShaderNodeBsdfPrincipled",
        "ShaderNodeBump",
        "ShaderNodeEmission",
        "ShaderNodeHueSaturation",
        "ShaderNodeMapping",
        "ShaderNodeMath",
        "ShaderNodeMix",
        "ShaderNodeNewGeometry",
        "ShaderNodeNormalMap",
        "ShaderNodeObjectInfo",
        "ShaderNodeOutputMaterial",
        "ShaderNodeOutputWorld",
        "ShaderNodeSeparateColor",
        "ShaderNodeTexBrick",
        "ShaderNodeTexChecker",
        "ShaderNodeTexCoord",
        "ShaderNodeTexEnvironment",
        "ShaderNodeTexImage",
        "ShaderNodeTexNoise",
        "ShaderNodeTexSky",
        "ShaderNodeTexWave",
        "ShaderNodeValToRGB",
        "ShaderNodeVectorMath",
        "ShaderNodeWireframe",
    }
)


def geometry_node_is_kept(node_type: str) -> bool:
    """Hair, curves, volume grids, grease pencil, and simulation zones are outside the agent path."""
    if any(
        token in node_type
        for token in ("GreasePencil", "Volume", "Hair", "Curve", "Spline", "NURBS")
    ):
        return False
    if node_type in {"GeometryNodeSimulationInput", "GeometryNodeSimulationOutput"}:
        return False
    if "SDF" in node_type:
        return False
    if "Grid" in node_type and "MeshGrid" not in node_type:
        return False
    return True


def node_type_allowed(node_type: str) -> bool:
    if node_type in _STRUCTURAL_NODE_TYPES:
        return True
    if node_type.startswith("ShaderNode"):
        return node_type in _ALLOWED_SHADER_NODES
    if node_type.startswith(("GeometryNode", "FunctionNode")):
        return geometry_node_is_kept(node_type)
    return False

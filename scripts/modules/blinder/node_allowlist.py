# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Node types the agent compiler and introspect will accept.

Every registered shader node is allowed, including import, export, authoring,
and niche types. Geometry and function nodes stay available except the
hair and curves, volume, grease-pencil, and simulation-zone groups.
Texture nodes are not part of the agent path. Still-image compositor
nodes are. Movie clip, tracking, sequencer, and time nodes stay out.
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
        "ShaderNodeAddShader",
        "ShaderNodeAmbientOcclusion",
        "ShaderNodeAttribute",
        "ShaderNodeBackground",
        "ShaderNodeBevel",
        "ShaderNodeBlackbody",
        "ShaderNodeBrightContrast",
        "ShaderNodeBsdfAnisotropic",
        "ShaderNodeBsdfDiffuse",
        "ShaderNodeBsdfGlass",
        "ShaderNodeBsdfGlossy",
        "ShaderNodeBsdfHair",
        "ShaderNodeBsdfHairPrincipled",
        "ShaderNodeBsdfMetallic",
        "ShaderNodeBsdfPrincipled",
        "ShaderNodeBsdfRayPortal",
        "ShaderNodeBsdfRefraction",
        "ShaderNodeBsdfSheen",
        "ShaderNodeBsdfToon",
        "ShaderNodeBsdfTranslucent",
        "ShaderNodeBsdfTransparent",
        "ShaderNodeBump",
        "ShaderNodeCameraData",
        "ShaderNodeClamp",
        "ShaderNodeCombineXYZ",
        "ShaderNodeDisplacement",
        "ShaderNodeEeveeSpecular",
        "ShaderNodeEmission",
        "ShaderNodeFloatCurve",
        "ShaderNodeFresnel",
        "ShaderNodeGamma",
        "ShaderNodeHairInfo",
        "ShaderNodeHoldout",
        "ShaderNodeHueSaturation",
        "ShaderNodeInvert",
        "ShaderNodeLayerWeight",
        "ShaderNodeLightAccumulation",
        "ShaderNodeLightEvaluation",
        "ShaderNodeLightFalloff",
        "ShaderNodeLightInfo",
        "ShaderNodeLightIterInternalInput",
        "ShaderNodeLightIterInternalOutput",
        "ShaderNodeLightPath",
        "ShaderNodeMapRange",
        "ShaderNodeMapping",
        "ShaderNodeMath",
        "ShaderNodeMix",
        "ShaderNodeMixRGB",
        "ShaderNodeMixShader",
        "ShaderNodeNewGeometry",
        "ShaderNodeNormal",
        "ShaderNodeNormalMap",
        "ShaderNodeObjectInfo",
        "ShaderNodeOutputAOV",
        "ShaderNodeOutputLineStyle",
        "ShaderNodeOutputMaterial",
        "ShaderNodeOutputWorld",
        "ShaderNodeParticleInfo",
        "ShaderNodePointInfo",
        "ShaderNodeRGB",
        "ShaderNodeRGBCurve",
        "ShaderNodeRGBToBW",
        "ShaderNodeRadialTiling",
        "ShaderNodeScript",
        "ShaderNodeSeparateColor",
        "ShaderNodeSeparateXYZ",
        "ShaderNodeShaderToRGB",
        "ShaderNodeShadowRaycast",
        "ShaderNodeSqueeze",
        "ShaderNodeSubsurfaceScattering",
        "ShaderNodeTangent",
        "ShaderNodeTexBrick",
        "ShaderNodeTexChecker",
        "ShaderNodeTexCoord",
        "ShaderNodeTexEnvironment",
        "ShaderNodeTexGabor",
        "ShaderNodeTexGradient",
        "ShaderNodeTexIES",
        "ShaderNodeTexImage",
        "ShaderNodeTexMagic",
        "ShaderNodeTexNoise",
        "ShaderNodeTexSky",
        "ShaderNodeTexVoronoi",
        "ShaderNodeTexWave",
        "ShaderNodeTexWhiteNoise",
        "ShaderNodeUVAlongStroke",
        "ShaderNodeUVMap",
        "ShaderNodeValToRGB",
        "ShaderNodeValue",
        "ShaderNodeVectorCurve",
        "ShaderNodeVectorDisplacement",
        "ShaderNodeVectorMath",
        "ShaderNodeVectorRotate",
        "ShaderNodeVectorTransform",
        "ShaderNodeVertexColor",
        "ShaderNodeVolumeAbsorption",
        "ShaderNodeVolumeCoefficients",
        "ShaderNodeVolumeInfo",
        "ShaderNodeVolumePrincipled",
        "ShaderNodeVolumeScatter",
        "ShaderNodeWavelength",
        "ShaderNodeWireframe",
    }
)


# Video, tracking, and time nodes. Their implementations stay deleted.
_DROPPED_COMPOSITOR_NODES = frozenset(
    {
        "CompositorNodeKeyingScreen",
        "CompositorNodeMovieClip",
        "CompositorNodeMovieDistortion",
        "CompositorNodePlaneTrackDeform",
        "CompositorNodeSceneTime",
        "CompositorNodeSequencerStripInfo",
        "CompositorNodeStabilize",
        "CompositorNodeTime",
        "CompositorNodeTrackPos",
    }
)


_HAIR_CURVE_NODES = {
    "GeometryNodeDeformCurvesOnSurface",
    "GeometryNodeInterpolateCurves",
}


def geometry_node_is_kept(node_type: str) -> bool:
    """Hair, volume grids, grease pencil, and simulation zones are outside the agent path.

    Curve, spline, and NURBS nodes stay. Only the hair-grooming curve nodes are dropped.
    """
    if node_type in _HAIR_CURVE_NODES:
        return False
    if any(token in node_type for token in ("GreasePencil", "Volume", "Hair")):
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
    if node_type.startswith("CompositorNode"):
        return node_type not in _DROPPED_COMPOSITOR_NODES
    return False

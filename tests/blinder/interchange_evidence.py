# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fixture-scoped evidence. Never infer authoring from preservation, or playback from validation."""

from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
OPERATIONS = ("read", "inspect", "edit", "create", "write", "preserve", "validate", "playback")
MORPH_READERS = {"gltf-validator": "validate", "three": "playback", "@babylonjs/core": "playback", "godot": "playback"}


class Check(NamedTuple):
    suite: str
    scope: str
    direct: str
    consumers: dict[str, str]
    gate: tuple[str, ...] = ()
    feature: str | None = None


# Tag only the subject actually exercised by these operations. Split a row if
# the independently checked behavior differs. Untagged cases remain in v1.
CHECKS = (
    Check("gltf_core", "glTF 2.0: sparse/interleaved POSITION in GLB, data URI and external buffer; posed samples",
          "read inspect playback", {"gltf-validator": "validate"}, feature="gltf.accessor.sparse"),
    *(Check("gltf_core", f"glTF 2.0: sparse {part} bufferView and values expanded to dense storage",
            "read inspect write", {"gltf-validator": "validate"}, feature=f"gltf.accessor.sparse.{part}")
      for part in ("indices", "values")),
    Check("gltf_core", "glTF 2.0: raw accessor values unchanged after expansion to dense storage",
          "read write preserve", {}, feature="gltf.accessor"),
    Check("gltf_core", "glTF 2.0: padded MAT2/MAT3 and float MAT4 raw values", "read", {}, feature="gltf.accessor"),
    Check("gltf_core", "glTF 2.0: inspect modes 2–4, load all seven modes and two scenes on dense derivatives",
          "inspect write", {"gltf-validator": "validate", "three": "read"}, feature="gltf.mesh.primitive"),
    *(Check("gltf_core", f"glTF 2.0: core {subject} schema fields round-tripped in strict GLB derivation",
            "read inspect edit write preserve", {"gltf-validator": "validate", "three": "read"},
            feature=f"gltf.{subject}")
      for subject in ("glTF", "asset", "scene", "node", "mesh", "buffer", "bufferView",
                      "glTFid", "glTFProperty", "glTFChildOfRootProperty")),
    Check("gltf_core", "glTF 2.0: node translation and PBR roughness with unrelated animation",
          "edit write", {"gltf-validator": "validate", "three": "playback"}),
    Check("gltf_core", "GLB: opaque vendor extension and unknown chunk during TRS edit",
          "inspect preserve", {}, feature="gltf.extensions"),
    Check("gltf_core", "GLB: preserved extras on core document and nodes during TRS edit",
          "inspect preserve", {}, feature="gltf.extras"),
    Check("gltf_optics", "GLB: static perspective and orthographic projections; loader values, not pixels",
          "inspect edit write preserve", {"gltf-validator": "validate", "three": "read"}, feature="gltf.camera"),
    *(Check("gltf_optics", f"GLB: static {proj} camera projection edited and preserved",
            "inspect edit write preserve", {"gltf-validator": "validate", "three": "read"},
            feature=f"gltf.camera.{proj}")
      for proj in ("perspective", "orthographic")),
    Check("gltf_optics", "KHR_lights_punctual: directional, point and spot parameters on an existing GLB",
          "inspect edit write preserve", {"gltf-validator": "validate", "three": "read"}, feature="KHR_lights_punctual"),
    Check("key_reduce", "GLB: long arcs and STEP holds, normalized weights and inverse binds across two skins",
          "read edit write preserve", {}),
    Check("gltf_core", "EXT_mesh_gpu_instancing: hierarchical TRIANGLES with nonuniform scale and instance IDs",
          "read create write", {"three": "read"}, feature="EXT_mesh_gpu_instancing"),
    Check("gltf_core", "GLB: sparse POSITION rows and five influences across two normalized skin weight sets",
          "read playback", {}, feature="gltf.skin"),
    Check("gltf_core", "EXT_mesh_gpu_instancing: three world positions on transformed instance 4096",
          "read playback", {"three": "playback"}, feature="EXT_mesh_gpu_instancing"),
    Check("delivery", "KHR_materials_variants: select default primitive binding", "edit write preserve", {},
          feature="KHR_materials_variants"),
    Check("gltf_variants", "KHR_materials_variants: append mappings to a separate glTF and preserve external buffer",
          "create write preserve", {}, feature="KHR_materials_variants"),
    Check("gltf_variants", "KHR_materials_variants: GLB fallback, three selectable finishes and reset in Babylon.js",
          "create write preserve", {"gltf-validator": "validate", "@babylonjs/core": "playback"},
          feature="KHR_materials_variants"),
    Check("delivery", "GLB: Godot BulbSocket over 25 poses and switch events driving a socket light",
          "", {"godot": "playback"}),
    Check("delivery", "Godot: lamp switch illuminates a matte card; previous frame and same-pose off controls",
          "", {"godot": "playback"}, ("--render",)),
    Check("delivery_verify",
          "Relocated GLB, game GLB, separate glTF, USDC, USDA and USDZ: receipts, feature counts and runtime bindings",
          "read inspect create write", {}),
    Check("handoff", "GLB: three MCP sessions, relocated recipe, unchanged binary and JSON except image names",
          "read inspect edit create write preserve", {}),
    Check("reference_lamp", "GLB: recovered lamp, collider dimensions, socket transform over 25 poses",
          "create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("reference_lamp", "Godot: projected shade, three poses, unlit Cycles pixel comparison and mirror control",
          "", {"godot": "playback"}),
    Check("reference_project", "GLB: projected sRGB image bytes on baseColorTexture", "create write preserve", {}),
    Check("reference_project", "USDZ: projected PNG bytes in package, binding not checked", "write preserve", {}),
    Check("scan_delivery", "GLB: reduced photometric albedo, normals and measured roughness in the packed green channel",
          "create write preserve", {}),
    Check("scan_delivery", "USDZ: reduced photometric albedo, normal and roughness PNG bytes",
          "write preserve", {}),
    Check("scan_delivery", "USDZ: resolved roughness binding, raw red channel, st primvar and exact packaged bytes",
          "", {"usd-core": "read"}),
    Check("scan_delivery", "Godot: relit game GLB versus tilted geometry and flat controls under four lights",
          "", {"godot": "playback"}),
    Check("scan_delivery", "Godot: packed roughness versus intended and swapped scalar controls under three lights",
          "", {"godot": "playback"}),
    *(Check("gltf_materials", f"KHR_materials_{name}: static factors on GLB, loader values only",
            "inspect create write", {"three": "read", **({"gltf-validator": "validate"}
                                                         if name != "diffuse_roughness" else {})},
            feature=f"KHR_materials_{name}")
      for name in ("clearcoat", "sheen", "specular", "ior", "transmission", "volume", "dispersion",
                   "anisotropy", "iridescence", "emissive_strength", "diffuse_roughness")),
    Check("gltf_materials", "KHR_materials_clearcoat: factor edit preserves texture info, extras and requirement",
          "edit write preserve", {}, feature="KHR_materials_clearcoat"),
    Check("gltf_extensions", "KHR_materials_diffuse_transmission: static factor and tint on GLB in Babylon.js",
          "inspect create edit write preserve", {"gltf-validator": "validate", "@babylonjs/core": "read"},
          feature="KHR_materials_diffuse_transmission"),
    *(Check("gltf_extensions", f"KHR_node_{flag}: node interactivity flag on GLB in Babylon.js",
            "inspect create edit write preserve", {"gltf-validator": "validate", "@babylonjs/core": "read"},
            feature=f"KHR_node_{flag}")
      for flag in ("visibility", "selectability", "hoverability")),
    Check("gltf_extensions", "KHR_xmp_json_ld: asset and node XMP packets preserved and loaded in Babylon.js",
          "inspect create edit write preserve", {"gltf-validator": "validate", "@babylonjs/core": "read"},
          feature="KHR_xmp_json_ld"),
    Check("gltf_extensions", "EXT_texture_webp: WebP deliverable export, validator check and realtime texture audit",
          "create write inspect", {"gltf-validator": "validate"}, feature="EXT_texture_webp"),
    Check("gltf_khronos_remaining", "KHR_materials_retroreflection: factor, roughness, and texture on a GLB",
          "read inspect create edit write preserve", {}, feature="KHR_materials_retroreflection"),
    Check("gltf_khronos_remaining", "KHR_gaussian_splatting: POINTS kernel and splat attributes on a GLB",
          "read inspect create edit write preserve", {"three": "read"}, feature="KHR_gaussian_splatting"),
    Check("gltf_khronos_remaining", "KHR_interactivity: behavior graph declarations, nodes, and events on a GLB",
          "read inspect create edit write preserve", {"@babylonjs/core": "read"}, feature="KHR_interactivity"),
    Check("gltf_vendor_archived", "KHR_materials_pbrSpecularGlossiness: factors on a GLB, validator schema and Babylon.js values",
          "read inspect create edit write preserve",
          {"gltf-validator": "validate", "@babylonjs/core": "read"}, feature="KHR_materials_pbrSpecularGlossiness"),
    Check("gltf_vendor_archived", "KHR_techniques_webgl: programs and material technique preserved across unrelated edits",
          "read inspect write preserve", {}, feature="KHR_techniques_webgl"),
    Check("gltf_vendor_archived", "KHR_xmp: legacy packets preserved across a child translation and migrated",
          "read inspect edit write preserve", {}, feature="KHR_xmp"),
    Check("gltf_vendor_archived", "KHR_xmp_json_ld: legacy packets copied and packet indices retargeted",
          "create write", {}, feature="KHR_xmp_json_ld"),
    *(Check("gltf_vendor_archived", f"{name}: payload authored, one field edited, and preserved across a child translation",
            "read inspect create edit write preserve", {}, feature=name)
      for name in (
          "ADOBE_materials_clearcoat_specular", "ADOBE_materials_clearcoat_tint", "ADOBE_materials_thin_transparency",
          "AGI_articulations", "AGI_stk_metadata", "CESIUM_primitive_outline",
          "EXT_lights_ies", "EXT_lights_image_based", "EXT_mesh_manifold", "EXT_mesh_primitive_edge_visibility",
          "EXT_mesh_primitive_restart", "EXT_texture_astc", "FB_geometry_metadata", "GRIFFEL_bim_data",
          "MPEG_accessor_timed", "MPEG_animation_timing", "MPEG_audio_spatial", "MPEG_buffer_circular", "MPEG_media",
          "MPEG_mesh_linking", "MPEG_scene_dynamic", "MPEG_texture_video", "MPEG_viewport_recommended",
          "MSFT_lod", "MSFT_packing_normalRoughnessMetallic", "MSFT_packing_occlusionRoughnessMetallic",
          "MSFT_texture_dds", "NV_materials_mdl")),
    Check("gltf_vendor_archived", "GODOT_single_root: extensionsUsed flag created and preserved across a child translation",
          "read inspect create write preserve", {}, feature="GODOT_single_root"),
    Check("gltf_texture_transform", "KHR_texture_transform: GLB and separate glTF, five core slots, UV matrices only",
          "read inspect create edit write preserve", {"gltf-validator": "validate", "three": "read"},
          feature="KHR_texture_transform"),
    *(Check("gltf_texture_transform", f"glTF 2.0: core {subject} bindings preserved across strict derivation",
            "read inspect edit write preserve", {"gltf-validator": "validate", "three": "read"},
            feature=f"gltf.{subject}")
      for subject in ("material", "material.pbrMetallicRoughness", "material.textureInfo",
                      "material.normalTextureInfo", "material.occlusionTextureInfo",
                      "texture", "sampler", "image")),
    Check("uv_layers", "GLB: two face-corner UV sets, seam and V conversion before and after recipe restart",
          "create write", {}, feature="gltf.mesh.primitive"),
    Check("uv_layers", "USDA and USDC: two named indexed faceVarying texture-coordinate sets and a narrow seam",
          "create write", {"usd-core": "read"}, feature="usd.PrimvarsAPI"),
    Check("gltf_animation", "glTF 2.0: STEP scale, CUBICSPLINE translation, LINEAR quaternion and morph weights",
          "read create write playback", {"gltf-validator": "validate", "@babylonjs/core": "playback"},
          feature="gltf.animation"),
    *(Check("gltf_animation", f"glTF 2.0: native animation {part} targeting node TRS and morph weights",
            "read create write playback", {"gltf-validator": "validate", "@babylonjs/core": "playback"},
            feature=f"gltf.animation.{part}")
      for part in ("channel", "channel.target")),
    *(Check("gltf_animation", f"KHR_animation_pointer: {scope}", "read create write playback",
            {"gltf-validator": "validate", "@babylonjs/core": "playback"}, feature="KHR_animation_pointer")
      for scope in ("linear metallic-roughness roughnessFactor",
                    "LINEAR perspective yfov, LINEAR punctual color and STEP intensity; loader values only",
                    "cubic RGBA, metallic, roughness, emission, point color and intensity, vertical FOV and holds")),
    Check("gltf_cubic_import", "GLB: signed cubic joint, two morphs, translation and scale, 121 world-space poses",
          "read playback", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.animation.sampler"),
    Check("gltf_cubic_import", "GLB: LINEAR half-turn, hold and reversal, native and imported rigid and skinned vertices",
          "read playback", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.animation.sampler"),
    Check("gltf_cubic_import", "GLB: ACTIONS re-export, signed joint and fitted spherical arcs at 121 poses",
          "read write playback", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.animation.sampler"),
    Check("gltf_cubic_import", "EXT_meshopt_compression: exact cubic rotation rows and times; posed skin and morphs",
          "read write preserve playback", {"meshoptimizer": "read", "three": "playback"},
          feature="EXT_meshopt_compression"),
    Check("gltf_vertex_skin", "GLB: node morph override before two-joint skinning with inverse binds and a moving parent",
          "read playback", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.skin"),
    Check("gltf_bone_scale", "GLB: off-axis parent and leaf scale, including anisotropic cubic slopes",
          "read playback", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.skin"),
    Check("gltf_quantization", "KHR_mesh_quantization: normalized BYTE/SHORT positions and normals, UVs and BYTE morph",
          "read", {"gltf-validator": "validate", "three": "read"}, feature="KHR_mesh_quantization"),
    Check("gltf_basisu", "KHR_texture_basisu: ETC1S color, GLB, data URI, external image and PNG fallback",
          "read create write", {}, feature="KHR_texture_basisu"),
    Check("gltf_basisu", "KHR_texture_basisu: ETC1S and UASTC stored mip costs in actor and world budgets",
          "inspect", {}, feature="KHR_texture_basisu"),
    Check("gltf_basisu", "KHR_texture_basisu: generated ETC1S color/alpha and UASTC normal pyramids through 1x1",
          "create write", {"three": "read"}, feature="KHR_texture_basisu"),
    Check("gltf_basisu", "KHR_texture_basisu: Basis WASM RGBA8 pixels and BC7/ETC2/ASTC 4x4/RGBA8 mip byte counts",
          "", {"three": "read"}, feature="KHR_texture_basisu"),
    Check("meshopt", "EXT_meshopt_compression: native sphere, positions and triangle count",
          "read inspect create write", {}, feature="EXT_meshopt_compression"),
    Check("meshopt", "EXT_meshopt_compression: compare decoded sphere positions and indices with Three.js",
          "read", {"three": "read"}, ("--consumers",), feature="EXT_meshopt_compression"),
    Check("meshopt", "EXT_meshopt_compression: WASM attribute and index streams",
          "read", {"meshoptimizer": "read"}, ("--consumers",), feature="EXT_meshopt_compression"),
    Check("meshopt", "KHR_meshopt_compression: encoded attribute and index streams including COLOR",
          "read", {"meshoptimizer": "read"}, ("--consumers",), feature="KHR_meshopt_compression"),
    Check("usd_stack", "KHR_draco_mesh_compression: native sphere round-trip", "read create write", {},
          ("--require-full",), feature="KHR_draco_mesh_compression"),
    Check("draco", "KHR_draco_mesh_compression: paged position, normal, UV and index rows and vertex probes",
          "create write inspect read", {"three": "read"}, feature="KHR_draco_mesh_compression"),
    Check("draco_budget", "KHR_draco_mesh_compression: shared descriptors, triangle budgets and static bounds",
          "read inspect", {}, feature="KHR_draco_mesh_compression"),
    Check("fit_occlusion", "KHR_draco_mesh_compression: post-export instrument silhouette in a held-out view",
          "create write read", {}, feature="KHR_draco_mesh_compression"),
    Check("fit_occlusion", "USD: instrument silhouette after USDA, USDC and USDZ export; sampled instances and points",
          "create write read playback", {}),
    Check("fit_occlusion", "USDA: inherited skeleton, geometry bind offset and reordered subset of blend channels",
          "read playback", {}, feature="usd.SkelBindingAPI"),
    Check("fit_occlusion", "USDA: simultaneous expression and joint rotation, analytic pixels at half time",
          "read playback", {}, feature="usd.SkelAnimation"),
    Check("fit_occlusion", "USDA: mapped blend offsets before skinning and rejection of missing targets",
          "read playback", {}, feature="usd.BlendShape"),
    Check("fit_occlusion", "USDA: new rest-based action with local translation, rotation, scale and shape weights",
          "create write playback", {}, feature="usd.SkelAnimation"),
    Check("fit_occlusion", "USDA: bind an alternate action without changing the source rig",
          "edit write playback", {}, feature="usd.SkelBindingAPI"),
    Check("usd_stack", "MaterialX: local standard surface discovery in Python and OpenUSD; GLSL source, not rendering",
          "read create", {}, ("--require-full",), feature="usd.materialx"),
    Check("stage_edits", "OpenUSD: sparse opinions, layer strength, variant selection, relationships, samples",
          "read inspect edit write preserve", {}, feature="usd.variant-selection"),
    Check("usd_author", "USD: mixed-rate sublayers, distinct display rate, reversed strength and composed sample times",
          "read inspect create write preserve", {"usd-core": "playback"}, feature="usd.sublayers"),
    *(Check("usd_reference", f"USD: {scope}", "read inspect create write playback",
            {"usd-core": "read playback"}, feature=f"usd.{name}")
      for name, scope in (("references", "relative USDA reference with stronger local custom attributes"),
                          ("payloads", "relocated USDC payload targeting the default prim, unloaded then loaded in OpenUSD"),
                          ("layer-offsets", "nested rate conversions, authored and effective offsets and eight seeks"))),
    Check("usd_author", "USDA: indexed UVs, colors, points, linear curves, lights, camera, relationships, sampled transforms",
          "read inspect create write", {"usd-core": "playback validate"}),
    *(Check("usd_author", f"USDA: {kind} {scope}", "create write",
            {"usd-core": "read validate"}, feature=f"usd.{kind}")
      for kind, scope in (("RectLight", "extent, color temperature and static transform"),
                          ("SphereLight", "radius, energy, color and position"),
                          ("DistantLight", "angle and color"),
                          ("Camera", "perspective, orientation, focal length and clipping range"),
                          ("PrimvarsAPI", "indexed UVs and vertex colors"))),
    Check("usd_author", "USDA: DiskLight extent, color temperature and sampled transform",
          "create write", {"usd-core": "read playback validate"}, feature="usd.DiskLight"),
    *(Check("usd_author", f"USDA: {kind} {scope}", "create write",
            {"usd-core": "read validate"}, feature=f"usd.{kind}")
      for kind, scope in (("Sphere", "radius and enclosing static extent"),
                          ("Plane", "axis, width, length and computed extent"),
                          ("Cone", "axis, height, radius and computed extent"),
                          ("Cylinder", "axis, height, radius and computed extent"),
                          ("Capsule", "axis, height, radius and computed extent"),
                          ("Capsule_1", "axis, height, asymmetric radii and computed extent"),
                          ("CylinderLight", "length, radius, treatAsLine and computed extent"),
                          ("DomeLight", "texture file, format, guide radius and intensity"),
                          ("DomeLight_1", "texture file, format, pole axis and guide radius"))),
    Check("usd_author", "USDA: Cube sampled dimensions, LIVRPS composition and refreshed override extent",
          "create edit write", {"usd-core": "read playback validate"}, feature="usd.Cube"),
    Check("usd_author", "USDA: Cylinder_1 asymmetric radii and sampled extents",
          "create write", {"usd-core": "read playback validate"}, feature="usd.Cylinder_1"),
    Check("usd_author", "USDA: Class inherits arc beating specializes and yielding to local custom attributes",
          "create write", {"usd-core": "read validate"}, feature="usd.inherits"),
    Check("usd_author", "USDA: Class specializes arc providing fallback custom attributes beneath inherits",
          "create write", {"usd-core": "read validate"}, feature="usd.specializes"),
    Check("usd_author", "USDA: pinned B-spline and Catmull-Rom point, tangent and width samples; OpenUSD segment counts",
          "read create write", {"usd-core": "read validate"}, feature="usd.BasisCurves"),
    Check("usd_curves", "USDA and USDC: open and periodic cubic curves, segment counts, widths and extent containment",
          "read create write", {"usd-core": "read validate"}, feature="usd.BasisCurves"),
    Check("usd_curves", "USDA and USDC: periodic linear strands with shared or separate varying width endpoints",
          "read create write", {"usd-core": "read validate"}, feature="usd.BasisCurves"),
    Check("usd_author", "USDC: static triangle, rectangular and disk lights, Z up, centimetres, custom frame rate",
          "create write", {"usd-core": "read validate"}, feature="usd.Mesh"),
    Check("usd_clips", "USD: relocated point cache, defaults, negative times and bounded seeks; validator errors only",
          "read create write validate playback", {"usd-core": "playback validate"}, feature="usd.ClipsAPI"),
    Check("usd_clips", "USDZ to loose coat clips: relocated stage and runtime sidecar",
          "read create write validate", {}, feature="usd.ClipsAPI"),
    Check("usd_clips", "USD: compare coat clip joint transforms and skinned vertices with the original",
          "", {"usd-core": "playback"}, feature="usd.ClipsAPI"),
    Check("usd_clips", "USDZ: standalone courier value clips, digest and runtime sidecar",
          "read create write", {}, feature="usd.package"),
    Check("usd_clips", "USDZ: compare standalone courier package at 97 skinned poses",
          "", {"usd-core": "playback"}, feature="usd.package"),
    Check("usd_clips", "USDZ: packaged value clips as a nested payload, unchanged inner bytes and sampled pelvis",
          "read create write preserve playback", {}, feature="usd.package"),
    Check("usd_clips", "USDZ: 38 skinned points across 97 poses in loose, packaged and payload-mounted clips",
          "read playback", {}, feature="usd.SkelRoot"),
    Check("usd_clips", "USDZ: replace stale SkelRoot extents and bound edited coat, eyes and a rigid attachment",
          "edit write playback", {"usd-core": "read playback"}, feature="usd.SkelRoot"),
    Check("usd_clips", "USD: named joint and expression edits over clips, local channels and relocated animation",
          "read inspect edit write playback", {"usd-core": "playback"}, feature="usd.SkelAnimation"),
    *(Check("usd_clips", "USDZ: rig translated meshes with two joints, weighted points and a rigid attachment",
            "create write playback", {"usd-core": "playback"}, feature="usd." + schema)
      for schema in ("SkelRoot", "Skeleton", "SkelBindingAPI")),
    Check("usd_clips", "USDZ: sparse and dense offsets driven by one expression before skinning",
          "create write playback", {"usd-core": "playback"}, feature="usd.BlendShape"),
    Check("usd_clips", "USDZ: harmonic skin weights across two coincident, disconnected sheets",
          "create write playback", {"usd-core": "read"}, feature="usd.SkelBindingAPI"),
    *(Check("usd_deform", f"USD: fixed-count {kind} animation with sampled extent",
            "create write playback", {"usd-core": "playback"}, feature=f"usd.{kind}")
      for kind in ("Mesh", "Points", "BasisCurves")),
    Check("usd_deform", "USDZ: bind a six-map Preview Surface on a moving clipped mesh",
          "create write", {}, feature="usd.preview-surface"),
    Check("usd_deform", "USDZ: verify Preview Surface texture hashes and color spaces",
          "", {"usd-core": "read"}, feature="usd.preview-surface"),
    Check("usd_deform", "USDZ: moved package, stage validation and interpolated clip points",
          "read create write validate playback", {"usd-core": "read playback"}, feature="usd.package"),
    Check("usd_morph", "USDZ point cache to GLB: morph positions and smooth normals at keys and midpoints",
          "read create write", MORPH_READERS),
    Check("gale", "USDC to GLB: pinned seam, signed weights and eight-target playback at 97 samples",
          "read create write playback", MORPH_READERS, feature="gltf.morph-targets"),
    Check("gale", "GLB reimport: two evaluated surface anchors on signed LINEAR morph weights at 97 samples",
          "read playback", {}),
    Check("usd_morph_topology", "USDA to GLB: reflected winding and smooth normals across an indexed UV seam",
          "read create write", {}),
    Check("usd_finish", "UsdShade: two mesh bindings and a relocated six-map UsdPreviewSurface on a USDC sublayer",
          "read create write", {"usd-core": "read validate"}, feature="usd.preview-surface"),
    Check("usd_finish", "UsdShade: 1 mm leather height range on a reduced six-map finish in a centimetre stage",
          "read create write", {"usd-core": "read validate"}, feature="usd.displacement"),
    Check("usd_subset", "USD: materialBind face partition and a relocated Preview Surface on non-overlapping subsets",
          "read create write preserve", {"usd-core": "read validate"}, feature="usd.GeomSubset"),
    Check("usd_subset", "USD: resolved material bindings on two face subsets", "read create write",
          {"usd-core": "read validate"}, feature="usd.MaterialBindingAPI"),
    Check("leather", "Native USDA, USDC and USDZ: resolved 1 mm displacement network and texture bytes after moving",
          "create write", {"usd-core": "read"}, ("--usd-python",), feature="usd.displacement"),
    Check("leather", "Installed bindings: reopen native USDA, USDC and USDZ displacement networks after moving",
          "create write read", {}, ("--require-native",), feature="usd.displacement"),
    Check("world_playback", "OpenUSD: relocated cell payload load/unload and static bounds",
          "create write", {"usd-core": "playback"}, feature="usd.payloads"),
    Check("world_playback", "OpenUSD: PointInstancer, stable identifiers, collections and incremental cell edits",
          "read create write", {"usd-core": "playback validate"}, feature="usd.PointInstancer"),
    Check("world_playback", "USD: moving masked copies and analytic footprints of 1024 point-instanced arches",
          "read playback", {}, feature="usd.PointInstancer"),
    Check("world_playback", "OpenUSD: static box collision bindings and placement transforms, no simulation",
          "create write", {"usd-core": "read validate"}, feature="usd.PhysicsCollisionAPI"),
    Check("world_playback", "Godot: six meshes, eight static bodies, physics rays, swept boxes, unload and a rejected stale GLB",
          "", {"godot": "playback"}),
    Check("world_playback", "Godot: 3072 part transforms matched to MultiMesh instances",
          "", {"godot": "playback"}, ("--render",)),
    Check("world_playback", "Godot: rendered draw counts and seven successive route steps",
          "", {"godot": "playback"}, ("--render",)),
    Check("street", "OpenUSD: three point cells and three referenced cells, 16 point IDs and 33 collision boxes",
          "create write", {"usd-core": "read"}),
    Check("street", "Godot: facade edit in a six-cell street, retained pavement, physics rays and awning pixel change",
          "", {"godot": "playback"}),
    Check("street", "Godot: match six predicted tier sets after a shop edit; compare visible draws and pixels",
          "", {"godot": "playback"}),
    Check("bookshop", "OpenUSD: load and unload furnished and empty shop payloads, collision transforms and dimensions",
          "create write", {"usd-core": "read"}),
    Check("bookshop", "Godot: furnishing update, blocked direct leg, planned detour, floor rays and unload",
          "", {"godot": "playback"}),
    Check("impostor_godot", "Lumen Lane tree: eight prelit views, PNG and JSON digests, held-out Cycles image",
          "create write", {}),
    Check("impostor_capture", "Impostor atlas: reordered external captures, exact RGBA and source preservation",
          "read create write preserve", {}),
    Check("impostor_godot", "Godot: static tree card, azimuth boundaries, held-out silhouette and front tile color",
          "", {"godot": "playback"}),
    Check("impostor_godot", "Godot: game GLB vs two static tree cards, target-renderer captures, draws and held-out pixels",
          "create write", {"godot": "playback"}, ("--godot",)),
    Check("street_actor", "GLB: published courier Walk stride, grip socket and clip duration",
          "read create write", {}),
    Check("street_actor",
          "Godot: courier phase, socket, planted contacts and swing lift while static cells stream, no pixels",
          "", {"godot": "playback"}),
    Check("traffic", "Actor layer: loop seams, moving and static proxy clearance, budgets and reproducible manifest",
          "read create write", {}),
    Check("traffic", "Van GLB: four wheel pivots and travel per revolution",
          "", {"gltf-validator": "validate", "three": "playback"}),
    Check("traffic", "Godot: independent courier and vehicle motion, shared resources and rejected stale remount",
          "", {"godot": "playback"}),
    Check("world_hlod",
          "GLB: point-cell positions, normals and colors; one primitive for two arches, two for distinct roughness",
          "create write inspect", {}),
    Check("world_hlod", "GLB: HLOD mesh count, positions and vertex colors, no pixels",
          "", {"gltf-validator": "validate", "three": "read"}),
    Check("world_hlod", "Godot: compare rendered silhouette, colors and draws for the two-arch bake",
          "", {"godot": "playback"}),
    Check("world_lod", "Godot: two-cell distance thresholds, wrong inputs, atomic rollback, retry and unload",
          "", {"godot": "playback"}),
    Check("drafting_lamp",
          "GLB: Godot headless Reach and Return joint and socket samples for game and mobile, no draw counts or pixels",
          "", {"godot": "playback"}),
    Check("drafting_lamp",
          "GLB: Godot draw counts, loop closure and paired foreground pixels for game and mobile",
          "", {"godot": "playback"}, ("--render",)),
    Check("morph_clips", "GLB: reduced fractional-rate transform and morph takes, sampler durations and reimported keys",
          "read inspect create write", {}),
    Check("morph_clips", "USDZ: UsdSkel blend shapes attached to a moving head at 24 and 30000/1001 fps",
          "create write", {"usd-core": "playback"}, feature="usd.BlendShape"),
    Check("morph_clips", "USDZ: fractional-frame moving-head masks compared with the GLB in a calibrated camera",
          "read playback", {}, feature="usd.BlendShape"),
    Check("courier_coat", "GLB: identical coat deformation on two body tiers, heel roll, yoke attachment and eye shapes",
          "read inspect create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("courier_coat", "GLB: reduced coat surface error in both directions, two clips and a wrong-clip control",
          "read playback", {"three": "playback"}, feature="gltf.skin"),
    Check("courier_coat", "USDZ: weighted coat, 49 baked world-space poses and yoke attachment",
          "create write", {"usd-core": "playback"}),
    Check("courier_coat", "USDZ: direct joint evaluation across 97 poses and side-view comparison to two GLB clips",
          "read playback", {}, feature="usd.Skeleton"),
    Check("courier_coat", "Godot: rendered clips, eye shapes and 50 baked coat poses compared with USDZ",
          "", {"godot": "playback"}, ("--usd-python", "--godot")),
    Check("gait", "GLB: retargeted Walk/Wave, leg binds, planted shoe vertices, bag socket and expressions",
          "read create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("gait", "GLB: reduced animation keys, protected frames and dense vs compact posed vertices",
          "create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("sable_mobile", "GLB: reduced courier geometry, attachments, facial shapes, planted feet and eight surface poses",
          "create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("sable_mobile", "USDZ: relocated reduced courier, triangle counts per material, sockets and baked eye shapes",
          "create write", {"usd-core": "playback"}, ("--usd-python",)),
    Check("sable_mobile", "Godot: courier geometry tiers, loop seams, silhouettes and linear colors over 50 paired poses",
          "", {"godot": "playback"}),
    Check("courier_style", "GLB: baked unlit palette binding, Three.js MeshBasicMaterial, no pixels",
          "create write", {"gltf-validator": "validate", "three": "read"}, feature="KHR_materials_unlit"),
    Check("courier_style", "GLB: skinned and morphed courier before and after portable unlit band baking",
          "create write", {"gltf-validator": "validate", "three": "playback"}, feature="gltf.skin"),
    Check("courier_style", "Godot: reversible bindings, palette, relighting, outlines and reverse pose replay",
          "", {"godot": "playback"}),
    Check("gait", "glTF: external buffer and node weight defaults when a clip omits a morph track", "read", {}),
    Check("gait", "USDZ: retargeted pivots, feet and facial shapes over the combined 49-frame take",
          "create write", {"usd-core": "playback"}),
    Check("quadruped", "GLB: 25 joints, locked paw vertices, Walk and Idle, streamed stride and attachments",
          "create write inspect", {"gltf-validator": "validate", "three": "playback"}),
    Check("quadruped", "USDZ: UsdSkel deformation and paw sockets compared with GLB for 49 integral frames",
          "create write", {"usd-core": "playback validate"}, feature="usd.Skeleton"),
    Check("pose_lod", "GLB: retained skin weights, contacts and bidirectional surface samples over two clips",
          "create write", {"gltf-validator": "validate", "three": "playback"}),
    Check("pose_lod", "USDZ: reduced skin and attachment samples compared against reduced GLB",
          "", {"usd-core": "playback validate"}),
    Check("sonde", "USDZ: isolated six-map asset dependency resolution", "create write", {"usd-core": "validate"}),
    *(Check("usd_geom_lux_shade", scope, "read inspect create edit write preserve",
            {"usd-core": "read validate"}, feature=feature)
      for feature, scope in (
          ("usd.APISchemaBase", "USD: CollectionAPI reports IsAPISchema, IsAppliedAPISchema and IsMultipleApplyAPISchema"),
          ("usd.CollectionAPI", "USD: collection geom expandPrims, includeRoot, includes and excludes, then a sparse includes replacement"),
          ("usd.ColorSpaceAPI", "USD: ColorSpaceAPI name lin_rec709_scene on the component"),
          ("usd.ColorSpaceDefinitionAPI", "USD: ColorSpaceDefinitionAPI studio primaries, white point, gamma and linear bias"),
          ("usd.ModelAPI", "USD: ModelAPI kind hierarchy assembly, group, component and subcomponent"),
          ("usd.Typed", "USD: concrete prims IsA Typed and construct Usd.Typed"),
          ("usd.BackPlateAPI", "USD: BackPlateAPI image, solo plateVisibility and scale tweak on the camera"),
          ("usd.Boundable", "USD: Boundable.ComputeExtent on curves, patch, tet mesh, portal and volume"),
          ("usd.Curves", "USD: Curves curveVertexCounts on NurbsCurves and HermiteCurves"),
          ("usd.GeomModelAPI", "USD: GeomModelAPI drawMode cards and cardGeometry box"),
          ("usd.Gprim", "USD: Gprim on nurbs, hermite, patch, tet mesh, mesh and volume"),
          ("usd.HermiteCurves", "USD: HermiteCurves points, paired tangents, constant width and extent"),
          ("usd.Imageable", "USD: Imageable.ComputeVisibility inherited, including after the guide override"),
          ("usd.MotionAPI", "USD: MotionAPI blur scale, velocity scale and nonlinear samples, with a sparse blur edit"),
          ("usd.NurbsCurves", "USD: NurbsCurves order, knots, ranges, constant width and extent"),
          ("usd.NurbsPatch", "USD: NurbsPatch orders, knots, vertex counts and extent"),
          ("usd.PointBased", "USD: PointBased.GetPointsAttr on curves, patch, tet mesh and mesh"),
          ("usd.Scope", "USD: Scope prims for layout, looks and volumes"),
          ("usd.TetMesh", "USD: TetMesh tetVertexIndices, surface faces, points and extent"),
          ("usd.VisibilityAPI", "USD: VisibilityAPI guide, proxy and render, then a sparse guideVisibility edit"),
          ("usd.Xform", "USD: Xform prims for the assembly, component, subcomponent and light group"),
          ("usd.XformCommonAPI", "USD: XformCommonAPI translate, rotate XYZ, scale, pivot and local-to-world"),
          ("usd.Xformable", "USD: Xformable.ComputeLocalToWorldTransform on the assembly and its descendants"),
          ("usd.ConnectableAPI", "USD: ConnectableAPI on material, shader and node graph, non-applied"),
          ("usd.CoordSysAPI", "USD: CoordSysAPI model binding from the material to the component"),
          ("usd.Material", "USD: Material surface output connected to the preview surface shader"),
          ("usd.NodeDefAPI", "USD: NodeDefAPI ids and implementation source id on shaders, plugin light and plugin filter"),
          ("usd.NodeGraph", "USD: NodeGraph result output connected to the primvar reader"),
          ("usd.Shader", "USD: UsdPreviewSurface and UsdPrimvarReader_float with a string varname"),
          ("usd.BoundableLightBase", "USD: PortalLight IsA BoundableLightBase and ComputeExtent"),
          ("usd.GeometryLight", "USD: GeometryLight geometry target, intensity and filter relationship"),
          ("usd.LightAPI", "USD: LightAPI intensity, shader id and filters on lights, mesh light and volume light"),
          ("usd.LightFilter", "USD: LightFilter shader id on the geometry light child"),
          ("usd.LightListAPI", "USD: LightListAPI cache behavior and light list on the light group"),
          ("usd.ListAPI", "USD: ListAPI cache behavior and light list on the assembly, distinct from LightListAPI"),
          ("usd.MeshLightAPI", "USD: MeshLightAPI intensity and shader id on the card mesh"),
          ("usd.NonboundableLightBase", "USD: GeometryLight IsA NonboundableLightBase"),
          ("usd.PluginLight", "USD: PluginLight node id, intensity and filter relationship"),
          ("usd.PluginLightFilter", "USD: PluginLightFilter shader id and node id under the plugin light"),
          ("usd.PortalLight", "USD: PortalLight width, height and extent"),
          ("usd.ShadowAPI", "USD: ShadowAPI enable, color, distance and falloff on the geometry light"),
          ("usd.ShapingAPI", "USD: ShapingAPI focus, cone angle and softness on the geometry light"),
          ("usd.VolumeLightAPI", "USD: VolumeLightAPI intensity and shader id on the volume"),
          ("usd.Field3DAsset", "USD: Field3DAsset file path, field name, data type and purpose"),
          ("usd.FieldAsset", "USD: FieldAsset filePath, fieldName and fieldDataType on OpenVDB and Field3D"),
          ("usd.FieldBase", "USD: FieldBase on both field prims targeted by the volume"),
          ("usd.OpenVDBAsset", "USD: OpenVDBAsset file path, density field, float data type and fogvolume class"),
          ("usd.Volume", "USD: Volume extent and density and temperature field relationships"),
          ("usd.VolumeFieldAsset", "USD: VolumeFieldAsset on OpenVDB and Field3D prims"),
          ("usd.VolumeFieldBase", "USD: VolumeFieldBase on OpenVDB and Field3D prims"),
      )),
    *(Check(
        "usd_domain_schemas",
        f"USD: {name} created, inspected, sparsely overridden and validated in USDA and USDC",
        "create inspect edit write",
        {"usd-core": "read validate"},
        ("--usd-python",),
        feature=f"usd.{name}",
    ) for name in (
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
    )),
)


INVENTORY = json.loads((HERE / "interchange_inventory.json").read_text())


def catalog_digest():
    """Don't reassign runs to a later specification snapshot or changed test declarations."""
    payload = json.dumps([INVENTORY, CHECKS], sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def _values(flags, name):
    """Collect valid arguments, including the --flag=value spelling."""
    values = []
    for index, arg in enumerate(flags):
        if arg.startswith(name + "="):
            value = arg[len(name)+1:]
        elif arg == name and index + 1 < len(flags):
            value = flags[index+1]
        else:
            continue
        if value and not value.startswith("-"):
            values.append(value)
    return values


def _probe(versions, key, command, first_line=False):
    if key not in versions:
        text = subprocess.check_output(command, text=True).strip()
        versions[key] = text.splitlines()[0] if first_line else text
    return versions[key]


def _readers(result, suite, consumer, versions):
    flags = result.spec.extra_args
    if consumer == "usd-core":
        readers = _values(flags, "--usd-python")
        # Only parsers with argparse's append action exercise every supplied reader.
        if suite not in {"usd_clips", "usd_curves", "usd_reference", "uv_layers", "usd_geom_lux_shade", "usd_domain_schemas"}:
            readers = readers[-1:]
        for python in readers:
            yield _probe(versions, (consumer, python), [
                python, "-c", "from pxr import Usd; print('.'.join(map(str, Usd.GetVersion())))",
            ]) if result.passed else None
    elif consumer == "godot":
        for godot in _values(flags, "--godot")[-1:]:
            yield _probe(versions, (consumer, godot), [godot, "--version"], first_line=True) if result.passed else None
    elif "--consumers" in flags:
        if not result.passed:
            yield None
            return
        if ("node", consumer) not in versions:
            package = HERE / "consumers/node_modules" / consumer / "package.json"
            versions[("node", consumer)] = json.loads(package.read_text())["version"]
        yield versions[("node", consumer)]


def build(results, binary):
    """A skipped, partial or failed invocation must not confer a passing capability."""
    suites = {}
    for result in results:
        path = result.spec.script.resolve()
        if path.parent != HERE or not path.name.endswith("_test.py"):
            continue
        suites.setdefault(path.stem.removesuffix("_test"), []).append(result)
    versions = {}
    records = []
    for check in CHECKS:
        evidence = {name: [] for name in OPERATIONS}
        for result in suites.get(check.suite, []):
            flags = result.spec.extra_args
            if not all(_values(flags, flag) if flag in {"--usd-python", "--godot"}
                       else flag in flags for flag in check.gate):
                continue
            status = "passed" if result.passed else "failed"
            for operation in check.direct.split():
                evidence[operation].append({"status": status, "reader": "blinder"})
            for consumer, operations in check.consumers.items():
                for version in _readers(result, check.suite, consumer, versions):
                    for operation in operations.split():
                        evidence[operation].append({"status": status, "reader": consumer, "version": version})
        for key, items in evidence.items():
            unique = {(item["reader"], item["status"], item.get("version") or ""): item for item in items}
            evidence[key] = [unique[k] for k in sorted(unique)]
        record = {"scope": check.scope, "suite": f"{check.suite}_test.py", "evidence": evidence}
        if check.feature:
            record["feature"] = check.feature
        records.append(record)
    with open(binary, "rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    return {
        "schema": "blinder.interchange-evidence.v1", "executable_sha256": digest, "catalog_sha256": catalog_digest(),
        "scope": "Empty entries are unverified. Results describe fixtures, not registry or device certification. "
                 "A failed suite invalidates its evidence. Executable hash excludes scripts and libraries.",
        "suites_passed": all(result.passed for result in results),
        "checks": records,
    }

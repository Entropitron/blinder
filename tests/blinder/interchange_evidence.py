# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fixture-scoped evidence. Never infer authoring from preservation, or playback from validation."""

from hashlib import file_digest
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
OPERATIONS = ("read", "inspect", "edit", "create", "write", "preserve", "validate", "playback")
MORPH_READERS = {"gltf-validator": "validate", "three": "playback", "@babylonjs/core": "playback", "godot": "playback"}

# suite, scope, directly exercised operations, optional independent consumers and their enabling flags
CHECKS = (
    ("gltf_core", "glTF 2.0: GLB, data URI and external buffer; sparse/interleaved POSITION to dense",
     "read inspect edit write", {"gltf-validator": "validate"}),
    ("gltf_core", "glTF 2.0: padded MAT2/MAT3 and float MAT4 raw values", "read", {}),
    ("gltf_core", "glTF 2.0: two scenes and all seven primitive modes on dense derivatives",
     "inspect write", {"gltf-validator": "validate", "three": "playback"}),
    ("gltf_core", "glTF 2.0: node translation and PBR roughness with unrelated animation",
     "inspect edit write preserve", {"gltf-validator": "validate", "three": "playback"}),
    ("gltf_core", "GLB: opaque vendor extension and unknown chunk during TRS edit", "inspect preserve", {}),
    ("gltf_optics", "GLB: static perspective and orthographic projections; loader values, not pixels",
     "inspect edit write preserve", {"gltf-validator": "validate", "three": "read"}),
    ("gltf_optics", "KHR_lights_punctual: directional, point and spot parameters on an existing GLB",
     "inspect edit write preserve", {"gltf-validator": "validate", "three": "read"}),
    ("key_reduce", "GLB: long arcs and STEP holds, normalized weights and inverse binds across two skins",
     "read edit write preserve", {}),
    ("gltf_core", "EXT_mesh_gpu_instancing: hierarchical TRIANGLES with nonuniform scale and instance IDs",
     "read create write", {"three": "playback"}),
    ("gltf_core", "GLB: sparse POSITION rows and five influences across two normalized skin weight sets",
     "read playback", {}),
    ("gltf_core", "EXT_mesh_gpu_instancing: three world positions on transformed instance 4096",
     "read playback", {"three": "playback"}),
    ("delivery", "KHR_materials_variants: select default primitive binding", "edit write preserve", {}),
    ("gltf_variants", "KHR_materials_variants: append mappings to a separate glTF and preserve external buffer",
     "inspect create edit write preserve", {}),
    ("gltf_variants", "KHR_materials_variants: GLB fallback, three selectable finishes and reset in Babylon.js",
     "inspect create edit write preserve", {"gltf-validator": "validate", "@babylonjs/core": "playback"}),
    ("delivery", "GLB: Godot BulbSocket over 25 poses and switch events driving a socket light",
     "", {"godot": "playback"}),
    ("delivery", "Godot: lamp switch illuminates a matte card; previous frame and same-pose off controls",
     "", {"godot": "playback"}, ("--render",)),
    ("delivery_verify",
     "Relocated GLB, game GLB, separate glTF, USDC, USDA and USDZ: receipts, feature counts and runtime bindings",
     "read inspect create write", {}),
    ("handoff", "GLB: three MCP sessions, relocated recipe, unchanged binary and JSON except image names",
     "read inspect edit create write preserve", {}),
    ("reference_lamp", "GLB: recovered lamp, collider dimensions, socket transform over 25 poses",
     "create write", {"gltf-validator": "validate", "three": "playback"}),
    ("reference_lamp", "Godot: projected shade, three poses, unlit Cycles pixel comparison and mirror control",
     "", {"godot": "playback"}),
    ("reference_project", "GLB: projected sRGB image bytes on baseColorTexture", "create write preserve", {}),
    ("reference_project", "USDZ: projected PNG bytes in package, binding not checked", "write preserve", {}),
    ("scan_delivery", "GLB: reduced photometric albedo and normal PNG bytes in the correct material slots",
     "create write preserve", {}),
    ("scan_delivery", "USDZ: reduced photometric albedo and normal PNG bytes, binding not checked",
     "write preserve", {}),
    ("scan_delivery", "Godot: relit game GLB versus tilted geometry and flat controls under four lights",
     "", {"godot": "playback"}),
    *(("gltf_materials", f"KHR_materials_{name}: static factors on GLB, loader values only",
       "inspect create write", {"three": "read", **({"gltf-validator": "validate"}
                                                     if name != "diffuse_roughness" else {})})
      for name in ("clearcoat", "sheen", "specular", "ior", "transmission", "volume", "dispersion",
                   "anisotropy", "iridescence", "emissive_strength", "diffuse_roughness")),
    ("gltf_materials", "KHR_materials_clearcoat: factor edit preserves texture info, extras and requirement",
     "edit write preserve", {}),
    ("gltf_texture_transform", "KHR_texture_transform: GLB and separate glTF, five core slots, UV matrices only",
     "read inspect create edit write preserve", {"gltf-validator": "validate", "three": "read"}),
    ("gltf_animation", "glTF 2.0: STEP scale, CUBICSPLINE translation, LINEAR quaternion and morph weights",
     "read create write", {"gltf-validator": "validate", "@babylonjs/core": "playback"}),
    ("gltf_animation", "KHR_animation_pointer: linear and cubic metallic-roughness roughnessFactor",
     "read create write", {"@babylonjs/core": "playback"}),
    ("gltf_animation",
     "KHR_animation_pointer: LINEAR perspective yfov, LINEAR punctual color and STEP intensity; loader values only",
     "read create write playback", {"@babylonjs/core": "playback"}),
    ("gltf_animation",
     "KHR_animation_pointer: cubic RGBA, metallic, roughness, emission, point color and intensity, vertical FOV and holds",
     "read create write playback", {"@babylonjs/core": "playback"}),
    ("gltf_cubic_import", "GLB: signed cubic joint, two morphs, translation and scale, 121 world-space poses",
     "read playback", {"gltf-validator": "validate", "three": "playback"}),
    ("gltf_cubic_import", "GLB: LINEAR half-turn, hold and reversal, native and imported rigid and skinned vertices",
     "read playback", {"gltf-validator": "validate", "three": "playback"}),
    ("gltf_vertex_skin", "GLB: node morph override before two-joint skinning with inverse binds and a moving parent",
     "read playback", {"gltf-validator": "validate", "three": "playback"}),
    ("meshopt", "EXT_meshopt_compression: native sphere, positions and triangle indices",
     "read inspect create write", {"three": "playback"}),
    ("meshopt", "KHR_meshopt_compression: encoded attribute and index streams including COLOR",
     "", {"meshoptimizer": "read"}),
    ("usd_stack", "KHR_draco_mesh_compression: native sphere round-trip", "read create write", {}),
    ("usd_stack", "MaterialX: local standard surface discovery in Python and OpenUSD; GLSL source, not rendering",
     "read create", {}),
    ("stage_edits", "OpenUSD: sparse opinions, layer strength, variant selection, relationships, samples",
     "read inspect edit write preserve", {}),
    ("usd_author", "USD: mixed-rate sublayers, distinct display rate, reversed strength and composed sample times",
     "read inspect create write preserve", {"usd-core": "playback"}),
    ("usd_author", "USDA: indexed UVs, colors, points, linear curves, lights, camera, relationships, sampled transforms",
     "read inspect create write", {"usd-core": "playback validate"}),
    ("usd_author", "USDA: rectangular and disk lights, extents, color temperature and sampled transform",
     "read create write", {"usd-core": "playback validate"}),
    ("usd_author", "USDA: pinned B-spline and Catmull-Rom point, tangent and width samples; OpenUSD segment counts",
     "read create write", {"usd-core": "read validate"}),
    ("usd_curves", "USDA and USDC: open and periodic cubic curves, segment counts, widths and extent containment",
     "read create write", {"usd-core": "read validate"}),
    ("usd_curves", "USDA and USDC: periodic linear strands with shared or separate varying width endpoints",
     "read create write", {"usd-core": "read validate"}),
    ("usd_author", "USDC: static triangle, rectangular and disk lights, Z up, centimetres, custom frame rate",
     "read create write", {"usd-core": "read validate"}),
    ("usd_clips", "USD: relocated value clips, sparse point cache, defaults, negative times and bounded seeks",
     "read inspect create write validate", {"usd-core": "playback validate"}),
    ("usd_clips", "USDZ to value clips: animated courier coat joint transforms and skinned vertices",
     "read create write validate", {"usd-core": "playback"}),
    ("usd_clips", "USDZ: standalone courier value clips, runtime sidecar and 97 skinned poses",
     "read create write validate", {"usd-core": "playback"}),
    ("usd_clips", "USDZ: packaged value clips as a nested payload, unchanged inner bytes and sampled pelvis",
     "read create write preserve validate playback", {}),
    ("usd_deform", "USD: fixed-count mesh, points and cubic curve animation with sampled extents",
     "create write", {"usd-core": "playback"}),
    ("usd_deform", "USDZ: six Preview Surface texture hashes and color spaces on a moving clipped mesh",
     "read create write validate", {"usd-core": "read playback"}),
    ("usd_morph", "USDZ point cache to GLB: morph positions and smooth normals at keys and midpoints",
     "read create write", MORPH_READERS),
    ("gale", "USDC to GLB: pinned seam, signed weights and eight-target playback at 97 samples",
     "read create write playback", MORPH_READERS),
    ("gale", "GLB reimport: two evaluated surface anchors on signed LINEAR morph weights at 97 samples",
     "read playback", {}),
    ("usd_morph_topology", "USDA to GLB: reflected winding and smooth normals across an indexed UV seam",
     "read create write", {}),
    ("usd_finish", "UsdShade: two mesh bindings and a relocated six-map UsdPreviewSurface on a USDC sublayer",
     "read create write preserve", {"usd-core": "read validate"}),
    ("usd_finish", "UsdShade: 1 mm leather height range on a reduced six-map finish in a centimetre stage",
     "read create write", {"usd-core": "read validate"}),
    ("usd_subset", "USD: materialBind face partition and a relocated Preview Surface on non-overlapping subsets",
     "read create write preserve", {"usd-core": "read validate"}),
    ("leather", "Native USDA, USDC and USDZ: resolved 1 mm displacement network and texture bytes after moving",
     "create write", {"usd-core": "read"}, ("--usd-python",)),
    ("leather", "Installed bindings: reopen native USDA, USDC and USDZ displacement networks after moving",
     "create write read", {}, ("--require-native",)),
    ("world_playback", "OpenUSD: relocated cell payload load/unload and static bounds",
     "create write", {"usd-core": "playback"}),
    ("world_playback", "OpenUSD: PointInstancer, stable identifiers, collections and incremental cell edits",
     "read create write", {"usd-core": "playback validate"}),
    ("world_playback", "OpenUSD: static box collision bindings and placement transforms, no simulation",
     "create write", {"usd-core": "read validate"}),
    ("world_playback", "Godot: six meshes, eight static bodies, physics rays, swept boxes, unload and a rejected stale GLB",
     "", {"godot": "playback"}),
    ("world_playback", "Godot: 3072 part transforms matched to MultiMesh instances",
     "", {"godot": "playback"}, ("--render",)),
    ("world_playback", "Godot: rendered draw counts and seven successive route steps",
     "", {"godot": "playback"}, ("--render",)),
    ("street", "OpenUSD: three point cells and three referenced cells, 16 point IDs and 33 collision boxes",
     "create write", {"usd-core": "read"}),
    ("street", "Godot: facade edit in a six-cell street, retained pavement, physics rays and awning pixel change",
     "", {"godot": "playback"}),
    ("street", "Godot: match six predicted tier sets after a shop edit; compare visible draws and pixels",
     "", {"godot": "playback"}),
    ("bookshop", "OpenUSD: load and unload furnished and empty shop payloads, collision transforms and dimensions",
     "create write", {"usd-core": "read"}),
    ("bookshop", "Godot: furnishing update, blocked direct leg, planned detour, floor rays and unload",
     "", {"godot": "playback"}),
    ("impostor_godot", "Lumen Lane tree: eight prelit views, PNG and JSON digests, held-out Cycles image",
     "create write", {}),
    ("impostor_capture", "Impostor atlas: reordered external captures, exact RGBA and source preservation",
     "read create write preserve", {}),
    ("impostor_godot", "Godot: static tree card, azimuth boundaries, held-out silhouette and front tile color",
     "", {"godot": "playback"}),
    ("impostor_godot", "Godot: game GLB vs two static tree cards, target-renderer captures, draws and held-out pixels",
     "create write", {"godot": "playback"}, ("--godot",)),
    ("street_actor", "GLB: published courier Walk stride, grip socket and clip duration",
     "read create write", {}),
    ("street_actor",
     "Godot: courier phase, socket, planted contacts and swing lift while static cells stream, no pixels",
     "", {"godot": "playback"}),
    ("traffic", "Actor layer: loop seams, moving and static proxy clearance, budgets and reproducible manifest",
     "read create write", {}),
    ("traffic", "Van GLB: four wheel pivots and travel per revolution",
     "", {"gltf-validator": "validate", "three": "playback"}),
    ("traffic", "Godot: independent courier and vehicle motion, shared resources and rejected stale remount",
     "", {"godot": "playback"}),
    ("world_hlod",
     "GLB: point-cell positions, normals and colors; one primitive for two arches, two for distinct roughness",
     "create write inspect", {}),
    ("world_hlod", "GLB: HLOD mesh count, positions and vertex colors, no pixels",
     "", {"gltf-validator": "validate", "three": "read"}),
    ("world_hlod", "Godot: compare rendered silhouette, colors and draws for the two-arch bake",
     "", {"godot": "playback"}),
    ("world_lod", "Godot: two-cell distance thresholds, wrong inputs, atomic rollback, retry and unload",
     "", {"godot": "playback"}),
    ("drafting_lamp",
     "GLB: Godot headless Reach and Return joint and socket samples for game and mobile, no draw counts or pixels",
     "", {"godot": "playback"}),
    ("drafting_lamp",
     "GLB: Godot draw counts, loop closure and paired foreground pixels for game and mobile",
     "", {"godot": "playback"}, ("--render",)),
    ("morph_clips", "GLB: reduced fractional-rate transform and morph takes, sampler durations and reimported keys",
     "read inspect create write", {}),
    ("morph_clips", "USDZ: UsdSkel blend shapes attached to a moving head at 24 and 30000/1001 fps",
     "create write", {"usd-core": "playback"}),
    ("courier_coat", "GLB: identical coat deformation on two body tiers, heel roll, yoke attachment and eye shapes",
     "read inspect create write", {"gltf-validator": "validate", "three": "playback"}),
    ("courier_coat", "USDZ: weighted coat, 49 baked world-space poses and yoke attachment",
     "create write", {"usd-core": "playback"}),
    ("courier_coat", "Godot: rendered clips, eye shapes and 50 baked coat poses compared with USDZ",
     "", {"godot": "playback"}, ("--usd-python", "--godot")),
    ("gait", "GLB: retargeted Walk/Wave, leg binds, planted shoe vertices, bag socket and expressions",
     "read create write", {"gltf-validator": "validate", "three": "playback"}),
    ("gait", "GLB: reduced animation keys, protected frames and dense vs compact posed vertices",
     "create write", {"gltf-validator": "validate", "three": "playback"}),
    ("sable_mobile", "GLB: reduced courier geometry, attachments, facial shapes, planted feet and eight surface poses",
     "create write", {"gltf-validator": "validate", "three": "playback"}),
    ("sable_mobile", "USDZ: relocated reduced courier, triangle counts per material, sockets and baked eye shapes",
     "create write", {"usd-core": "playback"}, ("--usd-python",)),
    ("sable_mobile", "Godot: courier geometry tiers, loop seams, silhouettes and linear colors over 50 paired poses",
     "", {"godot": "playback"}),
    ("courier_style", "GLB: skinned and morphed courier before and after portable unlit band baking",
     "create write", {"gltf-validator": "validate", "three": "playback"}),
    ("courier_style", "Godot: reversible bindings, palette, relighting, outlines and reverse pose replay",
     "", {"godot": "playback"}),
    ("gait", "glTF: external buffer and node weight defaults when a clip omits a morph track", "read", {}),
    ("gait", "USDZ: retargeted pivots, feet and facial shapes over the combined 49-frame take",
     "create write", {"usd-core": "playback"}),
    ("quadruped", "GLB: 25 joints, locked paw vertices, Walk and Idle, streamed stride and attachments",
     "create write inspect", {"gltf-validator": "validate", "three": "playback"}),
    ("quadruped", "USDZ: UsdSkel deformation and paw sockets compared with GLB for 49 integral frames",
     "create write", {"usd-core": "playback validate"}),
    ("pose_lod", "GLB: retained skin weights, contacts and bidirectional surface samples over two clips",
     "create write", {"gltf-validator": "validate", "three": "playback"}),
    ("pose_lod", "USDZ: reduced skin and attachment samples compared against reduced GLB",
     "", {"usd-core": "playback validate"}),
    ("sonde", "USDZ: isolated six-map asset dependency resolution", "create write", {"usd-core": "validate"}),
)


def _value(flags, name):
    """The argument after a flag, or None when the invocation does not carry one."""
    if name not in flags:
        return None
    index = flags.index(name)
    if index + 1 >= len(flags) or flags[index + 1].startswith("-"):
        return None
    return flags[index + 1]


def _probe(versions, key, command, first_line=False):
    if key not in versions:
        text = subprocess.check_output(command, text=True).strip()
        versions[key] = text.splitlines()[0] if first_line else text
    return versions[key]


def build(results, binary):
    """A skipped, partial or failed invocation must not confer a passing capability."""
    suites = {}
    for result in results:
        path = result.spec.script.resolve()
        if path.parent != HERE:
            continue
        suites.setdefault(path.stem.removesuffix("_test"), []).append(result)
    versions = {}
    records = []
    for item in CHECKS:
        suite, scope, direct, consumers = item[:4]
        # Extra flags the suite must have been given. Godot draw/route rows require --render;
        # --godot alone must not fill them. The consumer still needs its own executable argument.
        gate = item[4] if len(item) > 4 else ()
        evidence = {name: [] for name in OPERATIONS}
        for result in suites.get(suite, []):
            flags = result.spec.extra_args
            if suite == "usd_stack" and "--require-full" not in flags:
                continue
            if not all(_value(flags, flag) is not None if flag in {"--usd-python", "--godot"}
                       else flag in flags for flag in gate):
                continue
            status = "passed" if result.passed else "failed"
            for operation in direct.split():
                evidence[operation].append({"status": status, "reader": "blinder"})
            for consumer, operations in consumers.items():
                version = None
                if consumer == "usd-core":
                    python = _value(flags, "--usd-python")
                    if python is None:
                        continue
                    if result.passed:
                        version = _probe(versions, ("usd-core", python), [
                            python, "-c", "from pxr import Usd; print('.'.join(map(str, Usd.GetVersion())))",
                        ])
                elif consumer == "godot":
                    godot = _value(flags, "--godot")
                    if godot is None:
                        continue
                    if result.passed:
                        version = _probe(versions, ("godot", godot), [godot, "--version"], first_line=True)
                elif "--consumers" not in flags:
                    continue
                elif result.passed:
                    if ("node", consumer) not in versions:
                        package = HERE / "consumers/node_modules" / consumer / "package.json"
                        versions[("node", consumer)] = json.loads(package.read_text())["version"]
                    version = versions[("node", consumer)]
                for operation in operations.split():
                    evidence[operation].append({"status": status, "reader": consumer, "version": version})
        for key, items in evidence.items():
            unique = {(item["reader"], item["status"], item.get("version") or ""): item for item in items}
            evidence[key] = [unique[k] for k in sorted(unique)]
        records.append({"scope": scope, "suite": f"{suite}_test.py", "evidence": evidence})
    with open(binary, "rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    return {
        "schema": "blinder.interchange-evidence.v1", "executable_sha256": digest,
        "scope": "Empty entries are unverified. Results describe fixtures, not registry or device certification. "
                 "A failed suite invalidates its evidence. Executable hash excludes scripts and libraries.",
        "suites_passed": all(result.passed for result in results),
        "checks": records,
    }

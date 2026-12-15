# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Preflight and publish a new, verified asset directory from the live scene."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import struct
import tempfile

from . import api, export


def _has_motion(obj):
    for owner in (obj, obj.data, getattr(obj.data, "shape_keys", None)):
        animation = getattr(owner, "animation_data", None)
        if animation and (animation.action or animation.nla_tracks or animation.drivers):
            return True
    return False


def plan(*, profile, targets=None, options=None, required=None, budgets=None, clips=None, batch_rigid=False,
         transmission_fallback=None, usd_checks=None, style_bakes=None, key_reduction=None, basis_target=None):
    """Report known source features and omissions without invoking an exporter."""
    import blinder
    from .scene_ir import live_runtime_metadata

    cfg = export.get_export_profile(profile)
    if not cfg["available"]:
        raise ValueError(cfg["unavailable_reason"])
    category, name = cfg["operator"].split(".")
    operator = getattr(getattr(blinder.ops, category), name)
    _, effective = export._prepare_operator_kwargs(
        operator, cfg["options"], options, export.EXPORT_PROFILES[profile]["selection_kwarg"]
    )
    # Packages own their destination and layout. General exporter overrides
    # (e.g. external texture directories) belong on export_asset instead.
    switches = {"export_cameras", "export_lights", "export_animation", "export_animations",
                "export_morph", "export_shapekeys", "export_anim_slide_to_zero", "export_armature_object_remove"}
    for key, value in (options or {}).items():
        if key not in switches or not isinstance(value, bool):
            raise ValueError(f"Unsupported delivery option {key!r}; only boolean feature switches are allowed")
    objects = api.list_objects() if targets is None else api._resolve_objects(targets)
    if not objects:
        raise ValueError("Nothing to deliver")
    gltf = cfg["format"] == "GLTF"
    features = {
        "animation": (sorted(o.name for o in objects if _has_motion(o)),
                      "export_animations" if gltf else "export_animation"),
        "cameras": (sorted(o.name for o in objects if o.type == "CAMERA"), "export_cameras"),
        "lights": (sorted(o.name for o in objects if o.type == "LIGHT"), "export_lights"),
        "morphs": (sorted(o.name for o in objects if getattr(o.data, "shape_keys", None)),
                   "export_morph" if gltf else "export_shapekeys"),
    }
    required = set(required or ())
    unknown = required.difference(features)
    if unknown:
        raise ValueError(f"Unknown feature requirements: {sorted(unknown)}")
    blocked = []
    warnings = []
    if effective.get("export_armature_object_remove"):
        for obj in objects:
            if obj.type == "ARMATURE" and sum(b.parent is None for b in obj.data.bones) != 1:
                blocked.append(f"Removing the armature object requires a single root bone on {obj.name}")
        warnings.append("The glTF hierarchy will omit the armature object; bind to joints instead.")
    if budgets and not gltf:
        blocked.append("Realtime budgets require a glTF delivery profile")
    if basis_target is not None:
        from . import realtime

        realtime.validate_basis_target(basis_target)
        if profile != "gltf_ktx2":
            blocked.append("basis_target requires the gltf_ktx2 delivery profile")
    elif profile == "gltf_ktx2" and budgets and "max_resident_bytes" in budgets:
        warnings.append("Basis texture residency will be unknown without basis_target; a missing metric blocks publication.")
    if usd_checks is not None:
        from .stage_validation import registered_checks

        if cfg["format"] != "USD":
            blocked.append("OpenUSD checks require a USD delivery profile")
        elif not (checks := registered_checks()):
            blocked.append("This installation has no registered OpenUSD validators")
        elif missing := sorted(set(usd_checks.get("required_validators", ())) - set(checks)):
            blocked.append(f"Missing required OpenUSD validators: {missing}")
    if batch_rigid:
        if profile != "gltf_game":
            blocked.append("Rigid batching requires gltf_game")
        meshes = [obj for obj in objects if obj.type == "MESH"]
        skinned = {obj for obj in meshes if any(m.type == "ARMATURE" and m.object for m in obj.modifiers)}
        rigid = {obj for obj in meshes if not obj.data.shape_keys and obj not in skinned}
        if not rigid:
            blocked.append("Batching requires at least one rigid mesh without shape keys")
        for obj in meshes:
            node = obj
            while node.parent:
                if node.parent_type == "BONE" or (obj in rigid and node.parent.type == "ARMATURE"):
                    blocked.append(f"Batching excludes parts attached to an existing armature: {obj.name}")
                    break
                node = node.parent
        if skinned:
            warnings.append("Existing skinned meshes retain their weights, bindings and separate draws.")
        if features["morphs"][0]:
            if not effective.get("export_morph"):
                blocked.append("Keep export_morph enabled when batching alongside shape keys")
            warnings.append("Morph meshes stay separate with their own draw calls and weight channels.")
        warnings.append("Rigid mesh nodes become joints. Independent part visibility and culling are lost.")
    if key_reduction is not None:
        if not clips:
            blocked.append("Key reduction requires named clips")
        # Same numeric contract as the MCP schema: nonnegative and finite, rotation at most 180.
        ceilings = {"translation_m": None, "rotation_degrees": 180, "scale": None, "weights": None}
        for name, ceiling in ceilings.items():
            if name not in key_reduction:
                continue
            value = key_reduction[name]
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not number or not math.isfinite(value) or value < 0 or (ceiling is not None and value > ceiling):
                blocked.append(f"Invalid key reduction {name}")
        for frame in key_reduction.get("protected_frames", ()):
            if not any(c["frame_start"] <= frame <= c["frame_end"] for c in clips or ()):
                blocked.append(f"Protected frame {frame} is outside all clips")
        warnings.append("Key tolerances apply to local channels at original sample times, not skinned surfaces.")
    if clips:
        scene = blinder.context.scene
        if profile != "gltf_game":
            blocked.append("Named clips require the gltf_game profile")
        elif not effective["export_anim_slide_to_zero"]:
            blocked.append("Named clips require export_anim_slide_to_zero")
        if len({clip["name"] for clip in clips}) != len(clips):
            blocked.append("Each clip must have a unique name")
        for clip in clips:
            if not scene.frame_start <= clip["frame_start"] < clip["frame_end"] <= scene.frame_end:
                blocked.append(f"Invalid range for {clip['name']!r} within {scene.frame_start}..{scene.frame_end}")
        required.add("animation")
        effective.update(export_animation_mode="SCENE", export_anim_scene_split_object=False,
                         export_optimize_animation_size=False)
    runtime = live_runtime_metadata()
    if runtime:
        omitted = {n["name"] for n in runtime["nodes"]} - {obj.name for obj in objects}
        if omitted:
            blocked.append(f"Selection omits runtime nodes: {sorted(omitted)}")
    materials = {slot.material for obj in objects for slot in obj.material_slots if slot.material}
    styles = {}
    if style_bakes:
        from . import style_bake

        if profile != "gltf_game":
            blocked.append("Style baking requires gltf_game")
        unknown = set(style_bakes) - {mat.name for mat in materials}
        if unknown:
            blocked.append(f"No selected materials for style baking: {sorted(unknown)}")
        if set(style_bakes).intersection(transmission_fallback or {}):
            blocked.append("Style baking and transmission fallback cannot target the same material")
        styles = style_bake.prepare(style_bakes)
        warnings.append("Style ramps replace PBR and freeze diffuse lighting in the mesh's local base pose. "
                        "No dynamic relighting, rim, specular spark or painterly grain.")
        if any("outline" in style for style in styles.values()):
            warnings.append("Godot outlines add a back-face pass per outlined surface outside GLB budgets. "
                            "Open seams or split normals can break the stroke.")
    if transmission_fallback:
        if profile != "gltf_game" or batch_rigid:
            blocked.append("Transmission fallback requires gltf_game without rigid batching")
        unknown = set(transmission_fallback) - {mat.name for mat in materials}
        if unknown:
            blocked.append(f"No selected materials for transmission fallback: {sorted(unknown)}")
        warnings.append("Alpha blending replaces transmission on the requested materials. "
                        "Refraction is lost and transparent faces require sorting.")
    for mat in sorted(materials, key=lambda m: m.name):
        if not mat.node_tree:
            continue
        for node in mat.node_tree.nodes:
            expected = node.get("blinder_expected_colorspace")
            if expected and node.type == "TEX_IMAGE":
                actual = node.image.colorspace_settings.name if node.image else "missing image"
                if actual != expected:
                    blocked.append(f"{mat.name}.{node.name}: expected {expected}, got {actual}")
    for feature, (sources, option) in features.items():
        if feature in required and not sources:
            blocked.append(f"No source for required {feature}")
        if sources and not effective[option]:
            issue = f"{feature} disabled for {sources}; set {option}=true"
            (blocked if feature in required else warnings).append(issue)
    if gltf:
        omitted = sorted(o.name for o in objects if o.type == "CURVES")
        if omitted:
            warnings.append(f"Use hair cards for glTF; omitted curves: {omitted}")
        if export._collect_udim_tiles(objects):
            warnings.append("UDIM becomes separate glTF materials and primitives per tile")
    return {
        "profile": profile,
        "sources": {key: names for key, (names, _) in features.items()},
        "options": effective,
        "warnings": warnings,
        "blocked": blocked,
        "required": sorted(required),
        "budgets": budgets,
        **({"basis_target": basis_target} if basis_target is not None else {}),
        "usd_checks": usd_checks,
        "style_bakes": styles,
        "clips": clips,
        "key_reduction": key_reduction,
        "batch_rigid": batch_rigid,
        "transmission_fallback": transmission_fallback,
        "runtime_scene_id": runtime["scene"]["id"] if runtime else None,
    }


def inspect_delivery(filepath):
    """Count features in the written artifact, not the in-memory source."""
    path = Path(filepath)
    if path.suffix.lower() in {".gltf", ".glb"}:
        doc = export._read_gltf_document(str(path))
        nodes = doc.get("nodes", [])
        channels = [channel for clip in doc.get("animations", []) for channel in clip["channels"]]
        return {
            "animation": len(channels),
            "cameras": sum("camera" in node for node in nodes),
            "lights": sum("KHR_lights_punctual" in node.get("extensions", {}) for node in nodes),
            "morphs": sum(any(p.get("targets") for p in mesh["primitives"]) for mesh in doc.get("meshes", [])),
        }
    from pxr import Usd

    stage = Usd.Stage.Open(str(path))
    counts = dict.fromkeys(
        ("animation", "cameras", "lights", "morphs", "curves", "animated_curves", "curves_with_widths"),
        0,
    )
    for prim in stage.Traverse():
        kind = prim.GetTypeName()
        counts["cameras"] += kind == "Camera"
        counts["lights"] += kind.endswith("Light")
        counts["morphs"] += kind == "BlendShape"
        counts["animation"] += sum(attr.GetNumTimeSamples() > 1 for attr in prim.GetAttributes())
        if kind == "BasisCurves":
            counts["curves"] += 1
            points = prim.GetAttribute("points")
            if points and points.GetNumTimeSamples() > 0:
                counts["animated_curves"] += 1
            widths = prim.GetAttribute("widths")
            if widths and widths.HasAuthoredValue():
                counts["curves_with_widths"] += 1
    return counts


def _annotate_package(artifact, runtime):
    """Only modify a staged, single-layer USDZ produced by our exporter."""
    import zipfile
    from . import runtime_metadata

    with tempfile.TemporaryDirectory(dir=artifact.parent) as tmp:
        with zipfile.ZipFile(artifact) as package:
            names = package.namelist()
            layers = [n for n in names if Path(n).suffix in (".usd", ".usdc", ".usda")]
            if len(layers) != 1 or layers[0] != names[0]:
                raise ValueError("Runtime annotation needs one root layer at the start of the USDZ")
            layer = Path(tmp) / Path(layers[0]).name
            layer.write_bytes(package.read(layers[0]))
        result = runtime_metadata.annotate(layer, runtime)
        export._repack_usdz(str(artifact), layers[0], str(layer))
        sidecar = json.loads(Path(result["sidecar_path"]).read_text(encoding="utf-8"))
        sidecar["asset"] = {"kind": "usdz", "sha256": export._sha256_file(artifact)}
        result["sidecar_path"] = runtime_metadata.default_sidecar_path(artifact)
        Path(result["sidecar_path"]).write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
        return result


def _runtime_bindings(artifact, document=None):
    """Map runtime node ids to glTF indexes or USD prim paths."""
    from . import runtime_metadata

    bindings = {}
    if artifact.suffix in (".glb", ".gltf"):
        doc = document if document is not None else export._read_gltf_document(str(artifact))
        for idx, obj in enumerate(doc.get("nodes", [])):
            block = obj.get("extras", {}).get(runtime_metadata.GLTF_EXTRAS_KEY)
            if block:
                bindings[block["id"]] = idx
        return bindings
    from pxr import Usd

    stage = Usd.Stage.Open(str(artifact))
    for prim in stage.Traverse():
        attr = prim.GetAttribute("blinder:runtime:id")
        if attr:
            bindings[attr.Get()] = str(prim.GetPath())
    return bindings


def _embed_runtime(artifact, runtime):
    from . import runtime_metadata

    if artifact.suffix == ".usdz":
        result = _annotate_package(artifact, runtime)
    else:
        result = runtime_metadata.annotate(artifact, runtime)
    verification = runtime_metadata.verify(artifact)
    if not verification["ok"]:
        raise ValueError(f"Runtime verification failed: {verification['errors']}")
    bindings = _runtime_bindings(artifact)
    if set(bindings) != {n["id"] for n in runtime["nodes"]}:
        raise ValueError("Missing runtime node bindings in exported artifact")
    return {"sidecar": Path(result["sidecar_path"]).name, "bindings": bindings,
            "json_only": result["unsupported"]}


def _split_scene(artifact, clips):
    """Slice a freshly sampled GLB using zero-copy views into its animation buffer."""
    import blinder

    scene = blinder.context.scene
    frames = scene.frame_end - scene.frame_start + 1
    seconds = scene.render.fps_base / scene.render.fps
    doc = export._read_gltf_document(str(artifact))
    if len(doc.get("animations", [])) != 1:
        raise ValueError("Expected one synchronized scene animation")
    source = doc["animations"][0]
    accessors = doc["accessors"]
    # Transform outputs contain one vector per frame. Morph outputs contain
    # one scalar per target per frame, in the mesh's target order.
    layouts = {}
    for channel in source["channels"]:
        target = channel["target"]
        path = target["path"]
        if path == "weights":
            mesh = doc["meshes"][doc["nodes"][target["node"]]["mesh"]]
            widths = {len(p.get("targets", ())) for p in mesh["primitives"]}
            if len(widths) != 1 or not next(iter(widths)):
                raise ValueError("Inconsistent morph target count on animated mesh")
            layout = ("SCALAR", widths.pop())
        elif path in {"translation", "scale", "rotation"}:
            layout = ("VEC4" if path == "rotation" else "VEC3", 1)
        else:
            raise ValueError(f"Unsupported animation path for named clips: {path}")
        if layouts.setdefault(channel["sampler"], layout) != layout:
            raise ValueError("Shared animation sampler has incompatible channel layouts")
    times = {}
    with artifact.open("rb") as stream:
        stream.seek(12)
        json_size, = struct.unpack("<I", stream.read(4))
        stream.seek(20 + json_size)
        _, kind = struct.unpack("<I4s", stream.read(8))
        if kind != b"BIN\0":
            raise ValueError("Expected GLB animation buffer")
        base = stream.tell()
        for i, sampler in enumerate(source["samplers"]):
            if sampler.get("interpolation", "LINEAR") not in {"LINEAR", "STEP"}:
                raise ValueError("Named clips require sampled animation")
            output_type, width = layouts[i]
            for key, kind, count in (("input", "SCALAR", frames), ("output", output_type, frames * width)):
                acc = accessors[sampler[key]]
                if "bufferView" not in acc or "sparse" in acc:
                    raise ValueError("Named clips require dense animation samples")
                view = doc["bufferViews"][acc["bufferView"]]
                if (acc["type"] != kind or acc["count"] != count or acc["componentType"] != 5126
                        or view["buffer"] != 0 or "extensions" in view or "byteStride" in view):
                    raise ValueError("Named clips require dense, uncompressed transform or morph samples")
            index = sampler["input"]
            if index not in times:
                acc = accessors[index]
                view = doc["bufferViews"][acc["bufferView"]]
                stream.seek(base + view.get("byteOffset", 0) + acc.get("byteOffset", 0))
                samples = struct.unpack(f"<{frames}f", stream.read(4 * frames))
                if any(not math.isclose(t, i * seconds, rel_tol=1e-6, abs_tol=1e-6)
                       for i, t in enumerate(samples)):
                    raise ValueError("Scene animation must be uniformly sampled from zero")
                times[index] = samples

    # Equal-duration takes reuse their clock. Outputs reuse the corresponding
    # span of the original data, including a shared frame at a clip boundary.
    slices = {}

    def window(index, offset, count, *, clock=False):
        key = (index, offset, count, clock)
        if key not in slices:
            acc = dict(accessors[index], count=count)
            if clock:
                acc.update(min=[0], max=[times[index][count-1]])
            else:
                stride = {"SCALAR": 4, "VEC3": 12, "VEC4": 16}[acc["type"]]
                acc["byteOffset"] = acc.get("byteOffset", 0) + offset * stride
                acc.pop("min", None)
                acc.pop("max", None)
            slices[key] = len(accessors)
            accessors.append(acc)
        return slices[key]

    doc["animations"] = []
    for clip in clips:
        first = clip["frame_start"] - scene.frame_start
        count = clip["frame_end"] - clip["frame_start"] + 1
        samplers = []
        for i, sampler in enumerate(source["samplers"]):
            width = layouts[i][1]
            samplers.append(dict(sampler, input=window(sampler["input"], 0, count, clock=True),
                                 output=window(sampler["output"], first * width, count * width)))
        # The glTF clock is in seconds, but importers may resample to a
        # different rate. Retain the source grid even after key reduction.
        timing = {"frame_start": clip["frame_start"], "frame_end": clip["frame_end"],
                  "fps": scene.render.fps, "fps_base": scene.render.fps_base}
        extras = dict(source.get("extras", {}), blinder_timing=timing)
        doc["animations"].append(dict(source, name=clip["name"], samplers=samplers, extras=extras))
    export._replace_glb_json(str(artifact), doc)


def _fallback_glass(artifact, opacity):
    """Only rewrite explicitly selected, constant thin glass in the staged game GLB."""
    doc = export._read_gltf_document(str(artifact))
    key = "KHR_materials_transmission"
    if key in doc.get("extensionsRequired", ()) or "KHR_animation_pointer" in doc.get("extensionsUsed", ()):
        raise ValueError("Cannot remove required or potentially animated transmission")
    changes = []
    materials = doc.get("materials", [])
    for name, alpha in opacity.items():
        matches = [(i, mat) for i, mat in enumerate(materials) if mat.get("name") == name]
        if len(matches) != 1:
            raise ValueError(f"Expected one exported material named {name!r}")
        index, mat = matches[0]
        extensions = mat.get("extensions", {})
        transmission = extensions.get(key, {})
        if (not transmission.get("transmissionFactor") or "transmissionTexture" in transmission
                or "KHR_materials_volume" in extensions or mat.get("alphaMode", "OPAQUE") != "OPAQUE"):
            raise ValueError(f"{name}: expected unmasked, constant transmission without volume")
        pbr = mat.setdefault("pbrMetallicRoughness", {})
        if "baseColorTexture" in pbr:
            raise ValueError(f"{name}: base color texture may change fallback opacity")
        del extensions[key]
        if not extensions:
            del mat["extensions"]
        pbr.setdefault("baseColorFactor", [1, 1, 1, 1])[3] = alpha
        mat["alphaMode"] = "BLEND"
        changes.append({"material": name, "index": index, "transmission": transmission["transmissionFactor"],
                        "opacity": alpha, "lost": ["refraction"]})
    if not any(key in mat.get("extensions", {}) for mat in materials):
        doc["extensionsUsed"].remove(key)
        if not doc["extensionsUsed"]:
            del doc["extensionsUsed"]
    export._replace_glb_json(str(artifact), doc)
    return changes


def publish(output_dir, *, profile, targets=None, options=None, required=None, qa_preset=None, budgets=None,
            clips=None, batch_rigid=False, transmission_fallback=None, usd_checks=None, style_bakes=None,
            key_reduction=None, basis_target=None):
    """Stage all artifacts together. Never replace a previous build on failure."""
    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("output_dir must be a new directory; choose a new revision")
    report = plan(profile=profile, targets=targets, options=options, required=required, budgets=budgets, clips=clips,
                  batch_rigid=batch_rigid, transmission_fallback=transmission_fallback, usd_checks=usd_checks,
                  style_bakes=style_bakes, key_reduction=key_reduction, basis_target=basis_target)
    if report["blocked"]:
        raise ValueError("; ".join(report["blocked"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    filename = "asset" + export.EXPORT_PROFILES[profile]["extension"]
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".blinder-") as tmp:
        root = Path(tmp)
        artifact = root / filename
        exported = export.export_asset(
            str(artifact), profile=profile, targets=targets, options=report["options"], qa_preset=qa_preset,
            auto_uv=False,
        )
        report["warnings"].extend(exported["warnings"])
        if clips:
            _split_scene(artifact, clips)
        if transmission_fallback:
            report["material_fallbacks"] = _fallback_glass(artifact, transmission_fallback)
        if report["style_bakes"]:
            from . import style_bake

            style_bake.bake(artifact, report["style_bakes"], style_bakes)
        if batch_rigid:
            from . import rigid_batch

            report["batch"] = rigid_batch.pack(artifact)
        if key_reduction is not None:
            from .key_reduce import reduce_keys

            report["motion_packing"] = reduce_keys(artifact, clips, **key_reduction)
        if report["runtime_scene_id"]:
            from .scene_ir import live_runtime_metadata

            report["runtime"] = _embed_runtime(artifact, live_runtime_metadata())
        if usd_checks is not None:
            from .stage_validation import validate_stage

            validation = validate_stage(artifact, **usd_checks)
            if not validation["ok"]:
                raise ValueError(f"OpenUSD checks failed: {validation.get('unavailable') or validation['issues'][:8]}")
            report["usd_validation"] = validation
        if budgets or basis_target is not None:
            from . import realtime

            costs = realtime.analyze(artifact, budgets=budgets, basis_target=basis_target)
            if not costs["ok"]:
                issues = costs["budget_errors"] + costs["errors"]
                raise ValueError(f"Realtime checks failed: {issues[:8]}")
            report["realtime"] = {
                "geometry": costs["geometry"], "textures": {
                    key: costs["textures"][key] for key in ("resident_bytes", "encoded_bytes", "resident_estimate")
                },
                "missing": costs["missing"],
            }
        counts = inspect_delivery(artifact)
        for key in report["required"]:
            minimum = len(report["sources"][key]) if key in {"cameras", "lights"} else 1
            if counts[key] < minimum:
                raise ValueError(f"Written {filename} has {counts[key]} {key}; expected at least {minimum}")
        report.update({
            "file": filename,
            "features_written": counts,
            "sha256": {
                path.relative_to(root).as_posix(): export._sha256_file(path)
                for path in sorted(root.rglob("*")) if path.is_file()
            },
        })
        manifest = root / "delivery.json"
        manifest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        # Keep the digest outside the package so the caller can pin this
        # revision independently of the files it receives later.
        manifest_sha256 = export._sha256_file(manifest)
        os.rename(root, destination)
    return {**report, "manifest_sha256": manifest_sha256, "output_dir": str(destination)}

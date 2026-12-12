# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Preflight and publish a new, verified asset directory from the live scene."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from . import api, export


def _has_motion(obj):
    for owner in (obj, obj.data, getattr(obj.data, "shape_keys", None)):
        animation = getattr(owner, "animation_data", None)
        if animation and (animation.action or animation.nla_tracks or animation.drivers):
            return True
    return False


def plan(*, profile, targets=None, options=None, required=None, budgets=None):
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
                "export_morph", "export_shapekeys", "export_anim_slide_to_zero"}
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
    if budgets and not gltf:
        blocked.append("Realtime budgets require a glTF delivery profile")
    runtime = live_runtime_metadata()
    if runtime:
        omitted = {n["name"] for n in runtime["nodes"]} - {obj.name for obj in objects}
        if omitted:
            blocked.append(f"Selection omits runtime nodes: {sorted(omitted)}")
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
    counts = dict.fromkeys(("animation", "cameras", "lights", "morphs"), 0)
    for prim in stage.Traverse():
        kind = prim.GetTypeName()
        counts["cameras"] += kind == "Camera"
        counts["lights"] += kind.endswith("Light")
        counts["morphs"] += kind == "BlendShape"
        counts["animation"] += sum(attr.GetNumTimeSamples() > 1 for attr in prim.GetAttributes())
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


def _embed_runtime(artifact, runtime):
    from . import runtime_metadata

    if artifact.suffix == ".usdz":
        result = _annotate_package(artifact, runtime)
    else:
        result = runtime_metadata.annotate(artifact, runtime)
    verification = runtime_metadata.verify(artifact)
    if not verification["ok"]:
        raise ValueError(f"Runtime verification failed: {verification['errors']}")
    bindings = {}
    if artifact.suffix in (".glb", ".gltf"):
        doc = export._read_gltf_document(str(artifact))
        for idx, obj in enumerate(doc.get("nodes", [])):
            block = obj.get("extras", {}).get(runtime_metadata.GLTF_EXTRAS_KEY)
            if block:
                bindings[block["id"]] = idx
    else:
        from pxr import Usd

        stage = Usd.Stage.Open(str(artifact))
        for prim in stage.Traverse():
            attr = prim.GetAttribute("blinder:runtime:id")
            if attr:
                bindings[attr.Get()] = str(prim.GetPath())
    if set(bindings) != {n["id"] for n in runtime["nodes"]}:
        raise ValueError("Missing runtime node bindings in exported artifact")
    return {"sidecar": Path(result["sidecar_path"]).name, "bindings": bindings,
            "json_only": result["unsupported"]}


def publish(output_dir, *, profile, targets=None, options=None, required=None, qa_preset=None, budgets=None):
    """Stage all artifacts together. Never replace a previous build on failure."""
    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("output_dir must be a new directory; choose a new revision")
    report = plan(profile=profile, targets=targets, options=options, required=required, budgets=budgets)
    if report["blocked"]:
        raise ValueError("; ".join(report["blocked"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    filename = "asset" + export.EXPORT_PROFILES[profile]["extension"]
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".blinder-") as tmp:
        root = Path(tmp)
        artifact = root / filename
        exported = export.export_asset(
            str(artifact), profile=profile, targets=targets, options=options, qa_preset=qa_preset,
            auto_uv=False,
        )
        report["warnings"].extend(exported["warnings"])
        if report["runtime_scene_id"]:
            from .scene_ir import live_runtime_metadata

            report["runtime"] = _embed_runtime(artifact, live_runtime_metadata())
        if budgets:
            from . import realtime

            costs = realtime.analyze(artifact, budgets=budgets)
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
        (root / "delivery.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        os.rename(root, destination)
    return {**report, "output_dir": str(destination)}

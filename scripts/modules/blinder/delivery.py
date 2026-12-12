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


def plan(*, profile, targets=None, options=None, required=None):
    """Report known source features and omissions without invoking an exporter."""
    import blinder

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


def publish(output_dir, *, profile, targets=None, options=None, required=None, qa_preset=None):
    """Stage all artifacts together. Never replace a previous build on failure."""
    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("output_dir must be a new directory; choose a new revision")
    report = plan(profile=profile, targets=targets, options=options, required=required)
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

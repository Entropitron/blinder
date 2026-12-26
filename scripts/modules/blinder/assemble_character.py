# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Assemble a character from a head, body, optional garment, and optional groom.

GNM weights are used when they are installed. Missing weights do not stop the
assembly: existing meshes or simple stand-in volumes are enough. The result is
a manifest of the objects that were created or reused.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def assemble_character(
    output_dir: str | None = None,
    *,
    name: str = "Character",
    face: str | None = None,
    body: str | None = None,
    body_rig: str | None = None,
    garment: str | None = None,
    groom: bool = False,
    cards: bool = False,
    merge_armatures: bool = False,
    simulate_garment: bool = False,
    solver: str = "numpy",
    atlas_path: str | None = None,
) -> dict[str, Any]:
    """Build or reuse a head and body, attach them, and optionally dress and groom."""
    import blinder

    if output_dir is not None and (not isinstance(output_dir, str) or not output_dir):
        raise ValueError("output_dir must be a nonempty path")
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a nonempty string")
    if solver not in ("numpy", "xpbd"):
        raise ValueError("solver must be 'numpy' or 'xpbd'")
    for flag, label in (
        (groom, "groom"),
        (cards, "cards"),
        (merge_armatures, "merge_armatures"),
        (simulate_garment, "simulate_garment"),
    ):
        if not isinstance(flag, bool):
            raise TypeError(f"{label} must be a boolean")

    notes: list[str] = []
    face_name = face or _ensure_head(name, notes)
    body_name, rig_name = _ensure_body(name, body, body_rig, notes)
    from .gnm.body_merge import attach_body

    attached = attach_body(
        face=face_name,
        body_rig=rig_name,
        body_mesh=body_name,
        merge_armatures=merge_armatures,
    )
    garment_report = None
    if garment:
        garment_report = _fit_garment(garment, body_name, rig_name, simulate_garment, solver, notes)
    groom_report = None
    cards_report = None
    if groom or cards:
        groom_report = _groom_face(face_name, notes)
        if cards and groom_report is not None:
            cards_report = _cards(groom_report["groom"], atlas_path, output_dir, notes)

    manifest = {
        "ok": True,
        "name": name,
        "face": face_name,
        "body": body_name,
        "body_rig": rig_name,
        "face_armature": attached.get("face_armature"),
        "merged": bool(attached.get("merged")),
        "garment": None if garment_report is None else garment_report.get("garment"),
        "groom": None if groom_report is None else groom_report.get("groom"),
        "cards": None if cards_report is None else cards_report.get("cards"),
        "solver": solver,
        "weights_required": False,
        "notes": notes,
        "attach": attached,
        "garment_fit": garment_report,
        "groom_report": groom_report,
        "cards_report": cards_report,
    }
    if output_dir:
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        path = destination / "character_manifest.json"
        path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
        manifest["manifest"] = str(path)
    _ = blinder
    return manifest


def _ensure_head(name: str, notes: list[str]) -> str:
    import blinder
    from .gnm.builder import create_head
    from .gnm.registry import MissingWeights

    existing = blinder.data.objects.get(f"{name}Head")
    if existing is not None and existing.type == "MESH":
        return existing.name
    try:
        report = create_head(name=f"{name}Head", blendshapes="none", materials=False)
        if report.get("ok"):
            notes.append("created GNM head from local weights")
            return report["name"]
        notes.append("GNM head weights were unavailable; using a stand-in head")
    except (MissingWeights, ValueError, FileNotFoundError, OSError) as exc:
        notes.append(f"GNM head skipped: {exc}")
    return _standin_head(f"{name}Head")


def _ensure_body(name: str, body: str | None, body_rig: str | None, notes: list[str]) -> tuple[str, str]:
    import blinder
    from .autorig import autorig

    if body and body_rig:
        return body, body_rig
    mesh_name = body or f"{name}Body"
    mesh = blinder.data.objects.get(mesh_name)
    if mesh is None:
        mesh_name = _standin_body(mesh_name)
        notes.append("using a stand-in body; GNM body weights were not required")
    rig_name = body_rig or f"{name}Rig"
    if blinder.data.objects.get(rig_name) is None:
        created = autorig(action={"create": {
            "mesh": mesh_name,
            "template": "biped",
            "name": rig_name,
            "weights": {"method": "proximity"},
        }})
        if not created.get("ok"):
            raise RuntimeError(f"autorig failed: {created}")
        notes.append("created a biped autorig")
        rig_name = created.get("rig") or rig_name
    return mesh_name, str(rig_name)


def _fit_garment(garment, body, rig, simulate_garment, solver, notes):
    import tempfile
    import blinder
    from .garment_rig import fit, simulate
    from .garment_sew import sew

    garment_name = garment
    sewn = None
    if blinder.data.objects.get(garment) is None:
        with tempfile.TemporaryDirectory(prefix="blinder_assemble_sew_") as tmp:
            sewn = sew(tmp, garment=garment, body=body, armature=rig)
        garment_name = sewn["object"]
        notes.append(f"sewed a {garment} garment")
    with tempfile.TemporaryDirectory(prefix="blinder_assemble_garment_") as tmp:
        report = fit(tmp, garment=garment_name, body=body, armature=rig, simulated="hem")
    if sewn is not None:
        report["sew"] = sewn
    if simulate_garment:
        report["simulate"] = simulate(garment_name, body, frames=4, solver=solver)
        notes.append("simulated the garment hem")
    return report


def _groom_face(face: str, notes: list[str]) -> dict:
    from .groom import groom_on_surface

    report = groom_on_surface(face, count=8, points=3, length=0.03, seed=1, groom_name=f"{face}Groom")
    notes.append("grew a short groom on the face")
    return report


def _cards(groom: str, atlas_path: str | None, output_dir: str | None, notes: list[str]) -> dict | None:
    from pathlib import Path
    from .groom import hair_cards

    atlas = atlas_path
    if not atlas:
        root = Path(output_dir) if output_dir else Path(".")
        atlas = str(root / "hair_atlas.png")
        _write_tiny_atlas(atlas)
    try:
        report = hair_cards(groom, atlas_path=atlas, lod_levels=0)
        notes.append("built hair cards")
        return report
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        notes.append(f"hair cards skipped: {exc}")
        return None


def _standin_head(name: str) -> str:
    import blinder

    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(
        [(-0.08, -0.08, 1.28), (0.08, -0.08, 1.28), (0.08, 0.08, 1.28), (-0.08, 0.08, 1.28),
         (-0.08, -0.08, 1.44), (0.08, -0.08, 1.44), (0.08, 0.08, 1.44), (-0.08, 0.08, 1.44)],
        [],
        [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
    )
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj.name


def _standin_body(name: str) -> str:
    import blinder

    parts = [
        blinder.create_cylinder(name + "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
        blinder.create_uv_sphere(name + "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
        blinder.create_cylinder(name + "LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
        blinder.create_cylinder(name + "LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
    ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = name
    return body.name


def _write_tiny_atlas(path: str) -> None:
    import blinder

    image = blinder.data.images.new("AssembleAtlas", 8, 8, alpha=True)
    try:
        image.pixels = [0.2, 0.15, 0.1, 1.0] * 64
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
    finally:
        blinder.data.images.remove(image)

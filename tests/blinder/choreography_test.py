#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Choreography beats on biped and quadruped autorigs.

    python3 tests/blinder/choreography_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _mesh(name: str, kind: str):
    import blinder

    if kind == "biped":
        parts = [
            blinder.create_cylinder(name + "Torso", radius=0.09, depth=0.42, segments=6, location=(0.0, 0.0, 0.95), calc_uvs=False),
            blinder.create_uv_sphere(name + "Head", radius=0.08, segments=6, rings=4, location=(0.0, 0.0, 1.24), calc_uvs=False),
            blinder.create_cylinder(name + "LegL", radius=0.04, depth=0.7, segments=6, location=(0.08, 0.0, 0.4), calc_uvs=False),
            blinder.create_cylinder(name + "LegR", radius=0.04, depth=0.7, segments=6, location=(-0.08, 0.0, 0.4), calc_uvs=False),
        ]
    else:
        parts = [
            blinder.create_cube(name + "Body", size=1.0, location=(0.0, 0.45, 0.4), calc_uvs=False),
            blinder.create_uv_sphere(name + "Head", radius=0.12, segments=6, rings=4, location=(0.0, 0.95, 0.62), calc_uvs=False),
        ]
    objects = [blinder.data.objects[item] if isinstance(item, str) else item for item in parts]
    for obj in blinder.context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    blinder.context.view_layer.objects.active = objects[0]
    blinder.ops.object.join()
    body = blinder.context.view_layer.objects.active
    body.name = name
    if kind == "quadruped":
        body.scale = (0.28, 0.7, 0.28)
        blinder.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return body


def _rig(mesh_name: str, template: str, rig_name: str):
    from blinder.autorig import autorig

    created = autorig(action={"create": {
        "mesh": mesh_name,
        "template": template,
        "name": rig_name,
        "weights": {"method": "proximity"},
    }})
    assert created["ok"] is True, created


def _beats(kind: str) -> list:
    if kind == "biped":
        return [
            {"action": "approach", "target": [0.0, 0.45, 0.0], "duration": 0.4},
            {"action": "anticipate", "duration": 0.25},
            {"action": "leap", "target": [0.0, 0.9, 0.0], "height": 0.24, "duration": 0.4},
            {"action": "land", "duration": 0.25},
            {"action": "turn", "yaw": 0.8, "duration": 0.3},
            {"action": "look_at", "target": [0.4, 1.0, 1.3], "duration": 0.25},
            {"action": "reach", "target": [0.25, 0.7, 1.05], "hand": "l", "duration": 0.3},
            {"action": "recoil", "amount": 0.1, "duration": 0.25},
            {"action": "idle_hold", "duration": 0.25},
        ]
    return [
        {"action": "approach", "target": [0.0, 0.8, 0.0], "duration": 0.4},
        {"action": "anticipate", "duration": 0.25},
        {"action": "leap", "target": [0.0, 1.2, 0.0], "height": 0.18, "duration": 0.4},
        {"action": "land", "duration": 0.25},
        {"action": "turn", "yaw": -0.6, "duration": 0.3},
        {"action": "look_at", "target": [0.3, 1.3, 0.7], "duration": 0.25},
        "recoil",
        "idle_hold",
    ]


def _root_name(arm) -> str:
    for name in ("root", "pelvis"):
        if name in arm.pose.bones:
            return name
    return arm.pose.bones[0].name


def test_choreography() -> None:
    import blinder
    from blinder.choreography import choreograph

    blinder.ops.wm.read_factory_settings(use_empty=True)
    for mesh_name, template in (("Biped", "biped"), ("Quad", "quadruped")):
        _mesh(mesh_name, template)
        _rig(mesh_name, template, mesh_name + "Rig")
        arm = blinder.data.objects[mesh_name + "Rig"]
        root = _root_name(arm)
        blinder.context.view_layer.update()
        rest_feet = {
            name: float((arm.matrix_world @ arm.pose.bones[name].head).z)
            for name in ("foot_l", "foot_r", "paw_l", "paw_r", "hind_paw_l", "hind_paw_r")
            if name in arm.pose.bones
        }
        report = choreograph(mesh_name + "Rig", _beats(template), fps=24, spring=True)
        assert report["ok"] is True, report
        assert report["morphology"] == template
        assert report["frames"][1] > report["frames"][0]
        assert [beat["action"] for beat in report["beats"]][:4] == ["approach", "anticipate", "leap", "land"]

        blinder.context.scene.frame_set(report["frames"][0])
        blinder.context.view_layer.update()
        start = (arm.matrix_world @ arm.pose.bones[root].head).copy()
        leap = next(beat for beat in report["beats"] if beat["action"] == "leap")
        peak = start.z
        mid = leap["start"] + max(1, (leap["end"] - leap["start"]) // 2)
        for frame in range(leap["start"], leap["end"] + 1):
            blinder.context.scene.frame_set(frame)
            blinder.context.view_layer.update()
            peak = max(peak, float((arm.matrix_world @ arm.pose.bones[root].head).z))
        assert peak > start.z + 0.05, (mesh_name, peak, start.z)

        land = next(beat for beat in report["beats"] if beat["action"] == "land")
        blinder.context.scene.frame_set(land["end"])
        blinder.context.view_layer.update()
        feet = [name for name in rest_feet if name in arm.pose.bones]
        lows = [float((arm.matrix_world @ arm.pose.bones[name].head).z) for name in feet]
        assert lows, mesh_name
        for name, height in zip(feet, lows):
            assert abs(height - rest_feet[name]) < 0.08, (mesh_name, name, height, rest_feet[name])
            assert height > -0.08, (mesh_name, name, height)

        approach = next(beat for beat in report["beats"] if beat["action"] == "approach")
        blinder.context.scene.frame_set(approach["end"])
        blinder.context.view_layer.update()
        arrived = arm.matrix_world @ arm.pose.bones[root].head
        assert (arrived - start).length > 0.08, (mesh_name, arrived, start)

        blinder.context.scene.frame_set(mid)
        blinder.context.view_layer.update()
        moved = any(
            abs(bone.rotation_quaternion.w) < 0.999 or bone.location.length > 1e-4
            for bone in arm.pose.bones
        )
        assert moved, mesh_name

        look = next(beat for beat in report["beats"] if beat["action"] == "look_at")
        assert look["end"] > look["start"], look
        assert "head" in arm.pose.bones, mesh_name
        blinder.context.scene.frame_set(look["start"])
        blinder.context.view_layer.update()
        look_start = arm.pose.bones["head"].rotation_quaternion.copy()
        neck_start = (
            arm.pose.bones["neck"].rotation_quaternion.copy()
            if "neck" in arm.pose.bones else None
        )
        blinder.context.scene.frame_set(look["end"])
        blinder.context.view_layer.update()
        look_end = arm.pose.bones["head"].rotation_quaternion.copy()
        head_turned = abs(float(look_start.dot(look_end))) < 0.999
        neck_turned = False
        if neck_start is not None:
            neck_end = arm.pose.bones["neck"].rotation_quaternion
            neck_turned = abs(float(neck_start.dot(neck_end))) < 0.999
        assert head_turned or neck_turned, (mesh_name, tuple(look_start), tuple(look_end))

    with tempfile.TemporaryDirectory(prefix="blinder_choreography_") as tmp:
        glb = str(Path(tmp) / "beats.glb")
        usd = str(Path(tmp) / "beats.usda")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            export_animations=True,
            export_skins=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usd,
            export_animation=True,
            export_armatures=True,
        )
        assert Path(glb).stat().st_size > 64
        text = Path(usd).read_text(encoding="utf-8", errors="replace")
        assert "BipedRig" in text or "thigh_l" in text

    from blinder.choreography import choreograph_actors
    from blinder.clip_pack import pack_actors

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _mesh("ActorA", "biped")
    _rig("ActorA", "biped", "ActorARig")
    _mesh("ActorB", "biped")
    blinder.data.objects["ActorB"].location.x = 1.2
    _rig("ActorB", "biped", "ActorBRig")
    staged = choreograph_actors({
        "ActorARig": [{"action": "idle_hold", "duration": 0.3}, {"action": "turn", "yaw": 0.4, "duration": 0.3}],
        "ActorBRig": [{"action": "approach", "target": [1.2, 0.4, 0.0], "duration": 0.4}],
    }, fps=24)
    assert staged["ok"] is True and staged["shared_timing"] is True, staged
    assert staged["frames"][1] > staged["frames"][0]
    assert set(staged["actors"]) == {"ActorARig", "ActorBRig"}

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _mesh("PackA", "biped")
    _rig("PackA", "biped", "PackARig")
    _mesh("PackB", "biped")
    blinder.data.objects["PackB"].location.x = 1.2
    _rig("PackB", "biped", "PackBRig")
    with tempfile.TemporaryDirectory(prefix="blinder_two_actor_pack_") as tmp:
        packed = pack_actors(["PackARig", "PackBRig"], tmp, clips=["idle"], fps=24)
        assert packed["ok"] is True and packed["shared_timing"] is True, packed
        assert packed["frames"] > 1
        assert set(packed["actors"]) == {"PackARig", "PackBRig"}


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_choreography_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "choreography_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("choreography_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("choreography_test: biped and quadruped beats passed")
        return 0
    test_choreography()
    print("choreography_test: biped and quadruped beats passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"choreography_test FAILED: {exc}", file=sys.stderr)
        raise

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stitch a GNM or retargeted face rig onto a body armature head bone.

The default keeps two armatures: the face keeps its own armature, shape keys,
and facial bone parents, and that armature is bone-parented to the body
``head`` bone so posing and gait clips on the body carry the face.
``merge_armatures=True`` copies the facial bones into the body armature.
Grooms whose surface is the face stay parented to that surface and follow it.
"""

from __future__ import annotations

import json

PROP = "blinder_gnm_attach_body"
_FACE_BONES = ("jaw", "eye_l", "eye_r", "ear_l", "ear_r", "tongue")


def attach_body(
    face: str,
    body_rig: str,
    body_mesh: str | None = None,
    head_bone: str = "head",
    align: bool = True,
    groom: str | None = None,
    merge_armatures: bool = False,
) -> dict:
    """Parent ``face`` onto ``body_rig`` at ``head_bone`` and keep the face rig live.

    ``merge_armatures`` copies the facial bones into the body armature and
    rebinds the face mesh to that single skeleton. The default keeps two
    armatures, with the face rig bone-parented to the body head.
    """
    import blinder
    from mathutils import Matrix, Vector

    if not isinstance(face, str) or not face:
        raise ValueError("face must be a nonempty string")
    if not isinstance(body_rig, str) or not body_rig:
        raise ValueError("body_rig must be a nonempty string")
    if not isinstance(head_bone, str) or not head_bone:
        raise ValueError("head_bone must be a nonempty string")
    if not isinstance(align, bool):
        raise TypeError("align must be a boolean")
    if body_mesh is not None and (not isinstance(body_mesh, str) or not body_mesh):
        raise ValueError("body_mesh must be a nonempty string")
    if groom is not None and (not isinstance(groom, str) or not groom):
        raise ValueError("groom must be a nonempty string")
    if not isinstance(merge_armatures, bool):
        raise TypeError("merge_armatures must be a boolean")

    face_obj = blinder.data.objects.get(face)
    if face_obj is None or face_obj.type != "MESH":
        raise ValueError(f"face mesh {face!r} was not found")
    body = blinder.data.objects.get(body_rig)
    if body is None or body.type != "ARMATURE":
        raise ValueError(f"body rig {body_rig!r} was not found")
    if head_bone not in body.data.bones:
        raise ValueError(f"body rig {body_rig!r} has no bone {head_bone!r}")
    if body_mesh is not None:
        mesh_obj = blinder.data.objects.get(body_mesh)
        if mesh_obj is None or mesh_obj.type != "MESH":
            raise ValueError(f"body mesh {body_mesh!r} was not found")

    face_arm = _face_armature(face_obj)
    if face_arm is None:
        face_arm = _ensure_face_armature(face_obj)
    if face_arm == body:
        raise ValueError("face and body must use separate armatures")

    shapes_before = _shape_names(face_obj)
    hierarchy_before = _hierarchy(face_arm)
    grooms = _grooms_for(face_obj, groom)

    if align:
        _align_face(face_obj, face_arm, body, head_bone)

    world = face_arm.matrix_world.copy()
    face_arm.parent = body
    face_arm.parent_type = "BONE"
    face_arm.parent_bone = head_bone
    face_arm.matrix_world = world
    # Bone parenting uses the bone tail. Reapply the world matrix after the
    # parent inverse settles so the face stays where alignment put it.
    blinder.context.view_layer.update()
    face_arm.matrix_world = world
    blinder.context.view_layer.update()

    if face_obj.parent != face_arm:
        mesh_world = face_obj.matrix_world.copy()
        face_obj.parent = face_arm
        face_obj.matrix_parent_inverse = face_arm.matrix_world.inverted()
        face_obj.matrix_world = mesh_world

    for groom_obj in grooms:
        if groom_obj.data.surface != face_obj:
            groom_obj.data.surface = face_obj
        if groom_obj.parent != face_obj:
            groom_world = groom_obj.matrix_world.copy()
            groom_obj.parent = face_obj
            groom_obj.matrix_world = groom_world

    shapes_after = _shape_names(face_obj)
    if shapes_after != shapes_before:
        raise RuntimeError("attach changed the face shape keys")
    hierarchy_after = _hierarchy(face_arm)
    if hierarchy_after != hierarchy_before:
        raise RuntimeError("attach changed the facial bone hierarchy")

    state = {
        "version": 1,
        "face": face_obj.name,
        "body_rig": body.name,
        "body_mesh": body_mesh or "",
        "head_bone": head_bone,
        "face_armature": face_arm.name,
        "grooms": [item.name for item in grooms],
        "shapes": shapes_after,
        "bones": hierarchy_after,
    }
    face_obj[PROP] = json.dumps(state)
    _ = (Matrix, Vector)
    result = {
        "ok": True,
        "face": face_obj.name,
        "body_rig": body.name,
        "body_mesh": body_mesh or "",
        "head_bone": head_bone,
        "face_armature": face_arm.name,
        "aligned": bool(align),
        "shapes": shapes_after,
        "bones": sorted(face_arm.data.bones.keys()),
        "facial_bones": [name for name in _FACE_BONES if name in face_arm.data.bones],
        "grooms": state["grooms"],
        "parent_bone": face_arm.parent_bone,
        "merged": False,
        "armatures": [body.name, face_arm.name],
    }
    if merge_armatures:
        merged = _merge_armatures(face_obj, face_arm, body, head_bone)
        result.update(merged)
        state["merged"] = True
        state["face_armature"] = body.name
        face_obj[PROP] = json.dumps(state)
        result["face_armature"] = body.name
        result["bones"] = sorted(body.data.bones.keys())
    return result


def _merge_armatures(face_obj, face_arm, body, head_bone):
    """Copy facial bones into ``body`` and bind the face mesh to that armature."""
    import blinder

    blinder.context.view_layer.update()
    body_inv = body.matrix_world.inverted()
    face_world = face_arm.matrix_world
    rename = {}
    blinder.context.view_layer.objects.active = body
    body.select_set(True)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        pending = list(face_arm.data.bones)
        created = {}
        guard = 0
        while pending and guard < 256:
            guard += 1
            bone = pending.pop(0)
            dest = bone.name if bone.name not in body.data.edit_bones else f"face_{bone.name}"
            if dest in created.values() or dest in body.data.edit_bones:
                dest = f"face_{bone.name}"
            edit = body.data.edit_bones.new(dest)
            head = body_inv @ (face_world @ bone.head_local)
            tail = body_inv @ (face_world @ bone.tail_local)
            if (tail - head).length < 1e-5:
                tail = head.copy()
                tail.z += 0.02
            edit.head = head
            edit.tail = tail
            edit.use_deform = True
            created[bone.name] = dest
            rename[bone.name] = dest
        for bone in face_arm.data.bones:
            dest = created[bone.name]
            edit = body.data.edit_bones[dest]
            if bone.parent is not None and bone.parent.name in created:
                edit.parent = body.data.edit_bones[created[bone.parent.name]]
            else:
                edit.parent = body.data.edit_bones[head_bone]
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")

    for group in list(face_obj.vertex_groups):
        if group.name in rename and rename[group.name] != group.name:
            group.name = rename[group.name]
    modifier = None
    for item in face_obj.modifiers:
        if item.type == "ARMATURE":
            modifier = item
            break
    if modifier is None:
        modifier = face_obj.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = body
    mesh_world = face_obj.matrix_world.copy()
    face_obj.parent = body
    face_obj.matrix_world = mesh_world
    face_arm_name = face_arm.name
    blinder.data.objects.remove(face_arm, do_unlink=True)
    return {
        "merged": True,
        "armatures": [body.name],
        "renamed_bones": rename,
        "removed_face_armature": face_arm_name,
        "parent_bone": "",
    }


def _face_armature(obj):
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            return modifier.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def _ensure_face_armature(obj):
    import blinder
    from mathutils import Vector

    coords = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    if not coords:
        raise ValueError(f"face mesh {obj.name!r} has no vertices")
    center = sum(coords, Vector((0.0, 0.0, 0.0))) / len(coords)
    data = blinder.data.armatures.new(f"{obj.name}FaceRig")
    arm = blinder.data.objects.new(data.name, data)
    blinder.context.scene.collection.objects.link(arm)
    blinder.context.view_layer.objects.active = arm
    arm.select_set(True)
    blinder.ops.object.mode_set(mode="EDIT")
    try:
        bone = data.edit_bones.new("head")
        bone.head = center
        bone.tail = center + Vector((0.0, 0.0, 0.04))
        bone.use_deform = True
    finally:
        blinder.ops.object.mode_set(mode="OBJECT")
    modifier = obj.modifiers.new(name="GNMFace", type="ARMATURE")
    modifier.object = arm
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    group = obj.vertex_groups.get("head") or obj.vertex_groups.new(name="head")
    group.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    world = obj.matrix_world.copy()
    obj.parent = arm
    obj.matrix_world = world
    return arm


def _align_face(face_obj, face_arm, body, head_bone) -> None:
    import blinder
    from mathutils import Vector

    blinder.context.view_layer.update()
    bone = body.pose.bones[head_bone]
    target = body.matrix_world @ bone.tail
    root = _face_root(face_arm)
    delta = target - root
    if delta.length < 1e-8:
        return
    face_arm.matrix_world.translation = face_arm.matrix_world.translation + delta
    if face_obj.parent != face_arm:
        face_obj.matrix_world.translation = face_obj.matrix_world.translation + delta
    blinder.context.view_layer.update()
    _ = Vector


def _face_root(face_arm):
    bone = face_arm.data.bones.get("head")
    if bone is None:
        roots = [item for item in face_arm.data.bones if item.parent is None]
        bone = roots[0] if roots else face_arm.data.bones[0]
    return face_arm.matrix_world @ bone.head_local


def _shape_names(obj) -> list[str]:
    keys = obj.data.shape_keys
    if keys is None:
        return []
    return [block.name for block in keys.key_blocks]


def _hierarchy(arm) -> dict[str, str]:
    return {
        bone.name: bone.parent.name if bone.parent is not None else ""
        for bone in arm.data.bones
    }


def _grooms_for(face_obj, groom_name: str | None) -> list:
    import blinder

    found = []
    if groom_name is not None:
        groom = blinder.data.objects.get(groom_name)
        if groom is None or groom.type != "CURVES":
            raise ValueError(f"groom {groom_name!r} was not found")
        found.append(groom)
    for obj in blinder.data.objects:
        if obj.type != "CURVES" or obj in found:
            continue
        surface = getattr(obj.data, "surface", None)
        if surface == face_obj or obj.parent == face_obj:
            found.append(obj)
    return found

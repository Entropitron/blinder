# SPDX-FileCopyrightText: 2018-2021 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import blinder
import numpy as np
from mathutils import Vector

from ...io.imp.user_extensions import import_user_extensions
from ...io.imp.gltf2_io_binary import BinaryData
from .animation_utils import make_fcurve, get_or_create_action_and_slot
from .vnode import VNode


def _linear_rotations(keys, output):
    """Fit glTF SLERP with component curves. Subdivide by angle, never by frame count."""
    times = np.asarray(keys, dtype=float).ravel()
    quats = np.asarray(output, dtype=float)
    lengths = np.linalg.norm(quats, axis=1, keepdims=True)
    if np.any(lengths < 1e-10) or np.any(np.diff(times) <= 0):
        raise ValueError("Expected nonzero rotations and strictly increasing key times")
    quats = quats / lengths
    # Choose the shortest arc in source space, before bone or camera corrections
    # can change the sign of a near-zero dot product. Keep the sign at exact ties.
    dots = np.sum(quats[1:] * quats[:-1], axis=1)
    quats[1:] *= np.cumprod(np.where(dots < 0, -1, 1))[:, None]
    angles = np.arccos(np.minimum(np.abs(dots), 1))
    if np.all(angles < .02):
        # Normalized linear interpolation differs by < 3e-7 rad on these arcs.
        return keys, quats, 'LINEAR'

    # At most eight pieces per half-turn. A cubic Hermite approximation
    # of sin/cos over pi/16 has component error <= (pi/16)^4 / 384.
    pieces = np.maximum(1, np.ceil(angles * (16 / np.pi)).astype(int))
    offsets = np.cumsum(pieces) - pieces
    segment = np.repeat(np.arange(len(angles)), pieces)
    u = (np.arange(len(segment)) - offsets[segment]) / pieces[segment]
    stamps = np.append(times[segment] + u * np.diff(times)[segment], times[-1])
    a = angles[segment] / np.pi
    # sin(u*theta) / sin(theta), including the limit at identical keys.
    left = (1-u) * np.sinc((1-u)*a) / np.sinc(a)
    right = u * np.sinc(u*a) / np.sinc(a)
    samples = np.zeros((len(stamps), 3, 4))
    values = samples[:, 1]
    values[:-1] = left[:, None]*quats[segment] + right[:, None]*quats[segment+1]
    values[-1] = quats[-1]
    # Differentiate SLERP on each piece. Incoming and outgoing velocities
    # at an authored key are independent, especially at direction changes.
    theta = (angles / pieces)[segment]
    cosine = np.cos(theta)[:, None]
    factor = 1 / (np.diff(stamps) * np.sinc(theta / np.pi))[:, None]
    samples[:-1, 2] = (values[1:] - cosine*values[:-1]) * factor
    samples[1:, 0] = (cosine*values[1:] - values[:-1]) * factor
    return stamps[:, None], samples.reshape(-1, 4), 'CUBICSPLINE'


class BlenderNodeAnim():
    """Blinder Object Animation."""
    def __new__(cls, *args, **kwargs):
        raise RuntimeError("%s should not be instantiated" % cls)

    @staticmethod
    def anim(gltf, anim_idx, node_idx):
        """Manage animation targeting a node's TRS."""
        animation = gltf.data.animations[anim_idx]
        node = gltf.data.nodes[node_idx]

        if anim_idx not in node.animations.keys():
            return

        for channel_idx in node.animations[anim_idx]:
            channel = animation.channels[channel_idx]
            if channel.target.path not in ['translation', 'rotation', 'scale', 'pointer']:
                continue

            if channel.target.path == "pointer" and channel.target.extensions is None:
                continue

            if channel.target.path == "pointer" and (
                    "KHR_animation_pointer" not in channel.target.extensions or "pointer" not in channel.target.extensions["KHR_animation_pointer"]):
                continue

            if channel.target.path == "pointer":
                pointer_tab = channel.target.extensions["KHR_animation_pointer"]["pointer"].split("/")
                if not (
                    len(pointer_tab) >= 4 and pointer_tab[1] == "nodes" and pointer_tab[3] in [
                        "translation",
                        "rotation",
                        "scale"]):
                    continue

            BlenderNodeAnim.do_channel(gltf, anim_idx, node_idx, channel)

    @staticmethod
    def do_channel(gltf, anim_idx, node_idx, channel):
        animation = gltf.data.animations[anim_idx]
        vnode = gltf.vnodes[node_idx]
        path = channel.target.path

        if path == "pointer":
            path = channel.target.extensions["KHR_animation_pointer"]["pointer"].split("/")[3]

        import_user_extensions('gather_import_animation_channel_before_hook', gltf, animation, vnode, path, channel)

        action, slot = get_or_create_action_and_slot(gltf, node_idx, anim_idx, path)

        sampler = animation.samplers[channel.sampler]
        interpolation = sampler.interpolation
        keys = BinaryData.get_data_from_accessor(gltf, sampler.input)
        output = BinaryData.get_data_from_accessor(gltf, sampler.output)

        blender_path = {"translation": "location", "rotation": "rotation_quaternion", "scale": "scale"}[path]
        group_name = "Object Transforms"
        num_components = 4 if path == "rotation" else 3

        def convert_samples(samples, derivative):
            # Same linear map for keys and tangents. Constant offsets
            # (bone tip, edit-bone translation) do not affect derivatives.
            if path == "translation":
                samples = [gltf.loc_gltf_to_blender(vals) for vals in samples]
                samples = vnode.base_locs_to_final_locs(samples)
                if (
                        not derivative
                        and vnode.type == VNode.Object
                        and vnode.parent is not None
                        and gltf.vnodes[vnode.parent].type == VNode.Bone
                ):
                    bone_length = gltf.vnodes[vnode.parent].bone_length
                    off = Vector((0, -bone_length, 0))
                    samples = [vals + off for vals in samples]
                if vnode.type == VNode.Bone:
                    edit_rot_inv = vnode.editbone_rot.conjugated()
                    if derivative:
                        samples = [edit_rot_inv @ trans for trans in samples]
                    else:
                        edit_trans = vnode.editbone_trans
                        samples = [
                            edit_rot_inv @ (trans - edit_trans)
                            for trans in samples
                        ]
            elif path == "rotation":
                samples = [gltf.quaternion_gltf_to_blender(vals) for vals in samples]
                samples = vnode.base_rots_to_final_rots(samples)
                if vnode.type == VNode.Bone:
                    edit_rot_inv = vnode.editbone_rot.conjugated()
                    samples = [edit_rot_inv @ rot for rot in samples]
            elif path == "scale":
                samples = [gltf.scale_gltf_to_blender(vals) for vals in samples]
                samples = vnode.base_scales_to_final_scales(samples)
            return samples

        if path == 'rotation' and (interpolation or 'LINEAR') == 'LINEAR':
            keys, output, interpolation = _linear_rotations(keys, output)

        # Cubic samples are stored as (in-tangent, value, out-tangent).
        if interpolation == "CUBICSPLINE":
            in_tangents = convert_samples(output[::3], True)
            values = convert_samples(output[1::3], False)
            out_tangents = convert_samples(output[2::3], True)
        else:
            values = convert_samples(output, False)

        if vnode.type == VNode.Bone:
            # Need to animate the pose bone when the node is a bone.
            group_name = vnode.blender_bone_name
            blender_path = 'pose.bones["%s"].%s' % (
                blinder.utils.escape_identifier(vnode.blender_bone_name),
                blender_path
            )

        # Flipping cubic keys would change the signed path and its derivatives.
        if path == 'rotation' and interpolation == 'STEP':
            for i in range(1, len(values)):
                if values[i].dot(values[i - 1]) < 0:
                    values[i] = -values[i]

        render = blinder.context.scene.render
        # Frames per second, including fps_base (24 fps / 1.001, and so on).
        fps = render.fps / render.fps_base

        coords = [0] * (2 * len(keys))
        coords[::2] = (key[0] * fps for key in keys)

        for i in range(0, num_components):
            coords[1::2] = (vals[i] for vals in values)
            if interpolation == "CUBICSPLINE":
                # glTF slopes are per second. One frame is 1/fps seconds.
                tangents = [
                    (in_tangents[k][i] / fps, out_tangents[k][i] / fps)
                    for k in range(len(keys))
                ]
            else:
                tangents = None
            make_fcurve(
                action,
                slot,
                coords,
                data_path=blender_path,
                index=i,
                group_name=group_name,
                interpolation=interpolation,
                tangents=tangents,
            )

        import_user_extensions('gather_import_animation_channel_after_hook',
                               gltf, animation, vnode, path, channel, action)

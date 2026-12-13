# SPDX-FileCopyrightText: 2018-2021 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import blinder
from blinder.gltf_animation import cubic_bounds

from ...io.imp.user_extensions import import_user_extensions
from ...io.imp.gltf2_io_binary import BinaryData
from .animation_utils import make_fcurve, get_or_create_action_and_slot

# rna_ShapeKey_slider_*_range clamps the slider to [-10, 10].
_SLIDER_LIMIT = 10.0


def _cover_slider(gltf, keyblock, low, high):
    """Expand the shape key range to the curve, staying inside the kernel limits."""
    if low < -_SLIDER_LIMIT or high > _SLIDER_LIMIT:
        # Route this through the import operator's reports so MCP clients see it.
        gltf.log.warning(f"Morph {keyblock.name} spans [{low:g}, {high:g}]; scene playback clips to [-10, 10]",
                         popup=True)
    low = max(min(keyblock.slider_min, low), -_SLIDER_LIMIT)
    high = min(max(keyblock.slider_max, high), _SLIDER_LIMIT)
    if high > keyblock.slider_max:
        keyblock.slider_max = high
    if low < keyblock.slider_min:
        keyblock.slider_min = low


class BlenderWeightAnim():
    """Blinder ShapeKey Animation."""
    def __new__(cls, *args, **kwargs):
        raise RuntimeError("%s should not be instantiated" % cls)

    @staticmethod
    def anim(gltf, anim_idx, vnode_id):
        """Manage animation."""
        vnode = gltf.vnodes[vnode_id]

        node_idx = vnode.mesh_node_idx

        import_user_extensions('gather_import_animation_weight_before_hook',
                               gltf, vnode, gltf.data.animations[anim_idx])

        if node_idx is None:
            return

        node = gltf.data.nodes[node_idx]
        obj = vnode.blender_object
        render = blinder.context.scene.render
        fps = render.fps / render.fps_base

        animation = gltf.data.animations[anim_idx]

        if anim_idx not in node.animations.keys():
            return

        for channel_idx in node.animations[anim_idx]:
            channel = animation.channels[channel_idx]
            if channel.target.path == "weights":
                path = channel.target.path
                break
            if channel.target.path == "pointer":
                pointer_tab = channel.target.extensions["KHR_animation_pointer"]["pointer"].split("/")
                if len(pointer_tab) >= 4 and pointer_tab[1] in ["nodes", "meshes"] and pointer_tab[3] == "weights":
                    path = pointer_tab[3]
                    break
        else:
            return

        action, slot = get_or_create_action_and_slot(gltf, vnode_id, anim_idx, path)

        keys = BinaryData.get_data_from_accessor(gltf, animation.samplers[channel.sampler].input)
        values = BinaryData.get_data_from_accessor(gltf, animation.samplers[channel.sampler].output)

        # retrieve number of targets
        pymesh = gltf.data.meshes[gltf.data.nodes[node_idx].mesh]
        nb_targets = len(pymesh.shapekey_names)

        interpolation = animation.samplers[channel.sampler].interpolation
        cubic = interpolation == "CUBICSPLINE"
        # Cubic output groups in-tangent, value, out-tangent for every target.
        times = [key[0] for key in keys]

        coords = [0] * (2 * len(keys))
        coords[::2] = (time * fps for time in times)

        for sk in range(nb_targets):
            if pymesh.shapekey_names[sk] is not None:  # Do not animate shapekeys not created
                samples = [v[0] for v in values[sk::nb_targets]]
                if cubic:
                    coords[1::2] = samples[1::3]
                    # glTF derivatives are per second; fcurve slopes are per frame.
                    tangents = [(a / fps, b / fps) for a, b in zip(samples[::3], samples[2::3], strict=True)]
                    low, high = cubic_bounds(samples, times)
                else:
                    coords[1::2] = samples
                    tangents = None
                    low, high = min(samples), max(samples)

                kb_name = pymesh.shapekey_names[sk]
                data_path = 'key_blocks["%s"].value' % blinder.utils.escape_identifier(kb_name)

                make_fcurve(
                    action,
                    slot,
                    coords,
                    data_path=data_path,
                    group_name="",
                    interpolation=interpolation,
                    tangents=tangents,
                )

                # Key values can sit at zero while the cubic still overshoots.
                _cover_slider(gltf, obj.data.shape_keys.key_blocks[kb_name], low, high)

        import_user_extensions('gather_import_animation_weight_after_hook', gltf, vnode, animation)

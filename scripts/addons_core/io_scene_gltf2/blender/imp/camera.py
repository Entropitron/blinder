# SPDX-FileCopyrightText: 2018-2021 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import blinder
from math import isclose, pi, tan
from ..com.extras import set_extras
from ...io.imp.gltf2_io_binary import BinaryData
from ...io.imp.user_extensions import import_user_extensions


class BlenderCamera():
    """Blinder Camera."""
    def __new__(cls, *args, **kwargs):
        raise RuntimeError("%s should not be instantiated" % cls)

    @staticmethod
    def create(gltf, vnode, camera_id):
        """Camera creation."""
        pycamera = gltf.data.cameras[camera_id]

        import_user_extensions('gather_import_camera_before_hook', gltf, vnode, pycamera)

        if not pycamera.name:
            pycamera.name = "Camera"

        cam = blinder.data.cameras.new(pycamera.name)
        set_extras(cam, pycamera.extras)

        # Blinder create a perspective camera by default
        if pycamera.type == "orthographic":
            cam.type = "ORTHO"

            cam.ortho_scale = max(pycamera.orthographic.xmag, pycamera.orthographic.ymag) * 2

            cam.clip_start = pycamera.orthographic.znear
            cam.clip_end = pycamera.orthographic.zfar

            # Store multiple channel data, as we will need all channels to convert to
            # blender data when animated by KHR_animation_pointer
            if gltf.data.extensions_used is not None and "KHR_animation_pointer" in gltf.data.extensions_used:
                if len(pycamera.animations) > 0:
                    for anim_idx in pycamera.animations.keys():
                        for channel_idx in pycamera.animations[anim_idx]:
                            channel = gltf.data.animations[anim_idx].channels[channel_idx]
                            pointer_tab = channel.target.extensions["KHR_animation_pointer"]["pointer"].split("/")
                            if len(pointer_tab) == 5 and pointer_tab[1] == "cameras" and \
                                    pointer_tab[3] == "orthographic" and \
                                    pointer_tab[4] in ["xmag", "ymag"]:
                                # Store multiple channel data, as we will need all channels to convert to
                                # blender data when animated
                                if not hasattr(pycamera, "multiple_channels_mag"):
                                    pycamera.multiple_channels_mag = {}
                                pycamera.multiple_channels_mag[pointer_tab[4]] = (anim_idx, channel_idx)

        else:
            # glTF specifies the projection, not a physical sensor size.
            # Choose a single sensor for every take so the widest angle
            # clears the kernel's 1 mm lens minimum, including between keys.
            widest = BlenderCamera.widest_angle(gltf, pycamera)
            cam.sensor_height = max(cam.sensor_height, 2.01 * tan(widest / 2))
            cam.lens = BlenderCamera.calc_lens_from_fov(gltf, pycamera.perspective.yfov, cam.sensor_height)
            cam.lens_unit = "FOV"
            cam.sensor_fit = "VERTICAL"

            # TODO: fov/aspect ratio

            cam.clip_start = pycamera.perspective.znear
            if pycamera.perspective.zfar is not None:
                cam.clip_end = pycamera.perspective.zfar
            else:
                # Infinite projection
                cam.clip_end = 1e12  # some big number

        pycamera.blender_object_data = cam  # Needed in case of KHR_animation_pointer
        if pycamera.extras is not None:
            pycamera.extras['blender_object_data'] = cam

        return cam

    @staticmethod
    def widest_angle(gltf, camera):
        from blinder.gltf_animation import cubic_bounds

        widest = camera.perspective.yfov
        for anim_idx, indices in getattr(camera, 'animations', {}).items():
            anim = gltf.data.animations[anim_idx]
            for index in indices:
                channel = anim.channels[index]
                pointer = channel.target.extensions["KHR_animation_pointer"]["pointer"]
                if not pointer.endswith("/perspective/yfov"):
                    continue
                sampler = anim.samplers[channel.sampler]
                values = BinaryData.get_data_from_accessor(gltf, sampler.output)
                if sampler.interpolation == 'CUBICSPLINE':
                    times = BinaryData.get_data_from_accessor(gltf, sampler.input)
                    low, high = cubic_bounds(values, [t[0] for t in times])
                else:
                    low, high = min(values)[0], max(values)[0]
                if not 0 < low <= high < pi:
                    raise ValueError("Animated camera yfov must be inside (0, pi)")
                widest = max(widest, high)
        return widest

    @staticmethod
    def calc_lens_from_fov(gltf, input_value, sensor):
        return (sensor / 2.0) / tan(input_value * 0.5)

    @staticmethod
    def lens_curve(gltf, sensor, keys, values, slopes):
        """Fit lens in mm to a linear or Hermite track authored in radians.

        Interpolating only the converted keys changes the vertical angle even
        for LINEAR. Split in angle space and convert both endpoint derivatives
        by the chain rule. Times and derivatives here are still in seconds.
        """
        times, lenses, handles = [], [], []

        def convert(angle):
            lens = BlenderCamera.calc_lens_from_fov(gltf, angle, sensor)
            return lens, -(sensor / 4 + lens * lens / sensor)

        def hermite(a, b, m, n, u):
            return (1-u)**2 * ((1+2*u)*a + u*m) + u*u * ((3-2*u)*b - (1-u)*n)

        def segment(start, end, a, b, m, n, depth=0):
            # m and n are slopes multiplied by this segment's duration.
            left, dl = convert(a)
            right, dr = convert(b)
            for u in (.25, .5, .75):
                exact, _ = convert(hermite(a, b, m, n, u))
                estimate = hermite(left, right, dl*m, dr*n, u)
                if not isclose(exact, estimate, rel_tol=1e-6):
                    if depth >= 16:
                        raise ValueError("Could not fit animated camera yfov to a lens curve")
                    middle = (start + end) / 2
                    angle = hermite(a, b, m, n, .5)
                    slope = 1.5*(b-a) - .25*(m+n)
                    segment(start, middle, a, angle, m/2, slope/2, depth+1)
                    segment(middle, end, angle, b, slope/2, n/2, depth+1)
                    return
            if not times:
                times.append([start])
                lenses.append([left])
                handles.append(([0.0], [0.0]))
            handles[-1][1][0] = dl*m / (end-start)
            times.append([end])
            lenses.append([right])
            handles.append(([dr*n / (end-start)], [0.0]))

        for i in range(len(keys) - 1):
            start, end = keys[i][0], keys[i + 1][0]
            a, b = values[i][0], values[i + 1][0]
            m = n = b - a
            if slopes is not None:
                m = slopes[i][1][0] * (end - start)
                n = slopes[i + 1][0][0] * (end - start)
            segment(start, end, a, b, m, n)
        return times, lenses, handles

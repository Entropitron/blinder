# SPDX-FileCopyrightText: 2018-2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

import blinder
from blinder.app.handlers import persistent


@persistent
def load_handler(_):
    blinder.ops.mesh.primitive_quad_sphere_add(segments=64)
    blinder.ops.object.mode_set(mode='SCULPT')


def register():
    blinder.app.handlers.load_factory_startup_post.append(load_handler)


def unregister():
    blinder.app.handlers.load_factory_startup_post.remove(load_handler)

# SPDX-FileCopyrightText: 2025 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later


import unittest
import blinder
import sys


class TestObjectEdit(unittest.TestCase):

    def setUp(self):
        import blinder
        if blinder.context.object and blinder.context.object.mode != 'OBJECT':
            blinder.ops.object.mode_set(mode='OBJECT')
        for mesh in [mesh for mesh in blinder.data.meshes]:
            blinder.data.meshes.remove(mesh)
        for ob in [ob for ob in blinder.data.objects]:
            blinder.data.objects.remove(ob)

    def test_auto_smooth_detection(self):
        import blinder
        blinder.ops.mesh.primitive_cube_add()
        ob = blinder.context.object
        blinder.ops.object.shade_auto_smooth(use_auto_smooth=True)
        blinder.ops.object.shade_auto_smooth(use_auto_smooth=True)
        blinder.ops.object.shade_auto_smooth(use_auto_smooth=True)
        blinder.ops.object.shade_auto_smooth(use_auto_smooth=True)
        self.assertEqual(len(ob.modifiers), 1)
        blinder.ops.object.shade_flat()
        self.assertEqual(len(ob.modifiers), 0)
        blinder.ops.object.shade_auto_smooth(use_auto_smooth=True)
        blinder.ops.object.shade_smooth()
        self.assertEqual(len(ob.modifiers), 0)


if __name__ == '__main__':
    import sys
    sys.argv = [__file__] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    unittest.main()

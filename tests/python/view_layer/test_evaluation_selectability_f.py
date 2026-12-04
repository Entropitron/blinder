# SPDX-FileCopyrightText: 2017-2022 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# ############################################################
# Importing - Same For All Render Layer Tests
# ############################################################

import unittest

from view_layer_common import (
    ViewLayerTesting,
    setup_extra_arguments,
)


# ############################################################
# Testing
# ############################################################

class UnitTesting(ViewLayerTesting):
    def test_selectability(self):
        import blinder
        scene = blinder.context.scene
        view_layer = blinder.context.view_layer

        cube = blinder.data.objects.new('guinea pig', blinder.data.meshes.new('mesh'))
        scene_collection = scene.master_collection.collections.new('collection')
        layer_collection = view_layer.collections.link(scene_collection)

        view_layer.update()  # update depsgraph

        scene_collection.objects.link(cube)

        self.assertTrue(layer_collection.enabled)
        self.assertTrue(layer_collection.selectable)

        view_layer.update()  # update depsgraph
        cube.select_set(True)
        self.assertTrue(cube.select_get())


# ############################################################
# Main - Same For All Render Layer Tests
# ############################################################

if __name__ == '__main__':
    UnitTesting._extra_arguments = setup_extra_arguments(__file__)
    unittest.main()

# SPDX-FileCopyrightText: 2025 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Initialization script for Storyboarding template

import blinder
from blinder.app.handlers import persistent


def update_factory_startup_screens():
    # Storyboarding.
    screen = blinder.data.screens["Storyboarding"]
    for area in screen.areas:
        if area.type == 'PROPERTIES':
            # Set Tool settings as default in properties panel.
            space = area.spaces.active
            space.context = 'TOOL'
        elif area.type == 'DOPESHEET_EDITOR':
            # Open sidebar in Dope-sheet.
            space = area.spaces.active
            space.show_region_ui = True


def update_factory_startup_scenes():
    for scene in blinder.data.scenes:
        scene.tool_settings.use_keyframe_insert_auto = True
        scene.tool_settings.gpencil_sculpt.use_scale_thickness = True

        if scene.name == "Edit":
            scene.tool_settings.use_keyframe_insert_auto = False


def update_factory_startup_grease_pencils():
    for grease_pencil in blinder.data.grease_pencils:
        grease_pencil.onion_keyframe_type = 'ALL'


@persistent
def load_handler(_):
    update_factory_startup_screens()
    update_factory_startup_scenes()
    update_factory_startup_grease_pencils()


def register():
    blinder.app.handlers.load_factory_startup_post.append(load_handler)


def unregister():
    blinder.app.handlers.load_factory_startup_post.remove(load_handler)

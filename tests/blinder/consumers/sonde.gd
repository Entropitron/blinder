# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _render.call_deferred()


func _render() -> void:
    var args := OS.get_cmdline_user_args()
    var view := SubViewport.new()
    view.size = Vector2i(640, 512)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    view.own_world_3d = true
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.fov = 29.0
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(.15, .18, .21)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(.60, .64, .68)
    camera.environment = env
    var light := DirectionalLight3D.new()
    view.add_child(light)
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    var model := doc.generate_scene(state)
    view.add_child(model)
    var target := Vector3(0, .135, 0)
    for frame in range(15):
        var angle := deg_to_rad(10 + frame * 3)
        camera.look_at_from_position(target + Vector3(sin(angle), .26, cos(angle)) * .98, target)
        light.rotation_degrees = Vector3(-35, -55 + 9 * frame, 0)
        await RenderingServer.frame_post_draw
        var image := view.get_texture().get_image()
        if image.save_png(args[1].path_join("sonde_%02d.png" % frame)) != OK:
            quit(1)
            return
    print("SONDE " + JSON.stringify({
        "device": RenderingServer.get_video_adapter_name(),
        "engine": Engine.get_version_info().string,
        "draws": view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
        "triangles": view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME),
    }))
    quit(0)

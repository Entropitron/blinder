# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Real renderer only: run in a fresh Godot process per GLB. No GUI interaction.
extends SceneTree


func _initialize() -> void:
    _measure.call_deferred()


func _measure() -> void:
    var args := OS.get_cmdline_user_args()
    var view := SubViewport.new()
    view.size = Vector2i(512, 512)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    view.own_world_3d = true
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.fov = 35.0
    camera.look_at_from_position(Vector3(.42, .42, .82), Vector3(.05, .2, 0))
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(.16, .2, .24)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(.75, .78, .82)
    camera.environment = env
    var light := DirectionalLight3D.new()
    light.rotation_degrees = Vector3(-40, -35, 0)
    view.add_child(light)
    await RenderingServer.frame_post_draw
    var memory := RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_BUFFER_MEM_USED)
    var start := Time.get_ticks_usec()
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    var scene := doc.generate_scene(state)
    view.add_child(scene)
    if args.size() == 3:
        var adapter = load("res://blinder_styles.gd")
        if not adapter or adapter.apply(scene, args[2]) != 4:
            push_error("Expected all four Kestrel material bindings")
            quit(1)
            return
    var import_us := Time.get_ticks_usec() - start
    var player := scene.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    player.play("Reach")
    player.pause()
    # Exclude compilation and first-frame uploads from frame timing.
    for i in range(6):
        await RenderingServer.frame_post_draw
    var times := []
    var draws := []
    var triangles := []
    for clip in ["Reach", "Return"]:
        player.play(clip)
        player.pause()
        for i in range(25):
            start = Time.get_ticks_usec()
            player.seek(i / 24.0, true)
            await RenderingServer.frame_post_draw
            times.append(Time.get_ticks_usec() - start)
            draws.append(view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME))
            triangles.append(view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME))
            if i in [0, 12, 24]:
                var image := view.get_texture().get_image()
                if image.save_png(args[1].path_join(clip + str(i) + ".png")) != OK:
                    quit(1)
                    return
    times.sort()
    var buffer_bytes := RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_BUFFER_MEM_USED) - memory
    print("RENDER " + JSON.stringify({
        "device": RenderingServer.get_video_adapter_name(), "engine": Engine.get_version_info().string,
        "import_us": import_us, "frame_wall_median_us": times[25], "buffer_delta_bytes": buffer_bytes,
        "draws": [draws.min(), draws.max()], "triangles": [triangles.min(), triangles.max()],
    }))
    quit(0)

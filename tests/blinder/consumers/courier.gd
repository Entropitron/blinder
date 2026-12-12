# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Render the delivered GLB, with no editor-side rig or material overrides.
extends SceneTree


func _initialize() -> void:
    _render.call_deferred()


func _render() -> void:
    var args := OS.get_cmdline_user_args()
    var otter := args.size() > 2 and args[2] == "Pebble"
    var view := SubViewport.new()
    view.size = Vector2i(896, 640) if otter else Vector2i(704, 896)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    view.own_world_3d = true
    view.msaa_3d = Viewport.MSAA_4X
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = 1.96
    camera.look_at_from_position(Vector3(-1.55, 1.45, -4), Vector3(-.1, .82, 0))
    if otter:
        camera.size = .54
        camera.look_at_from_position(Vector3(-1.3, .65, -.95), Vector3(0, .16, 0))
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(.93, .89, .79)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(.71, .77, .82)
    camera.environment = env
    var key := DirectionalLight3D.new()
    key.rotation_degrees = Vector3(-42, 144, 0)
    key.light_energy = 1.35
    view.add_child(key)
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    var model := doc.generate_scene(state)
    view.add_child(model)
    var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    for clip in ["Walk", "Idle" if otter else "Wave"]:
        player.play(clip)
        player.pause()
        player.seek(0, true)
        await RenderingServer.frame_post_draw
        var start: PackedByteArray
        for i in range(25):
            player.seek(i / 24.0, true)
            await RenderingServer.frame_post_draw
            var draws := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
            var triangles := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)
            var wrong_draws := (draws < 1 or draws > 16) if otter else draws != 8
            if wrong_draws or triangles > 8000 or triangles == 0:
                push_error("Unexpected geometry: %d draws, %d triangles" % [draws, triangles])
                quit(1)
                return
            var image := view.get_texture().get_image()
            if i == 0:
                start = image.get_data()
            if i == 24:
                # Compare actual pixels: small rounding differences at an
                # MSAA edge can change the entire compressed PNG stream.
                var end := image.get_data()
                var changed := 0
                var delta := 0
                for index in range(start.size()):
                    if start[index] != end[index]:
                        changed += 1
                        delta += absi(start[index] - end[index])
                print("SEAM ", clip, " changed channels: ", changed, " total absolute error: ", delta)
                # Skin interpolation at subpixel edges can affect isolated MSAA samples.
                if (otter and (changed > 256 or delta > 1024)) or (not otter and changed > 16):
                    quit(1)
                    return
            if image.save_png(args[1].path_join(clip + str(i) + ".png")) != OK:
                quit(1)
                return
            if i == 12:
                print("PEBBLE " if otter else "SABLE ", clip, " ", draws, " draws, ", triangles, " triangles")
    quit(0)

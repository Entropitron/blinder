# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Render the delivered GLB, with no editor-side rig or material overrides.
extends SceneTree


func _initialize() -> void:
    _render.call_deferred()


func _render() -> void:
    var args := OS.get_cmdline_user_args()
    var otter := args.size() > 2 and args[2] == "Pebble"
    var footwork := args.size() > 2 and args[2] == "Footwork"
    var wardrobe := args.size() > 2 and args[2] == "Coat"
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
    elif footwork:
        # A side view puts both ground contacts on the same screen row.
        camera.size = .8
        camera.look_at_from_position(Vector3(-3, .31, 0), Vector3(0, .31, 0))
    elif wardrobe:
        camera.size = 1.86
        camera.look_at_from_position(Vector3(2.6, 1.05, 1.35), Vector3(0, .8, .02))
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(.93, .89, .79)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(.71, .77, .82)
    camera.environment = env
    var key := DirectionalLight3D.new()
    key.rotation_degrees = Vector3(-42, 144, 0)
    if wardrobe:
        key.rotation_degrees = Vector3(-38, -36, 0)
    key.light_energy = 1.35
    view.add_child(key)
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    # Preserve every authored key. A 30 Hz bake of the 24 Hz source
    # resamples the gesture twice when queried at its original key times.
    var model: Node
    if wardrobe:
        var clock: Dictionary = state.json.animations[0].extras.blinder_timing
        model = doc.generate_scene(state, float(clock.fps) / float(clock.fps_base))
    else:
        model = doc.generate_scene(state)
    view.add_child(model)
    var coat: MeshInstance3D
    var eyes: MeshInstance3D
    var samples := []
    if wardrobe:
        for part in model.find_children("*", "MeshInstance3D", true, false):
            if part.skin and part.skin.get_bind_count() == 4:
                coat = part
            if part.get_blend_shape_count() == 2:
                eyes = part
        if not coat or not eyes:
            push_error("Missing coat or expressions")
            quit(1)
            return
    var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    for clip in ["Walk", "Idle" if otter else "Wave"]:
        player.play(clip)
        player.pause()
        player.seek(0, true)
        await RenderingServer.frame_post_draw
        var start: PackedByteArray
        var initial_pose := []
        for i in range(25):
            player.seek(i / 24.0, true)
            await RenderingServer.frame_post_draw
            if footwork and (i == 0 or i == 24):
                var rig := model.find_child("*Skeleton*", true, false) as Skeleton3D
                var drift := 0.0
                for bone in rig.get_bone_count():
                    var pose := rig.get_bone_global_pose(bone)
                    if i == 0:
                        initial_pose.append(pose)
                    else:
                        drift = maxf(drift, pose.origin.distance_to(initial_pose[bone].origin))
                if i == 24:
                    print("POSE ", clip, " seam drift (m) ", drift)
                    if initial_pose.size() != 32 or drift > .000001:
                        quit(1)
                        return
            var draws := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
            var triangles := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)
            var wrong_draws := (draws < 1 or draws > 16) if otter else draws != 8
            if footwork:
                # Culling the independent eye mesh saves one draw.
                wrong_draws = draws != 7 or triangles != 4652
            elif wardrobe:
                wrong_draws = draws != 10 or triangles != 4916
                var baked := coat.bake_mesh_from_current_skeleton_pose()
                var points := []
                for surface in baked.get_surface_count():
                    for vertex in baked.surface_get_arrays(surface)[Mesh.ARRAY_VERTEX]:
                        var p := coat.to_global(vertex)
                        points.append([p.x, p.y, p.z])
                samples.append({"frame": i + (1 if clip == "Walk" else 25), "points": points,
                                "blink": eyes.get_blend_shape_value(eyes.find_blend_shape_by_name("Blink")),
                                "glance": eyes.get_blend_shape_value(eyes.find_blend_shape_by_name("Glance"))})
            if wrong_draws or triangles > 8000 or triangles == 0:
                push_error("Unexpected geometry: %d draws, %d triangles" % [draws, triangles])
                quit(1)
                return
            var image := view.get_texture().get_image()
            if footwork:
                # Count dark sole pixels on the projected ground row. One
                # flat shoe spans ~174 pixels; a tilted edge touches only a few.
                var ground := floori(view.size.y * (.5 + camera.position.y / camera.size))
                var contact := 0
                for x in view.size.x:
                    if image.get_pixel(x, ground - 1).r < .47:
                        contact += 1
                    if image.get_pixel(x, ground + 1).r < .47:
                        push_error("Foot below floor")
                        quit(1)
                        return
                var strike: bool = i == 0 or i == 24 or (clip == "Walk" and i == 12)
                var flat: bool = clip == "Wave" and i >= 6 and i <= 18
                if contact == 0 or (strike and contact > 30) or (flat and contact < 300):
                    push_error("Unexpected foot contact: %s %d %d" % [clip, i, contact])
                    quit(1)
                    return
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
                # The foot close-up magnifies the shoes by 2.45x. Bound both
                # the changed channels and total code error as well as joint drift.
                if footwork or wardrobe:
                    if changed > 64 or delta > 512:
                        quit(1)
                        return
                elif (otter and (changed > 256 or delta > 1024)) or (not otter and changed > 16):
                    quit(1)
                    return
            if image.save_png(args[1].path_join(clip + str(i) + ".png")) != OK:
                quit(1)
                return
            if i == 12:
                print("PEBBLE " if otter else "SABLE ", clip, " ", draws, " draws, ", triangles, " triangles")
    if wardrobe:
        var file := FileAccess.open(args[1].path_join("coat.json"), FileAccess.WRITE)
        file.store_string(JSON.stringify(samples, "", true, true))
        file.close()
    quit(0)

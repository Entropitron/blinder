# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Compare both paths on the same imported skeleton, viewport and camera trajectory.
extends SceneTree


func _initialize() -> void:
    _render.call_deferred()


func _bindings(adapter, model: Node) -> bool:
    var surfaces := []
    for node in model.find_children("*", "MeshInstance3D", true, false):
        for i in range(node.mesh.get_surface_count()):
            surfaces.append([node, i])
    if surfaces.size() != 8:
        return false
    # Conflict at the end of the traversal must not partially replace earlier surfaces.
    var owner: MeshInstance3D = surfaces.back()[0]
    var index: int = surfaces.back()[1]
    var custom := StandardMaterial3D.new()
    owner.set_surface_override_material(index, custom)
    if adapter.apply(model, "res://courier", true) != -1 or owner.get_surface_override_material(index) != custom:
        return false
    owner.set_surface_override_material(index, null)
    for folder in ["missing", "wrong", "unresolved", "duplicate"]:
        if adapter.apply(model, "res://" + folder, true) != -1:
            return false
        for entry in surfaces:
            if entry[0].get_surface_override_material(entry[1]) != null:
                return false
    for i in range(2):
        if adapter.apply(model, "res://courier", true) != 8:
            return false
    owner.set_surface_override_material(index, custom)
    if adapter.apply(model, "res://courier", true) != -1:
        return false
    if adapter.restore(model) != 7 or adapter.restore(model) != 0:
        return false
    if owner.get_surface_override_material(index) != custom:
        return false
    owner.set_surface_override_material(index, null)
    for entry in surfaces:
        if entry[0].get_surface_override_material(entry[1]) != null:
            return false
    return true


func _render() -> void:
    var args := OS.get_cmdline_user_args()
    var view := SubViewport.new()
    view.size = Vector2i(384, 512)
    view.transparent_bg = true
    view.own_world_3d = true
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var camera := Camera3D.new()
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = 1.96
    view.add_child(camera)
    var key := DirectionalLight3D.new()
    key.shadow_enabled = false
    view.add_child(key)
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    var model := doc.generate_scene(state)
    view.add_child(model)
    var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    var adapter = load("res://blinder_styles.gd")
    if not _bindings(adapter, model):
        push_error("Style verification, rollback or restoration failed")
        quit(1)
        return
    for mode in ["portable", "dynamic"]:
        if mode == "dynamic" and adapter.apply(model, "res://courier", true) != 8:
            push_error("Failed to bind all surfaces, including the eyes")
            quit(1)
            return
        for clip in ["Walk", "Wave"]:
            player.play(clip)
            player.pause()
            player.seek(0, true)
            await RenderingServer.frame_post_draw
            var frames := []
            # Samples 25 and 26 repeat the opening pose with changed light only,
            # then restore both camera and light for a repeatability control.
            for i: int in range(27) + range(24, -1, -1):
                var phase := TAU * (i % 24) / 24.0 if i < 25 else 0.0
                var offset := Vector3(-1.45, .63, -4).rotated(Vector3.UP, .45 * sin(phase))
                var center := Vector3(-.1, .82, 0)
                camera.look_at_from_position(center + offset, center)
                var yaw := 144.0 + 78.0 * sin(phase)
                key.rotation_degrees = Vector3(-42, 220 if i == 25 else yaw, 0)
                player.seek(i / 24.0 if i <= 24 else 0.0, true)
                await RenderingServer.frame_post_draw
                var draws := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
                var triangles := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)
                var expected := Vector2i(12, 7436) if mode == "dynamic" else Vector2i(8, 4844)
                if Vector2i(draws, triangles) != expected:
                    push_error("Unexpected render counts: %d, %d" % [draws, triangles])
                    quit(1)
                    return
                var image := view.get_texture().get_image()
                if frames.size() == 27:
                    if frames[i] != image.get_data():
                        push_error("History-dependent pixels at %s %s %d" % [mode, clip, i])
                        quit(1)
                        return
                    continue
                frames.append(image.get_data())
                var path := args[1].path_join(mode).path_join(clip + str(i) + ".png")
                if image.save_png(path) != OK:
                    quit(1)
                    return
            print("COURIER ", mode, " ", clip, " reverse replay matched")
    quit(0)

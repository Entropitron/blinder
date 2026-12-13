# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Compare the same live GLB with Cycles and engine-matched prelit cards.
extends SceneTree


func _initialize() -> void:
    _run.call_deferred()


func _fail(message: String) -> void:
    print("FAIL: ", message)
    quit(1)


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    var adapter = load(args[0])
    var card: Node3D = adapter.load_card(args[1], args[2], args[3])
    if card == null:
        _fail("card load: " + str(adapter.last_error))
        return
    var document := GLTFDocument.new()
    var state := GLTFState.new()
    var imported := document.append_from_file(args[4], state)
    if imported != OK:
        _fail("GLB import: " + error_string(imported))
        return
    var near: Node = document.generate_scene(state)
    if near == null:
        _fail("GLB import produced no scene")
        return
    var manifest: Dictionary = card.get_meta("blinder_impostor")
    var viewport := SubViewport.new()
    viewport.own_world_3d = true
    var pixels := int(manifest.views[0].rect.width)
    viewport.size = Vector2i(pixels, pixels)
    viewport.transparent_bg = true
    viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(viewport)
    var placement := Node3D.new()
    placement.position = Vector3(0.94, 0, 6)
    placement.rotation.y = deg_to_rad(12)
    viewport.add_child(placement)
    placement.add_child(near)
    var camera := Camera3D.new()
    var env := Environment.new()
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(0.62, 0.68, 0.74).linear_to_srgb()
    env.ambient_light_energy = 0.15
    camera.environment = env
    viewport.add_child(camera)
    var light := DirectionalLight3D.new()
    viewport.add_child(light)
    light.shadow_enabled = false
    light.look_at(Vector3(0.220088, -0.880352, -0.420168))
    light.light_color = Color(1.0, 0.97, 0.92).linear_to_srgb()
    light.light_energy = 5.0
    if args.size() == 6:
        var posed := placement.transform
        placement.scale = Vector3(-1, 1, 1)
        var mirrored: Array = await adapter.capture_views(card, placement, camera, args[5])
        if not mirrored.is_empty() or "reflection" not in adapter.last_error or DirAccess.dir_exists_absolute(args[5]):
            quit(1)
            return
        placement.transform = posed
        var invalid := manifest.duplicate(true)
        invalid.views[-1].erase("camera_direction")
        card.set_meta("blinder_impostor", invalid)
        var rejected: Array = await adapter.capture_views(card, placement, camera, args[5])
        if not rejected.is_empty() or "layout" not in adapter.last_error or DirAccess.dir_exists_absolute(args[5]):
            quit(1)
            return
        card.set_meta("blinder_impostor", manifest)
        camera.h_offset = 2.0
        camera.v_offset = -3.0
        viewport.render_target_clear_mode = SubViewport.CLEAR_MODE_NEVER
        var captures: Array = await adapter.capture_views(card, placement, camera, args[5])
        if captures.size() != manifest.views.size():
            print("Capture failed: ", adapter.last_error)
            quit(1)
            return
        print("CAPTURES ", JSON.stringify(captures))
    placement.add_child(card)
    var width := float(manifest.scale.width_m)
    camera.set_orthogonal(width, width * 0.1, width * 5)
    var pivot: Array = manifest.pivot.card_center
    var center := Vector3(pivot[0], pivot[2], -pivot[1])
    for angle in [0.0, 22.5, 67.5, 157.5]:
        var viewer := center + Vector3.BACK.rotated(Vector3.UP, deg_to_rad(angle)) * width * 3
        camera.look_at_from_position(placement.to_global(viewer), placement.to_global(center))
        adapter.apply_view(card, viewer)
        var frames := []
        var counts := []
        for far in [false, true]:
            near.visible = not far
            card.visible = far
            for i in 3:
                await RenderingServer.frame_post_draw
            frames.append(viewport.get_texture().get_image())
            counts.append([
                viewport.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
                viewport.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)])
        print("SWITCH ", JSON.stringify([angle, counts, _compare(frames[0], frames[1])]))
    quit(0)


func _compare(a: Image, b: Image) -> Array:
    var covered := 0
    var overlap := 0
    var error := 0.0
    for y in a.get_height():
        for x in a.get_width():
            var p := a.get_pixel(x, y)
            var q := b.get_pixel(x, y)
            if maxf(p.a, q.a) >= 0.5:
                covered += 1
            if minf(p.a, q.a) >= 0.5:
                overlap += 1
                error += absf(p.r - q.r) + absf(p.g - q.g) + absf(p.b - q.b)
    return [float(overlap) / maxi(1, covered), error / (3 * overlap) if overlap else null]

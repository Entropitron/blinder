# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Inspect the imported PBR material first. Isolate the shade and disable
## lighting only for comparison with the unlit Cycles holdout.
extends SceneTree


func _initialize() -> void:
    run.call_deferred()


func run() -> void:
    if not OS.is_debug_build():
        quit(1)
        return
    var args := OS.get_cmdline_user_args()
    var directory := args[0]
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    assert(doc.append_from_file(directory.path_join("painted/asset.glb"), state) == OK)
    var model := doc.generate_scene(state)
    var shade := model.find_child("Shade", true, false) as MeshInstance3D
    var socket := model.find_child("BulbSocket", true, false) as Node3D
    var hinge := model.find_child("Hinge", true, false) as Node3D
    assert(shade.get_parent() == hinge and socket.get_parent() == hinge)
    var paint := shade.get_active_material(0) as StandardMaterial3D
    assert(paint.resource_name == "Paint" and paint.shading_mode == BaseMaterial3D.SHADING_MODE_PER_PIXEL)
    assert(is_equal_approx(paint.roughness, 0.42) and paint.metallic == 0 and paint.albedo_color == Color.WHITE)
    var imported := paint.albedo_texture.get_image()
    var expected := Image.load_from_file(directory.path_join("finish/base_color.png"))
    assert(imported.get_size() == Vector2i(512, 512) and expected.get_size() == imported.get_size())
    imported.clear_mipmaps()
    imported.convert(Image.FORMAT_RGB8)
    expected.convert(Image.FORMAT_RGB8)
    assert(imported.get_data() == expected.get_data())
    paint.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
    model.find_child("Base", true, false).hide()
    model.find_child("Stand", true, false).hide()

    var view := SubViewport.new()
    view.size = Vector2i(1024, 1024)
    view.own_world_3d = true
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.fov = rad_to_deg(2.0 * atan(18.0 / 49.0))
    var angle := deg_to_rad(args[1].to_float())
    var target := Vector3(0.04, 0.19, 0)
    camera.look_at_from_position(target + Vector3(1.06 * sin(angle), args[2].to_float(), 1.06 * cos(angle)), target)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color.BLACK
    camera.environment = env
    view.add_child(model)
    var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    assert(player.get_animation_list().size() == 1)
    player.play(player.get_animation_list()[0])
    player.pause()
    for i in range(3):
        player.seek(i * 0.5, true)
        await RenderingServer.frame_post_draw
        var rotation := Quaternion(Vector3.FORWARD, i * PI / 6)
        var pivot := Vector3(0, 0.352, 0)
        assert(hinge.quaternion.angle_to(rotation) < 0.001)
        assert(shade.global_position.distance_to(pivot + rotation * Vector3(0.084, 0, 0)) < 0.001)
        assert(socket.global_position.distance_to(pivot + rotation * Vector3(0.084, 0.136/3, 0)) < 0.001)
        assert(view.get_texture().get_image().save_png(directory.path_join("engine%d.png" % i)) == OK)
    print("PASS: painted GLB texture and hinge poses")
    quit()

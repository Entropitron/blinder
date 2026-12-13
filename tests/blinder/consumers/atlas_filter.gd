# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Measure the edge of an inset UV chart with and without a four-texel gutter.
extends SceneTree


func _initialize() -> void:
    run.call_deferred()


func run() -> void:
    if not OS.is_debug_build():
        quit(1)
        return
    var directory := OS.get_cmdline_user_args()[0]
    var view := SubViewport.new()
    view.own_world_3d = true
    view.size = Vector2i(128, 128)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.look_at_from_position(Vector3.UP * 3, Vector3.ZERO, Vector3.FORWARD)
    for label in ["control", "gutter"]:
        var doc := GLTFDocument.new()
        var state := GLTFState.new()
        assert(doc.append_from_file(directory.path_join(label + "/game/asset.glb"), state) == OK)
        var model := doc.generate_scene(state)
        view.add_child(model)
        var board := model.find_child("Board", true, false) as MeshInstance3D
        var paint := board.get_active_material(0) as StandardMaterial3D
        var albedo := paint.albedo_texture.get_image()
        assert(albedo.get_size() == Vector2i(32, 32))
        # Runtime glTF imports can omit the mip chain. Exercise trilinear
        # sampling with the same Godot-generated levels on both assets.
        assert(albedo.generate_mipmaps() == OK)
        paint.albedo_texture = ImageTexture.create_from_image(albedo)
        paint.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
        paint.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
        for width in [128.0, 7.25]:
            # At the smaller scale the outer sample is just inside the chart,
            # not aligned on a mip texel center.
            camera.set_orthogonal(256.0 / width, .01, 10)
            for frame in 3:
                await RenderingServer.frame_post_draw
            var image := view.get_texture().get_image()
            var edge := 64 - ceili(width / 2)
            var center := image.get_pixel(64, 64).r
            var loss := center - image.get_pixel(edge, 64).r
            print("ATLAS ", label, " width ", width, " red loss ", loss)
            assert(center > .98)
            assert(loss > .1 if label == "control" else absf(loss) < .01)
        model.queue_free()
    print("PASS: atlas")
    quit()

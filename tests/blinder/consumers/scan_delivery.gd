# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Compare a measured normal with the same tilt in geometry under four suns.
extends SceneTree


func _initialize() -> void:
    run.call_deferred()


func patch(image: Image, cx: int) -> Vector3:
    var mean := Vector3.ZERO
    for y in range(24, 40):
        for x in range(cx - 8, cx + 8):
            var pixel := image.get_pixel(x, y).srgb_to_linear()
            mean += Vector3(pixel.r, pixel.g, pixel.b)
    return mean / 256.0


func check_gloss(view: SubViewport, sun: DirectionalLight3D) -> Array:
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    assert(doc.append_from_file(OS.get_cmdline_user_args()[1], state) == OK)
    var model := doc.generate_scene(state)
    view.add_child(model)
    var mesh := model.find_child("Sample", true, false) as MeshInstance3D
    var finish := mesh.get_active_material(0) as StandardMaterial3D
    assert(finish.roughness_texture != null)
    var reference_finish := finish.duplicate() as StandardMaterial3D
    reference_finish.roughness_texture = null
    var results := []
    sun.light_energy = 0.6
    for degrees in [5, 35, 70]:
        var angle := deg_to_rad(degrees)
        sun.look_at(Vector3(-sin(angle), -cos(angle), 0), Vector3.UP)
        var pairs := []
        # Compare the actual packed material against two constant finishes
        # at the same screen positions. Leave normals and base color intact.
        for roughness in [1.0, 0.32, 0.72]:
            mesh.material_override = null if roughness == 1.0 else reference_finish
            reference_finish.roughness = roughness
            for frame in 3:
                await RenderingServer.frame_post_draw
            var image := view.get_texture().get_image()
            pairs.append([patch(image, 16), patch(image, 48)])
        var errors := []
        for side in 2:
            var actual: Vector3 = pairs[0][side]
            for reference in [side + 1, 2 - side]:
                errors.append((actual - pairs[reference][side]).abs().dot(Vector3.ONE) / 3)
        results.append(errors)
    return results


func run() -> void:
    if not OS.is_debug_build():
        quit(1)
        return
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    assert(doc.append_from_file(OS.get_cmdline_user_args()[0], state) == OK)
    var model := doc.generate_scene(state)
    var view := SubViewport.new()
    view.own_world_3d = true
    view.size = Vector2i(64, 64)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    view.add_child(model)
    var mesh := model.find_child("Sample", true, false) as MeshInstance3D
    var finish := mesh.get_active_material(0) as StandardMaterial3D
    assert(finish.normal_enabled and finish.normal_texture != null and finish.albedo_texture != null)
    var camera := Camera3D.new()
    camera.set_orthogonal(0.032, 0.01, 1.0)
    view.add_child(camera)
    var center := Vector3(0.032, 0, -0.032)
    camera.look_at_from_position(center + Vector3.UP * 0.2, center, Vector3.FORWARD)
    var sun := DirectionalLight3D.new()
    view.add_child(sun)
    # Scene IR X,Y,Z become X,-Z,Y axes in Godot. A slope of +0.2 in X
    # and -0.4 in V has the geometric normal (-1, 5, -2) after conversion.
    var tilt := Basis(Quaternion(Vector3.UP, Vector3(-1, 5, -2).normalized()))
    var initial := mesh.global_transform
    var errors := []
    var controls := []
    for direction in [Vector3.LEFT, Vector3.RIGHT, Vector3.FORWARD, Vector3.BACK]:
        sun.look_at(-direction - Vector3.UP * 0.55, Vector3.UP)
        var colors := []
        for mode in ["scan", "geometry", "flat"]:
            finish.normal_enabled = mode == "scan"
            mesh.global_transform = initial
            if mode == "geometry":
                mesh.global_transform = Transform3D(tilt, center - tilt * center) * initial
            for frame in 3:
                await RenderingServer.frame_post_draw
            colors.append(patch(view.get_texture().get_image(), 32))
        errors.append((colors[0] - colors[1]).abs().dot(Vector3.ONE) / 3)
        controls.append((colors[2] - colors[1]).abs().dot(Vector3.ONE) / 3)
    model.free()
    var gloss := await check_gloss(view, sun)
    print("SCAN ", JSON.stringify([errors, controls, gloss]))
    quit()

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _render.call_deferred()


func _render() -> void:
    var view := SubViewport.new()
    view.size = Vector2i(384, 384)
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    view.own_world_3d = true
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = 2.4
    camera.position.z = 4
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color.BLACK
    env.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
    camera.environment = env
    var light := DirectionalLight3D.new()
    view.add_child(light)
    var surface := MeshInstance3D.new()
    var sphere := SphereMesh.new()
    sphere.radius = 1
    sphere.height = 2
    sphere.radial_segments = 128
    sphere.rings = 64
    surface.mesh = sphere
    view.add_child(surface)
    for profile in ["cel", "toon", "ink", "painterly"]:
        surface.show()
        var material := load("res://" + profile + ".tres") as ShaderMaterial
        if not material or not material.get_shader_parameter("cel_ramp"):
            quit(1)
            return
        surface.material_override = material
        var rim: float = material.get_shader_parameter("rim_strength")
        var spark: float = material.get_shader_parameter("highlight_strength")
        material.set_shader_parameter("highlight_strength", 0.0)
        material.set_shader_parameter("rim_strength", 0.0)
        for frame in range(13):
            if frame == 1:
                material.set_shader_parameter("highlight_strength", spark)
                material.set_shader_parameter("rim_strength", rim)
            var t := maxf(0, frame - 1) / 10.0
            if frame == 12:
                t = 0
            camera.look_at_from_position(Vector3(sin(t * 0.6), 0, cos(t * 0.6)) * 4, Vector3.ZERO)
            light.rotation.y = deg_to_rad(-55 + 135 * t)
            await RenderingServer.frame_post_draw
            var image := view.get_texture().get_image()
            if image.save_png("res://%s_%02d.png" % [profile, frame]) != OK:
                quit(1)
                return
        surface.hide()
        var loader := GLTFDocument.new()
        var state := GLTFState.new()
        if loader.append_from_file("res://%s/asset.glb" % profile, state) != OK:
            quit(1)
            return
        var baked := loader.generate_scene(state)
        view.add_child(baked)
        for pose in ["baked", "relit"]:
            light.rotation.y = deg_to_rad(-55 if pose == "baked" else 80)
            await RenderingServer.frame_post_draw
            if view.get_texture().get_image().save_png("res://%s_%s.png" % [profile, pose]) != OK:
                quit(1)
                return
        baked.queue_free()
    print("STYLE ", RenderingServer.get_video_adapter_name())
    quit(0)

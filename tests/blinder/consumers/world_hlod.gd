# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _compare.call_deferred()


func fail(message: String) -> void:
    print("HLOD FAIL ", message)
    quit(1)


func _foreground(color: Color) -> bool:
    return absf(color.r - 1.0) > 0.02 or color.g > 0.02 or absf(color.b - 1.0) > 0.02


func _stats(view: SubViewport) -> Vector2i:
    return Vector2i(
        view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
        view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME))


func _frame(parent: Node3D, camera: Camera3D, light: DirectionalLight3D) -> bool:
    var box := AABB()
    var first := true
    for mesh in parent.find_children("*", "MeshInstance3D", true, false):
        mesh.force_update_transform()
        var world_box: AABB = mesh.global_transform * mesh.get_aabb()
        box = world_box if first else box.merge(world_box)
        first = false
    if first:
        return false
    var center := box.get_center()
    var extent := maxf(box.size.length(), 1.0)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.look_at_from_position(center + Vector3(extent, extent * 0.75, extent), center)
    camera.size = extent * 1.15
    light.shadow_enabled = false
    light.look_at_from_position(center + Vector3(-extent, extent * 1.2, extent * 0.3), center)
    return true


func _compare() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 4:
        fail("expected adapter, world directory, cell key, and HLOD directory")
        return
    var info := Engine.get_version_info()
    var method := RenderingServer.get_current_rendering_method()
    var device := RenderingServer.get_video_adapter_name()
    if method != "gl_compatibility":
        fail(method)
        return
    var adapter = load(args[0])
    var world_dir: String = args[1]
    var key: String = args[2]
    var hlod_dir: String = args[3]
    var view := SubViewport.new()
    view.size = Vector2i(384, 384)
    view.own_world_3d = true
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    view.msaa_3d = Viewport.MSAA_DISABLED
    view.screen_space_aa = Viewport.SCREEN_SPACE_AA_DISABLED
    view.use_taa = false
    root.add_child(view)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(1, 0, 1)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
    env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    env.glow_enabled = false
    var camera := Camera3D.new()
    camera.environment = env
    view.add_child(camera)
    var light := DirectionalLight3D.new()
    view.add_child(light)
    var parent := Node3D.new()
    view.add_child(parent)
    var cell: Node3D = adapter.load_cell(world_dir, key)
    if cell == null:
        fail("unbatched load_cell")
        return
    parent.add_child(cell)
    if not _frame(parent, camera, light):
        fail("empty near cell")
        return
    await RenderingServer.frame_post_draw
    await RenderingServer.frame_post_draw
    var near_stats := _stats(view)
    var near_image := view.get_texture().get_image()
    var receipt := FileAccess.get_sha256(hlod_dir.path_join("hlod.json"))
    var tiers := {key: {"directory": hlod_dir, "manifest_sha256": receipt}}
    if not adapter.update_lod(parent, world_dir, tiers, Vector3(0, 0, 100), 5.0, 10.0):
        fail("update_lod")
        return
    if parent.get_child_count() != 1 or not parent.get_child(0).has_meta("blinder_hlod"):
        fail("far tier was not installed")
        return
    await RenderingServer.frame_post_draw
    await RenderingServer.frame_post_draw
    var far_stats := _stats(view)
    var far_image := view.get_texture().get_image()
    var metrics: Dictionary = near_image.compute_image_metrics(far_image, false)
    var occupied := 0
    var changed := 0
    var overlap := 0
    var color_error := 0.0
    var worst := 0.0
    var worst_at := Vector2i.ZERO
    for y in near_image.get_height():
        for x in near_image.get_width():
            var pa := near_image.get_pixel(x, y)
            var pb := far_image.get_pixel(x, y)
            var near_on := _foreground(pa)
            var far_on := _foreground(pb)
            if near_on != far_on:
                changed += 1
            if near_on:
                occupied += 1
            if not near_on or not far_on:
                continue
            overlap += 1
            var delta := (absf(pa.r - pb.r) + absf(pa.g - pb.g) + absf(pa.b - pb.b)) / 3.0
            color_error += delta
            if delta > worst:
                worst = delta
                worst_at = Vector2i(x, y)
    var fg_mean := color_error / float(maxi(overlap, 1))
    var mean := float(metrics.mean) / 255.0
    var psnr := float(metrics.peak_snr)
    print("HLOD source_draws=%d hlod_draws=%d source_triangles=%d hlod_triangles=%d silhouette=%d changed=%d fg_mean=%.6f rgb_mean=%.6f rgb_psnr=%.3f worst=%.5f at=%s,%s device=%s version=%s method=%s" % [
        near_stats.x, far_stats.x, near_stats.y, far_stats.y, occupied, changed, fg_mean, mean, psnr, worst,
        worst_at.x, worst_at.y, device, info.string, method])
    if near_stats.y != far_stats.y or near_stats.y != 48:
        fail("triangles %s -> %s" % [near_stats, far_stats])
        return
    if near_stats.x != 4 or far_stats.x != 1:
        fail("draws %s -> %s" % [near_stats, far_stats])
        return
    # Baking into world-space floats can move a rasterized edge by a
    # sample. Keep silhouette coverage separate from interior RGB error.
    if occupied < 6000 or changed > 2:
        fail("silhouette %d changed %d" % [occupied, changed])
        return
    # Godot packs vertex colors into bytes; allow half a code on average.
    if overlap <= 0 or fg_mean * 255.0 > 0.5:
        var sample := "near %s far %s" % [near_image.get_pixel(worst_at.x, worst_at.y), far_image.get_pixel(worst_at.x, worst_at.y)]
        fail("foreground mean %.6f %s" % [fg_mean, sample])
        return
    print("PASS: arch bake")
    quit(0)

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    check.call_deferred()


func cast(a: Vector3, b: Vector3) -> String:
    var query := PhysicsRayQueryParameters3D.create(a, b)
    var hit := root.world_3d.direct_space_state.intersect_ray(query)
    if hit.is_empty():
        return ""
    return hit.collider.get_meta("blinder_id") + ":" + hit.collider.get_meta("blinder_collider")


func sweep(start: Vector3, end: Vector3, size: Vector3) -> float:
    var box := BoxShape3D.new()
    box.size = size
    var query := PhysicsShapeQueryParameters3D.new()
    query.shape = box
    query.transform = Transform3D(Basis.IDENTITY, start + Vector3.UP * size.y / 2.0)
    query.motion = end - start
    var hit := root.world_3d.direct_space_state.cast_motion(query)
    assert(hit.size() == 2)
    return hit[0]


func check() -> void:
    if not OS.is_debug_build():
        push_error("World playback requires assertions enabled")
        quit(1)
        return
    var args := OS.get_cmdline_user_args()
    var adapter = load(args[0])
    var index = JSON.parse_string(FileAccess.get_file_as_string(args[1].path_join("world.json")))
    var key: String
    for entry in index.cells:
        if entry.usd_layout == "references":
            key = entry.key
    var cell: Node3D = adapter.load_cell(args[1], key)
    root.add_child(cell)
    await physics_frame
    await physics_frame
    assert(cell.get_child_count() == 2)
    assert(cell.get_child(0).get_meta("blinder_components").room == "hall")
    assert(cell.find_children("*", "MeshInstance3D", true, false).size() == 6)
    assert(cell.find_children("*", "StaticBody3D", true, false).size() == 8)
    assert(cast(Vector3(0, 1, 2), Vector3(0, 1, -2)) == "")
    assert(cast(Vector3(-1.75, 1, 2), Vector3(-1.75, 1, -2)) == "front:west")
    assert(cast(Vector3(0, 1, 0), Vector3(0, 5, 0)) == "front:beam")
    assert(cast(Vector3(0, 1, 3.75), Vector3(0, -1, 3.75)) == "front:landing")
    assert(cast(Vector3(10, 1, 0), Vector3(6, 1, 0)) == "")
    assert(cast(Vector3(10, 1, -2.625), Vector3(6, 1, -2.625)) == "side:east")
    assert(cast(Vector3(13.5, 1, 0), Vector3(13.5, -1, 0)) == "side:landing")
    # Same analytic entry fractions as world_playback_test.clearance. Leave
    # a small floor gap and room for the physics backend's contact margin.
    var front := Vector3(0, .02, 4)
    var rear := Vector3(0, .02, -4)
    var clear := sweep(front, rear, Vector3(.5, 1.8, .6))
    var high := sweep(front, rear, Vector3(.5, 2.76, .6))
    var side := sweep(Vector3(14, .02, 2.7), Vector3(3, .02, 2.7), Vector3(.4, 1.8, .4))
    print("SWEEPS clear, high, side: ", clear, ", ", high, ", ", side)
    assert(clear == 1 and absf(high - 3.3/8) < .005 and absf(side - 5.2/11) < .005)
    cell.free()
    await physics_frame
    await physics_frame
    assert(cast(Vector3(13.5, 1, 0), Vector3(13.5, -1, 0)) == "")
    assert(adapter.load_cell(args[2], key) == null)
    print("PASS: two entrances, six meshes, eight static bodies, passage, unload and stale GLB")
    # The dummy headless renderer does not store MultiMesh transforms.
    if args.size() > 4:
        await points(adapter, args[3], args.has("profile"), args.has("share"))
    if args.has("primary"):
        textured(adapter, args[3].get_base_dir().path_join("textured"))
    quit()


func textured(adapter, directory: String) -> void:
    # A disjoint replacement can use a verified mesh from the outgoing
    # cell, but another world parent must pay for a separate import.
    var steps = JSON.parse_string(FileAccess.get_file_as_string(directory.path_join("steps.json")))
    var cells := Node3D.new()
    var other := Node3D.new()
    assert(adapter.apply_delta(cells, directory, steps[0], true, true))
    var first: MultiMesh = cells.get_child(0).get_child(0).multimesh
    var material: BaseMaterial3D = first.mesh.surface_get_material(0)
    assert(material.albedo_texture)
    assert(adapter.apply_delta(other, directory, steps[0], true, true))
    var isolated: Mesh = other.get_child(0).get_child(0).multimesh.mesh
    assert(isolated != first.mesh and isolated.surface_get_material(0).albedo_texture != material.albedo_texture)
    other.free()
    assert(adapter.apply_delta(cells, directory, steps[1], true, true))
    var second: MultiMesh = cells.get_child(0).get_child(0).multimesh
    assert(first != second and first.mesh == second.mesh)
    assert(second.mesh.surface_get_material(0).albedo_texture == material.albedo_texture)
    assert(adapter.apply_delta(cells, directory, steps[2], true, true))
    assert(cells.get_child(0).get_child(0).multimesh == second)
    assert(adapter.apply_delta(cells, directory, steps[3], true, true))
    assert(cells.get_child_count() == 0)
    cells.free()
    print("PASS: shared textured mesh across disjoint cells, isolated parents")


func apply_step(adapter, cells, directory, step, share: bool) -> bool:
    if share:
        return adapter.apply_delta(cells, directory, step, true, true)
    # Older comparison adapters do not accept the sharing option.
    return adapter.apply_delta(cells, directory, step, true)


func points(adapter, directory: String, profile: bool, share: bool) -> void:
    var index = JSON.parse_string(FileAccess.get_file_as_string(directory.path_join("world.json")))
    var view := SubViewport.new()
    view.size = Vector2i(768, 768)
    view.own_world_3d = true
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var camera := Camera3D.new()
    view.add_child(camera)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = 33.0
    camera.look_at_from_position(Vector3(8, 32, 20), Vector3(8, 2, 8))
    var light := DirectionalLight3D.new()
    light.rotation_degrees = Vector3(-50, 25, 0)
    view.add_child(light)
    var checked := 0
    var comparison := {}
    # MeshInstance and MultiMesh use distinct pipelines. Wait for each
    # before comparing their lighting, not only the first one drawn.
    var settle := 2 if RenderingServer.get_current_rendering_method() == "gl_compatibility" else 24
    for entry in index.cells:
        var plain: Node3D = adapter.load_cell(directory, entry.key)
        var packed: Node3D = adapter.load_cell(directory, entry.key, true)
        assert(plain.get_child_count() == 256 and packed.get_child_count() == 3)
        view.add_child(plain)
        var original := {}
        for item in plain.get_children():
            var id: String = item.get_meta("blinder_id")
            original[id] = {}
            for part in item.find_children("*", "MeshInstance3D", true, false):
                original[id][part.name] = part.global_transform
        for batch in packed.get_children():
            var ids: Array = batch.get_meta("blinder_instances")
            var name: StringName = batch.get_meta("blinder_part")
            for i in batch.multimesh.instance_count:
                var pose: Transform3D = batch.multimesh.get_instance_transform(i)
                assert(pose.is_equal_approx(original[ids[i].id][name]))
                original[ids[i].id].erase(name)
                checked += 1
        for parts in original.values():
            assert(parts.is_empty())
        if entry.coord == [0.0, 0.0]:
            for frame in range(settle):
                await RenderingServer.frame_post_draw
            var before := stats(view)
            var image := view.get_texture().get_image()
            plain.free()
            view.add_child(packed)
            for frame in range(settle):
                await RenderingServer.frame_post_draw
            var after := stats(view)
            var metrics := image.compute_image_metrics(view.get_texture().get_image(), false)
            print("GODOT ordinary / instanced (draws, triangles): ", before, " / ", after, " ", metrics)
            assert(before.y == after.y and before.y == 9216 and before.x == 768 and after.x == 3)
            # Godot reports channel differences in byte levels, not [0,1].
            assert(metrics.mean / 255.0 < .0001 and metrics.peak_snr > 60.0)
            comparison = {"ordinary_draws": before.x, "instanced_draws": after.x,
                          "triangles": after.y, "mean_rgb_error": metrics.mean / 255.0,
                          "peak_snr_db": metrics.peak_snr if is_finite(metrics.peak_snr) else null}
        else:
            plain.free()
        packed.free()
    assert(checked == 3072)
    print("PASS: ", checked, " instance transforms")
    var route = JSON.parse_string(FileAccess.get_file_as_string(directory.path_join("route.json")))
    if share:
        route.steps = route.shared_steps
    var cells := Node3D.new()
    view.add_child(cells)
    camera.size = 55.0
    var measured := []
    var samples := []
    var rid := view.get_viewport_rid()
    if profile:
        RenderingServer.viewport_set_measure_render_time(rid, true)
    for i in route.steps.size():
        var step: Dictionary = route.steps[i]
        if i == 3:
            # Fail on the second new cell. Neither a partial import nor the
            # premature retirement of an existing cell may reach the scene.
            var before := cells.get_children()
            var bad := step.duplicate(true)
            bad.load[1] = "0".repeat(64)
            bad.unload.append(before[0].get_meta("blinder_cell"))
            bad.cells -= 1
            assert(not apply_step(adapter, cells, directory, bad, share))
            assert(cells.get_children() == before)
            # Two cells, but not the two required by the later transition.
            assert(not apply_step(adapter, cells, directory, route.steps[5], share))
        var started := Time.get_ticks_usec()
        assert(apply_step(adapter, cells, directory, step, share))
        var apply_us := Time.get_ticks_usec() - started
        var meshes := {}
        var buffers := {}
        for loaded in cells.get_children():
            for batch in loaded.get_children():
                meshes[batch.multimesh.mesh.get_instance_id()] = true
                buffers[batch.multimesh.get_instance_id()] = true
        assert(buffers.size() == step.draws)
        assert(meshes.size() == (mini(3, step.draws) if share else step.draws))
        var target := Vector3(route.path[i][0], 2, route.path[i][1])
        camera.look_at_from_position(target + Vector3(0, 38, 12), target)
        await RenderingServer.frame_post_draw
        await RenderingServer.frame_post_draw
        var count := stats(view)
        assert(count.x == step.draws and count.y == step.triangles)
        measured.append(count)
        if profile:
            # Let delayed GPU counters settle after the previous camera and
            # collect steady samples separately from synchronous cell loading.
            for frame in range(16):
                await RenderingServer.frame_post_draw
            var cpu := []
            var gpu := []
            for frame in range(50):
                await RenderingServer.frame_post_draw
                assert(stats(view) == count)
                cpu.append(RenderingServer.viewport_get_measured_render_time_cpu(rid))
                gpu.append(RenderingServer.viewport_get_measured_render_time_gpu(rid))
            samples.append({
                "step": i, "cells": cells.get_child_count(), "draws": count.x, "triangles": count.y,
                "mesh_resources": meshes.size(), "instance_buffers": buffers.size(),
                "apply_delta_us": apply_us, "target": route.path[i], "cpu_ms": cpu, "gpu_ms": gpu,
                "buffer_bytes": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_BUFFER_MEM_USED),
                "texture_bytes": RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TEXTURE_MEM_USED),
            })
    assert(cells.get_child_count() == 0)
    print("PASS: 7 route steps (draws, triangles): ", measured)
    if profile:
        # Repeat only the transitions, after recording the viewport counters.
        # Every lap begins and ends empty; don't include rendering in load time.
        for row in samples:
            row["warm_apply_us"] = []
        for lap in range(20):
            for i in route.steps.size():
                var step: Dictionary = route.steps[i]
                var started := Time.get_ticks_usec()
                assert(apply_step(adapter, cells, directory, step, share))
                samples[i].warm_apply_us.append(Time.get_ticks_usec() - started)
                assert(cells.get_child_count() == step.cells)
                var target := Vector3(route.path[i][0], 2, route.path[i][1])
                camera.look_at_from_position(target + Vector3(0, 38, 12), target)
                await RenderingServer.frame_post_draw
            assert(cells.get_child_count() == 0)
        var adapter_type := RenderingServer.get_video_adapter_type()
        var gpu_types := [RenderingDevice.DEVICE_TYPE_DISCRETE_GPU, RenderingDevice.DEVICE_TYPE_INTEGRATED_GPU]
        print("WORLD_PROFILE " + JSON.stringify({
            "device": RenderingServer.get_video_adapter_name(), "engine": Engine.get_version_info().string,
            "vendor": RenderingServer.get_video_adapter_vendor(), "gpu_adapter": adapter_type in gpu_types,
            "api": RenderingServer.get_video_adapter_api_version(), "renderer": RenderingServer.get_current_rendering_method(),
            "viewport": [view.size.x, view.size.y], "steps": samples, "comparison": comparison,
            "share_points": share,
        }))


func stats(view: SubViewport) -> Vector2i:
    return Vector2i(
        view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
        view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME))

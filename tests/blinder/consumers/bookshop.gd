# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Verify the open entrance, live cell replacement and interior occupancy.
extends SceneTree


func _initialize() -> void:
    _run.call_deferred()


func _fail(message: String) -> void:
    push_error(message)
    quit(1)


func _actor(view: SubViewport, a: Vector3, b: Vector3) -> float:
    var shape := BoxShape3D.new()
    shape.size = Vector3(.6, 1.8, .4)
    var query := PhysicsShapeQueryParameters3D.new()
    query.shape = shape
    query.transform = Transform3D(Basis.IDENTITY, a + Vector3.UP * .9)
    query.motion = b - a
    var hit := view.find_world_3d().direct_space_state.cast_motion(query)
    return hit[0] if hit.size() == 2 else -1.0


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    var adapter = load(args[0])
    var path := args[1]
    var plan = JSON.parse_string(FileAccess.get_file_as_string(path.path_join("steps.json")))
    var view := SubViewport.new()
    view.size = Vector2i(896, 560)
    view.own_world_3d = true
    view.msaa_3d = Viewport.MSAA_4X
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var cells := Node3D.new()
    view.add_child(cells)
    var camera := Camera3D.new()
    camera.fov = 69
    camera.near = .035
    view.add_child(camera)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(.58, .73, .85)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(.83, .88, .98)
    env.ambient_light_energy = .32
    camera.environment = env
    var key := OmniLight3D.new()
    key.position = Vector3(2.5, 2.74, -.95)
    key.light_color = Color(1, .83, .64)
    key.light_energy = .68
    key.omni_range = 5
    key.shadow_enabled = true
    view.add_child(key)
    var neighbor: Node
    var empty: Image
    var entrance := Vector3(2, .28, 1.5)
    var inside := Vector3(2, .28, -1.4)
    var rear := Vector3(2, .28, -3.8)
    for step in plan:
        if not adapter.apply_delta(cells, path.path_join(step.directory), step):
            _fail("Delta rejected: " + str(step.directory))
            return
        await physics_frame
        await physics_frame
        if step.overlap.is_empty():
            if cells.get_child_count() != 0 or _actor(view, inside, rear) != 1:
                _fail("Unloaded shop left a collision shape")
                return
            continue
        if step.directory == "empty":
            for cell in cells.get_children():
                if cell.get_meta("blinder_cell") == step.neighbor:
                    neighbor = cell
        if not is_instance_valid(neighbor) or neighbor.get_parent() != cells:
            _fail("Unchanged shop was replaced")
            return
        var fraction := _actor(view, inside, rear)
        if _actor(view, entrance, inside) != 1 or absf(fraction - step.fraction) > .01:
            _fail("Unexpected physics clearance: " + str(fraction))
            return
        var goal := Vector3(4.8, .28, -2.1)
        var direct := _actor(view, inside, goal)
        if direct < 0 or (direct < 1) != (step.directory == "stocked"):
            _fail("Counter did not change the direct cast as expected")
            return
        var last := inside
        for p in step.route.slice(1):
            var next := Vector3(p[0], p[1], p[2])
            if _actor(view, last, next) != 1:
                _fail("Blocked route segment: %s to %s" % [last, next])
                return
            last = next
        if not last.is_equal_approx(goal):
            _fail("Route missed its destination")
            return
        print("ROUTE ", step.directory, " legs ", step.route.size() - 1, " direct fraction ", direct)
        for z in [-.4, -1.4]:
            var ray := PhysicsRayQueryParameters3D.create(Vector3(2, 1, z), Vector3(2, 0, z))
            var floor_hit := view.find_world_3d().direct_space_state.intersect_ray(ray)
            if floor_hit.is_empty() or absf(floor_hit.position.y - .26) > .001:
                _fail("No level floor inside shop")
                return
        camera.look_at_from_position(Vector3(1.69, 1.57, -1.08), Vector3(2.98, 1.46, -2.04))
        for i in 3:
            await RenderingServer.frame_post_draw
        var shot := view.get_texture().get_image()
        if shot.save_png(path.path_join(step.directory + ".png")) != OK:
            _fail("Failed to save interior")
            return
        var draws := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
        var tris := view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME)
        if not empty:
            empty = shot
        elif shot.compute_image_metrics(empty, false).mean < 4:
            _fail("Furnishing did not change enough visible pixels")
            return
        print("INTERIOR ", step.directory, " draws ", draws, " triangles ", tris, " sweep ", fraction)
    print("PASS: bookshop")
    quit()

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Static beauty frames for the Lumen Lane block.
## Args: adapter.gd, world directory, probes.json, preview directory.
extends SceneTree


func _initialize() -> void:
	check.call_deferred()


func _vec(v: Array) -> Vector3:
	return Vector3(float(v[0]), float(v[1]), float(v[2]))


func _find(holder: Node, id: String) -> Node:
	for cell in holder.get_children():
		for child in cell.get_children():
			if child.has_meta("blinder_id") and str(child.get_meta("blinder_id")) == id:
				return child
	return null


func _cast(start: Array, end: Array) -> Array:
	var query := PhysicsRayQueryParameters3D.create(_vec(start), _vec(end))
	var hit := root.world_3d.direct_space_state.intersect_ray(query)
	if hit.is_empty():
		return ["", ""]
	return [str(hit.collider.get_meta("blinder_id")), str(hit.collider.get_meta("blinder_collider"))]


func _fail(message: String) -> void:
	push_error(message)
	quit(1)


func _scan(image: Image) -> Dictionary:
	var warm := 0
	var green := 0
	var lo := 1.0
	var hi := 0.0
	for y in range(0, image.get_height(), 3):
		for x in range(0, image.get_width(), 3):
			var color := image.get_pixel(x, y)
			var luma := color.r * 0.3 + color.g * 0.59 + color.b * 0.11
			lo = min(lo, luma)
			hi = max(hi, luma)
			if color.r > color.g + 0.05 and color.r > color.b and color.r > 0.25:
				warm += 1
			if color.g > color.r + 0.04 and color.g > color.b and color.g > 0.16:
				green += 1
	return {"warm": warm, "green": green, "lo": lo, "hi": hi}


func _frame(view: SubViewport, camera: Camera3D, shot: Dictionary, directory: String) -> Image:
	camera.fov = float(shot.fov)
	camera.position = _vec(shot.position)
	camera.look_at(_vec(shot.look), Vector3.UP)
	for frame in 4:
		await RenderingServer.frame_post_draw
	var image := view.get_texture().get_image()
	var path := directory.path_join(shot.file)
	if image.save_png(path) != OK:
		_fail("Could not save " + path)
		return null
	var stats := _scan(image)
	print("FRAME ", shot.file, " ", image.get_width(), "x", image.get_height(), " ", stats)
	if float(stats.hi) - float(stats.lo) < 0.18:
		_fail("Flat frame " + shot.file)
		return null
	for kind in shot.expect:
		if int(stats[kind]) < 24:
			_fail(shot.file + " is missing " + str(kind) + " pixels")
			return null
	return image


func _changed_cloth(before: Image, after: Image) -> int:
	var changed := 0
	for y in range(0, before.get_height(), 2):
		for x in range(0, before.get_width(), 2):
			var a := before.get_pixel(x, y)
			var b := after.get_pixel(x, y)
			if a.r - a.g > 0.18 and b.g - b.r > 0.13 and b.b > b.r:
				changed += 1
	return changed


func _stats(view: SubViewport) -> Vector2i:
	return Vector2i(
		view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME),
		view.get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_PRIMITIVES_IN_FRAME))


func _switch(adapter, holder: Node3D, directory: String, tiers: Dictionary, route: Dictionary, i: int) -> bool:
	var eye := _vec(route.viewers[i])
	if not adapter.update_lod(holder, directory, tiers, eye, route.near_m, route.far_m):
		return false
	var far := []
	for cell in holder.get_children():
		if cell.has_meta("blinder_hlod"):
			far.append(cell.get_meta("blinder_cell"))
	far.sort()
	return far == route.steps[i].far


func check() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() != 4:
		_fail("Expected adapter, world, probes and preview directory")
		return
	var adapter = load(args[0])
	var world_dir: String = args[1]
	var probes = JSON.parse_string(FileAccess.get_file_as_string(args[2]))
	var preview: String = args[3]
	var index = JSON.parse_string(FileAccess.get_file_as_string(world_dir.path_join("world.json")))
	var holder := Node3D.new()
	root.add_child(holder)
	var point_key := ""
	var layouts := {}
	for entry in index.cells:
		var cell = adapter.load_cell(world_dir, entry.key)
		if cell == null:
			_fail("Rejected cell " + str(entry.coord))
			return
		holder.add_child(cell)
		var coord := Vector2i(int(entry.coord[0]), int(entry.coord[1]))
		layouts[entry.usd_layout] = int(layouts.get(entry.usd_layout, 0)) + 1
		var wanted: Array = probes["point_cell"]
		if coord == Vector2i(int(wanted[0]), int(wanted[1])):
			point_key = entry.key
	if point_key == "" or int(layouts.get("points", 0)) < 1 or int(layouts.get("references", 0)) < 1:
		_fail("Expected both point and reference cells")
		return
	await physics_frame
	await physics_frame
	var bodies := holder.find_children("*", "StaticBody3D", true, false).size()
	if bodies != int(probes.collision_bodies):
		_fail("Static bodies " + str(bodies))
		return
	var shop := _find(holder, probes.identity.id)
	if shop == null or str(shop.get_meta("blinder_components").role) != str(probes.identity.role):
		_fail("Missing runtime identity for " + str(probes.identity.id))
		return
	for probe in probes.hits:
		var hit := _cast(probe["from"], probe["to"])
		if hit[0] != str(probe.id) or hit[1] != str(probe.box):
			_fail("Ray " + str(probe.box) + " returned " + str(hit))
			return
	for probe in probes.misses:
		var miss := _cast(probe["from"], probe["to"])
		if miss[0] != "":
			_fail("Open ray hit " + str(miss))
			return
	var packed = adapter.load_cell(world_dir, point_key, true)
	if packed == null:
		_fail("Point cell refused opaque batching")
		return
	var repeated := 0
	for batch in packed.get_children():
		if not batch is MultiMeshInstance3D:
			_fail("Point batch was not a MultiMesh")
			return
		repeated = max(repeated, batch.multimesh.instance_count)
	packed.free()
	if repeated < 3:
		_fail("Expected repeated sidewalk copies in the point cell")
		return
	var view := SubViewport.new()
	view.size = Vector2i(1280, 720)
	view.own_world_3d = true
	view.transparent_bg = false
	view.msaa_3d = SubViewport.MSAA_4X
	view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(view)
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.66, 0.82, 0.87)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.79, 0.83, 0.94)
	environment.ambient_light_energy = 0.49
	var sky := WorldEnvironment.new()
	sky.environment = environment
	view.add_child(sky)
	var sun := DirectionalLight3D.new()
	sun.light_color = Color(1.0, 0.85, 0.67)
	sun.light_energy = 0.61
	sun.rotation_degrees = Vector3(-42, -37, 0)
	sun.shadow_enabled = true
	sun.shadow_bias = 0.12
	sun.shadow_normal_bias = 0.8
	sun.directional_shadow_max_distance = 32.0
	sun.directional_shadow_blend_splits = true
	view.add_child(sun)
	var fill := DirectionalLight3D.new()
	fill.light_color = Color(0.72, 0.8, 0.92)
	fill.light_energy = 0.13
	fill.rotation_degrees = Vector3(-18, 200, 0)
	view.add_child(fill)
	var camera := Camera3D.new()
	camera.current = true
	view.add_child(camera)
	holder.reparent(view)
	var facade: Image
	for shot in probes.cameras:
		facade = await _frame(view, camera, shot, preview)
		if not facade:
			return
	# Reuse the actual street-side nodes while replacing only shop cells.
	var revision := world_dir.get_base_dir().path_join("world-lagoon")
	var retained := _find(holder, "paver.0")
	if not adapter.apply_delta(holder, revision, probes.delta):
		_fail("Could not stream the revised storefronts")
		return
	if not is_instance_valid(retained) or _find(holder, "paver.0") != retained or is_instance_valid(shop):
		_fail("Revision did not retain the street and replace the old shop")
		return
	if holder.find_children("*", "StaticBody3D", true, false).size() != bodies:
		_fail("Revision changed the number of colliders")
		return
	var shot: Dictionary = probes.cameras.back().duplicate()
	shot.file = "lagoon.png"
	var lagoon := await _frame(view, camera, shot, preview)
	if not lagoon:
		return
	var changed := _changed_cloth(facade, lagoon)
	print("REVISED red-to-teal samples: ", changed)
	if changed < 1000:
		_fail("The edited awning did not appear in the same view")
		return
	# The original point-cell bakes also apply to the revised street. Compare
	# identical camera positions so the distance switch is the only change.
	var wide := {"file": "full.png", "position": [9, 7, 24], "look": [9, 2, 3],
		"fov": 39, "expect": ["warm", "green"]}
	var full := await _frame(view, camera, wide, preview)
	if not full:
		return
	var before := _stats(view)
	var tiers: Dictionary = probes.tiers
	for tier in tiers.values():
		tier.directory = preview.path_join(tier.directory)
	var route: Dictionary = probes.route
	if _vec(route.viewers[1]) != camera.position:
		_fail("Wide camera differs from the tier planner")
		return
	for i in 2:
		if not _switch(adapter, holder, revision, tiers, route, i):
			_fail("Wrong tier at route step " + str(i))
			return
	if is_instance_valid(retained) or holder.find_children("*", "StaticBody3D", true, false).size() != bodies:
		_fail("Tier switch changed shop physics or failed to replace all three point cells")
		return
	wide.file = "far.png"
	var distant := await _frame(view, camera, wide, preview)
	if not distant:
		return
	var after := _stats(view)
	var metrics := full.compute_image_metrics(distant, false)
	print("STREET ordinary / far (draws, triangles): ", before, " / ", after, " ", metrics)
	# Godot reports byte levels. A linear COLOR_0 interpreted as sRGB on
	# Compatibility produced a 0.76 mean error, especially on curb and soil.
	if after.x >= before.x or after.y != before.y or metrics.mean > 0.1 or metrics.peak_snr < 50.0:
		_fail("Unexpected geometry, draw count or appearance after the street tier switch")
		return
	for i in range(2, route.steps.size()):
		if not _switch(adapter, holder, revision, tiers, route, i):
			_fail("Wrong tier at route step " + str(i))
			return
	if not _find(holder, "paver.0"):
		_fail("Near placement did not return")
		return
	print("PASS: lumen lane ", bodies, " static bodies, point copies ", repeated)
	quit()

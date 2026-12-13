# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Stream four Lumen Lane steps while fourteen actors stay resident.
## Args: kit directory, traffic test root, optional PNG.
extends SceneTree

const WHEELS := ["Wheel_FL", "Wheel_FR", "Wheel_RL", "Wheel_RR"]


func _initialize() -> void:
	# A standalone --script without project.godot starts in editor mode.
	# Request runtime meshes for both adapters, including morph targets.
	if Engine.is_editor_hint():
		GLTFDocument.register_gltf_document_extension(GLTFDocumentExtensionConvertImporterMesh.new())
	_run.call_deferred()


func _fail(message: String) -> void:
	print("FAIL: traffic ", message)
	quit(1)


func _vec(v: Array) -> Vector3:
	return Vector3(v[0], v[1], v[2])


func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var folder := args[1]
	var adapter = load(args[0].path_join("blinder_cell.gd"))
	var actors = load(args[0].path_join("blinder_actors.gd")).new()
	var directory := folder.path_join("traffic")
	var manifest := directory.path_join("actors.json")
	var digest := FileAccess.get_sha256(manifest)
	var plan = JSON.parse_string(FileAccess.get_file_as_string(manifest))
	var estimate = JSON.parse_string(FileAccess.get_file_as_string(folder.path_join("path-estimates.json")))
	var cells := Node3D.new()
	var traffic := Node3D.new()
	root.add_child(cells)
	root.add_child(traffic)
	if not actors.mount(traffic, directory, digest):
		_fail(actors.last_error)
		return
	var roster := {}
	var shared := {}
	var rigs := {}
	var players := {}
	for entry in plan.instances:
		var model := actors.actor(entry.id) as Node3D
		if not model or model.get_parent() != traffic or model.get_meta("blinder_id") != entry.id:
			_fail("Missing carrier " + entry.id)
			return
		if model.get_meta("blinder_prototype") != entry.prototype or model.get_meta("blinder_components") != entry.get("components", {}):
			_fail("Wrong metadata " + entry.id)
			return
		var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
		var rig := model.find_child("Skeleton3D", true, false) as Skeleton3D
		if not player or not rig or rigs.has(rig) or players.has(player):
			_fail("Missing or shared rig/player " + entry.id)
			return
		rigs[rig] = true
		players[player] = true
		var walking: bool = entry.prototype == "courier"
		var clip := "Walk" if walking else "Roll"
		var meshes := model.find_children("*", "MeshInstance3D", true, false).map(func(node): return node.mesh)
		if meshes.is_empty() or meshes.has(null) or not player.has_animation(clip):
			_fail("Missing geometry or clip " + entry.id)
			return
		var resources := [meshes, player.get_animation(clip)]
		if shared.get(clip, resources) != resources:
			_fail("Did not reuse meshes and animation " + entry.id)
			return
		shared[clip] = resources
		var foot := model.find_child("Contact_L", true, false) as Node3D
		if walking and not foot:
			_fail("Missing contact " + entry.id)
			return
		var stride := .44 if walking else TAU * .30
		roster[entry.id] = {"node": model, "player": player, "rig": rig, "foot": foot, "clip": clip,
			"start": _vec(entry.position), "dx": stride if entry.yaw > PI else -stride,
			"speed": entry.speed, "phase": entry.phase, "travel": 0.0}
	if roster.size() != 14 or shared.size() != 2 or estimate.steps.size() != 4:
		_fail("Unexpected roster or stream plan")
		return
	var counts := []
	var angle_error := 0.0
	var spread := 0.0
	# Include two non-monotonic seeks after four seconds of continuous playback.
	for frame: int in range(97) + [0, 48]:
		if frame % 24 == 0 and counts.size() < 4:
			var step: Dictionary = estimate.steps[counts.size()]
			if not adapter.apply_delta(cells, folder.path_join("world"), step, estimate.batch_points):
				_fail("Cell transition at frame " + str(frame))
				return
			counts.append(cells.get_child_count())
		var seconds := frame / 24.0
		if not actors.seek(seconds):
			_fail(actors.last_error)
			return
		await process_frame
		var contacts := []
		for id in roster:
			var item: Dictionary = roster[id]
			var model := actors.actor(id) as Node3D
			var elapsed: float = seconds * item.speed
			var cycle := fposmod(item.phase + elapsed, 1.0)
			var expected: Vector3 = item.start + Vector3.RIGHT * item.dx * elapsed
			if not model or model != item.node or model.position.distance_to(expected) > .0001:
				_fail("Changed identity or position at %s: %s" % [frame, id])
				return
			if item.player.assigned_animation != item.clip or absf(item.player.current_animation_position - cycle) > .0001:
				_fail("Lost phase at %s: %s" % [frame, id])
				return
			if item.foot:
				var pos := model.to_local(item.foot.global_position)
				for other in contacts:
					spread = maxf(spread, pos.distance_to(other))
				contacts.append(pos)
				if not item.has("home"):
					item.home = pos
				item.travel = maxf(item.travel, pos.distance_to(item.home))
			else:
				var rig: Skeleton3D = item.rig
				for bone in WHEELS:
					var index := rig.find_bone(bone)
					if index < 0:
						_fail("Missing wheel " + bone)
						return
					var turn := rig.get_bone_global_pose(index).basis.get_rotation_quaternion()
					var wanted := Quaternion(Vector3.RIGHT, -TAU * cycle)
					angle_error = maxf(angle_error, turn.angle_to(wanted))
		if contacts.size() != 12:
			_fail("Expected twelve walking couriers")
			return
	for item in roster.values():
		if item.foot and item.travel < .05:
			_fail("Frozen courier")
			return
	if spread < .05 or angle_error > .003 or counts != [4, 4, 4, 3]:
		_fail("Spread %s, wheel error %s, cells %s" % [spread, angle_error, counts])
		return
	if actors.mount(traffic, directory, "0".repeat(64)) or actors.mount(traffic, folder.path_join("stale"), digest):
		_fail("Stale remount succeeded")
		return
	for id in roster:
		if actors.actor(id) != roster[id].node:
			_fail("Failed remount lost " + id)
			return
	if args.size() > 2:
		# The swept route uses a narrow view. Restore the entire block for a wide still.
		cells.free()
		var street := folder.path_join("world")
		var index = JSON.parse_string(FileAccess.get_file_as_string(street.path_join("world.json")))
		for entry in index.cells:
			root.add_child(adapter.load_cell(street, entry.key, true))
		if not actors.seek(37.0 / 24.0) or not await _preview(args[2]):
			_fail("Could not save preview")
			return
	actors.clear()
	if traffic.get_child_count() or actors.actor("walker.00") or actors.seek(0.0):
		_fail("Failed to clear actors")
		return
	print("PASS: traffic cells ", counts, " contact spread m ", spread, " wheel error rad ", angle_error)
	quit()


func _preview(path: String) -> bool:
	var sky := WorldEnvironment.new()
	sky.environment = Environment.new()
	sky.environment.background_mode = Environment.BG_COLOR
	sky.environment.background_color = Color("c3e5ee")
	sky.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	sky.environment.ambient_light_color = Color("dae3ff")
	sky.environment.ambient_light_energy = .41
	root.add_child(sky)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-44, -32, 0)
	sun.light_color = Color("ffdfbf")
	sun.light_energy = .56
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 30
	root.add_child(sun)
	var fill := DirectionalLight3D.new()
	fill.rotation_degrees = Vector3(-24, 154, 0)
	fill.light_color = Color("d2ebff")
	fill.light_energy = .16
	root.add_child(fill)
	var camera := Camera3D.new()
	camera.fov = 31.5
	root.add_child(camera)
	camera.look_at_from_position(Vector3(7.8, 3.46, 19.25), Vector3(9.08, 1.25, 6.9))
	await process_frame
	await RenderingServer.frame_post_draw
	return root.get_texture().get_image().save_png(path) == OK

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Play the exported courier on the sidewalk while static cells stream.
## Args: adapter.gd, world directory, actor-plan.json.
## The actor is a sibling of the cell holder, so apply_delta cannot retire it.
## Every seek waits for a process frame. A frozen pose or a wrong stride fails.
extends SceneTree


func _initialize() -> void:
	check.call_deferred()


func _vec(v: Array) -> Vector3:
	return Vector3(float(v[0]), float(v[1]), float(v[2]))


func _arr(v: Vector3) -> Array:
	return [v.x, v.y, v.z]


func _fail(message: String) -> void:
	push_error(message)
	quit(1)


func _runtime_id(node: Node) -> String:
	if node == null or not node.has_meta("extras"):
		return ""
	var extras = node.get_meta("extras")
	if not extras is Dictionary or not extras.has("blinder_runtime"):
		return ""
	var block = extras["blinder_runtime"]
	if not block is Dictionary:
		return ""
	return str(block.get("id", ""))


func _present(player: AnimationPlayer, seconds: float) -> void:
	# seek(update) does not flush bone transforms until the next process frame.
	# Reading before that frame reports the previous pose, so a frozen clip passes.
	player.seek(seconds, true)
	await process_frame


func _sample_gait(player: AnimationPlayer, carrier: Node3D, contacts: Dictionary, base: Vector3, cycle: Vector3, length: float, count: int) -> Array:
	var saved_phase := player.current_animation_position
	var saved_pos := carrier.position
	var rows: Array = []
	for i in count:
		var phase := float(i) / float(count)
		carrier.position = base + cycle * phase
		await _present(player, phase * length)
		var local := {}
		var world := {}
		for side in contacts:
			var node := contacts[side] as Node3D
			local[str(side)] = _arr(carrier.global_transform.affine_inverse() * node.global_position)
			world[str(side)] = _arr(node.global_position)
		rows.append({"phase": phase, "root": _arr(carrier.position), "local": local, "world": world})
	carrier.position = saved_pos
	await _present(player, saved_phase)
	return rows


func check() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() != 3:
		_fail("Expected adapter, world directory, and actor plan")
		return
	var adapter = load(args[0])
	if adapter == null:
		_fail("Could not load cell adapter")
		return
	var world_dir: String = args[1]
	var plan = JSON.parse_string(FileAccess.get_file_as_string(args[2]))
	if not plan is Dictionary or not plan.steps is Array or not plan.stance is Dictionary:
		_fail("Actor plan is missing steps or stance")
		return
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	if doc.append_from_file(str(plan.glb), state) != OK:
		_fail("Could not read actor GLB")
		return
	var model := doc.generate_scene(state)
	var player := model.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
	var socket := model.find_child(str(plan.socket_name), true, false)
	if player == null or socket == null:
		_fail("Actor is missing the Walk player or socket")
		return
	if not player.has_animation(str(plan.clip)):
		_fail("Missing clip " + str(player.get_animation_list()))
		return
	if _runtime_id(socket) != str(plan.socket_id):
		_fail("Socket runtime id is " + _runtime_id(socket) + " meta " + str(socket.get_meta_list()))
		return
	var contacts := {}
	for side in plan.stance:
		var foot := model.find_child("Contact_" + str(side), true, false) as Node3D
		if foot == null:
			_fail("Missing shoe contact " + str(side))
			return
		contacts[side] = foot
	# Scene extras are not copied onto the generated root. The carrier keeps
	# the exported scene id; the socket id is the one the importer stored.
	var carrier := Node3D.new()
	carrier.set_meta("blinder_id", str(plan.actor_id))
	var yaw := float(plan.yaw)
	carrier.basis = Basis(Vector3.UP, yaw)
	carrier.position = _vec(plan.origin)
	carrier.add_child(model)
	var cells := Node3D.new()
	root.add_child(cells)
	root.add_child(carrier)
	player.play(str(plan.clip))
	player.pause()
	await _present(player, 0.0)
	var length := player.current_animation_length
	if abs(length - float(plan.duration)) > 0.002 or length <= 0.0:
		_fail("Clip length " + str(length))
		return
	var travel := _vec(plan.translation_m_yup)
	var cycle := Basis(Vector3.UP, yaw) * travel
	if cycle.x <= 0.0 or abs(cycle.y) > 0.0001 or abs(cycle.z) > 0.0001:
		_fail("Locomotion is not east along the sidewalk: " + str(cycle))
		return
	var fraction := float(plan.phase_fraction)
	var sample_count := int(plan.shoe.samples)
	var elapsed := 0.0
	var expected_phase := 0.0
	var carrier_id := carrier.get_instance_id()
	var socket_node := socket.get_instance_id()
	var rest: Transform3D = carrier.global_transform.affine_inverse() * socket.global_transform
	var samples: Array = []
	var gait: Array = []
	var counts: Array = []
	for step in plan.steps:
		var phase_before := player.current_animation_position
		var socket_before: Transform3D = socket.global_transform
		var position_before := carrier.position
		if abs(phase_before - expected_phase) > 0.001:
			_fail("Phase drifted before streaming: " + str(phase_before))
			return
		if not adapter.apply_delta(cells, world_dir, step, true):
			_fail("apply_delta rejected step " + str(samples.size()))
			return
		var shift: float = socket.global_position.distance_to(socket_before.origin)
		if carrier.get_instance_id() != carrier_id or socket.get_instance_id() != socket_node:
			_fail("Actor or socket identity changed while cells streamed")
			return
		if str(carrier.get_meta("blinder_id")) != str(plan.actor_id):
			_fail("Stable id changed")
			return
		# current_animation is empty while paused. assigned_animation keeps the clip.
		if player.assigned_animation != str(plan.clip):
			_fail("Clip changed during streaming: " + str(player.assigned_animation))
			return
		if abs(player.current_animation_position - phase_before) > 0.001 or shift > 0.001:
			_fail("Clip phase or socket jumped during apply_delta")
			return
		if carrier.position.distance_to(position_before) > 0.0001:
			_fail("Actor moved while static cells changed")
			return
		if not socket.global_transform.is_equal_approx(socket_before):
			_fail("Socket transform changed while static cells changed")
			return
		var sweep_now: bool = samples.is_empty() or samples.size() == plan.steps.size() - 1
		if sweep_now:
			var rows: Array = await _sample_gait(player, carrier, contacts, position_before, cycle, length, sample_count)
			if socket.global_position.distance_to(socket_before.origin) > 0.001:
				_fail("Gait sample did not restore the streamed pose")
				return
			gait.append({
				"step": samples.size(),
				"cells": int(step.cells),
				"base": _arr(position_before),
				"samples": rows,
			})
		elapsed += length * fraction
		expected_phase = fmod(elapsed, length)
		carrier.position = _vec(plan.origin) + cycle * (elapsed / length)
		await _present(player, expected_phase)
		if abs(player.current_animation_position - expected_phase) > 0.001:
			_fail("Seek did not keep the clip phase")
			return
		if abs(carrier.position.y - float(plan.origin[1])) > 0.0001 or abs(carrier.position.z - float(plan.origin[2])) > 0.0001:
			_fail("Left the sidewalk line " + str(carrier.position))
			return
		var local_step := {}
		for side in contacts:
			var foot := contacts[side] as Node3D
			local_step[str(side)] = _arr(carrier.global_transform.affine_inverse() * foot.global_position)
		var changed := (step.load as Array).size() > 0 or (step.unload as Array).size() > 0
		counts.append(int(step.cells))
		samples.append({
			"cells": int(step.cells),
			"changed": changed,
			"phase_before": phase_before,
			"phase": player.current_animation_position,
			"position": [carrier.position.x, carrier.position.y, carrier.position.z],
			"socket_shift_m": shift,
			"local": local_step,
		})
	var socket_at_phase: Vector3 = socket.global_position
	var root_at_phase: Vector3 = carrier.global_position
	var local_at_phase: Transform3D = carrier.global_transform.affine_inverse() * socket.global_transform
	elapsed += length
	expected_phase = fmod(elapsed, length)
	carrier.position = _vec(plan.origin) + cycle * (elapsed / length)
	await _present(player, expected_phase)
	var local_after: Transform3D = carrier.global_transform.affine_inverse() * socket.global_transform
	var moved_socket: Vector3 = socket.global_position - socket_at_phase
	var carried: Vector3 = carrier.global_position - root_at_phase
	var cycle_drift: float = moved_socket.distance_to(carried)
	if cycle_drift > 0.001 or local_at_phase.origin.distance_to(local_after.origin) > 0.001:
		_fail("Socket drifted over a locomotion cycle: " + str(cycle_drift))
		return
	await _present(player, 0.0)
	var rest_again: Transform3D = carrier.global_transform.affine_inverse() * socket.global_transform
	var rest_drift: float = rest.origin.distance_to(rest_again.origin)
	if rest_drift > 0.001:
		_fail("Walk pose did not return after streaming: " + str(rest_drift))
		return
	if gait.size() < 2:
		_fail("Shoe samples did not cover two streamed residencies")
		return
	var report := {
		"id": str(plan.actor_id),
		"socket_id": str(plan.socket_id),
		"duration": length,
		"cycle_drift_m": cycle_drift,
		"rest_drift_m": rest_drift,
		"steps": samples,
		"gait": gait,
	}
	var file := FileAccess.open(str(plan.evidence), FileAccess.WRITE)
	if file == null or not file.store_string(JSON.stringify(report)):
		_fail("Could not write actor evidence")
		return
	file.close()
	print("PASS: street actor ", plan.actor_id, " cells ", counts)
	quit(0)

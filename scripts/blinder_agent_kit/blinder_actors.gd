# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

## Godot 4 adapter for a compiled blinder.actors.v1 directory.
## Y-up metres, yaw in radians. Each prototype GLB is hashed and then imported
## once. Instances duplicate that scene so meshes and animations are shared
## and skeleton poses are not. horizon_s is the checked interval; seek may
## pass it. The caller awaits a process frame after seek before reading bones.
extends RefCounted


var last_error := ""
var _parent: Node3D
var _carriers := {}
var _motion := {}


func mount(parent: Node3D, directory: String, manifest_sha256 := "") -> bool:
	if parent == null or not is_instance_valid(parent):
		last_error = "Actor parent is missing"
		return false
	var parsed := _read_manifest(directory, manifest_sha256)
	if parsed.is_empty():
		return false
	var prototypes: Dictionary = parsed.prototypes
	var instances: Array = parsed.instances
	var templates := {}
	for spec in prototypes.values():
		if not templates.has(spec.digest):
			var path := directory.path_join(spec.digest + ".glb")
			if FileAccess.get_sha256(path) != spec.digest:
				last_error = "SHA-256 mismatch for " + spec.id
				_release(templates.values())
				return false
			var scene := _import_glb(path)
			if scene == null:
				last_error = "Could not import " + spec.id
				_release(templates.values())
				return false
			templates[spec.digest] = scene
		if not _clip_matches(templates[spec.digest], spec):
			_release(templates.values())
			return false
	var carriers := {}
	var motion := {}
	for actor in instances:
		var proto: Dictionary = prototypes[actor.prototype]
		var model := (templates[proto.digest] as Node).duplicate()
		var player := _find_player(model, proto.clip)
		if player == null:
			if is_instance_valid(model):
				model.free()
			last_error = "Duplicated actor lost clip " + proto.clip
			_release(templates.values())
			_release(carriers.values())
			return false
		var carrier := Node3D.new()
		carrier.set_meta("blinder_id", actor.id)
		carrier.set_meta("blinder_prototype", proto.id)
		carrier.set_meta("blinder_components", actor.components)
		carrier.basis = Basis(Vector3.UP, actor.yaw)
		carrier.add_child(model)
		carriers[actor.id] = carrier
		motion[actor.id] = {
			"carrier": carrier,
			"player": player,
			"clip": proto.clip,
			"duration": proto.duration,
			"origin": actor.origin,
			"travel": carrier.basis * proto.translation,
			"phase": actor.phase,
			"speed": actor.speed,
		}
		if not _drive(motion[actor.id], 0.0):
			last_error = "Invalid initial pose for " + actor.id
			_release(templates.values())
			_release(carriers.values())
			return false
	var previous := _carriers
	_carriers = carriers
	_motion = motion
	_parent = parent
	for id in _carriers:
		parent.add_child(_carriers[id])
	_release(previous.values())
	_release(templates.values())
	last_error = ""
	return true


func seek(seconds: float) -> bool:
	if _parent == null or not is_instance_valid(_parent) or _carriers.is_empty():
		last_error = "Actors are not mounted"
		return false
	if not _finite(seconds) or seconds < 0.0:
		last_error = "Seek time must be finite and nonnegative"
		return false
	for id in _motion:
		if not _drive(_motion[id], seconds):
			last_error = "Could not seek " + id
			return false
	last_error = ""
	return true


func actor(id: String) -> Node3D:
	var node = _carriers.get(id)
	if is_instance_valid(node):
		return node
	return null


func clear() -> void:
	_release(_carriers.values())
	_carriers.clear()
	_motion.clear()
	_parent = null


func _drive(spec: Dictionary, seconds: float) -> bool:
	var player := spec.player as AnimationPlayer
	var carrier := spec.carrier as Node3D
	if not is_instance_valid(player) or not is_instance_valid(carrier) or not player.has_animation(spec.clip):
		return false
	var cycles := seconds * float(spec.speed) / float(spec.duration)
	var position: Vector3 = spec.origin + spec.travel * cycles
	if not is_finite(cycles) or not position.is_finite():
		return false
	carrier.position = position
	if player.assigned_animation != spec.clip or player.is_playing():
		player.play(spec.clip)
		player.pause()
	player.seek(fposmod(float(spec.phase) + cycles, 1.0) * float(spec.duration), true)
	return true


func _read_manifest(directory: String, manifest_sha256: String) -> Dictionary:
	var path := directory.path_join("actors.json")
	if not FileAccess.file_exists(path):
		last_error = "actors.json is missing"
		return {}
	if not manifest_sha256.is_empty() and FileAccess.get_sha256(path) != manifest_sha256:
		last_error = "Stale actor manifest"
		return {}
	var parsed = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not parsed is Dictionary or parsed.get("schema") != "blinder.actors.v1":
		last_error = "actors.json schema is not blinder.actors.v1"
		return {}
	if not _finite(parsed.get("horizon_s")) or float(parsed.get("horizon_s")) <= 0.0:
		last_error = "horizon_s must be a positive finite interval"
		return {}
	if not parsed.get("prototypes") is Array or not parsed.get("instances") is Array:
		last_error = "actors.json is missing prototypes or instances"
		return {}
	if parsed.prototypes.is_empty() or parsed.prototypes.size() > parsed.instances.size() or parsed.instances.size() > 512:
		last_error = "Invalid prototype or instance count"
		return {}
	var by_id := {}
	for entry in parsed.prototypes:
		if not entry is Dictionary:
			last_error = "Prototype entry is not an object"
			return {}
		var id = entry.get("id", "")
		if not id is String or id.is_empty() or by_id.has(id):
			last_error = "Prototype id is missing or duplicated"
			return {}
		var digest = entry.get("sha256", "")
		if not digest is String or digest.length() != 64 or not digest.is_valid_hex_number(false) or entry.get("file") != digest + ".glb":
			last_error = "Invalid hash-named GLB for " + id
			return {}
		var clip = entry.get("clip", "")
		if not clip is String or clip.is_empty():
			last_error = "Prototype clip is missing for " + id
			return {}
		if not _finite(entry.get("duration_s")) or float(entry.duration_s) <= 0.0:
			last_error = "duration_s must be positive for " + id
			return {}
		var translation := _vec3(entry.get("translation_m_yup"))
		if not translation.is_finite() or translation.y != 0.0:
			last_error = "translation_m_yup must be finite and level for " + id
			return {}
		var size := _vec3(entry.get("size"))
		if not size.is_finite() or size.x <= 0.0 or size.y <= 0.0 or size.z <= 0.0:
			last_error = "size must be a positive finite vector for " + id
			return {}
		by_id[id] = {
			"id": id,
			"digest": digest,
			"clip": clip,
			"duration": float(entry.duration_s),
			"translation": translation,
		}
	var instances: Array = []
	var seen := {}
	for entry in parsed.instances:
		if not entry is Dictionary:
			last_error = "Instance entry is not an object"
			return {}
		var id = entry.get("id", "")
		if not id is String or id.is_empty() or seen.has(id):
			last_error = "Instance id is missing or duplicated"
			return {}
		var proto_id = entry.get("prototype", "")
		if not proto_id is String or not by_id.has(proto_id):
			last_error = "Instance prototype is unknown"
			return {}
		var origin := _vec3(entry.get("position"))
		if not origin.is_finite() or not _finite(entry.get("yaw")) or not _finite(entry.get("phase")) or not _finite(entry.get("speed")):
			last_error = "Instance pose or timing is not finite for " + str(id)
			return {}
		if entry.speed <= 0.0 or entry.phase < 0.0 or entry.phase >= 1.0:
			last_error = "Invalid playback speed or phase for " + id
			return {}
		var components = entry.get("components", {})
		if not components is Dictionary:
			last_error = "Instance components must be an object for " + str(id)
			return {}
		seen[id] = true
		instances.append({
			"id": id,
			"prototype": proto_id,
			"origin": origin,
			"yaw": float(entry.yaw),
			"phase": float(entry.phase),
			"speed": float(entry.speed),
			"components": components,
		})
	return {"prototypes": by_id, "instances": instances}


func _clip_matches(scene: Node, proto: Dictionary) -> bool:
	var player := _find_player(scene, proto.clip)
	if player == null:
		last_error = "Missing clip " + proto.clip + " for " + proto.id
		return false
	var length := player.get_animation(proto.clip).length
	if length <= 0.0 or absf(length - float(proto.duration)) > 0.002:
		last_error = "Clip length does not match duration_s for " + proto.id
		return false
	return true


func _import_glb(path: String) -> Node:
	var document := GLTFDocument.new()
	var state := GLTFState.new()
	if document.append_from_file(path, state) != OK:
		return null
	return document.generate_scene(state)


func _find_player(model: Node, clip: String) -> AnimationPlayer:
	for item in model.find_children("*", "AnimationPlayer", true, false):
		var player := item as AnimationPlayer
		if player and player.has_animation(clip):
			return player
	return null


func _finite(value) -> bool:
	return (typeof(value) == TYPE_FLOAT or typeof(value) == TYPE_INT) and is_finite(float(value))


func _vec3(value) -> Vector3:
	if not value is Array or value.size() != 3:
		return Vector3(NAN, NAN, NAN)
	if not _finite(value[0]) or not _finite(value[1]) or not _finite(value[2]):
		return Vector3(NAN, NAN, NAN)
	return Vector3(float(value[0]), float(value[1]), float(value[2]))


func _release(nodes: Array) -> void:
	for node in nodes:
		if is_instance_valid(node):
			node.free()

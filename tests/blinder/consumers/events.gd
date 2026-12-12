# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Interval and negative tests. The lamp delivery attaches the switch light.
extends SceneTree


var _failures := 0
var _kit = null


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty() or load(args[0]) == null:
		quit(1)
		return
	_kit = load(args[0])
	_metadata()
	_clock()
	if _failures:
		push_error("%d event adapter checks failed" % _failures)
		quit(1)
		return
	print("PASS: event crossings, seek, seam and multi-loop")
	quit(0)


func _check(cond: bool, label: String) -> void:
	if cond:
		return
	_failures += 1
	push_error("FAIL " + label)


func _runtime(id: String, components: Dictionary, version = 1) -> Dictionary:
	return {"blinder_runtime": {"version": version, "id": id, "components": components}}


func _doc(scene_extras, nodes: Array, roots: Array) -> Dictionary:
	var scene := {"name": "Main", "nodes": roots}
	if scene_extras != null:
		scene["extras"] = scene_extras
	return {"asset": {"version": "2.0"}, "scene": 0, "scenes": [scene], "nodes": nodes}


func _import(doc: Dictionary):
	var document := GLTFDocument.new()
	var state := GLTFState.new()
	if document.append_from_buffer(_glb(doc), "", state) != OK:
		return null
	var scene_root := document.generate_scene(state)
	root.add_child(scene_root)
	return {"root": scene_root, "state": state}


func _bind(doc: Dictionary, clip_duration: float, component := "game:event"):
	var imported = _import(doc)
	if imported == null:
		return null
	var clock = _kit.new()
	clock.bind(imported.root, imported.state, clip_duration, component)
	imported["clock"] = clock
	return imported


func _glb(doc: Dictionary) -> PackedByteArray:
	var payload := JSON.stringify(doc).to_utf8_buffer()
	var pad := (4 - (payload.size() % 4)) % 4
	for _i in pad:
		payload.append(0x20)
	var out := PackedByteArray()
	out.append_array("glTF".to_utf8_buffer())
	_u32(out, 2)
	_u32(out, 12 + 8 + payload.size() + 8)
	_u32(out, payload.size())
	_u32(out, 0x4E4F534A)
	out.append_array(payload)
	_u32(out, 0)
	_u32(out, 0x004E4942)
	return out


func _u32(buf: PackedByteArray, value: int) -> void:
	buf.append(value & 0xff)
	buf.append((value >> 8) & 0xff)
	buf.append((value >> 16) & 0xff)
	buf.append((value >> 24) & 0xff)


func _ids(clock) -> Array:
	var ids := []
	for rec in clock.records():
		ids.append(rec.id)
	return ids


func _metadata() -> void:
	var empty = _bind(_doc(null, [{"name": "Arm"}], [0]), 1.0)
	_check(empty.clock.records().is_empty() and empty.clock.play_delta(0.5).is_empty(), "no metadata")
	# A consumer can discard non-event geometry before binding the clock.
	var unrelated = _import(_doc(_runtime("scene", {"game:event": {"time_seconds": 0.5, "action": "switch"}}),
		[{"name": "Discard", "extras": _runtime("mesh", {"game:collider": {}})}], [0]))
	unrelated.state.get_scene_node(0).free()
	var scene_clock = _kit.new()
	_check(scene_clock.bind(unrelated.root, unrelated.state, 1.0) and _ids(scene_clock) == ["scene"],
		"binding a scene event must not touch discarded geometry")
	var nodes := [
		{"name": "Arm", "extras": _runtime("node_arm", {"game:event": {"time_seconds": 0.25, "action": "switch"}}, 2)},
		{"name": "Kept", "extras": _runtime("node_kept", {"game:event": {"time_seconds": 0.5, "action": "switch", "watt": 6}})},
	]
	var versioned = _bind(_doc(null, nodes, [0, 1]), 1.0)
	_check("version" in versioned.clock.issues and _ids(versioned.clock) == ["node_kept"], "version 2 skipped")
	var hit: Array = versioned.clock.play_delta(0.5)
	_check(hit.size() == 1 and hit[0].id == "node_kept" and hit[0].owner == versioned.state.get_scene_node(1) and hit[0].payload.watt == 6, "payload and owner")
	var scene := _runtime("scene_alpha", {
		"game:note": {"label": "keep"},
		"game:boom": {"time_seconds": 0.25, "action": "detonate"},
		"app:cue": {"time_seconds": 0.25, "action": "cue"},
		"game:event": [
			{"time_seconds": 0.75, "action": "switch"},
			{"time_seconds": 2.0, "action": "switch"},
			{"time_seconds": "nope", "action": "switch"},
		],
	})
	var nodes2 := [
		{"name": "Arm", "extras": _runtime("node_arm", {"game:event": {"time_seconds": 0.5, "action": "switch"}})},
		{"name": "Orphan", "extras": _runtime("node_orphan", {"game:event": {"time_seconds": 0.5, "action": "switch"}})},
	]
	var imported = _bind(_doc(scene, nodes2, [0]), 1.0)
	var clock = imported.clock
	var arm: Node = imported.state.get_scene_node(0)
	_check(not imported.root.has_meta("extras"), "scene extras stay in the JSON")
	arm.set_meta("extras", {})
	clock.bind(imported.root, imported.state, 1.0)
	var actions := []
	var late := false
	var orphan := false
	for rec in clock.records():
		actions.append(rec.action)
		late = late or rec.reason == "outside"
		orphan = orphan or (rec.id == "node_orphan" and rec.reason == "unbound" and not rec.active)
	_check(actions.size() == 4 and "time" in clock.issues and late and orphan, "only game:event, outside and unbound stay inert")
	_check(arm.get_meta("extras").is_empty() and "node_arm" in _ids(clock), "cleared node meta is not the source")
	var early: Array = clock.play_delta(0.5)
	_check(early.size() == 1 and early[0].id == "node_arm" and early[0].action == "switch", "unrelated keys do not cross")
	var rest: Array = clock.play_delta(5.0)
	var saw_inert := false
	var saw_scene := false
	for item in rest:
		saw_inert = saw_inert or item.id == "node_orphan" or float(item.time_seconds) > 1.0
		saw_scene = saw_scene or item.id == "scene_alpha"
	_check(not saw_inert and saw_scene, "long playback still skips inert events")
	var cue = _bind(_doc(scene, [{"name": "Arm"}], [0]), 1.0, "app:cue")
	var cue_hit: Array = cue.clock.play_delta(0.25)
	_check(cue.clock.records().size() == 1 and cue_hit.size() == 1 and cue_hit[0].action == "cue" and cue_hit[0].id == "scene_alpha", "explicit component key")


func _clock() -> void:
	var one = _bind(_doc(_runtime("scene_one", {"game:event": {"time_seconds": 0.5, "action": "switch"}}), [{"name": "Arm"}], [0]), 1.0)
	var clock = one.clock
	_check(clock.play_delta(100000.0).is_empty() and clock.last_error == "delta" and clock.cursor == 0.0, "huge delta")
	_check(clock.seek(0.75).is_empty() and clock.cursor == 0.75, "seek emits nothing")
	_check(clock.play_delta(0.125).is_empty(), "seek does not arm a later sample")
	_check(clock.seek(0.5).is_empty() and clock.play_delta(0.0).is_empty() and clock.play_delta(0.25).is_empty() and clock.cursor == 0.75, "open at the cursor and repeated sample")
	clock.seek(0.25)
	var fired: Array = clock.play_delta(0.25)
	_check(fired.size() == 1 and fired[0].time_seconds == 0.5 and fired[0].payload.action == "switch" and clock.cursor == 0.5, "playback crosses once")
	fired[0].payload.action = "edited"
	clock.records()[0].payload.time_seconds = 99.0
	_check(clock.play_delta(0.0).is_empty() and clock.seek(clock.cursor).is_empty(), "repeat is empty")
	clock.seek(0.25)
	fired = clock.play_delta(0.5)
	_check(fired.size() == 1 and fired[0].action == "switch", "seek leaves the next crossing intact")
	_check(fired[0].payload == {"time_seconds": 0.5, "action": "switch"}, "payload copies are independent")
	var cursor: float = clock.cursor
	_check(clock.seek(-0.1).is_empty() and clock.last_error == "seek" and clock.cursor == cursor, "negative seek")
	_check(clock.play_delta(-0.2).is_empty() and clock.last_error == "delta" and clock.cursor == cursor, "negative playback")
	_check(clock.seek(NAN).is_empty() and clock.last_error == "seek" and clock.cursor == cursor, "NaN seek")
	_check(clock.seek(1.5).is_empty() and clock.last_error == "" and is_equal_approx(clock.cursor, 0.5), "seek wraps without firing")
	var laps: Array = clock.play_delta(2.0)
	_check(laps.size() == 2 and laps[0].time_seconds == 0.5 and laps[1].time_seconds == 0.5 and clock.cursor == 0.5, "two laps in one delta")
	var seam_events := [
		{"time_seconds": 0.75, "action": "switch"},
		{"time_seconds": 0.0, "action": "switch"},
		{"time_seconds": 0.25, "action": "switch"},
	]
	var seam = _bind(_doc(_runtime("scene_seam", {"game:event": seam_events}), [{"name": "Arm"}], [0]), 1.0)
	var times := []
	for rec in seam.clock.records():
		times.append(rec.time)
	_check(times == [0.0, 0.25, 0.75], "sorted once at bind")
	_check(seam.clock.play_delta(0.125).is_empty(), "time 0 waits for the seam")
	seam.clock.seek(0.5)
	var order := []
	for item in seam.clock.play_delta(0.75):
		order.append(item.time_seconds)
	_check(order == [0.75, 0.0, 0.25] and seam.clock.cursor == 0.25, "one seam")
	order.clear()
	for item in seam.clock.play_delta(1.0):
		order.append(item.time_seconds)
	_check(order == [0.75, 0.0, 0.25], "the next lap repeats once")
	var end = _bind(_doc(_runtime("scene_end", {"game:event": {"time_seconds": 1.0, "action": "switch"}}), [{"name": "Arm"}], [0]), 1.0)
	_check(end.clock.records()[0].time == 0.0 and end.clock.records()[0].payload.time_seconds == 1.0, "duration is the loop point")
	_check(end.clock.play_delta(0.5).is_empty(), "loop point stays quiet before the seam")
	var point: Array = end.clock.play_delta(0.5)
	_check(point.size() == 1 and point[0].time_seconds == 0.0 and end.clock.cursor == 0.0, "reaching duration fires it once")
	for fps in [24, 30, 60, 120]:
		clock.seek(0.0)
		end.clock.seek(0.0)
		for frame in range(1, fps + 1):
			var half: Array = clock.play_delta(1.0 / fps)
			var wrap: Array = end.clock.play_delta(1.0 / fps)
			_check(half.size() == int(frame * 2 == fps), "half-second event at %d fps, step %d" % [fps, frame])
			_check(wrap.size() == int(frame == fps), "seam at %d fps, step %d" % [fps, frame])
	end.clock.bind(end.root, end.state, 1.0)
	_check(end.clock.play_delta(1.0).size() == 1 and end.clock.play_delta(1.0).size() == 1, "each full lap fires the loop point once")
	var short = _bind(_doc(_runtime("short", {"game:event": {"time_seconds": 0.0, "action": "pulse"}}), [{"name": "Arm"}], [0]), 0.1)
	_check(short.clock.play_delta(0.3).size() == 3 and short.clock.cursor == 0.0, "decimal multi-lap boundary")
	short.clock.seek(0.3)
	_check(short.clock.cursor == 0.0 and short.clock.play_delta(0.099999999).is_empty(), "seek to seam, then just before next seam")
	_check(short.clock.play_delta(0.000000002).size() == 1, "one crossing at the next seam")
	end.root.free()
	one.root.free()
	_check(end.clock.play_delta(1.0).is_empty() and clock.play_delta(1.0).is_empty(), "unloaded owners stay silent")
	var bare = _import(_doc(null, [{"name": "Arm"}], [0]))
	var rejected = _kit.new()
	_check(not rejected.bind(bare.root, bare.state, 0.0) and "duration" in rejected.issues, "zero duration")
	_check(not rejected.bind(null, bare.state, 1.0) and "root" in rejected.issues, "missing root")

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Clock for Blinder animation events on an imported glTF. No game actions.
##
## bind() reads extras.blinder_runtime from GLTFState.json after generate_scene().
## Godot keeps node extras on meta and drops scene extras, so the JSON is the
## source. Only `component` is read (default "game:event"): one object, or an
## array of them, each with numeric time_seconds and a string action. Other
## components are ignored. Ids and payloads come from that block. A crossing is
## {id, owner, action, time_seconds, payload} with the original payload.
##
## time == duration is the loop point and is stored as 0. Any other time outside
## [0, duration) does not fire. A null owner does not fire. Events are sorted
## once at bind, by time then discovery order.
##
## play_delta(0) fires nothing. Forward playback fires (cursor, landing] once
## each. Hitting duration fires (cursor, duration], then time 0, and the cursor
## becomes 0; further laps repeat that. seek() uses fposmod and fires nothing.
## Negative, NaN, and infinite inputs are rejected and the cursor stays put.
## A wrapped AnimationPlayer position is ambiguous: pass the delta you advanced.
extends RefCounted


var cursor := 0.0
var duration := 0.0
var last_error := ""
var issues: Array = []
var _events: Array = []
var _next := 0
var _roundoff := 0.0


func bind(root: Node, state: GLTFState, clip_duration: float, component := "game:event") -> bool:
	_events.clear()
	issues.clear()
	cursor = 0.0
	_roundoff = 0.0
	last_error = ""
	duration = 0.0
	_next = 0
	if root == null or state == null:
		issues.append("root")
		return false
	if is_nan(clip_duration) or is_inf(clip_duration) or clip_duration <= 0.0:
		issues.append("duration")
		return false
	duration = clip_duration
	var json = state.json
	if not json is Dictionary:
		issues.append("json")
		return false
	var scenes = json.get("scenes", [])
	if scenes is Array and not scenes.is_empty():
		var index := _as_int(json.get("scene", 0))
		if index < 0 or index >= scenes.size() or not scenes[index] is Dictionary:
			issues.append("scene")
		else:
			_read(scenes[index].get("extras"), root, component)
	var nodes = json.get("nodes", [])
	if nodes is Array:
		for i in nodes.size():
			if nodes[i] is Dictionary:
				_read(nodes[i].get("extras"), root, component, state, i)
			else:
				issues.append("node")
	_events.sort_custom(_earlier)
	return true


func records() -> Array:
	var copy: Array = []
	for ev in _events:
		copy.append((ev as Dictionary).duplicate(true))
	return copy


func _wrapped(time: float) -> float:
	# 0.3 modulo 0.1 can be just under 0.1. Snap only within a few
	# double-precision rounding units of an integral number of laps.
	var remainder := fposmod(time, duration)
	if minf(remainder, duration - remainder) <= time * 8.881784197001252e-16:
		return 0.0
	return remainder


func seek(time: float) -> Array:
	last_error = ""
	if duration <= 0.0:
		last_error = "duration"
		return []
	if is_nan(time) or is_inf(time) or time < 0.0:
		last_error = "seek"
		return []
	cursor = _wrapped(time)
	_roundoff = 0.0
	return []


func play_delta(delta: float) -> Array:
	last_error = ""
	if duration <= 0.0:
		last_error = "duration"
		return []
	if is_nan(delta) or is_inf(delta) or delta < 0.0 or delta > duration * 10000.0:
		last_error = "delta"
		return []
	if delta == 0.0:
		return []
	# Compensated addition keeps 30 advances at 60 fps on the 0.5 s cue.
	# A broad time epsilon would also fire genuinely later events early.
	var corrected := delta - _roundoff
	var landed := cursor + corrected
	_roundoff = (landed - cursor) - corrected
	var position := _wrapped(landed)
	if landed < duration and position == landed:
		var fired := _range(cursor, landed)
		cursor = landed
		return fired
	var fired_wrap := _range(cursor, duration)
	cursor = position
	var laps := roundi((landed - cursor) / duration)
	_roundoff = 0.0
	fired_wrap.append_array(_at_zero())
	for lap in range(1, laps):
		fired_wrap.append_array(_range(0.0, duration))
		fired_wrap.append_array(_at_zero())
	if cursor > 0.0:
		fired_wrap.append_array(_range(0.0, cursor))
	return fired_wrap


func _read(extras, root: Node, component: String, state: GLTFState = null, index := -1) -> void:
	if extras == null:
		return
	if not extras is Dictionary:
		issues.append("extras")
		return
	if not extras.has("blinder_runtime"):
		return
	var block = extras.blinder_runtime
	if not block is Dictionary:
		issues.append("runtime")
		return
	var version = block.get("version")
	if not _number(version) or float(version) != 1.0:
		issues.append("version")
		return
	var id = block.get("id")
	if not id is String or (id as String).is_empty():
		issues.append("id")
		return
	var components = block.get("components")
	if not components is Dictionary:
		issues.append("components")
		return
	if not components.has(component):
		return
	# Only resolve actual event targets. A discarded mesh may no longer
	# have a live scene node, even though its JSON metadata is intact.
	var owner := root if state == null else state.get_scene_node(index)
	_collect(str(id), owner, component, components[component])


func _collect(id: String, owner: Node, key: String, value) -> void:
	if value is Array:
		for item in value:
			_one(id, owner, key, item)
		return
	_one(id, owner, key, value)


func _one(id: String, owner: Node, key: String, value) -> void:
	if not value is Dictionary or not value.has("time_seconds") or not value.has("action"):
		return
	var action = value.action
	var raw = value.time_seconds
	if not action is String or (action as String).is_empty():
		issues.append("action")
		return
	if not _number(raw) or is_nan(float(raw)) or is_inf(float(raw)):
		issues.append("time")
		return
	var time := float(raw)
	var active := true
	var reason := ""
	if time == duration:
		time = 0.0
	elif time < 0.0 or time > duration:
		active = false
		reason = "outside"
	if owner == null:
		active = false
		reason = "unbound"
	_events.append({
		"index": _next, "id": id, "owner": owner, "action": action, "time": time,
		"payload": value.duplicate(true), "active": active, "reason": reason, "component": key,
	})
	_next += 1


func _range(after: float, until: float) -> Array:
	var out: Array = []
	for ev in _events:
		if ev.active and ev.time > after and ev.time <= until and is_instance_valid(ev.owner):
			out.append(_crossing(ev))
	return out


func _at_zero() -> Array:
	var out: Array = []
	for ev in _events:
		if ev.active and ev.time == 0.0 and is_instance_valid(ev.owner):
			out.append(_crossing(ev))
	return out


func _crossing(ev: Dictionary) -> Dictionary:
	return {
		"id": ev.id, "owner": ev.owner, "action": ev.action,
		"time_seconds": ev.time, "payload": ev.payload.duplicate(true),
	}


func _earlier(a: Dictionary, b: Dictionary) -> bool:
	if float(a.time) == float(b.time):
		return int(a.index) < int(b.index)
	return float(a.time) < float(b.time)


func _number(value) -> bool:
	var kind := typeof(value)
	return kind == TYPE_FLOAT or kind == TYPE_INT


func _as_int(value) -> int:
	if typeof(value) == TYPE_INT:
		return value
	if typeof(value) == TYPE_FLOAT:
		return int(value)
	return -1

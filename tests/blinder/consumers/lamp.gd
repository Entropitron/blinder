# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _check_lamp.call_deferred()


func _check_lamp() -> void:
    var document := GLTFDocument.new()
    var state := GLTFState.new()
    var path := OS.get_cmdline_user_args()[0]
    var started := Time.get_ticks_usec()
    if document.append_from_file(path, state) != OK:
        quit(1)
        return
    var lamp := document.generate_scene(state)
    root.add_child(lamp)
    var socket := lamp.find_child("BulbSocket", true, false) as Node3D
    var player := lamp.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    if not socket or not player or player.get_animation_list().size() != 1:
        push_error("Missing socket or animation in imported lamp")
        quit(1)
        return
    var load_us := Time.get_ticks_usec() - started
    var clip := player.get_animation_list()[0]
    player.play(clip)
    var max_drift := 0.0
    for frame in range(25):
        player.seek(frame / 24.0, true)
        var angle := deg_to_rad(frame * 2.5)
        var expected := Vector3(0, 0.36, 0) + Vector3(0.075, 0.04, 0).rotated(Vector3.BACK, -angle)
        max_drift = maxf(max_drift, socket.global_position.distance_to(expected))
    var report := {"import_us": load_us, "max_drift_m": max_drift, "clip": clip}
    if max_drift >= 0.001:
        print(JSON.stringify(report))
        quit(1)
        return
    if OS.get_cmdline_user_args().size() < 2:
        push_error("Missing runtime event adapter path")
        quit(1)
        return
    var kit = load(OS.get_cmdline_user_args()[1])
    if kit == null:
        push_error("Could not load runtime event adapter")
        quit(1)
        return
    var played := _play_switch(lamp, state, player, clip, socket, kit)
    if played.is_empty():
        quit(1)
        return
    report.merge(played)
    print(JSON.stringify(report))
    quit(0)


# The adapter only reports crossings. This consumer turns "switch" into a bulb
# light on the socket and steps it with the imported clip.
func _play_switch(lamp: Node, state: GLTFState, player: AnimationPlayer, clip: String, socket: Node3D, kit) -> Dictionary:
    var animation := player.get_animation(clip)
    var clip_length := animation.length
    animation.loop_mode = Animation.LOOP_LINEAR
    var clock = kit.new()
    if not clock.bind(lamp, state, clip_length):
        push_error("Event adapter rejected the imported lamp")
        return {}
    var active: Array = []
    for rec in clock.records():
        if rec.active:
            active.append(rec)
    if active.size() != 1 or active[0].action != "switch" or active[0].owner != lamp:
        push_error("Expected one scene switch from the embedded metadata")
        return {}
    var event_time: float = active[0].time
    var scene_id: String = active[0].id
    var embedded := _embedded_event(state)
    if embedded.is_empty() or embedded.id != scene_id or not is_equal_approx(float(embedded.time_seconds), event_time):
        push_error("Adapter event does not match embedded runtime metadata")
        return {}
    if event_time <= 0.0 or event_time >= clip_length:
        push_error("Switch time is outside the imported clip")
        return {}
    var light := OmniLight3D.new()
    light.light_energy = 0.0
    light.visible = false
    socket.add_child(light)
    if light.get_parent() != socket:
        push_error("Bulb light was not parented to the socket")
        return {}
    player.play(clip)
    var past := event_time + (clip_length - event_time) * 0.5
    player.seek(past, true)
    if not clock.seek(past).is_empty() or light.light_energy != 0.0 or socket.global_position.distance_to(Vector3(0.075, 0.4, 0)) <= 0.01:
        push_error("Seek across the switch changed the bulb or skipped the pose")
        return {}
    player.seek(0.0, true)
    clock.seek(0.0)
    var dt := clip_length / 24.0
    var steps := 0
    var fired: Array = []
    while clock.cursor < event_time and steps < 48:
        var before: float = clock.cursor
        player.advance(dt)
        fired = clock.play_delta(dt)
        steps += 1
        if not fired.is_empty():
            if before >= event_time or clock.cursor < event_time:
                push_error("Switch fired outside the step that crosses its time")
                return {}
            break
    if steps != 12 or not is_equal_approx(event_time, 0.5):
        push_error("Expected the half-second cue on advance 12 at 24 fps, got %d" % steps)
        return {}
    if not _toggle(light, fired) or fired[0].id != scene_id or fired[0].payload.action != "switch" or light.light_energy != 1.0:
        push_error("Playback did not switch the bulb on")
        return {}
    var angle: float = deg_to_rad(60.0) * (float(clock.cursor) / clip_length)
    var expected := Vector3(0, 0.36, 0) + Vector3(0.075, 0.04, 0).rotated(Vector3.BACK, -angle)
    var drift := socket.global_position.distance_to(expected)
    if drift >= 0.001 or not is_equal_approx(player.current_animation_position, clock.cursor):
        push_error("Switch pose drifted from the playing clip")
        return {}
    player.advance(0.0)
    if not clock.play_delta(0.0).is_empty() or light.light_energy != 1.0:
        push_error("Repeating the current sample toggled the bulb")
        return {}
    var land := event_time * 0.5
    var wrap := (clip_length - past) + land
    player.seek(past, true)
    clock.seek(past)
    player.advance(wrap)
    var seam: Array = clock.play_delta(wrap)
    if not seam.is_empty() or light.light_energy != 1.0 or not is_equal_approx(clock.cursor, land):
        push_error("Loop seam that misses the event still changed the bulb")
        return {}
    player.advance(event_time - land)
    var again: Array = clock.play_delta(event_time - land)
    if not _toggle(light, again) or light.light_energy != 0.0 or light.visible:
        push_error("Second playback crossing did not switch the bulb off")
        return {}
    return {
        "event_id": scene_id,
        "event_time": event_time,
        "seek_skipped": true,
        "repeat_skipped": true,
        "seam_skipped": true,
        "switch_energy": [1.0, 0.0],
        "event_drift_m": drift,
    }


func _toggle(light: OmniLight3D, hits: Array) -> bool:
    if hits.size() != 1 or hits[0].action != "switch":
        return false
    var on := light.light_energy == 0.0
    light.light_energy = 1.0 if on else 0.0
    light.visible = on
    return true


func _embedded_event(state: GLTFState) -> Dictionary:
    var json: Dictionary = state.json
    var scene: Dictionary = json.scenes[int(json.get("scene", 0))]
    var payload = scene.extras.blinder_runtime.components["game:event"]
    if not payload is Dictionary:
        return {}
    return {"id": scene.extras.blinder_runtime.id, "time_seconds": payload.time_seconds, "action": payload.action}

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _check_lamp.call_deferred()


func _check_lamp() -> void:
    var args := OS.get_cmdline_user_args()
    var document := GLTFDocument.new()
    var state := GLTFState.new()
    var path := args[0]
    var render := args.has("--render")
    var started := Time.get_ticks_usec()
    if document.append_from_file(path, state) != OK:
        quit(1)
        return
    var lamp := document.generate_scene(state)
    var view: SubViewport = null
    if render:
        view = SubViewport.new()
        view.size = Vector2i(256, 256)
        view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
        view.own_world_3d = true
        root.add_child(view)
        view.add_child(lamp)
    else:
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
    if args.size() < 2:
        push_error("Missing runtime event adapter path")
        quit(1)
        return
    var kit = load(args[1])
    if kit == null:
        push_error("Could not load runtime event adapter")
        quit(1)
        return
    var played := await _play_switch(lamp, state, player, clip, socket, kit, view)
    if played.is_empty():
        quit(1)
        return
    report.merge(played)
    print(JSON.stringify(report))
    quit(0)


# The adapter only reports crossings. This consumer turns "switch" into a bulb
# light on the socket and steps it with the imported clip.
func _play_switch(lamp: Node, state: GLTFState, player: AnimationPlayer, clip: String,
                  socket: Node3D, kit, view: SubViewport) -> Dictionary:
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
    # Range shapes the spot. Attenuation 0 drops the inverse-distance term so
    # energy 1 stays unsaturated on the card. The switch still sets energy to 1 or 0.
    if view != null:
        light.omni_range = 0.22
        light.omni_attenuation = 0.0
        light.light_specular = 0.0
        light.shadow_enabled = false
        # Leave the socket hierarchy live, but measure the receiver alone.
        for mesh in lamp.find_children("*", "MeshInstance3D", true, false):
            mesh.hide()
        _mount_card(view)
        player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
    player.play(clip)
    if view != null:
        player.pause()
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
    var illumination := {}
    while clock.cursor < event_time and steps < 48:
        var before: float = clock.cursor
        player.advance(dt)
        fired = clock.play_delta(dt)
        steps += 1
        if view != null and steps == 11:
            if not fired.is_empty():
                push_error("Step 11 emitted an event")
                return {}
            var shot := await _capture(view, player, socket)
            if shot.is_empty():
                return {}
            illumination["before"] = shot.luma
            illumination["before_time_s"] = shot.time_s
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
    if view != null:
        var lit := await _capture(view, player, socket)
        if lit.is_empty():
            return {}
        light.light_energy = 0.0
        light.visible = false
        var dark := await _capture(view, player, socket)
        if dark.is_empty():
            return {}
        if absf(lit.time_s - dark.time_s) > 0.000001 or lit.socket.distance_to(dark.socket) > 0.000001:
            push_error("Forcing the bulb off moved the pose")
            return {}
        illumination["after"] = lit.luma
        illumination["peak_after"] = lit.peak
        illumination["after_time_s"] = lit.time_s
        illumination["off"] = dark.luma
        # The emitted switch left the bulb on. Put that state back so the
        # repeat, seam, and second crossing still see energy 1.
        light.light_energy = 1.0
        light.visible = true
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
    var result := {
        "event_id": scene_id,
        "event_time": event_time,
        "seek_skipped": true,
        "repeat_skipped": true,
        "seam_skipped": true,
        "switch_energy": [1.0, 0.0],
        "event_drift_m": drift,
    }
    if view != null:
        result["illumination"] = illumination
    return result


func _mount_card(view: SubViewport) -> void:
    var camera := Camera3D.new()
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = 0.16
    view.add_child(camera)
    camera.current = true
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color(0, 0, 0)
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color(0, 0, 0)
    env.ambient_light_energy = 0.0
    env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    env.glow_enabled = false
    camera.environment = env
    # Fixed under the step-12 socket (~30 degrees). Not parented to the hinge.
    var card_pos := Vector3(0.045, 0.26, 0.0)
    var card := MeshInstance3D.new()
    var mesh := PlaneMesh.new()
    mesh.size = Vector2(0.2, 0.2)
    card.mesh = mesh
    var material := StandardMaterial3D.new()
    material.albedo_color = Color(0.4, 0.4, 0.4)
    material.roughness = 1.0
    material.metallic = 0.0
    material.metallic_specular = 0.0
    card.material_override = material
    card.position = card_pos
    view.add_child(card)
    camera.look_at_from_position(card_pos + Vector3(0.0, 0.22, 0.012), card_pos)


func _capture(view: SubViewport, player: AnimationPlayer, socket: Node3D) -> Dictionary:
    var time_s := player.current_animation_position
    var pose := socket.global_position
    await RenderingServer.frame_post_draw
    await RenderingServer.frame_post_draw
    var time_drift := absf(player.current_animation_position - time_s)
    var pose_drift := socket.global_position.distance_to(pose)
    if time_drift > 0.000001 or pose_drift > 0.000001:
        push_error("Pose moved while awaiting a frame")
        return {}
    var image := view.get_texture().get_image()
    var luma := 0.0
    var peak := 0.0
    var count := 0
    for y in range(64, 192):
        for x in range(64, 192):
            var color := image.get_pixel(x, y).srgb_to_linear()
            luma += color.get_luminance()
            peak = maxf(peak, maxf(color.r, maxf(color.g, color.b)))
            count += 1
    return {
        "luma": luma / count,
        "peak": peak,
        "time_s": time_s,
        "socket": pose,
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

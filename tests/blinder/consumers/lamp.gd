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
    print(JSON.stringify({"import_us": load_us, "max_drift_m": max_drift, "clip": clip}))
    quit(0 if max_drift < 0.001 else 1)

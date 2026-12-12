# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    _sample.call_deferred()


func at(scene: Node, part: String, height := 0.0) -> Array:
    var node := scene.find_child(part, true, false) as Node3D
    var p := node.to_global(Vector3(0, height, 0))
    return [p.x, p.y, p.z]


func _sample() -> void:
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(OS.get_cmdline_user_args()[0], state) != OK:
        quit(1)
        return
    var scene := doc.generate_scene(state)
    root.add_child(scene)
    var player := scene.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    for clip in ["Reach", "Return"]:
        if not player or not player.has_animation(clip):
            quit(1)
            return
        player.play(clip)
        for i in range(25):
            player.seek(i / 24.0, true)
            print("SAMPLE " + JSON.stringify({
                "frame": i + (1 if clip == "Reach" else 25),
                "Elbow": at(scene, "Elbow"), "Wrist": at(scene, "Wrist"), "Emitter": at(scene, "Emitter"),
                "tip": at(scene, "Tension", .16), "anchor": at(scene, "Shoulder", .16),
            }))
        player.stop()
    quit(0)

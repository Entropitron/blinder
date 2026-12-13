# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree

var skeleton: Skeleton3D


func _initialize() -> void:
    _sample.call_deferred()


func at(scene: Node, part: String, height := 0.0) -> Array:
    if skeleton and skeleton.find_bone(part) >= 0:
        var pose := skeleton.get_bone_global_pose(skeleton.find_bone(part))
        var point := skeleton.to_global(pose * Vector3(0, height, 0))
        return [point.x, point.y, point.z]
    var node := scene.find_child(part, true, false) as Node3D
    var p := node.to_global(Vector3(0, height, 0))
    return [p.x, p.y, p.z]


func _sample() -> void:
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(OS.get_cmdline_user_args()[0], state) != OK:
        quit(1)
        return
    var clock: Dictionary = state.json.animations[0].extras.blinder_timing
    var scene := doc.generate_scene(state, float(clock.fps) / float(clock.fps_base))
    root.add_child(scene)
    skeleton = scene.find_child("Skeleton3D", true, false) as Skeleton3D
    var player := scene.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    for clip in ["Reach", "Return"]:
        if not player or not player.has_animation(clip):
            quit(1)
            return
        player.play(clip)
        player.pause()
        for i in range(25):
            player.seek(i / 24.0, true)
            if skeleton:
                # Godot propagates skeletal transforms to BoneAttachment3D
                # after animation evaluation. Sample the actual child socket.
                await process_frame
            print("SAMPLE " + JSON.stringify({
                "frame": i + (1 if clip == "Reach" else 25),
                "Elbow": at(scene, "Elbow"), "Wrist": at(scene, "Wrist"), "Emitter": at(scene, "Emitter"),
                "tip": at(scene, "Tension", .16), "anchor": at(scene, "Shoulder", .16),
            }))
        player.stop()
    quit(0)

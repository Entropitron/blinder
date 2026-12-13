# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Evaluate imported blend shape arrays with the weights applied by AnimationPlayer.
extends SceneTree


func _initialize() -> void:
    check.call_deferred()


func check() -> void:
    var args := OS.get_cmdline_user_args()
    var reference: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(args[1]))
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(args[0], state) != OK:
        quit(1)
        return
    var scene := doc.generate_scene(state, 48.0, false, false)
    root.add_child(scene)
    var meshes := scene.find_children("*", "MeshInstance3D", true, false)
    var player := scene.find_child("*AnimationPlayer*", true, false) as AnimationPlayer
    if meshes.size() != 1 or not player:
        quit(1)
        return
    var mesh := meshes[0] as MeshInstance3D
    if not player.has_animation(mesh.name) or mesh.get_blend_shape_count() != int(reference.targets):
        quit(1)
        return
    var base := mesh.mesh.surface_get_arrays(0)
    var shapes := mesh.mesh.surface_get_blend_shape_arrays(0)
    var absolute: bool = mesh.mesh.get_blend_shape_mode() == Mesh.BLEND_SHAPE_MODE_NORMALIZED
    player.play(mesh.name)
    player.pause()
    var worst_m := 0.0
    var worst_deg := 0.0
    for sample in reference.samples:
        player.seek(sample.seconds, true)
        await process_frame
        if base[Mesh.ARRAY_VERTEX].size() != sample.positions.size():
            quit(1)
            return
        for i in sample.positions.size():
            var rest: Vector3 = base[Mesh.ARRAY_VERTEX][i]
            var axis: Vector3 = base[Mesh.ARRAY_NORMAL][i]
            var p := rest
            var n := axis
            for j in shapes.size():
                var w := mesh.get_blend_shape_value(j)
                p += w * (shapes[j][Mesh.ARRAY_VERTEX][i] - (rest if absolute else Vector3.ZERO))
                n += w * (shapes[j][Mesh.ARRAY_NORMAL][i] - (axis if absolute else Vector3.ZERO))
            var pos: Array = sample.positions[i]
            var normal: Array = sample.normals[i]
            if not p.is_finite() or not n.is_finite() or n.is_zero_approx():
                quit(1)
                return
            worst_m = maxf(worst_m, p.distance_to(Vector3(pos[0], pos[1], pos[2])))
            worst_deg = maxf(worst_deg, rad_to_deg(n.angle_to(Vector3(normal[0], normal[1], normal[2]))))
    print("Morph error (m, degrees): ", worst_m, ", ", worst_deg)
    if worst_m > reference.max_error_m or worst_deg > reference.max_normal_degrees:
        quit(1)
        return
    print("MORPH PASS")
    quit(0)

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

extends SceneTree


func _initialize() -> void:
    check.call_deferred()


func cast(a: Vector3, b: Vector3) -> String:
    var query := PhysicsRayQueryParameters3D.create(a, b)
    var hit := root.world_3d.direct_space_state.intersect_ray(query)
    if hit.is_empty():
        return ""
    return hit.collider.get_meta("blinder_id") + ":" + hit.collider.get_meta("blinder_collider")


func check() -> void:
    if not OS.is_debug_build():
        push_error("World playback requires assertions enabled")
        quit(1)
        return
    var args := OS.get_cmdline_user_args()
    var adapter = load(args[0])
    var index = JSON.parse_string(FileAccess.get_file_as_string(args[1].path_join("world.json")))
    var key: String
    for entry in index.cells:
        if entry.usd_layout == "references":
            key = entry.key
    var cell: Node3D = adapter.load_cell(args[1], key)
    root.add_child(cell)
    await physics_frame
    await physics_frame
    assert(cell.get_child_count() == 2)
    assert(cell.get_child(0).get_meta("blinder_components").room == "hall")
    assert(cell.find_children("*", "MeshInstance3D", true, false).size() == 6)
    assert(cell.find_children("*", "StaticBody3D", true, false).size() == 8)
    assert(cast(Vector3(0, 1, 2), Vector3(0, 1, -2)) == "")
    assert(cast(Vector3(-1.75, 1, 2), Vector3(-1.75, 1, -2)) == "front:west")
    assert(cast(Vector3(0, 1, 0), Vector3(0, 5, 0)) == "front:beam")
    assert(cast(Vector3(0, 1, 3.75), Vector3(0, -1, 3.75)) == "front:landing")
    assert(cast(Vector3(10, 1, 0), Vector3(6, 1, 0)) == "")
    assert(cast(Vector3(10, 1, -2.625), Vector3(6, 1, -2.625)) == "side:east")
    assert(cast(Vector3(13.5, 1, 0), Vector3(13.5, -1, 0)) == "side:landing")
    cell.free()
    await physics_frame
    await physics_frame
    assert(cast(Vector3(13.5, 1, 0), Vector3(13.5, -1, 0)) == "")
    assert(adapter.load_cell(args[2], key) == null)
    print("PASS: two entrances, six meshes, eight static bodies, passage, unload and stale GLB")
    quit()

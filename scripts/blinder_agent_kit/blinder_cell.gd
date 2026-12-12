# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Synchronous Godot 4 adapter for trusted static Blinder world packages.
## Add the returned node to a Y-up metre world. Free it to unload the cell.
extends RefCounted


static func _vec(v: Array) -> Vector3:
    return Vector3(v[0], v[1], v[2])


static func _model(directory: String, name: String) -> Node:
    if name.length() != 68 or not name.ends_with(".glb") or not name.left(64).is_valid_hex_number():
        return null
    var path := directory.path_join(name)
    if FileAccess.get_sha256(path) != name.left(64):
        return null
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(path, state) != OK:
        return null
    return doc.generate_scene(state)


static func load_cell(directory: String, key: String) -> Node3D:
    if key.length() != 64 or not key.is_valid_hex_number():
        return null
    var path := directory.path_join(key + ".json")
    if FileAccess.get_sha256(path) != key:
        return null
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not data is Dictionary or data.get("version") != 1 or data.bounds.always_resident:
        return null
    var cell := Node3D.new()
    cell.set_meta("blinder_cell", key)
    var models := {}
    for item in data.instances:
        var asset: Dictionary = data.prototypes[item.prototype]
        var model: Node
        if models.has(asset.glb):
            model = models[asset.glb].duplicate()
        else:
            model = _model(directory, asset.glb)
            models[asset.glb] = model
        if not model:
            cell.free()
            return null
        var placement := Node3D.new()
        placement.position = _vec(item.position)
        placement.rotation.y = deg_to_rad(item.get("yaw_degrees", 0.0))
        placement.set_meta("blinder_id", item.id)
        placement.set_meta("blinder_components", item.get("components", {}))
        cell.add_child(placement)
        # Bake scale into the box dimensions, never the physics body transform.
        var factor: float = item.get("scale", 1.0)
        var visual := Node3D.new()
        visual.scale = Vector3.ONE * factor
        placement.add_child(visual)
        visual.add_child(model)
        for box in asset.get("collision_boxes", []):
            var body := StaticBody3D.new()
            body.set_meta("blinder_id", item.id)
            body.set_meta("blinder_collider", box.id)
            body.position = _vec(box.center) * factor
            var collision := CollisionShape3D.new()
            var shape := BoxShape3D.new()
            shape.size = _vec(box.size) * factor
            collision.shape = shape
            body.add_child(collision)
            placement.add_child(body)
    return cell

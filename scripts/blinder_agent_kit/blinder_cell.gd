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
    return _verified_glb(directory.path_join(name), name.left(64))


static func _verified_glb(path: String, digest: String) -> Node:
    if digest.length() != 64 or FileAccess.get_sha256(path) != digest:
        return null
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_file(path, state) != OK:
        return null
    return doc.generate_scene(state)


static func _placement(item: Dictionary) -> Transform3D:
    var yaw := deg_to_rad(item.get("yaw_degrees", 0.0))
    return Transform3D(Basis(Vector3.UP, yaw), _vec(item.position))


## Yaw and uniform scale are identical for every mesh of one prototype group.
static func _placements(copies: Array) -> Array[Transform3D]:
    var poses: Array[Transform3D] = []
    poses.resize(copies.size())
    for i in copies.size():
        var transform := _placement(copies[i])
        transform.basis = transform.basis.scaled(Vector3.ONE * copies[i].get("scale", 1.0))
        poses[i] = transform
    return poses


## Only flatten opaque static meshes. Never silently drop lights, animation,
## cameras, alpha sorting, overrides or nested non-mesh features.
static func _collect_parts(node: Node, parent: Transform3D, parts: Array) -> bool:
    if node.get_class() not in ["Node3D", "MeshInstance3D"] or node.top_level or not node.visible:
        return false
    var local: Transform3D = parent * node.transform
    if node is MeshInstance3D:
        var source := node as MeshInstance3D
        if not source.mesh or source.skin or source.get_blend_shape_count() or source.material_override:
            return false
        for surface in source.mesh.get_surface_count():
            var material := source.get_active_material(surface)
            if source.get_surface_override_material(surface) or not material is BaseMaterial3D:
                return false
            if material.transparency != BaseMaterial3D.TRANSPARENCY_DISABLED:
                return false
        parts.append({"mesh": source.mesh, "name": node.name, "transform": local})
    for child in node.get_children():
        if not _collect_parts(child, local, parts):
            return false
    return true


static func _batch(cell: Node3D, parts: Array, copies: Array) -> void:
    var placements := _placements(copies)
    for part in parts:
        var local: Transform3D = part.transform
        var draws := MultiMesh.new()
        draws.transform_format = MultiMesh.TRANSFORM_3D
        draws.mesh = part.mesh
        draws.instance_count = copies.size()
        for i in copies.size():
            draws.set_instance_transform(i, placements[i] * local)
        var batch := MultiMeshInstance3D.new()
        batch.multimesh = draws
        batch.set_meta("blinder_instances", copies)
        batch.set_meta("blinder_part", part.name)
        cell.add_child(batch)


## Only resident cells own the shared parts. A transition borrows them from
## outgoing cells too, then releases the temporary index on success or failure.
static func _resident_parts(parent: Node3D, directory: String) -> Dictionary:
    var library := {}
    for cell in parent.get_children():
        if cell.get_meta("blinder_source", "") == directory and cell.has_meta("blinder_parts"):
            library.merge(cell.get_meta("blinder_parts"))
    return library


static func _points(directory: String, cell: Node3D, data: Dictionary, library: Dictionary, share: bool) -> bool:
    var groups := {}
    for item in data.instances:
        var asset: Dictionary = data.prototypes[item.prototype]
        if asset.has("collision_boxes"):
            return false
        if not groups.has(asset.glb):
            groups[asset.glb] = []
        groups[asset.glb].append(item)
    var used := {}
    for name in groups:
        var parts: Array = library.get(name, [])
        if parts.is_empty():
            var model := _model(directory, name)
            if not model:
                return false
            var ok := _collect_parts(model, Transform3D.IDENTITY, parts)
            model.free()
            if not ok or parts.is_empty():
                return false
            if share:
                library[name] = parts
        _batch(cell, parts, groups[name])
        if share:
            used[name] = parts
    if share:
        cell.set_meta("blinder_source", directory)
        cell.set_meta("blinder_parts", used)
    return true


static func load_cell(directory: String, key: String, batch_points := false) -> Node3D:
    return _load_cell(directory, key, batch_points, {}, false)


static func _load_cell(directory: String, key: String, batch_points: bool, library: Dictionary, share: bool) -> Node3D:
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
    if data.get("usd_layout") == "points":
        var low := _vec(data.bounds.min)
        cell.set_meta("blinder_lod_box", AABB(low, _vec(data.bounds.max) - low))
    if batch_points and data.get("usd_layout") == "points":
        if not _points(directory, cell, data, library, share):
            cell.free()
            return null
        return cell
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
        placement.transform = _placement(item)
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


## Compatibility shades in sRGB, but Godot 4.8 imports glTF COLOR_0 as
## linear numbers. Convert only the baked, color-only attribute stream;
## material base colors already get converted by the glTF importer.
static func _compatibility_colors(model: Node) -> void:
    if RenderingServer.get_current_rendering_method() != "gl_compatibility":
        return
    for instance in model.find_children("*", "MeshInstance3D", true, false):
        var mesh: ArrayMesh = instance.mesh
        for i in mesh.get_surface_count():
            if not mesh.surface_get_format(i) & Mesh.ARRAY_FORMAT_COLOR:
                continue
            var colors: PackedColorArray = mesh.surface_get_arrays(i)[Mesh.ARRAY_COLOR]
            var bytes := PackedByteArray()
            bytes.resize(colors.size() * 4)
            for j in colors.size():
                bytes.encode_u32(j * 4, colors[j].linear_to_srgb().to_abgr32())
            mesh.surface_update_attribute_region(i, 0, bytes)


static func _load_far(source: Node3D, tier: Dictionary) -> Node3D:
    var directory = tier.get("directory")
    var receipt = tier.get("manifest_sha256")
    if not directory is String or directory.is_empty() or not receipt is String or receipt.length() != 64:
        return null
    var path: String = directory.path_join("hlod.json")
    if FileAccess.get_sha256(path) != receipt:
        return null
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    var key: String = source.get_meta("blinder_cell")
    if not data is Dictionary or data.get("version") != 1 or data.get("cell") != key:
        return null
    if not data.get("output_sha256") is String:
        return null
    var model := _verified_glb(directory.path_join("hlod.glb"), data.output_sha256)
    if not model:
        return null
    _compatibility_colors(model)
    var cell := Node3D.new()
    cell.set_meta("blinder_cell", key)
    cell.set_meta("blinder_lod_box", source.get_meta("blinder_lod_box"))
    cell.set_meta("blinder_hlod", data)
    cell.set_meta("blinder_hlod_receipt", receipt)
    cell.add_child(model)
    return cell


## Call after apply_delta, using the viewer in the cell parent's local metres.
## tiers maps point-cell keys to {directory, manifest_sha256} from trusted bakes.
## Enter the far tier at far_m, return at near_m, keep the current tier between.
## Only read files on transitions. Cell keys stay stable for subsequent deltas.
static func update_lod(parent: Node3D, directory: String, tiers: Dictionary, viewer: Vector3,
        near_m: float, far_m: float, batch_points := false, share_points := false) -> bool:
    if share_points and not batch_points:
        return false
    if not viewer.is_finite() or not is_finite(near_m) or not is_finite(far_m) or near_m < 0 or near_m >= far_m:
        return false
    var changes := {}
    for cell in parent.get_children():
        if not cell.has_meta("blinder_cell"):
            return false
        if not cell.has_meta("blinder_lod_box"):
            continue  # Reference cells keep their individual placements and physics.
        var key: String = cell.get_meta("blinder_cell")
        var box: AABB = cell.get_meta("blinder_lod_box")
        var distance := viewer.distance_to(viewer.clamp(box.position, box.end))
        var was_far := cell.has_meta("blinder_hlod")
        var use_far := tiers.has(key) and (distance >= far_m or (was_far and distance > near_m))
        if use_far:
            if not tiers[key] is Dictionary:
                return false
            if not was_far or cell.get_meta("blinder_hlod_receipt") != tiers[key].get("manifest_sha256"):
                changes[cell] = tiers[key]
        elif was_far:
            changes[cell] = null

    var pending: Array[Node3D] = []
    var library := _resident_parts(parent, directory) if share_points and not changes.is_empty() else {}
    for cell in changes:
        var replacement: Node3D
        if changes[cell] == null:
            replacement = _load_cell(directory, cell.get_meta("blinder_cell"), batch_points, library, share_points)
        else:
            replacement = _load_far(cell, changes[cell])
        if not replacement:
            for staged in pending:
                staged.free()
            return false
        pending.append(replacement)
    for cell in changes.keys():
        cell.free()
    for cell in pending:
        parent.add_child(cell)
    return true


## Apply a trusted query_payloads delta or analyze_world_path step. Use a
## dedicated parent, from the main thread outside a physics callback.
## Validate residency and stage every import before retiring the old cells.
## Optional share_points borrows verified, immutable Mesh resources within
## this parent and directory. Instance buffers are always private to a cell.
static func apply_delta(parent: Node3D, directory: String, step: Dictionary, batch_points := false,
        share_points := false) -> bool:
    if (share_points and not batch_points) or not step.get("stale", []).is_empty():
        return false
    var active := {}
    for node in parent.get_children():
        if not node.has_meta("blinder_cell"):
            return false
        var key: String = node.get_meta("blinder_cell")
        if active.has(key):
            return false
        active[key] = node
    if step.has("prior_sha256"):
        var keys := active.keys()
        keys.sort()
        if "".join(keys).sha256_text() != step.prior_sha256:
            return false
    var removed := {}
    for key in step.unload:
        if not active.has(key) or removed.has(key):
            return false
        removed[key] = active[key]
    var pending := {}
    for key in step.load:
        if active.has(key) or pending.has(key):
            return false
        pending[key] = null
    if step.has("cells") and active.size() + pending.size() - removed.size() != step.cells:
        return false
    if step.has("overlap"):
        var wanted: Array = step.overlap
        if wanted.size() != active.size() + pending.size() - removed.size():
            return false
        for key in wanted:
            if removed.has(key) or (not active.has(key) and not pending.has(key)):
                return false
    var library := _resident_parts(parent, directory) if share_points and not pending.is_empty() else {}
    for key in pending:
        var cell := _load_cell(directory, key, batch_points, library, share_points)
        if not cell:
            for staged in pending.values():
                if staged:
                    staged.free()
            return false
        pending[key] = cell
    for cell in removed.values():
        cell.free()
    for cell in pending.values():
        parent.add_child(cell)
    return true

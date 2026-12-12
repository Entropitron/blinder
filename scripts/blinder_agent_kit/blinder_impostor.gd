# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## One prelit impostor card for a static mesh, such as a Lumen Lane tree.
## The manifest is Scene IR Z-up metres. The card is parented in Godot Y-up:
## scene (x, y, z) becomes (x, z, -y). Display the selected tile unlit.
##
## manifest_sha256 is the SHA-256 of the impostor.json file bytes.
## atlas_sha256 is the SHA-256 of atlas.png and must match atlas.digest.
## The quad and its material are built once. A new view only moves the UV
## rectangle. A new viewer only updates the card transform.
extends RefCounted

static var last_error := ""


static func load_card(directory: String, manifest_sha256: String, atlas_sha256: String) -> Node3D:
    last_error = ""
    if manifest_sha256.length() != 64 or atlas_sha256.length() != 64:
        return _fail("digest arguments must be 64 hex characters")
    if not manifest_sha256.is_valid_hex_number() or not atlas_sha256.is_valid_hex_number():
        return _fail("digest arguments must be hexadecimal")
    var manifest_path := directory.path_join("impostor.json")
    var file_digest := FileAccess.get_sha256(manifest_path)
    if file_digest.is_empty() or file_digest != manifest_sha256.to_lower():
        return _fail("manifest digest does not match")
    var parsed = JSON.parse_string(FileAccess.get_file_as_string(manifest_path))
    if typeof(parsed) != TYPE_DICTIONARY:
        return _fail("impostor.json is not an object")
    if not parsed.get("atlas") is Dictionary or not _layout_ok(parsed):
        return _fail("manifest capture layout is not usable")
    var atlas: Dictionary = parsed.atlas
    if parsed.get("version") != 1 or parsed.get("kind") != "vegetation_impostor":
        return _fail("unsupported impostor manifest")
    if str(atlas.get("algorithm", "")) != "sha256":
        return _fail("atlas hash algorithm is not sha256")
    if str(atlas.get("file", "")) != "atlas.png":
        return _fail("atlas file is not atlas.png")
    var atlas_path := directory.path_join("atlas.png")
    var atlas_file := FileAccess.get_sha256(atlas_path)
    var recorded := str(atlas.get("digest", "")).to_lower()
    if atlas_file.is_empty() or atlas_file != recorded or atlas_file != atlas_sha256.to_lower():
        return _fail("atlas hash does not match")
    var scale: Dictionary = parsed.get("scale", {})
    var width := float(scale.get("width_m", 0.0))
    var height := float(scale.get("height_m", 0.0))
    var image := Image.load_from_file(atlas_path)
    if (image == null or image.get_width() != atlas.get("width")
            or image.get_height() != atlas.get("height")):
        return _fail("atlas image missing or incorrectly sized")
    var material := _unlit(ImageTexture.create_from_image(image))
    var mesh_node := MeshInstance3D.new()
    mesh_node.name = "Card"
    mesh_node.mesh = _card_mesh(width, height)
    mesh_node.material_override = material
    var card := Node3D.new()
    card.name = "Impostor"
    card.add_child(mesh_node)
    card.set_meta("blinder_impostor", parsed)
    card.set_meta("blinder_impostor_view", -1)
    return card


## Offline only. Render the near mesh in its own lit SubViewport. The loaded
## card must be outside the viewport; placement is the near mesh's rigid
## parent. Use a dedicated camera and a new absolute directory for PNGs.
## The result is the captures array for blinder_repack_impostor.
static func capture_views(card: Node3D, placement: Node3D, camera: Camera3D, directory: String) -> Array:
    last_error = ""
    if (not is_instance_valid(card) or not is_instance_valid(placement) or not is_instance_valid(camera)
            or not camera.is_inside_tree() or not placement.is_inside_tree()):
        last_error = "expected a card, placed mesh and active viewport camera"
        return []
    var viewport := camera.get_viewport() as SubViewport
    if (viewport == null or not viewport.own_world_3d or placement.get_viewport() != viewport
            or viewport.is_ancestor_of(card) or not card.has_meta("blinder_impostor")):
        last_error = "expected a SubViewport with own_world_3d, the placement in that viewport, and an impostor card outside it"
        return []
    var basis := placement.global_basis
    if (not basis.is_finite() or not is_equal_approx(basis.determinant(), 1.0)
            or not basis.is_equal_approx(basis.orthonormalized())):
        last_error = "capture placement must not introduce reflection, scale or shear"
        return []
    var manifest = card.get_meta("blinder_impostor")
    if not manifest is Dictionary or not _layout_ok(manifest):
        last_error = "manifest capture layout is not usable"
        return []
    if not directory.is_absolute_path() or DirAccess.dir_exists_absolute(directory) or FileAccess.file_exists(directory):
        last_error = "expected a new absolute capture directory under an existing parent"
        return []
    manifest = manifest.duplicate(true)
    var pivot: Array = manifest.pivot.card_center
    var center := placement.to_global(Vector3(pivot[0], pivot[2], -pivot[1]))
    var pixels := int(manifest.views[0].rect.width)
    var width := float(manifest.scale.width_m)
    viewport.size = Vector2i(pixels, pixels)
    viewport.transparent_bg = true
    viewport.render_target_clear_mode = SubViewport.CLEAR_MODE_ALWAYS
    viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    camera.h_offset = 0.0
    camera.v_offset = 0.0
    camera.set_orthogonal(width, width * 0.1, width * 5.0)
    camera.make_current()
    var frames: Array[Image] = []
    for view in manifest.views:
        var axis: Array = view.camera_direction
        var direction := placement.global_basis * Vector3(axis[0], axis[2], -axis[1])
        camera.look_at_from_position(center + direction * width * 3.0, center, placement.global_basis.y)
        # Allow the newly positioned camera to reach the render thread.
        for frame in 2:
            await RenderingServer.frame_post_draw
        var image := viewport.get_texture().get_image()
        if image == null or image.get_format() != Image.FORMAT_RGBA8 or image.get_size() != Vector2i(pixels, pixels):
            last_error = "expected an RGBA8 viewport at the requested size"
            return []
        frames.append(image)
    # At most sixteen 128px frames. Finish rendering before writing anything.
    if DirAccess.make_dir_absolute(directory) != OK:
        last_error = "could not create capture directory"
        return []
    var captures := []
    for i in frames.size():
        var path := directory.path_join("view_%02d.png" % i)
        var digest := FileAccess.get_sha256(path) if frames[i].save_png(path) == OK else ""
        if digest.is_empty():
            for j in range(i + 1):
                DirAccess.remove_absolute(directory.path_join("view_%02d.png" % j))
            DirAccess.remove_absolute(directory)
            last_error = "could not write and hash capture"
            return []
        captures.append({"azimuth_deg": manifest.views[i].azimuth_deg, "filepath": path, "sha256": digest})
    return captures


## Viewer is parent-local Y-up metres. Returns the selected view, or -1.
static func apply_view(card: Node3D, viewer: Vector3) -> int:
    last_error = ""
    if card == null or not card.has_meta("blinder_impostor"):
        return _fail_index("missing impostor card")
    var manifest: Dictionary = card.get_meta("blinder_impostor")
    var selection: Dictionary = manifest.get("selection", {})
    var views: Array = manifest.get("views", [])
    var step := float(selection.get("step_degrees", 0.0))
    if step <= 0.0 or views.is_empty():
        return _fail_index("manifest has no views")
    var center: Array = manifest["pivot"]["card_center"]
    var origin := Vector3(center[0], center[2], -center[1])
    var delta := viewer - origin
    # Godot +Z corresponds to the bake's -Y. Keep the card vertical.
    var yaw := atan2(delta.x, delta.z)
    card.transform = Transform3D(Basis(Vector3.UP, yaw), origin)
    # Allow for the single-precision viewer coordinates at exact half-steps.
    var index := posmod(int(floor(rad_to_deg(yaw) / step + 0.500001)), views.size())
    if int(card.get_meta("blinder_impostor_view")) != index:
        var uv: Dictionary = views[index]["uv"]
        var u0 := float(uv["u0"])
        var v0 := float(uv["v0"])
        var material := (card.get_node("Card") as MeshInstance3D).material_override as StandardMaterial3D
        material.uv1_offset = Vector3(u0, v0, 0.0)
        material.uv1_scale = Vector3(float(uv["u1"]) - u0, float(uv["v1"]) - v0, 1.0)
        card.set_meta("blinder_impostor_view", index)
    return index


static func _number(value) -> bool:
    return (value is float or value is int) and is_finite(value)


static func _triple(value) -> bool:
    return value is Array and value.size() == 3 and value.all(_number)


static func _layout_ok(data: Dictionary) -> bool:
    if (not data.get("pivot") is Dictionary or not _triple(data.pivot.get("card_center"))
            or not data.get("scale") is Dictionary or not _number(data.scale.get("width_m"))
            or data.scale.width_m <= 0 or data.scale.width_m != data.scale.get("height_m")
            or not data.get("views") is Array or data.views.size() < 4 or data.views.size() > 16):
        return false
    var step: float = 360.0 / data.views.size()
    if (not data.get("selection") is Dictionary or not _number(data.selection.get("step_degrees"))
            or not is_equal_approx(data.selection.step_degrees, step)):
        return false
    for i in data.views.size():
        var view = data.views[i]
        if (not view is Dictionary or view.get("index") != i or not _number(view.get("azimuth_deg"))
                or not is_equal_approx(view.azimuth_deg, step * i) or not _triple(view.get("camera_direction"))
                or not view.get("rect") is Dictionary or not _number(view.rect.get("width"))
                or view.rect.width < 16 or view.rect.width > 128 or view.rect.width != int(view.rect.width)
                or view.rect.get("height") != view.rect.width or view.rect.width != data.views[0].rect.width
                or not view.get("uv") is Dictionary):
            return false
        var axis: Array = view.camera_direction
        var expected := Vector3.BACK.rotated(Vector3.UP, deg_to_rad(step * i))
        if Vector3(axis[0], axis[2], -axis[1]).distance_to(expected) > 0.00001:
            return false
        var uv: Dictionary = view.get("uv", {})
        for key in ["u0", "u1", "v0", "v1"]:
            if not _number(uv.get(key)) or uv[key] < 0.0 or uv[key] > 1.0:
                return false
        if str(uv.get("origin", "")) != "top_left" or str(uv.get("v", "")) != "down":
            return false
        if float(uv.get("u1", 0.0)) <= float(uv.get("u0", 0.0)):
            return false
        if float(uv.get("v1", 0.0)) <= float(uv.get("v0", 0.0)):
            return false
    return true


static func _card_mesh(width: float, height: float) -> ArrayMesh:
    var half_w := width * 0.5
    var half_h := height * 0.5
    var arrays := []
    arrays.resize(Mesh.ARRAY_MAX)
    arrays[Mesh.ARRAY_VERTEX] = PackedVector3Array([
        Vector3(-half_w, -half_h, 0.0),
        Vector3(-half_w, half_h, 0.0),
        Vector3(half_w, half_h, 0.0),
        Vector3(half_w, -half_h, 0.0),
    ])
    # (0, 0) is the top-left of the selected tile, matching uv origin top_left and v down.
    arrays[Mesh.ARRAY_TEX_UV] = PackedVector2Array([
        Vector2(0.0, 1.0), Vector2(0.0, 0.0), Vector2(1.0, 0.0), Vector2(1.0, 1.0),
    ])
    arrays[Mesh.ARRAY_INDEX] = PackedInt32Array([0, 1, 2, 0, 2, 3])
    var mesh := ArrayMesh.new()
    mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
    return mesh


static func _unlit(texture: Texture2D) -> StandardMaterial3D:
    var material := StandardMaterial3D.new()
    material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
    material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR
    material.alpha_scissor_threshold = 0.5
    material.cull_mode = BaseMaterial3D.CULL_DISABLED
    material.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR
    material.albedo_texture = texture
    return material


static func _fail(message: String) -> Node3D:
    last_error = message
    return null


static func _fail_index(message: String) -> int:
    last_error = message
    return -1

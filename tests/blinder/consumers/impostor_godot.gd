# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Compatibility render of one street-tree impostor card.
## Args: adapter, bake directory, manifest sha256, atlas sha256,
## bad manifest directory, bad atlas directory, capture directory, boundary yaw.
extends SceneTree


func _initialize() -> void:
    _run.call_deferred()


func _fail(message: String) -> void:
    print("FAIL: ", message)
    quit(1)


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 8:
        _fail("expected eight arguments")
        return
    var method := RenderingServer.get_current_rendering_method()
    if method != "gl_compatibility":
        _fail("renderer " + method)
        return
    var adapter = load(args[0])
    var directory: String = args[1]
    var manifest_sha: String = args[2]
    var atlas_sha: String = args[3]
    var boundary := float(args[7])
    if adapter.load_card(directory, "0".repeat(64), atlas_sha) != null:
        _fail("accepted a substituted manifest digest")
        return
    if not str(adapter.last_error).contains("manifest"):
        _fail("manifest rejection was " + str(adapter.last_error))
        return
    if adapter.load_card(directory, manifest_sha, "f".repeat(64)) != null:
        _fail("accepted a substituted atlas hash")
        return
    if not str(adapter.last_error).contains("atlas"):
        _fail("atlas rejection was " + str(adapter.last_error))
        return
    if adapter.load_card(args[4], manifest_sha, atlas_sha) != null:
        _fail("accepted a rewritten manifest")
        return
    if adapter.load_card(args[5], manifest_sha, atlas_sha) != null:
        _fail("accepted a rewritten atlas")
        return
    var card: Node3D = adapter.load_card(directory, manifest_sha, atlas_sha)
    if card == null:
        _fail("load_card " + str(adapter.last_error))
        return
    var manifest: Dictionary = card.get_meta("blinder_impostor")
    if not _right_handed(manifest):
        _fail("view basis is not right-handed")
        return
    var step := float(manifest["selection"]["step_degrees"])
    var count: int = manifest["views"].size()
    var mesh := card.get_node("Card") as MeshInstance3D
    var original_mesh := mesh.mesh
    var original_material := mesh.material_override
    for i in count:
        var midpoint := (float(i) + 0.5) * step
        for offset in [-0.05, 0.0, 0.05]:
            var expected := i if offset < 0.0 else (i + 1) % count
            if adapter.apply_view(card, _viewer(manifest, midpoint + offset)) != expected:
                _fail("wrong view at %.3f degrees" % (midpoint + offset))
                return
            if mesh.mesh != original_mesh or mesh.material_override != original_material:
                _fail("view change replaced mesh or material")
                return
    var below := boundary - 0.05
    if adapter.apply_view(card, _viewer(manifest, 0.0)) != 0:
        _fail("azimuth 0 selected " + str(card.get_meta("blinder_impostor_view")))
        return
    if adapter.apply_view(card, _viewer(manifest, below)) != _index(below, step, count):
        _fail("below the boundary selected " + str(card.get_meta("blinder_impostor_view")))
        return
    var chosen: int = adapter.apply_view(card, _viewer(manifest, boundary))
    var expect := _index(boundary, step, count)
    if chosen != expect:
        _fail("boundary selected %d, formula %d" % [chosen, expect])
        return
    var opposite := (chosen + count / 2) % count
    var view := _viewport(int(manifest["views"][0]["rect"]["width"]))
    var camera := view.get_node("Camera") as Camera3D
    view.add_child(card)
    var front := await _capture(view, camera, card, adapter, manifest, 0.0)
    var front_index := int(card.get_meta("blinder_impostor_view"))
    if front_index != 0:
        _fail("front capture selected " + str(front_index))
        return
    var seam := await _capture(view, camera, card, adapter, manifest, boundary)
    if int(card.get_meta("blinder_impostor_view")) != chosen:
        _fail("boundary capture changed view")
        return
    var capture := args[6]
    front.save_png(capture.path_join("godot_front.png"))
    seam.save_png(capture.path_join("godot_boundary.png"))
    var atlas := Image.load_from_file(directory.path_join("atlas.png"))
    var holdout := Image.load_from_file(directory.path_join("holdout_0.png"))
    if atlas == null or holdout == null:
        _fail("missing atlas or holdout image")
        return
    var tile0 := _tile(atlas, manifest["views"][0])
    var tile_chosen := _tile(atlas, manifest["views"][chosen])
    var tile_opposite := _tile(atlas, manifest["views"][opposite])
    var front_iou := _iou(_mask(front, false), _mask(tile0, true))
    var front_mae := _mae(front, tile0)
    var mirror := _closer(front, tile0, true)
    var upside := _closer(front, tile0, false)
    if front_iou < 0.99:
        _fail("front silhouette iou %.3f" % front_iou)
        return
    if front_mae > 0.02:
        _fail("front color mae %.3f" % front_mae)
        return
    if mirror.x <= mirror.y:
        _fail("horizontal mirror matched the card %.0f vs %.0f" % [mirror.x, mirror.y])
        return
    if upside.x <= upside.y:
        _fail("vertical flip matched the card %.0f vs %.0f" % [upside.x, upside.y])
        return
    var holes := _opaque(front, tile0)
    if holes.x > 0 or holes.y > int(front.get_width() * front.get_height() * 0.04):
        _fail("foreground was translucent or punched %s" % holes)
        return
    var seam_mask := _mask(seam, false)
    var hold_iou := _iou(seam_mask, _mask(holdout, true))
    var far_iou := _iou(seam_mask, _mask(tile_opposite, true))
    var chosen_iou := _iou(seam_mask, _mask(tile_chosen, true))
    var recall := _recall(seam_mask, _mask(holdout, true))
    if chosen_iou < 0.9:
        _fail("boundary card was not the selected tile %.3f" % chosen_iou)
        return
    # The street canopy is nearly round, so the opposite view stays close.
    # The boundary card still has to match the holdout and beat that far tile.
    if hold_iou < 0.9 or hold_iou <= far_iou + 0.03 or recall < 0.9:
        _fail("holdout iou %.3f opposite %.3f recall %.3f" % [hold_iou, far_iou, recall])
        return
    print("PASS: impostor card boundary=%d holdout_iou=%.3f opposite_iou=%.3f recall=%.3f front_iou=%.3f mae=%.3f" % [
        chosen, hold_iou, far_iou, recall, front_iou, front_mae])
    quit(0)


func _right_handed(manifest: Dictionary) -> bool:
    for view in manifest["views"]:
        var right := _vec(view["image_right"])
        var up := _vec(view["image_up"])
        var direction := _vec(view["camera_direction"])
        var handed := right.cross(up)
        if handed.length() < 0.99 or handed.dot(direction) < 0.99:
            return false
        # Manifest axes are Scene IR Z-up, not Godot's Y-up.
        if up.dot(Vector3(0, 0, 1)) < 0.99:
            return false
    return true


func _index(yaw: float, step: float, count: int) -> int:
    return posmod(int(floor(fposmod(yaw, 360.0) / step + 0.5)), count)


func _viewer(manifest: Dictionary, yaw: float) -> Vector3:
    var center: Array = manifest["pivot"]["card_center"]
    var distance := float(manifest["scale"]["width_m"]) * 3.0
    var radians := deg_to_rad(yaw)
    return _to_godot(Vector3(
        float(center[0]) + sin(radians) * distance,
        float(center[1]) - cos(radians) * distance,
        float(center[2])))


func _center(manifest: Dictionary) -> Vector3:
    var center: Array = manifest["pivot"]["card_center"]
    return _to_godot(Vector3(float(center[0]), float(center[1]), float(center[2])))


func _to_godot(scene: Vector3) -> Vector3:
    return Vector3(scene.x, scene.z, -scene.y)


func _vec(values: Array) -> Vector3:
    return Vector3(float(values[0]), float(values[1]), float(values[2]))


func _viewport(resolution: int) -> SubViewport:
    var view := SubViewport.new()
    view.size = Vector2i(resolution, resolution)
    view.own_world_3d = true
    view.transparent_bg = false
    view.msaa_3d = Viewport.MSAA_DISABLED
    view.screen_space_aa = Viewport.SCREEN_SPACE_AA_DISABLED
    view.use_taa = false
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var environment := Environment.new()
    environment.background_mode = Environment.BG_COLOR
    environment.background_color = Color(1, 0, 1)
    environment.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
    environment.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    environment.glow_enabled = false
    var camera := Camera3D.new()
    camera.name = "Camera"
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.environment = environment
    camera.current = true
    view.add_child(camera)
    return view


func _capture(view: SubViewport, camera: Camera3D, card: Node3D, adapter, manifest: Dictionary, yaw: float) -> Image:
    var width := float(manifest["scale"]["width_m"])
    camera.size = width
    camera.near = 0.01
    camera.far = width * 20.0
    adapter.apply_view(card, _viewer(manifest, yaw))
    camera.look_at_from_position(_viewer(manifest, yaw), _center(manifest), Vector3.UP)
    for _frame in 3:
        await RenderingServer.frame_post_draw
    return view.get_texture().get_image()


func _tile(atlas: Image, view: Dictionary) -> Image:
    var rect: Dictionary = view["rect"]
    return atlas.get_region(Rect2i(int(rect["x"]), int(rect["y"]), int(rect["width"]), int(rect["height"])))


func _clear(color: Color) -> bool:
    return color.r > 0.85 and color.b > 0.85 and color.g < 0.15


func _mask(image: Image, from_alpha: bool) -> PackedByteArray:
    var mask := PackedByteArray()
    mask.resize(image.get_width() * image.get_height())
    var index := 0
    for y in image.get_height():
        for x in image.get_width():
            var color := image.get_pixel(x, y)
            mask[index] = 1 if (color.a >= 0.5 if from_alpha else not _clear(color)) else 0
            index += 1
    return mask


func _iou(left: PackedByteArray, right: PackedByteArray) -> float:
    var overlap := 0
    var union := 0
    for index in left.size():
        if left[index] == 1 and right[index] == 1:
            overlap += 1
        if left[index] == 1 or right[index] == 1:
            union += 1
    return float(overlap) / float(union) if union else 0.0


func _recall(card: PackedByteArray, reference: PackedByteArray) -> float:
    var covered := 0
    var total := 0
    for index in reference.size():
        if reference[index] == 1:
            total += 1
            if card[index] == 1:
                covered += 1
    return float(covered) / float(total) if total else 0.0


func _mae(card: Image, tile: Image) -> float:
    var total := 0.0
    var count := 0
    for y in card.get_height():
        for x in card.get_width():
            var source := tile.get_pixel(x, y)
            if source.a < 0.95 or not _solid(tile, x, y):
                continue
            var got := card.get_pixel(x, y)
            total += (absf(got.r - source.r) + absf(got.g - source.g) + absf(got.b - source.b)) / 3.0
            count += 1
    return total / float(count) if count else 1.0


func _solid(image: Image, x: int, y: int) -> bool:
    for ny in range(maxi(y - 1, 0), mini(y + 2, image.get_height())):
        for nx in range(maxi(x - 1, 0), mini(x + 2, image.get_width())):
            if image.get_pixel(nx, ny).a < 0.95:
                return false
    return true


# Returns (pixels closer to the original tile, pixels closer to the flipped tile).
func _closer(card: Image, tile: Image, horizontal: bool) -> Vector2i:
    var straight := 0
    var flipped := 0
    var width := tile.get_width()
    var height := tile.get_height()
    for y in height:
        for x in width:
            var source := tile.get_pixel(x, y)
            if source.a < 0.8:
                continue
            var fx := width - 1 - x if horizontal else x
            var fy := y if horizontal else height - 1 - y
            var other := tile.get_pixel(fx, fy)
            var got := card.get_pixel(x, y)
            var plain := absf(got.r - source.r) + absf(got.g - source.g) + absf(got.b - source.b)
            var mirror := absf(got.r - other.r) + absf(got.g - other.g) + absf(got.b - other.b)
            if plain + 0.04 < mirror:
                straight += 1
            elif mirror + 0.04 < plain:
                flipped += 1
    return Vector2i(straight, flipped)


# x is interior texels blended toward the clear color. y is mask disagreements.
func _opaque(card: Image, tile: Image) -> Vector2i:
    var blended := 0
    var disagreed := 0
    for y in card.get_height():
        for x in card.get_width():
            var source := tile.get_pixel(x, y)
            var got := card.get_pixel(x, y)
            var foreground := source.a >= 0.5
            if foreground == _clear(got):
                disagreed += 1
            if source.a > 0.95 and _solid(tile, x, y):
                if got.b > source.b + 0.2 and got.g + 0.05 < source.g:
                    blended += 1
    return Vector2i(blended, disagreed)

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Headless checks for blinder_cell.gd update_lod. Release builds strip assert().
extends SceneTree


func _initialize() -> void:
    _run.call_deferred()


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() < 2:
        _fail("missing adapter and scenario arguments")
        return
    var adapter = load(args[0])
    var spec = JSON.parse_string(FileAccess.get_file_as_string(args[1]))
    if adapter == null or not spec is Dictionary:
        _fail("could not load the adapter or scenario")
        return
    var world: String = spec["world"]
    var near_m := float(spec["near_m"])
    var far_m := float(spec["far_m"])
    var subject: String = spec["subject"]
    var other: String = spec["other"]
    var parent := Node3D.new()
    root.add_child(parent)
    if not adapter.apply_delta(parent, world, spec["load_step"], false):
        _fail("apply_delta rejected the initial load of both cells")
        return
    if not _near(parent, subject) or not _near(parent, other):
        _fail("both cells should start on the ordinary tier")
        return

    var good: Dictionary = spec["good"]
    if adapter.update_lod(parent, world, good, Vector3.ZERO, near_m, near_m) or \
            adapter.update_lod(parent, world, good, Vector3.INF, near_m, far_m):
        _fail("invalid LOD parameters accepted")
        return
    var only_subject := {subject: good[subject]}
    if not _reject(adapter, parent, world, only_subject, spec["wrong_digest"], subject, near_m, far_m):
        _fail("wrong manifest_sha256 was accepted")
        return
    if not _reject(adapter, parent, world, only_subject, spec["wrong_cell"], subject, near_m, far_m):
        _fail("HLOD baked for another cell was accepted")
        return
    if not _reject(adapter, parent, world, only_subject, spec["corrupt_glb"], subject, near_m, far_m):
        _fail("corrupted HLOD GLB was accepted")
        return

    var box: AABB = _cell(parent, subject).get_meta("blinder_lod_box")
    var other_box: AABB = _cell(parent, other).get_meta("blinder_lod_box")
    if not _switched_far(adapter, parent, world, only_subject, _place(box, far_m), near_m, far_m, subject, other, box):
        return
    if not _held_far(adapter, parent, world, only_subject, _place(box, (near_m + far_m) * 0.5), near_m, far_m, subject, good[subject]["directory"]):
        return
    if not _switched_near(adapter, parent, world, only_subject, _place(box, near_m), near_m, far_m, subject, box):
        return
    if not _held_near(adapter, parent, world, only_subject, _place(box, (near_m + far_m) * 0.5), near_m, far_m, subject, good[subject]["directory"]):
        return

    # The other key has no tier, so a far viewer leaves it on the ordinary cell.
    var other_id := _cell(parent, other).get_instance_id()
    var viewer := _place(other_box, far_m)
    if _distance(other_box, viewer) < far_m or not adapter.update_lod(parent, world, only_subject, viewer, near_m, far_m, false):
        _fail("untiered cell could not be placed past far_m")
        return
    if _cell(parent, other).get_instance_id() != other_id or not _near(parent, other):
        _fail("a cell without a tier changed or left the near representation")
        return
    if _distance(box, viewer) >= far_m:
        if not _switched_near(adapter, parent, world, only_subject, _place(box, 0.0), near_m, far_m, subject, box):
            return
    elif not _near(parent, subject):
        _fail("subject left the near tier while the viewer stayed inside near_m")
        return

    # Both boxes have the same top and are at least three thresholds apart.
    viewer = _place(box, far_m)
    if not _atomic(adapter, parent, world, good, near_m, far_m, viewer):
        return
    if not adapter.update_lod(parent, world, good, viewer, near_m, far_m) or _near(parent, subject) or _near(parent, other):
        _fail("could not retry the paired switch after restoring the GLB")
        return
    if not adapter.apply_delta(parent, world, spec["unload_step"], false) or parent.get_child_count() != 0:
        _fail("final apply_delta did not unload both cells")
        return
    if not _shared(adapter, parent, spec, only_subject, box):
        _fail("point meshes were not shared, evicted or revalidated across LOD changes")
        return
    print("PASS: lod tiers")
    quit(0)


func _shared(adapter, parent, spec, tiers, box: AABB) -> bool:
    var world: String = spec.world
    if adapter.apply_delta(parent, world, spec.load_step, false, true):
        return false
    if not adapter.apply_delta(parent, world, spec.load_step, true, true):
        return false
    var a: MultiMesh = _cell(parent, spec.subject).get_child(0).multimesh
    var b: MultiMesh = _cell(parent, spec.other).get_child(0).multimesh
    if a == b or a.mesh != b.mesh:
        return false
    # Keep only the neighbor's copy live. Restoring detail must borrow
    # it without importing the on-disk prototype again.
    if not adapter.update_lod(parent, world, tiers, _place(box, spec.far_m), spec.near_m, spec.far_m, true, true):
        return false
    if not _cell(parent, spec.subject).has_meta("blinder_hlod"):
        return false
    var cell = JSON.parse_string(FileAccess.get_file_as_string(world.path_join(spec.subject + ".json")))
    var glb := world.path_join(cell.prototypes.block.glb)
    if DirAccess.rename_absolute(glb, glb + ".offline") != OK:
        return false
    if not adapter.update_lod(parent, world, tiers, box.position, spec.near_m, spec.far_m, true, true):
        return false
    if _cell(parent, spec.subject).get_child(0).multimesh.mesh != b.mesh:
        return false
    if not adapter.apply_delta(parent, world, spec.unload_step, true, true):
        return false
    if adapter.apply_delta(parent, world, spec.load_step, true, true) or parent.get_child_count():
        return false
    if DirAccess.rename_absolute(glb + ".offline", glb) != OK:
        return false
    if not adapter.apply_delta(parent, world, spec.load_step, true, true):
        return false
    if _cell(parent, spec.subject).get_child(0).multimesh.mesh == b.mesh:
        return false
    return adapter.apply_delta(parent, world, spec.unload_step, true, true)


func _reject(adapter, parent: Node3D, world: String, base: Dictionary, tier: Dictionary, key: String, near_m: float, far_m: float) -> bool:
    var before := _cell(parent, key).get_instance_id()
    var tiers := base.duplicate()
    tiers[key] = tier
    var viewer := _place(_cell(parent, key).get_meta("blinder_lod_box"), far_m)
    if adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false):
        return false
    return _cell(parent, key).get_instance_id() == before and _near(parent, key)


func _switched_far(adapter, parent, world, tiers, viewer, near_m, far_m, key, other, box: AABB) -> bool:
    var other_id := _cell(parent, other).get_instance_id()
    if not adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false):
        _fail("update_lod rejected a viewer at far_m")
        return false
    var cell := _cell(parent, key)
    var data = JSON.parse_string(FileAccess.get_file_as_string(tiers[key]["directory"].path_join("hlod.json")))
    if cell == null or cell.has_meta("blinder_hlod") == false or cell.get_meta("blinder_hlod") != data:
        _fail("far cell is missing the hlod.json dictionary")
        return false
    if cell.get_meta("blinder_cell") != key or cell.get_meta("blinder_hlod_receipt") != tiers[key]["manifest_sha256"]:
        _fail("far cell key or manifest receipt changed")
        return false
    if not cell.get_meta("blinder_lod_box").is_equal_approx(box) or cell.get_child_count() != 1:
        _fail("far cell dropped its runtime bounds or HLOD root")
        return false
    if _cell(parent, other).get_instance_id() != other_id or not _near(parent, other):
        _fail("the near cell reloaded while the subject moved to HLOD")
        return false
    return true


func _held_far(adapter, parent, world, tiers, viewer, near_m, far_m, key, directory: String) -> bool:
    var ident := _cell(parent, key).get_instance_id()
    if not adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false):
        _fail("hysteresis band rejected the current far tier")
        return false
    var glb := directory.path_join("hlod.glb")
    var saved := _flip(glb)
    var held: bool = adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false)
    _restore(glb, saved)
    if not held or _cell(parent, key).get_instance_id() != ident:
        _fail("far tier reloaded inside the hysteresis band")
        return false
    return true


func _switched_near(adapter, parent, world, tiers, viewer, near_m, far_m, key, box: AABB) -> bool:
    if not adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false):
        _fail("update_lod rejected the return to near_m")
        return false
    var cell := _cell(parent, key)
    if cell == null or not _near(parent, key) or cell.get_meta("blinder_cell") != key:
        _fail("near cell lost blinder_cell metadata")
        return false
    if not cell.get_meta("blinder_lod_box").is_equal_approx(box):
        _fail("near cell runtime bounds changed")
        return false
    return true


func _held_near(adapter, parent, world, tiers, viewer, near_m, far_m, key, directory: String) -> bool:
    var ident := _cell(parent, key).get_instance_id()
    var glb := directory.path_join("hlod.glb")
    var saved := _flip(glb)
    var held: bool = adapter.update_lod(parent, world, tiers, viewer, near_m, far_m, false)
    _restore(glb, saved)
    if not held or _cell(parent, key).get_instance_id() != ident or not _near(parent, key):
        _fail("near tier reloaded inside the hysteresis band")
        return false
    return true


func _atomic(adapter, parent, world, good: Dictionary, near_m: float, far_m: float, viewer: Vector3) -> bool:
    if not _near(parent, good.keys()[0]) or not _near(parent, good.keys()[1]) or parent.get_child_count() != 2:
        _fail("both cells were not near before the paired tier change")
        return false
    var ids := {}
    for child in parent.get_children():
        ids[child.get_meta("blinder_cell")] = child.get_instance_id()
    var second: String = parent.get_child(1).get_meta("blinder_cell")
    var glb: String = good[second]["directory"].path_join("hlod.glb")
    var saved := _flip(glb)
    var ok: bool = adapter.update_lod(parent, world, good, viewer, near_m, far_m, false)
    _restore(glb, saved)
    if ok:
        _fail("second tier failure still returned true")
        return false
    for key in ids:
        var cell := _cell(parent, key)
        if cell == null or cell.get_instance_id() != ids[key] or not _near(parent, key):
            _fail("a staged tier remained after the second cell failed")
            return false
    return true


func _place(box: AABB, metres: float) -> Vector3:
    return Vector3(box.get_center().x, box.end.y + metres, box.get_center().z)


func _distance(box: AABB, viewer: Vector3) -> float:
    return viewer.distance_to(viewer.clamp(box.position, box.end))


func _cell(parent: Node, key: String) -> Node3D:
    for child in parent.get_children():
        if str(child.get_meta("blinder_cell")) == key:
            return child
    return null


func _near(parent: Node, key: String) -> bool:
    var cell := _cell(parent, key)
    return cell != null and cell.has_meta("blinder_cell") and not cell.has_meta("blinder_hlod") and not cell.has_meta("blinder_hlod_receipt")


func _flip(path: String) -> PackedByteArray:
    var bytes := FileAccess.get_file_as_bytes(path)
    var saved := bytes.duplicate()
    bytes[20] = bytes[20] ^ 0xff
    var handle := FileAccess.open(path, FileAccess.WRITE)
    handle.store_buffer(bytes)
    handle.close()
    return saved


func _restore(path: String, saved: PackedByteArray) -> void:
    var handle := FileAccess.open(path, FileAccess.WRITE)
    handle.store_buffer(saved)
    handle.close()


func _fail(label: String) -> void:
    push_error("FAIL " + label)
    print("FAIL: " + label)
    quit(1)

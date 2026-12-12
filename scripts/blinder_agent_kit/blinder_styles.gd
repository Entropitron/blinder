# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Optional Godot 4 adapter for a Blinder delivery inside the project.
## Leave the GLB's unlit materials in place unless every requested binding resolves.
extends RefCounted


const BINDINGS := &"_blinder_style_bindings"


static func _matches(directory: String, hashes: Dictionary, path: String) -> bool:
    var digest := FileAccess.get_sha256(directory.path_join(path))
    return digest.length() == 64 and hashes.get(path) == digest


## Only use verify_files on project sources. Exported projects may remap
## imported files. The manifest is trusted; its hashes do not prove authorship.
static func apply(model: Node, directory: String, verify_files := false) -> int:
    if not is_instance_valid(model):
        return -1
    var file := FileAccess.open(directory.path_join("delivery.json"), FileAccess.READ)
    if not file:
        return -1
    var text := file.get_as_text()
    var manifest = JSON.parse_string(text)
    if not manifest is Dictionary or not manifest.get("style_bakes") is Dictionary:
        return -1
    if verify_files and (not manifest.get("sha256") is Dictionary or manifest.get("file") != "asset.glb"
            or not _matches(directory, manifest.sha256, "asset.glb")):
        return -1
    var paths := {}
    var materials := {}
    for name in manifest.style_bakes:
        var style = manifest.style_bakes[name]
        if not style is Dictionary or not style.get("godot_material") is bool:
            return -1
        if not style.godot_material:
            continue
        var index = style.get("material_index")
        if typeof(index) not in [TYPE_INT, TYPE_FLOAT] or not is_finite(index) or index < 0 or index != int(index):
            return -1
        var stem := "godot/material_%d" % int(index)
        if paths.has(stem) or style.get("godot_path") != stem + ".tres":
            return -1
        paths[stem] = name
        if verify_files:
            for suffix in [".tres", ".gdshader", ".ramp.png"]:
                if not _matches(directory, manifest.sha256, stem + suffix):
                    return -1
    for stem in paths:
        var path := directory.path_join(stem + ".tres")
        if not ResourceLoader.exists(path):
            return -1
        var material := load(path) as ShaderMaterial
        if not material or not material.shader or not material.get_shader_parameter("cel_ramp") is Texture2D:
            return -1
        materials[paths[stem]] = material
    var prior: Dictionary = model.get_meta(BINDINGS, {})
    var revision := text.sha256_text()
    if not prior.is_empty() and (prior.owner != model.get_instance_id() or prior.revision != revision):
        return -1
    var surfaces := []
    var seen := {}
    var nodes := model.find_children("*", "MeshInstance3D", true, false)
    if model is MeshInstance3D:
        nodes.append(model)
    for node in nodes:
        var instance := node as MeshInstance3D
        if not instance.mesh:
            continue
        for i in range(instance.mesh.get_surface_count()):
            var source := instance.mesh.surface_get_material(i)
            if source and materials.has(source.resource_name):
                var current := instance.get_surface_override_material(i)
                var target: ShaderMaterial = materials[source.resource_name]
                if instance.material_override or (current != null if prior.is_empty() else current != target):
                    return -1
                surfaces.append([instance, i, target])
                seen[source.resource_name] = true
    if seen.size() != materials.size():
        return -1
    if not prior.is_empty():
        return surfaces.size() if prior.surfaces == surfaces else -1
    for entry in surfaces:
        entry[0].set_surface_override_material(entry[1], entry[2])
    if not surfaces.is_empty():
        model.set_meta(BINDINGS, {"owner": model.get_instance_id(), "revision": revision, "surfaces": surfaces})
    return surfaces.size()


## Keep overrides installed by the application after binding.
static func restore(model: Node) -> int:
    if not is_instance_valid(model) or not model.has_meta(BINDINGS):
        return 0
    var state: Dictionary = model.get_meta(BINDINGS)
    if state.owner != model.get_instance_id():
        return 0
    var removed := 0
    for entry in state.surfaces:
        var instance = entry[0]
        if is_instance_valid(instance) and entry[1] < instance.get_surface_override_material_count():
            if instance.get_surface_override_material(entry[1]) == entry[2]:
                instance.set_surface_override_material(entry[1], null)
                removed += 1
    model.remove_meta(BINDINGS)
    return removed

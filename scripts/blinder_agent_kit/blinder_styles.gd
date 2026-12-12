# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

## Optional Godot 4 adapter for a Blinder delivery inside the project.
## Leave the GLB's unlit materials in place unless every requested binding resolves.
extends RefCounted


static func apply(model: Node, directory: String) -> int:
    var file := FileAccess.open(directory.path_join("delivery.json"), FileAccess.READ)
    if not file:
        return -1
    var manifest = JSON.parse_string(file.get_as_text())
    if not manifest is Dictionary or not manifest.get("style_bakes") is Dictionary:
        return -1
    var materials := {}
    for name in manifest.style_bakes:
        var style: Dictionary = manifest.style_bakes[name]
        if not style.get("godot_material", false):
            continue
        var path := "godot/material_%d.tres" % int(style.material_index)
        if style.get("godot_path") != path:
            return -1
        var material := load(directory.path_join(path)) as ShaderMaterial
        if not material or not material.shader or not material.get_shader_parameter("cel_ramp"):
            return -1
        materials[name] = material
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
                if instance.material_override:
                    return -1
                surfaces.append([instance, i, materials[source.resource_name]])
                seen[source.resource_name] = true
    if seen.size() != materials.size():
        return -1
    for entry in surfaces:
        entry[0].set_surface_override_material(entry[1], entry[2])
    return surfaces.size()

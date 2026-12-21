# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared material publish helpers.

Materials already own a node tree, so callers read ``material.node_tree``
directly. Object creation and scene export stay off unless requested.
Repeated publishes into the same directory replace the previous USDZ.
"""

from __future__ import annotations

import shutil
from pathlib import Path


def check_flags(*, export: bool, create_object: bool, overwrite: bool) -> None:
    for label, value in (
        ("export", export),
        ("create_object", create_object),
        ("overwrite", overwrite),
    ):
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be a boolean")


def node_tree(material):
    """Return the material node tree without the deprecated ``use_nodes`` flag."""
    tree = material.node_tree
    if tree is None:
        raise RuntimeError(f"material {material.name!r} has no node tree")
    return tree


def resolve_target(name: str | None, create_object: bool, factory):
    """Return an existing mesh, a newly created swatch, or ``None``."""
    import blinder

    if name:
        target = blinder.data.objects.get(name)
        if target is None or target.type != "MESH":
            raise ValueError(f"mesh {name!r} was not found")
        return target
    if not create_object:
        return None
    return factory()


def assign(target, material) -> None:
    if target is None:
        return
    if target.data.materials:
        target.data.materials[0] = material
    else:
        target.data.materials.append(material)


def publish(
    out: Path,
    stem: str,
    target,
    *,
    export: bool,
    overwrite: bool,
    usdz: bool,
    extra_objects=(),
) -> dict:
    """Export the assigned object when ``export`` is true.

    ``use_selection`` keeps the glTF write to the material object. USD uses
    ``selected_objects_only`` for the same scope. ``overwrite`` replaces an
    existing USDZ directory so a second call does not raise ``FileExistsError``.
    """
    import blinder

    files = {}
    if not export:
        return files

    selected = [obj for obj in (target, *extra_objects) if obj is not None]
    view_layer = blinder.context.view_layer
    previous = {obj.name: obj.select_get() for obj in view_layer.objects}
    active = view_layer.objects.active
    try:
        for obj in view_layer.objects:
            obj.select_set(False)
        for obj in selected:
            obj.select_set(True)
        if selected:
            view_layer.objects.active = selected[0]

        glb = out / f"{stem}.glb"
        usd = out / f"{stem}.usda"
        blinder.ops.export_scene.gltf(
            filepath=str(glb),
            export_format="GLB",
            use_selection=True,
        )
        blinder.ops.wm.usd_export(
            filepath=str(usd),
            selected_objects_only=True,
        )
        files["glb"] = str(glb)
        files["usd"] = str(usd)
        if usdz:
            from blinder.usd_package import package_usdz

            destination = out / "usdz"
            if destination.exists():
                if not overwrite:
                    raise FileExistsError(f"Output already exists: {destination}")
                shutil.rmtree(destination)
            packaged = package_usdz(str(usd), str(destination))
            files["usdz"] = packaged["filepath"]
    finally:
        for obj in view_layer.objects:
            if obj.name in previous:
                obj.select_set(previous[obj.name])
        if active is not None and active.name in blinder.data.objects:
            view_layer.objects.active = active
    return files


def wire_volume(tree, output, color, attenuation_distance: float, *, scatter: bool) -> None:
    """Connect Cycles volume absorption, and scatter for turbid media.

    glTF reads absorption color and ``1 / density`` as attenuation distance.
    """
    absorb = tree.nodes.new("ShaderNodeVolumeAbsorption")
    absorb.inputs["Color"].default_value = (
        float(color[0]),
        float(color[1]),
        float(color[2]),
        1.0,
    )
    density = 1.0 / float(attenuation_distance)
    absorb.inputs["Density"].default_value = density
    volume = absorb.outputs["Volume"]
    if scatter:
        scatter_node = tree.nodes.new("ShaderNodeVolumeScatter")
        scatter_node.inputs["Color"].default_value = (
            float(color[0]),
            float(color[1]),
            float(color[2]),
            1.0,
        )
        scatter_node.inputs["Density"].default_value = density * 0.35
        add = tree.nodes.new("ShaderNodeAddShader")
        tree.links.new(absorb.outputs["Volume"], add.inputs[0])
        tree.links.new(scatter_node.outputs["Volume"], add.inputs[1])
        volume = add.outputs["Shader"]
    tree.links.new(volume, output.inputs["Volume"])

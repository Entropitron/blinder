# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One-call hero finish: repair a quad cage, shrinkwrap it, bake maps, export.

The cage keeps its faces. Normals are reoriented outward. Each cage vertex is
projected to the closest point on the high-res source, and UV-seam vertices are
not smoothed across the seam. Surface distance is reported in metres and as a
fraction of the source bounding-box diagonal. This does not change the retopo
Hausdorff gate.
"""

from __future__ import annotations

import os

import numpy as np

_TRANSFER_MAPS = ("normal", "displacement", "ao", "curvature")
_PBR_MAPS = ("base_color", "metallic", "roughness", "opacity")
_MAPS = _TRANSFER_MAPS + _PBR_MAPS
_PACKS = ("orm", "mrao", "unity_mask")
_PACK_CHANNELS = ("ao", "roughness", "metallic")


def hero_transfer(
    cage: str,
    source: str,
    output_dir: str,
    *,
    maps: list | None = None,
    pack: str | None = None,
    width: int = 64,
    height: int = 64,
    samples: int = 4,
    contact_sheet: bool = False,
    export: bool = True,
) -> dict:
    """Repair ``cage``, shrinkwrap it onto ``source``, bake maps, and export."""
    import blinder

    cage_obj = _mesh(cage, "cage")
    source_obj = _mesh(source, "source")
    if cage_obj == source_obj:
        raise ValueError("cage and source must be different meshes")
    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    chosen = list(_TRANSFER_MAPS) if maps is None else list(maps)
    if not chosen or any(name not in _MAPS for name in chosen):
        raise ValueError(
            "maps must be a nonempty subset of normal, displacement, ao, curvature, "
            "base_color, metallic, roughness, opacity"
        )
    if pack is not None:
        if not isinstance(pack, str) or pack not in _PACKS:
            raise ValueError(f"pack must be one of {list(_PACKS)}, got {pack!r}")
    if not isinstance(contact_sheet, bool) or not isinstance(export, bool):
        raise TypeError("contact_sheet and export must be booleans")
    width = int(width)
    height = int(height)
    samples = int(samples)
    if width < 4 or height < 4 or samples < 1:
        raise ValueError("width and height must be at least 4, and samples at least 1")

    os.makedirs(output_dir, exist_ok=True)
    faces_before = len(cage_obj.data.polygons)
    quads_before = sum(1 for poly in cage_obj.data.polygons if len(poly.vertices) == 4)
    flipped = _repair_normals(cage_obj)
    if len(cage_obj.data.polygons) != faces_before:
        raise RuntimeError("normal repair changed the cage topology")

    seam_verts = _seam_vertices(cage_obj)
    _shrinkwrap(cage_obj, source_obj)
    distance = _distance_report(cage_obj, source_obj)

    uv_created = False
    if not cage_obj.data.uv_layers:
        from .uvpipe import uv_pipeline

        uv_report = uv_pipeline(object=cage_obj.name, preset="angle", pack={})
        if not uv_report.get("ok"):
            raise RuntimeError(f"UV pack failed: {uv_report}")
        uv_created = True
    if not cage_obj.data.uv_layers:
        raise RuntimeError(f"{cage_obj.name!r} still has no UV map")

    transfer_maps = [name for name in chosen if name in _TRANSFER_MAPS]
    pbr_maps = [name for name in chosen if name in _PBR_MAPS]
    if pack:
        for channel in _PACK_CHANNELS:
            if channel not in pbr_maps:
                pbr_maps.append(channel)

    written: dict = {}
    packed_info = None
    if transfer_maps:
        from ..sculpt.transfer import transfer

        baked = transfer(
            object=cage_obj.name,
            action="bake",
            source=source_obj.name,
            maps=transfer_maps,
            output_dir=output_dir,
            width=width,
            height=height,
            samples=samples,
            margin=2,
        )
        if not baked.get("ok"):
            raise RuntimeError(f"map bake failed: {baked}")
        written.update(baked.get("maps") or {})
    if pbr_maps:
        from ..bake import bake_pbr

        kwargs = {
            "maps": pbr_maps,
            "width": width,
            "height": height,
            "samples": samples,
            "margin": 2,
            "source_objects": [source_obj.name],
            "prefix": f"{cage_obj.name}_pbr" if transfer_maps else cage_obj.name,
        }
        if pack:
            kwargs["pack"] = pack
        baked_pbr = bake_pbr(cage_obj.name, output_dir, **kwargs)
        pbr_written = baked_pbr.get("maps") if isinstance(baked_pbr, dict) else None
        if not isinstance(pbr_written, dict):
            raise RuntimeError(f"PBR map bake failed: {baked_pbr}")
        for name, info in pbr_written.items():
            if name not in written:
                written[name] = info
        packed_info = baked_pbr.get("packed") or baked_pbr.get("orm")
    material = _wire_material(cage_obj, written)

    exports = {}
    if export:
        glb = os.path.join(output_dir, f"{cage_obj.name}.glb")
        usdz = os.path.join(output_dir, f"{cage_obj.name}.usdz")
        blinder.ops.export_scene.gltf(
            filepath=glb,
            export_format="GLB",
            use_selection=False,
            export_materials="EXPORT",
            export_normals=True,
        )
        blinder.ops.wm.usd_export(
            filepath=usdz,
            export_materials=True,
            export_uvmaps=True,
            export_normals=True,
        )
        exports = {"glb": glb, "usdz": usdz}

    sheet = None
    if contact_sheet:
        from ..render import contact_sheet as render_sheet

        sheet_path = os.path.join(output_dir, f"{cage_obj.name}_qa.png")
        sheet = render_sheet(
            items=[cage_obj.name],
            views=[
                {"preset": "front"},
                {"preset": "side"},
                {"preset": "three_quarter"},
                {"azimuth_deg": 180.0, "elevation_deg": 15.0},
            ],
            layout={"columns": 2, "cell_px": [128, 128]},
            output={"path": sheet_path},
            samples=2,
        )
        if sheet.get("ok") is False:
            raise RuntimeError(f"contact sheet failed: {sheet}")
        sheet = {"path": sheet_path, "ok": True}

    return {
        "ok": True,
        "cage": cage_obj.name,
        "source": source_obj.name,
        "normals_flipped": flipped,
        "faces": faces_before,
        "quads": quads_before,
        "quads_after": sum(1 for poly in cage_obj.data.polygons if len(poly.vertices) == 4),
        "seam_vertices": len(seam_verts),
        "uv_created": uv_created,
        "distance": distance,
        "maps": written,
        "pack": pack,
        "packed": packed_info,
        "material": material,
        "exports": exports,
        "contact_sheet": sheet,
    }


def _mesh(name: str, label: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError(f"{label} must be a nonempty string")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"{label} mesh {name!r} was not found")
    return obj


def _repair_normals(obj) -> int:
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        before = [face.normal.copy() for face in bm.faces]
        if bm.faces:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        volume = bm.calc_volume(signed=True)
        if volume < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        flipped = 0
        for face, old in zip(bm.faces, before):
            if face.normal.dot(old) < 0.0:
                flipped += 1
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return flipped


def _seam_vertices(obj) -> set[int]:
    mesh = obj.data
    seams = set()
    for edge in mesh.edges:
        if edge.use_seam:
            seams.update(edge.vertices)
    uv = mesh.uv_layers.active
    if uv is None:
        return seams
    # A vertex is a seam vertex when its loop UVs disagree.
    seen: dict[int, tuple[float, float]] = {}
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            vert = mesh.loops[loop_index].vertex_index
            coord = (round(float(uv.data[loop_index].uv[0]), 5), round(float(uv.data[loop_index].uv[1]), 5))
            previous = seen.get(vert)
            if previous is None:
                seen[vert] = coord
            elif previous != coord:
                seams.add(vert)
    return seams


def _shrinkwrap(cage, source) -> None:
    import blinder
    from mathutils.bvhtree import BVHTree

    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(source, depsgraph)
    inverse = cage.matrix_world.inverted()
    mesh = cage.data
    for vertex in mesh.vertices:
        world = cage.matrix_world @ vertex.co
        hit = tree.find_nearest(world)
        if hit[0] is None:
            continue
        vertex.co = inverse @ hit[0]
    mesh.update()


def _distance_report(cage, source) -> dict:
    import blinder
    from mathutils.bvhtree import BVHTree

    blinder.context.view_layer.update()
    depsgraph = blinder.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(source, depsgraph)
    distances = []
    for vertex in cage.data.vertices:
        world = cage.matrix_world @ vertex.co
        hit = tree.find_nearest(world)
        if hit[0] is None:
            continue
        distances.append(float((hit[0] - world).length))
    if not distances:
        raise RuntimeError("shrinkwrap found no source hits")
    values = np.asarray(distances, dtype=np.float64)
    points = np.array([(source.matrix_world @ vertex.co)[:] for vertex in source.data.vertices], dtype=np.float64)
    diagonal = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
    if diagonal <= 0.0:
        raise RuntimeError("source bounding box is degenerate")
    maximum = float(values.max())
    return {
        "mean_m": float(values.mean()),
        "p95_m": float(np.quantile(values, 0.95)),
        "max_m": maximum,
        "hausdorff_m": maximum,
        "bbox_diagonal_m": diagonal,
        "mean_of_diagonal": float(values.mean()) / diagonal,
        "p95_of_diagonal": float(np.quantile(values, 0.95)) / diagonal,
        "hausdorff_of_diagonal": maximum / diagonal,
    }


def _wire_material(obj, maps: dict) -> str:
    import blinder

    name = f"{obj.name}_Hero"
    material = blinder.data.materials.get(name) or blinder.data.materials.new(name)
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    normal_path = _map_path(maps, "normal")
    if normal_path and os.path.isfile(normal_path):
        image = blinder.data.images.load(normal_path, check_existing=True)
        image.colorspace_settings.name = "Non-Color"
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        normal = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(tex.outputs["Color"], normal.inputs["Color"])
        tree.links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
    base_color_tex = None
    base_color_path = _map_path(maps, "base_color")
    if base_color_path and os.path.isfile(base_color_path):
        image = blinder.data.images.load(base_color_path, check_existing=True)
        image.colorspace_settings.name = "sRGB"
        base_color_tex = tree.nodes.new("ShaderNodeTexImage")
        base_color_tex.image = image
        tree.links.new(base_color_tex.outputs["Color"], bsdf.inputs["Base Color"])
    ao_path = _map_path(maps, "ao")
    if ao_path and os.path.isfile(ao_path):
        image = blinder.data.images.load(ao_path, check_existing=True)
        image.colorspace_settings.name = "Non-Color"
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MULTIPLY"
        mix.inputs["Fac"].default_value = 1.0
        if base_color_tex is not None:
            tree.links.new(base_color_tex.outputs["Color"], mix.inputs["Color1"])
        else:
            mix.inputs["Color1"].default_value = (0.72, 0.72, 0.74, 1.0)
        tree.links.new(tex.outputs["Color"], mix.inputs["Color2"])
        tree.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
    if obj.data.materials:
        obj.data.materials[0] = material
    else:
        obj.data.materials.append(material)
    return material.name


def _map_path(maps: dict, name: str) -> str:
    info = maps.get(name)
    if isinstance(info, dict):
        return str(info.get("filepath") or info.get("path") or "")
    if isinstance(info, str):
        return info
    return ""

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Short surface grooms as curve objects, and mesh hair cards for glTF.

USD already writes ``OB_CURVES`` as ``UsdGeomBasisCurves``. glTF has no curve
primitive, so the card mesh is the exchange surface and the export report says
the groom curves were omitted. Hair geometry nodes stay rejected: cards are
built from the curve points here.
"""

from __future__ import annotations

import os
from typing import Any

import blinder
from mathutils import Vector

from . import api


def groom_on_surface(
    name: str,
    *,
    count: int = 24,
    length: float = 0.08,
    seed: int = 0,
    points: int = 4,
    groom_name: str | None = None,
) -> dict[str, Any]:
    """Scatter a short poly-curve groom on one mesh.

    ``count`` strands, each with ``points`` control points, grow along the
    sampled face normal for ``length`` (object-local units). The same ``seed``
    repeats the roots. The curves object is parented to the surface and its
    local space matches the surface, so USD exports the strands as BasisCurves.
    """
    surface = api.get_object(name)
    if surface.type != "MESH" or surface.data is None:
        raise ValueError(f"{name!r} is not a mesh")
    count_i = _positive_int(count, "count", maximum=4096)
    points_i = _positive_int(points, "points", minimum=2, maximum=32)
    if isinstance(length, bool) or not isinstance(length, (int, float)) or float(length) <= 0:
        raise ValueError("'length' must be a number > 0")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("'seed' must be an integer >= 0")
    length_f = float(length)

    mesh = surface.data
    mesh.calc_loop_triangles()
    if len(mesh.polygons) == 0:
        raise ValueError(f"{surface.name!r} has no faces to grow hair on")

    import random

    rng = random.Random(seed)
    roots = [_sample_polygon(mesh, rng) for _ in range(count_i)]
    curves_id = blinder.data.hair_curves.new(groom_name or f"{surface.name}_groom")
    curves_id.add_curves([points_i] * count_i)
    curves_id.set_types(type="POLY")
    flat: list[float] = []
    for root, normal in roots:
        direction = _strand_direction(normal, rng)
        for step in range(points_i):
            t = step / (points_i - 1)
            pos = root + direction * (length_f * t)
            flat.extend((float(pos.x), float(pos.y), float(pos.z)))
    curves_id.points.foreach_set("position", flat)
    radius = max(length_f * 0.02, 1e-4)
    curves_id.points.foreach_set("radius", [radius] * (count_i * points_i))

    groom = blinder.data.objects.new(curves_id.name, curves_id)
    _link_matching_surface(groom, surface)
    return {
        "surface": surface.name,
        "groom": groom.name,
        "curves": count_i,
        "points_per_curve": points_i,
        "length": length_f,
        "seed": seed,
        "curve_type": "POLY",
    }


def hair_cards(
    name: str,
    *,
    width: float = 0.004,
    atlas_path: str,
    card_name: str | None = None,
) -> dict[str, Any]:
    """Build one ribbon mesh per groom curve and a shared strand atlas.

    The ribbons use the curve points as the centerline. glTF exports this mesh
    and the atlas; it does not export the curves.
    """
    groom = api.get_object(name)
    if groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"{name!r} is not a hair curves object")
    if isinstance(width, bool) or not isinstance(width, (int, float)) or float(width) <= 0:
        raise ValueError("'width' must be a number > 0")
    if not isinstance(atlas_path, str) or not atlas_path.strip():
        raise ValueError("'atlas_path' must be a non-empty file path")
    width_f = float(width)
    curves_id = groom.data
    if len(curves_id.curves) == 0:
        raise ValueError(f"{groom.name!r} has no curves")

    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    loop_uvs: list[tuple[float, float]] = []
    for curve in curves_id.curves:
        pts = [Vector(point.position) for point in curve.points]
        if len(pts) < 2:
            continue
        base = len(vertices)
        steps = len(pts) - 1
        for index, point in enumerate(pts):
            side = _ribbon_side(pts, index)
            half = side * (width_f * 0.5)
            vertices.append(tuple(point - half))
            vertices.append(tuple(point + half))
        for step in range(steps):
            a = base + step * 2
            b = a + 1
            c = base + (step + 1) * 2 + 1
            d = base + (step + 1) * 2
            faces.append((a, b, c, d))
            u0 = step / steps
            u1 = (step + 1) / steps
            loop_uvs.extend(((u0, 0.0), (u0, 1.0), (u1, 1.0), (u1, 0.0)))
    if not faces:
        raise ValueError(f"{groom.name!r} has no curves long enough for cards")

    card = api.create_mesh(card_name or f"{groom.name}_cards", vertices, faces)
    mesh = card.data
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for index, uv in enumerate(loop_uvs):
        uv_layer.data[index].uv = uv
    atlas = _write_strand_atlas(os.path.abspath(atlas_path))
    material = _strand_material(f"{card.name}_mat", atlas)
    mesh.materials.append(material)
    _link_matching_surface(card, groom)
    return {
        "groom": groom.name,
        "cards": card.name,
        "ribbons": len(curves_id.curves),
        "faces": len(faces),
        "atlas": atlas,
        "width": width_f,
    }


def _positive_int(value: object, label: str, *, minimum: int = 1, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"'{label}' must be an integer from {minimum} to {maximum}")
    return value


def _sample_polygon(mesh: blinder.types.Mesh, rng: Any) -> tuple[Vector, Vector]:
    polygons = list(mesh.polygons)
    total = 0.0
    cumulative: list[float] = []
    for poly in polygons:
        total += max(float(poly.area), 0.0)
        cumulative.append(total)
    if total <= 0.0:
        poly = polygons[rng.randrange(len(polygons))]
    else:
        pick = rng.random() * total
        poly = polygons[-1]
        for candidate, end in zip(polygons, cumulative):
            if pick <= end:
                poly = candidate
                break
    coords = [Vector(mesh.vertices[index].co) for index in poly.vertices]
    if len(coords) < 3:
        return coords[0], Vector(poly.normal).normalized()
    hinge = rng.randrange(1, len(coords) - 1)
    a, b, c = coords[0], coords[hinge], coords[hinge + 1]
    u = rng.random()
    v = rng.random()
    if u + v > 1.0:
        u = 1.0 - u
        v = 1.0 - v
    point = a * (1.0 - u - v) + b * u + c * v
    normal = Vector(poly.normal)
    if normal.length <= 1e-8:
        normal = Vector((0.0, 0.0, 1.0))
    return point, normal.normalized()


def _strand_direction(normal: Vector, rng: Any) -> Vector:
    jitter = Vector((rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)))
    tangent = jitter - normal * jitter.dot(normal)
    if tangent.length <= 1e-8:
        return normal
    return (normal + tangent.normalized() * 0.2).normalized()


def _ribbon_side(points: list[Vector], index: int) -> Vector:
    if index + 1 < len(points):
        tangent = points[index + 1] - points[index]
    else:
        tangent = points[index] - points[index - 1]
    if tangent.length <= 1e-8:
        tangent = Vector((0.0, 0.0, 1.0))
    tangent.normalize()
    up = Vector((0.0, 0.0, 1.0))
    if abs(tangent.dot(up)) > 0.9:
        up = Vector((1.0, 0.0, 0.0))
    side = tangent.cross(up)
    if side.length <= 1e-8:
        side = Vector((1.0, 0.0, 0.0))
    return side.normalized()


def _link_matching_surface(obj: blinder.types.Object, source: blinder.types.Object) -> None:
    collections = list(source.users_collection) or [blinder.context.scene.collection]
    for collection in collections:
        if obj.name not in collection.objects:
            collection.objects.link(obj)
    # Local coordinates stay in the source object's space: the surface for a
    # groom, and the groom for its cards.
    world = source.matrix_world.copy()
    obj.matrix_world = world
    obj.parent = source
    obj.matrix_world = world


def _write_strand_atlas(path: str) -> str:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    width, height = 16, 64
    pixels: list[float] = []
    for y in range(height):
        for x in range(width):
            band = abs(x - (width - 1) / 2.0) / (width / 2.0)
            shade = max(0.15, 1.0 - band)
            pixels.extend((0.72 * shade, 0.48 * shade, 0.28 * shade, 1.0))
    image = blinder.data.images.new("HairAtlas", width, height, alpha=True, float_buffer=False)
    image.pixels.foreach_set(pixels)
    image.filepath_raw = path
    image.file_format = "PNG"
    image.save()
    return path


def _strand_material(name: str, atlas_path: str) -> blinder.types.Material:
    image = blinder.data.images.load(atlas_path, check_existing=True)
    image.colorspace_settings.name = "sRGB"
    mat = blinder.data.materials.new(name=name)
    mat.use_nodes = True
    tree = mat.node_tree
    if tree is None:
        raise RuntimeError(f"Material {name!r} has no node tree")
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.interpolation = "Linear"
    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return mat

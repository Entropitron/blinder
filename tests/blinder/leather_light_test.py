#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Curved pebbled-leather transfer and grazing highlights.

The host process does not import numpy. Cycles, mesh measurements and PNG
reloads run inside the Blinder binary. Shading (normal map, displacement
muted, method BUMP) and true displacement (method DISPLACEMENT, Scale and
space left as authored) are separate passes. One face render disconnects the
BSDF Normal socket on that same fresh material and compares it with the
mapped-normal render. The leather material keeps
``pbr.height_scale``. A control material is the same maps with only that key
omitted, so the Displacement node stays at its default. Scale,
space, and midlevel in the report are those socket readings. This test does
not change the surface API or material authoring.

Usage:
    python3 tests/blinder/leather_light_test.py /path/to/blinder [--proof DIR]
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def probe(out):
    import math
    import blinder
    from blinder import api, surfaces, textures
    from mathutils import Vector
    import numpy as np

    span_mm = 40.0
    resolution = 65
    def swatch(name, wear):
        return surfaces.generate_surface(os.path.join(out, name), preset="pebbled_leather",
                                         resolution=resolution, seed=4, depth=8, span_mm=span_mm, wear=wear)

    spec = swatch("fresh", 0.0)
    worn = swatch("worn", 1.0)
    scene = blinder.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 8
    scene.cycles.seed = 0
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    if hasattr(scene.cycles, "use_adaptive_sampling"):
        scene.cycles.use_adaptive_sampling = False
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 96
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.world = None

    span_m = span_mm / 1000.0
    radius = span_m / (2.0 * math.pi)
    length = span_m
    segments, rows = 48, 16
    verts, uvs = [], []
    for j in range(rows + 1):
        v = j / rows
        z = (v - 0.5) * length
        for i in range(segments + 1):
            u = i / segments
            ang = u * 2.0 * math.pi
            verts.append((radius * math.sin(ang), radius * math.cos(ang), z))
            uvs.append((u, v))
    faces = []
    for j in range(rows):
        for i in range(segments):
            a = j * (segments + 1) + i
            faces.append((a, a + 1, a + segments + 2, a + segments + 1))
    obj = api.create_mesh("Hide", verts, faces)
    mesh = obj.data
    mesh.shade_smooth()
    layer = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        for li, vi in zip(poly.loop_indices, poly.vertices):
            layer.data[li].uv = uvs[vi]

    def radial_dot():
        dots = []
        for poly in mesh.polygons:
            radial = Vector((poly.center.x, poly.center.y, 0.0))
            dots.append(poly.normal.dot(radial.normalized()))
        return float(sum(dots) / len(dots))

    api.recalc_normals(obj, inside=False)
    outward = radial_dot()
    api.recalc_normals(obj, inside=True)
    inward = radial_dot()
    api.recalc_normals(obj, inside=False)

    def set_radial_normals(sign):
        normals = []
        for poly in mesh.polygons:
            for vi in poly.vertices:
                co = mesh.vertices[vi].co
                normals.append(Vector((co.x, co.y, 0.0)).normalized() * sign)
        mesh.normals_split_custom_set(normals)

    set_radial_normals(1.0)
    mid = rows // 2 * (segments + 1)
    arc = 0.0
    for i in range(segments):
        arc += (Vector(mesh.vertices[mid + i].co) - Vector(mesh.vertices[mid + i + 1].co)).length
    seam_gap = float((Vector(mesh.vertices[mid].co) - Vector(mesh.vertices[mid + segments].co)).length)

    def read_node(material):
        disp = next(node for node in material.node_tree.nodes if node.type == "DISPLACEMENT")
        scale = float(disp.inputs["Scale"].default_value)
        return {
            "space": disp.space,
            "scale": scale,
            "midlevel": float(disp.inputs["Midlevel"].default_value),
            "method": material.displacement_method,
            "max_vertex_displacement": float(material.max_vertex_displacement),
        }

    def prepare(material, mode):
        api.assign_material(obj, material)
        disp = next(node for node in material.node_tree.nodes if node.type == "DISPLACEMENT")
        normal_map = next(node for node in material.node_tree.nodes if node.type == "NORMAL_MAP")
        disp.mute = mode != "displace"
        normal_map.mute = mode != "shade"
        material.displacement_method = "DISPLACEMENT" if mode == "displace" else "BUMP"

    fresh = api.create_pbr_material("Leather", **spec["pbr"])
    physical = read_node(fresh)
    stock_kw = dict(spec["pbr"])
    omitted_height_scale = stock_kw.pop("height_scale")
    stock_mat = api.create_pbr_material("LeatherStock", **stock_kw)
    stock = read_node(stock_mat)
    prepare(fresh, "shade")
    height = textures._read_png(spec["files"]["height"])[..., 0]
    normal = textures._read_png(spec["files"]["normal"])
    height_mm = (height - 0.5) * spec["options"]["relief_mm"]

    cam = blinder.data.objects.new("Cam", blinder.data.cameras.new("Cam"))
    scene.collection.objects.link(cam)
    cam.location = (0.0, 0.25, 0.0)
    api.look_at(cam, (0.0, 0.0, 0.0), track_axis="-Z", up_axis="Z")
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = length * 1.15
    cam.data.clip_start = 0.001
    cam.data.clip_end = 10.0
    scene.camera = cam
    sun = blinder.data.objects.new("Sun", blinder.data.lights.new("Sun", "SUN"))
    scene.collection.objects.link(sun)
    sun.data.energy = 4.0
    sun.data.angle = 0.0

    def aim(degrees):
        travel = Vector((-math.sin(math.radians(degrees)), -math.cos(math.radians(degrees)), 0.0))
        sun.rotation_euler = (-travel).to_track_quat("Z", "Y").to_euler()

    def measure(path):
        luma, mask = linear_luma(path)
        cols = np.flatnonzero(mask.any(axis=0))
        lo, hi = int(cols[0]), int(cols[-1])
        span = max(hi - lo, 1)
        center = (lo + hi) // 2
        def stat(sel):
            vals = luma[sel & mask]
            return {"n": int(vals.size), "mean": float(vals.mean()), "p95": float(np.quantile(vals, 0.95))}
        crown = np.zeros_like(mask)
        limb = np.zeros_like(mask)
        crown[:, lo + int(span * 0.4):lo + int(span * 0.6)] = True
        limb[:, lo:lo + max(int(span * 0.18), 1)] = True
        limb[:, lo + int(span * 0.82):hi + 1] = True
        seam = np.zeros_like(mask)
        seam[:, center - 1:center + 2] = True
        return {
            "width": int(hi - lo + 1), "opaque": int(mask.sum()),
            "crown": stat(crown), "limb": stat(limb), "all": stat(mask), "seam": stat(seam),
        }

    def set_normal_connected(material, connected):
        nt = material.node_tree
        bsdf = next(node for node in nt.nodes if node.type == "BSDF_PRINCIPLED")
        normal_map = next(node for node in nt.nodes if node.type == "NORMAL_MAP")
        for link in list(nt.links):
            if link.to_node == bsdf and link.to_socket.name == "Normal":
                nt.links.remove(link)
        if connected:
            nt.links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
        return any(link.to_node == bsdf and link.to_socket.name == "Normal" for link in nt.links)

    def linear_luma(path):
        image = blinder.data.images.load(path, check_existing=False)
        w, h = int(image.size[0]), int(image.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        image.pixels.foreach_get(buf)
        blinder.data.images.remove(image)
        pix = buf.reshape(h, w, 4)[::-1]
        luma = pix[..., :3] @ np.array([0.2126, 0.7152, 0.0722])
        alpha = pix[..., 3]
        assert alpha.min() == 0 and alpha.max() == 1
        mask = alpha > 0.5
        return luma, mask

    def masked_diff(path_a, path_b):
        luma_a, mask_a = linear_luma(path_a)
        luma_b, mask_b = linear_luma(path_b)
        both = mask_a & mask_b
        delta = np.abs(luma_a[both] - luma_b[both])
        return {
            "n": int(both.sum()),
            "mae": float(delta.mean()),
            "p95": float(np.quantile(delta, 0.95)),
            "max": float(delta.max()),
        }

    def render(tag, degrees):
        aim(degrees)
        path = os.path.join(out, tag + ".png")
        scene.render.filepath = path
        blinder.ops.render.render(write_still=True)
        return measure(path)

    renders = {}
    for name, degrees in (("face", 0), ("oblique", 55), ("graze", 80)):
        renders[name] = render("shade-" + name, degrees)
    renders["face_repeat"] = render("shade-face-repeat", 0)
    unmapped_linked = set_normal_connected(fresh, False)
    renders["face_unmapped"] = render("shade-face-unmapped", 0)
    renders["graze_unmapped"] = render("shade-graze-unmapped", 80)
    restored_linked = set_normal_connected(fresh, True)
    repeat_diff = masked_diff(os.path.join(out, "shade-face.png"), os.path.join(out, "shade-face-repeat.png"))
    face_diff = masked_diff(os.path.join(out, "shade-face.png"), os.path.join(out, "shade-face-unmapped.png"))
    graze_diff = masked_diff(os.path.join(out, "shade-graze.png"), os.path.join(out, "shade-graze-unmapped.png"))
    worn_mat = api.create_pbr_material("LeatherWorn", **worn["pbr"])
    prepare(worn_mat, "shade")
    renders["graze_worn"] = render("shade-graze-worn", 80)
    prepare(fresh, "shade")
    set_radial_normals(-1.0)
    renders["face_flipped"] = render("shade-face-flipped", 0)
    set_radial_normals(1.0)
    prepare(fresh, "displace")
    renders["displace_physical"] = render("displace-physical", 0)
    prepare(stock_mat, "displace")
    renders["displace_stock"] = render("displace-stock", 0)
    relief = float(spec["options"]["relief_mm"])
    peak = float(height_mm.max())

    def predicted_mm(scale):
        return peak / relief * scale * 1000.0

    return {
        "options": spec["options"],
        "height_scale": spec["pbr"]["height_scale"],
        "omitted_height_scale": omitted_height_scale,
        "roughness": {"fresh": spec["stats"]["roughness_mean"], "worn": worn["stats"]["roughness_mean"]},
        "height_mm": {"min": float(height_mm.min()), "max": peak},
        "tile_edges_match": bool(np.allclose(normal[0], normal[-1]) and np.allclose(normal[:, 0], normal[:, -1])),
        "displacement": {"physical": physical, "stock": stock},
        "predicted_mm": {"physical": predicted_mm(physical["scale"]), "stock": predicted_mm(stock["scale"])},
        "arc_m": arc, "span_m": span_m, "seam_gap_m": seam_gap,
        "seam_uv": [list(uvs[mid]), list(uvs[mid + segments])],
        "normal_dot": {"outward": outward, "inward": inward},
        "normal_socket": {
            "unmapped_linked": unmapped_linked,
            "restored_linked": restored_linked,
            "repeat": repeat_diff,
            "face": face_diff,
            "graze": graze_diff,
        },
        "renders": renders,
    }

def check(report):
    options = report["options"]
    assert options["span_mm"] == 40 and options["relief_mm"] == 1
    assert options["normal_strength"] == (65 - 1) * options["relief_mm"] / (2 * options["span_mm"])
    assert abs(report["arc_m"] - report["span_m"]) / report["span_m"] < 0.01
    assert report["seam_gap_m"] < 1e-6
    assert report["seam_uv"] == [[0.0, 0.5], [1.0, 0.5]]
    assert report["tile_edges_match"]
    assert report["normal_dot"]["outward"] > 0.99, report["normal_dot"]
    assert report["normal_dot"]["inward"] < -0.99, report["normal_dot"]
    assert 0.05 < report["height_mm"]["max"] < 1.0
    physical = report["displacement"]["physical"]
    stock = report["displacement"]["stock"]
    assert abs(report["height_scale"] - 0.001) < 1e-12
    assert report["omitted_height_scale"] == report["height_scale"]
    assert physical["space"] == "WORLD" and physical["method"] == "BUMP"
    assert abs(physical["scale"] - report["height_scale"]) < 1e-6
    assert abs(physical["midlevel"] - 0.5) < 1e-6
    assert stock["space"] == "OBJECT" and stock["method"] == "BUMP"
    assert abs(stock["scale"] - 0.01) < 1e-6
    assert abs(stock["midlevel"] - 0.5) < 1e-6
    renders = report["renders"]
    face, oblique, graze = renders["face"], renders["oblique"], renders["graze"]
    assert face["width"] == oblique["width"] == graze["width"]
    assert face["crown"]["mean"] > oblique["crown"]["mean"] + 0.10
    assert oblique["crown"]["mean"] > graze["crown"]["mean"] + 0.10
    assert face["crown"]["mean"] > face["limb"]["mean"] + 0.10
    assert face["limb"]["p95"] < face["crown"]["mean"]
    assert graze["limb"]["p95"] > graze["crown"]["mean"] + 0.25
    assert abs(face["seam"]["mean"] - face["crown"]["mean"]) < 0.04
    assert abs(face["crown"]["mean"] - renders["face_repeat"]["crown"]["mean"]) < 0.015
    assert renders["face_flipped"]["all"]["mean"] < 0.02
    assert face["all"]["mean"] > 0.20
    socket = report["normal_socket"]
    assert socket["unmapped_linked"] is False and socket["restored_linked"] is True
    assert renders["face_unmapped"]["width"] == face["width"]
    assert renders["graze_unmapped"]["width"] == graze["width"]
    assert socket["repeat"]["mae"] < 0.005, socket
    assert socket["face"]["mae"] > 0.006 and socket["face"]["p95"] > 0.015, socket
    assert socket["graze"]["mae"] > 0.008 and socket["graze"]["p95"] > 0.03 and socket["graze"]["max"] > 0.08, socket
    assert report["roughness"]["fresh"] > report["roughness"]["worn"] + 0.03
    assert renders["graze_worn"]["width"] == graze["width"]
    assert renders["graze_worn"]["limb"]["p95"] > 0.20
    shade_width = face["width"]

    assert abs(renders["displace_physical"]["width"] - shade_width) <= 3
    assert renders["displace_stock"]["width"] - shade_width >= 6
    print("Crown luminance:", [r["crown"]["mean"] for r in (face, oblique, graze)])
    print("Normal-map differences:", socket)
    print("Widths (shade, physical, stock):", shade_width, renders["displace_physical"]["width"],
          renders["displace_stock"]["width"])


def main():
    if "--" in sys.argv:
        out = Path(sys.argv[sys.argv.index("--") + 1])
        (out / "report.json").write_text(json.dumps(probe(out), allow_nan=False))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    parser.add_argument("--proof", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        if args.proof:
            out = args.proof.resolve()
            out.mkdir(parents=True)
        subprocess.run([args.blinder, "--python-exit-code", "1", "--python", __file__, "--", out],
                       check=True, timeout=180)
        check(json.loads((out / "report.json").read_text()))


if __name__ == "__main__":
    main()

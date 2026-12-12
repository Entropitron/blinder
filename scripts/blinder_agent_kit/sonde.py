#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sonde: a dimensioned, portable workshop oscilloscope. All lengths in mm.

python3 sonde.py > sonde.blinder.json
python3 sonde.py --fit triangulation.json --mobile > sonde_low.blinder.json

The fitting jig locates the eight chassis fasteners in a level, axis-aligned
coordinate frame. Only the shell dimensions are fitted. Details inside the
mounting pattern are procedural design choices, not measured observations.
"""

import argparse
import json
from math import cos, dist, pi, sin, tau
from statistics import mean

from drafting_lamp import Part


def panel_uvs(mesh, count):
    """Unroll the extruded housing in physical units, seam on the underside."""
    verts = mesh["verts"]
    # First ring, cap center, then the three remaining loops.
    ring = verts[count+1:2*count+1]
    arc = [0.]
    for a, b in zip(ring, ring[1:] + ring[:1]):
        arc.append(arc[-1] + dist(a, b))
    repeats = round(arc[-1] / .15)
    seam = 3*count//4
    uvs = []
    for face, slot in zip(mesh["faces"], mesh["face_materials"]):
        if slot == 0 and len(face) == 4:
            indices = [(v if v < count else v-1) % count for v in face]
            for i, v in zip(indices, face):
                # At the seam, one edge ends at a full repeat and
                # the adjacent face starts again at zero.
                u = ((arc[i] - arc[seam])/arc[-1]) % 1
                if i == seam and indices[0] != seam:
                    u = 1
                uvs.append([u*repeats, verts[v][2]/.15])
        else:
            uvs.extend([[verts[v][0]/.15, verts[v][1]/.15] for v in face])
    mesh["uvs"] = uvs


def dimensions(report):
    """Fastener centers: 14 mm inset, head faces 4 mm beyond each end."""
    scale = report["scale"]
    if not scale:
        raise ValueError("A measured baseline is required")
    points = report["points"]

    def span(axis, positive, negative):
        def center(tag):
            return mean(points[f"{face}.{side}.{level}"]["xyz"][axis]
                        for face in ("front", "rear") for side in ("left", "right") for level in ("low", "high")
                        if tag in (face, side, level))

        return (center(positive) - center(negative)) * scale["meters_per_unit"] * 1000

    return span(0, "right", "left") + 28, span(1, "rear", "front") - 8, span(2, "high", "low") + 28


def recipe(width=370, depth=230, height=218, *, mobile=False, finish=None):
    if not (340 <= width <= 450 and 160 <= depth <= 350 and 200 <= height <= 280):
        raise ValueError("Outside Sonde's supported chassis range (340–450 x 160–350 x 200–280 mm)")
    # Work in panel coordinates: X right, Y up, Z towards the operator.
    body, controls, display, hardware = (Part(name, 0) for name in ("Housing", "Controls", "Display", "Hardware"))
    mid, front = 14 + height/2, depth/2
    steps, sides = (3, 16) if mobile else (7, 40)
    profile_steps = 7  # Retain silhouette-critical arcs on both tiers.

    def box(part, material, center, size, radius, bevel=0):
        outer = part is body or (part is hardware and radius >= 10)
        part.rounded(material, center, size, radius, bevel, steps=profile_steps if outer else steps)

    def line(part, material, x, y, z, dx, dy, thickness):
        # Front-facing printed strokes; no invisible backs or end caps.
        length = (dx*dx + dy*dy)**.5
        a, b = -dy*thickness/(2*length), dx*thickness/(2*length)
        mesh = part.mesh
        start = len(mesh["verts"])
        mesh["verts"].extend([[u/1000, v/1000, z/1000] for u, v in
                              ((x-a, y-b), (x+dx-a, y+dy-b), (x+dx+a, y+dy+b), (x+a, y+b))])
        mesh["faces"].append(list(range(start, start+4)))
        if material not in mesh["material_slots"]:
            mesh["material_slots"].append(material)
        mesh["face_materials"].append(mesh["material_slots"].index(material))

    box(body, "Paint", (0, mid, 0), (width, height, depth-8), 24, 6)
    for sign in (-1, 1):
        box(body, "Nickel", (0, mid, sign*(front-4)), (width+1, height+1, 6), 24, 1.5)
        box(body, "Ivory" if sign > 0 else "Ink", (0, mid, sign*(front-1)), (width-9, height-9, 2), 20, .6)
    panel_uvs(body.mesh, 4*(profile_steps+1))
    # Handle, mounts and isolated rubber feet.
    for sign in (-1, 1):
        for end in (-1, 1):
            hardware.turned("Ink", [(0, 13), (2, 15), (15, 15)], x=sign*(width/2-38),
                            z=end*(front-36), axle=True, sides=sides)
        box(hardware, "Nickel", (sign*88, height+25, 0), (16, 28, 24), 5, 2)
    box(hardware, "Ink", (0, height+41, 0), (198, 23, 26), 10, 3)
    for i in range(-6, 7):
        hardware.rounded("Ink", (width/2, mid+26, i*10), (1.5, 72, 5), .7, steps=1 if mobile else 3)

    # Fasteners are separate from the artwork so a calibration render can
    # isolate their heads without needing the model's measured dimensions.
    screws = Part("Fasteners", 0)
    for end in (-1, 1):
        for x in (14-width/2, width/2-14):
            for y in (28, height):
                z = end*front
                profile = [(0, 5), (2, 5), (4, 4)] if not mobile else [(0, 5), (4, 4)]
                if end < 0:
                    profile = [(-a, b) for a, b in reversed(profile)]
                screws.turned("Nickel", profile, x, y, z, sides=sides)
                if end > 0:
                    line(hardware, "Ink", x-2, y-1, z+4.1, 4, 2, 1.2)

    sx, sy = -width/2+119, mid+7
    display.mesh["sharp_angle_deg"] = 32
    box(display, "Ink", (sx, sy, front+5), (179, 148, 14), 23, 4)
    box(display, "Nickel", (sx, sy, front+12), (160, 129, 4), 19, 1.5)
    box(display, "Phosphor", (sx, sy, front+14), (155, 124, 4), 17, 1)
    for i in range(-4, 5):
        line(display, "Grid", sx+i*15, sy-54, front+16.2, 0, 108, .55)
    for i in range(-3, 4):
        line(display, "Grid", sx-69, sy+i*15, front+16.2, 138, 0, .55)
    samples = 64 if mobile else 180
    for i in range(samples+1):
        t = i/samples
        x, y = sx-69+138*t, sy+30*sin(2*tau*t)+5*sin(5*tau*t)
        if i:
            line(display, "Trace", last_x, last_y, front+16.4, x-last_x, y-last_y, 1.7)
        last_x, last_y = x, y
    box(display, "Glass", (sx, sy, front+17.5), (154, 123, 1.6), 17, .6)

    # Dual range selectors with indexed legends and ribbed grips.
    for row, y in enumerate((mid+48, mid-24)):
        x = width/2-66
        controls.turned("Nickel", [(0, 23), (4, 23), (5, 21)], x, y, front, sides=sides)
        controls.turned("Ink", [(5, 19), (22, 19), (24, 17)], x, y, front, sides=sides)
        controls.turned("Signal", [(24, 11), (25, 11)], x, y, front, sides=sides)
        for j in range(21):
            a = pi * (j/14 - .25)
            n = 6 if j % 5 == 0 else 3
            line(controls, "Ink", x+26*cos(a), y+26*sin(a), front+.2, n*cos(a), n*sin(a), 1.3)
        a = 1.1 + row*1.5
        line(controls, "Ivory", x, y, front+25.1, 16*cos(a), 16*sin(a), 2)
        if not mobile:
            for j in range(24):
                a = tau*j/24
                controls.turned("Ink", [(6, 1.1), (21, 1.1)], x+19*cos(a), y+19*sin(a), front, sides=6)
    for i in range(3):
        x, y = width/2-45-i*29, mid-70
        controls.turned("Nickel", [(0, 11), (10, 11), (11, 9)], x, y, front, sides=sides)
        controls.turned("Signal" if i == 1 else "Ink", [(11, 7), (12, 7)], x, y, front, sides=sides)
        controls.turned("Ink", [(12, 4), (13, 4)], x, y, front, sides=sides)
    for i in range(5):
        line(controls, "Signal", sx-72+i*5, 42, front+.2, 5, 7, 2.5)
    line(controls, "Ink", sx-38, 45, front+.2, 106, 0, 2)

    def material(rgb, **settings):
        return {"pbr": {"base_color": [*rgb, 1], "roughness": .36, **settings}}

    materials = {
        "Paint": {"pbr": finish} if finish else material([.035, .24, .22], coat=.3),
        "Ink": material([.012, .02, .024], roughness=.48),
        "Nickel": material([.63, .65, .59], metallic=.85, roughness=.27),
        "Ivory": material([.75, .66, .48]),
        "Signal": material([.82, .096, .019]),
        "Phosphor": material([.005, .048, .044]),
        "Grid": material([.035, .21, .15]),
        "Trace": material([.005, .45, .08], emission_color=[.005, 1, .045, 1], emission_strength=1),
        "Glass": material([.88, 1, .95], transmission=1, roughness=.08, ior=1.46),
    }
    objects = []
    for part in (body, controls, display, hardware, screws):
        mesh = part.mesh
        mesh["verts"] = [[x, -z, y] for x, y, z in mesh["verts"]]
        objects.append(mesh)
    return {
        "schema_version": "1.0", "name": "Sonde", "units": "meters", "materials": materials, "objects": objects,
        "runtime": {
            "scene": {"id": "sonde", "components": {}},
            "nodes": [{"name": obj["name"], "id": "sonde." + obj["name"].lower(), "components": {}}
                      for obj in objects],
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fit", help="JSON result from blinder_triangulate_landmarks")
    parser.add_argument("--mobile", action="store_true")
    args = parser.parse_args()
    size = ()
    if args.fit:
        with open(args.fit, encoding="utf-8") as stream:
            size = dimensions(json.load(stream))
    print(json.dumps(recipe(*size, mobile=args.mobile)))

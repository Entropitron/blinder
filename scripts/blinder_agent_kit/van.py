#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pipit, a short-wheelbase parcel van for Lumen Lane. Print a Z-up Scene IR recipe."""

import json
import math

from street import Mesh, srgb

RADIUS = .30
AXLE = 1.05


def _lathe(mesh, material, center, profile, *, front=False, steps=32):
    """Revolve (axial offset, radius) pairs about +X or +Y. Closed profile, including caps."""
    x, y, z = center
    rings = []
    for offset, radius in profile:
        ring = []
        for i in range(steps if radius else 1):
            angle = math.tau * i / steps
            u, v = radius * math.cos(angle), radius * math.sin(angle)
            ring.append((x - u, y + offset, z + v) if front else (x + offset, y + u, z + v))
        rings.append(ring)
    for a, b in zip(rings, rings[1:]):
        n = len(a)
        if n == 1:
            faces = [(0, 1 + (i + 1) % steps, 1 + i) for i in range(steps)]
        elif len(b) == 1:
            faces = [(i, (i + 1) % steps, n) for i in range(steps)]
        else:
            faces = [(i, (i + 1) % steps, n + (i + 1) % steps, n + i) for i in range(steps)]
        mesh.add(material, a + b, faces)


def _wheel(side):
    wheel = Mesh()
    _lathe(wheel, "Ink", (0, 0, 0), [(-.08, 0), (-.08, .262), (-.056, RADIUS),
                                      (.056, RADIUS), (.08, .262), (.08, 0)])
    for material, start, end, radius in (("Ivory", .079, .083, .209), ("Teal", .082, .087, .165),
                                         ("Gold", .086, .097, .081)):
        _lathe(wheel, material, (0, 0, 0), [(start * side, 0), (start * side, radius),
                                           (end * side, radius - .008), (end * side, 0)][::side], steps=20)
    # A single index mark makes rotation visible, even at the quarter turns.
    wheel.box("Gold", (side * .089, 0, .114), (.008, .035, .07))
    return wheel


def _body():
    m = Mesh()

    def band(material, lower, upper):
        # Loft rounded horizontal sections: height, half width, rear, nose, corner radius.
        verts = []
        for z, w, back, nose, r in (lower, upper):
            for j, (x, y) in enumerate(((w-r, nose-r), (r-w, nose-r), (r-w, back+r), (w-r, back+r))):
                for k in range(5):
                    a = math.pi * (j/2 + k/8)
                    verts.append((x + r*math.cos(a), y + r*math.sin(a), z))
        m.add(material, verts, [(i, (i+1) % 20, (i+1) % 20 + 20, i+20) for i in range(20)])
        return verts

    levels = [
        (.64, .735, -1.66, 1.65, .14), (1.01, .735, -1.66, 1.65, .14),
        (1.05, .739, -1.664, 1.654, .14), (1.10, .735, -1.66, 1.65, .14),
        (1.72, .735, -1.66, 1.43, .14), (1.79, .750, -1.675, 1.44, .16),
        (1.87, .695, -1.62, 1.38, .18), (1.91, .605, -1.53, 1.29, .18),
    ]
    for i, material in enumerate(("Teal", "Gold", "Ivory", "Ivory", "Teal", "Ivory", "Ivory")):
        verts = band(material, levels[i], levels[i+1])
        if i == 0:
            m.add(material, verts[:20], [tuple(reversed(range(20)))])
    m.add("Ivory", verts[20:], [tuple(range(20))])
    m.box("Ink", (0, 0, .45), (1.13, 3.24, .38))
    # Leave a 5 mm radial gap to the tires at both ends.
    for y, length in ((-1.50, .29), (0, 1.42), (1.50, .29)):
        m.box("Teal", (0, y, .47), (1.47, length, .34))
    for side in (-1, 1):
        for y in (-AXLE, AXLE):
            # Split the arch into a painted surround and a recessed wheel well.
            for color, radius, width, depth in (("Ink", .33, .023, .745), ("Teal", .389, .059, .77)):
                strip = []
                for k in range(17):
                    a = math.pi * k / 16
                    for r in (radius, radius-width):
                        strip.append((side * depth, y + r*math.cos(a), RADIUS + r*math.sin(a)))
                m.add(color, strip, [(i, i+2, i+3, i+1)[::side] for i in range(0, 32, 2)])
        # Cab, sliding cargo door, rain gutter, grab handles and mirrors.
        for color, x, y, z, dy, dz in (
                ("Ink", .737, .882, 1.39, .92, .565), ("Glass", .740, .882, 1.392, .845, .486),
                ("Ink", .744, 1.115, 1.39, .026, .50), ("Ink", .737, .34, .865, .012, .425),
                ("Ink", .737, .50, .93, .156, .039), ("Ivory", .742, .50, .94, .12, .012),
                ("Ivory", .738, -.26, .402, .84, .04), ("Ink", .762, 1.28, 1.18, .11, .033),
                ("Teal", .774, 1.28, 1.26, .14, .15), ("Glass", .775, 1.205, 1.267, .10, .11)):
            m.box(color, (side*x, y, z), (.016, dy, dz))
        # Winged envelope on the cargo flank.
        m.box("Teal", (side*.738, -.64, 1.39), (.018, .63, .355))
        m.box("Gold", (side*.750, -.64, 1.39), (.01, .573, .30))
        m.add("Ivory", [(side*.757, y, z) for y, z in ((-.93, 1.54), (-.35, 1.54), (-.64, 1.34))],
              [(2, 1, 0)[::side]])
        for i in range(3):
            m.box("Teal", (side*.741, -1.085, 1.47-.08*i), (.015, .36-.085*i, .034))

    # Split windscreen follows the slope of the cab.
    for color, x, z0, z1, offset in (("Ink", .589, 1.11, 1.69, .004),
                                     ("Glass", .559, 1.14, 1.655, .009), ("Ivory", .018, 1.11, 1.69, .014)):
        m.add(color, [(u, 1.65 - (z-1.10)*.22/.62 + offset, z)
                      for u, z in ((-x, z0), (-x, z1), (x, z1), (x, z0))], [(0, 1, 2, 3)])
    for sign in (-1, 1):
        m.box("Ivory", (0, sign*1.666, .414), (1.51, .135, .124))
        m.box("Ink", (sign*.42, 1.731, .414), (.086, .064, .156))
        for color, y, r in (("Ink", 1.65, .134), ("Ivory", 1.669, .113), ("Gold", 1.687, .083)):
            _lathe(m, color, (sign*.49, y, .808), [(0, r), (.023, r-.008), (.023, 0)], front=True, steps=20)
        m.box("Red", (sign*.58, -1.667, .772), (.088, .047, .185))
        m.box("Glass", (sign*.292, -1.663, 1.374), (.502, .024, .408))
        m.box("Ink", (sign*.067, -1.676, .938), (.078, .024, .041))
    m.box("Ink", (0, -1.667, 1.157), (.012, .015, 1.1))
    m.box("Ink", (0, 1.653, .74), (.56, .03, .201))
    for i in range(3):
        m.box("Ivory", (0, 1.674, .674 + i*.066), (.528, .016, .018))
    return m


def recipe():
    objects, tracks = [], []

    def part(mesh, name, at):
        objects.append({"name": name, "kind": "mesh", "location": at, "verts": mesh.verts, "faces": mesh.faces,
                        "material_slots": mesh.slots, "face_materials": mesh.mats, "sharp_angle_deg": 35})

    part(_body(), "Coach", [0, 0, 0])
    for end, y in (("F", AXLE), ("R", -AXLE)):
        for side, x in (("L", -1), ("R", 1)):
            name = "Wheel_" + end + side
            part(_wheel(x), name, [.694*x, y, RADIUS])
            tracks.append({"type": "keyframes", "target": name, "frame_start": 1, "frame_end": 25,
                           "keyframes": [{"frame": i+1, "rotation_degrees": [-15*i, 0, 0]} for i in range(25)]})
    colors = {"Teal": (10, 131, 130), "Ivory": (253, 235, 185), "Gold": (249, 161, 42),
              "Glass": (49, 80, 96), "Ink": (33, 35, 44), "Red": (207, 58, 49)}
    return {
        "schema_version": "1.0", "name": "Pipit", "units": "meters", "auto_uv": True,
        "materials": {name: {"pbr": {"base_color": srgb(*rgb), "roughness": .78 if name == "Ink" else .34,
                                     "double_sided": True}} for name, rgb in colors.items()},
        "objects": objects, "animation": tracks,
        "runtime": {
            "scene": {"id": "van", "components": {"game:clips": {"Roll": [1, 25]},
                      "game:locomotion": {"Roll": {"translation_m_yup": [0, 0, -math.tau * RADIUS]}}}},
            "nodes": [{"name": p["name"], "id": "van." + p["name"].lower(), "components": {}} for p in objects],
        },
    }


if __name__ == "__main__":
    print(json.dumps(recipe(), separators=(",", ":")))

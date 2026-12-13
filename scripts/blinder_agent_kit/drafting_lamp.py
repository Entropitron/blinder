#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate the Kestrel drafting light as portable Scene IR, without a kernel.

    python3 drafting_lamp.py > kestrel.blinder.json

Dimensions here are millimetres. Pivots are authored in the straight, vertical
bind pose; the keys specify relative rotations around those pivot locations.
"""

import json
from math import atan2, cos, degrees, hypot, pi, radians, sin, tau


def metres(x, y, z):
    return [round(v * .001, 7) for v in (x, y, z)]


class Part:
    """Group all surfaces sharing the same rigid motion in one mesh."""

    def __init__(self, name, height, parent=None, offset=0):
        self.mesh = {
            "kind": "mesh", "name": name, "location": metres(offset, 0, height),
            "verts": [], "faces": [], "material_slots": [], "face_materials": [],
            "sharp_angle_deg": 48,
        }
        if parent:
            self.mesh["parent"] = parent

    def solid(self, material, rings):
        """Loft consistently oriented, equal-length loops with closed ends."""
        slots = self.mesh["material_slots"]
        if material not in slots:
            slots.append(material)
        faces = self.mesh["faces"]
        start = len(faces)
        verts = self.mesh["verts"]

        def cap(indices):
            # The exporter can compute MikkTSpace tangents on triangles and
            # quads only. All profiles here are convex.
            center = len(verts)
            verts.append([sum(verts[i][k] for i in indices) / len(indices) for k in range(3)])
            faces.extend([center, indices[i-1], v] for i, v in enumerate(indices))

        previous = None
        for ring in rings:
            indices = list(range(len(verts), len(verts) + len(ring)))
            verts.extend(metres(*p) for p in ring)
            if previous is None:
                cap(indices[::-1])
            else:
                for i in range(len(indices)):
                    faces.append([previous[i - 1], previous[i], indices[i], indices[i - 1]])
            previous = indices
        cap(previous)
        self.mesh["face_materials"].extend([slots.index(material)] * (len(faces) - start))

    def turned(self, material, profile, x=0, y=0, z=0, *, axle=False, sides=24):
        def point(r, h, a):
            u, v = r * cos(a), r * sin(a)
            return (x + u, y + h, z - v) if axle else (x + u, y + v, z + h)

        self.solid(material, [[point(r, h, tau * i / sides) for i in range(sides)] for h, r in profile])

    def rounded(self, material, center, size, radius, bevel=0, steps=3):
        x, y, z = center
        w, d, h = (v / 2 for v in size)
        levels = [(-h, bevel), (h, bevel)]
        if bevel:
            levels[1:1] = [(-h + bevel, 0), (h - bevel, 0)]
        rings = []
        for level, inset in levels:
            ring = []
            for q, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
                for j in range(steps + 1):
                    a = (q + j / steps) * pi / 2
                    ring.append((x + sx * (w - radius) + (radius - inset) * cos(a),
                                 y + sy * (d - radius) + (radius - inset) * sin(a), z + level))
            rings.append(ring)
        self.solid(material, rings)

    def pin(self, z, half_width, radius, x=0):
        w, r = half_width, radius
        self.turned("Ink", [(-w, r-1), (1-w, r), (w-1, r), (w, r-1)], x=x, z=z, axle=True)
        for side in (-1, 1):
            self.turned("Brass", [(-1, r*.71), (1, r*.71), (2, r*.57)], x, side*w, z, axle=True)
            self.turned("Ink", [(-.6, r*.28), (.6, r*.28)], x, side*(w+2), z, axle=True, sides=6)

    def spring(self, y):
        # A pair of helical wires share an axis of extension. The end shafts
        # line up with the two cross-pins even when the lower arm swings.
        rings = []
        for i in range(145):
            a = tau * i / 8
            h = 10 + 140 * i / 144
            rings.append([((5 + 1.35*cos(b))*cos(a), y + (5 + 1.35*cos(b))*sin(a), h - 1.35*sin(b))
                          for b in (tau*j/6 for j in range(6))])
        self.solid("Brass", rings)
        self.turned("Brass", [(0, 1.6), (7, 1.6), (9, 6), (11, 6)], y=y, sides=12)
        self.turned("Brass", [(149, 6), (151, 6), (153, 1.6), (160, 1.6)], y=y, sides=12)


def pose(frame):
    """An eased reach and return with an independently aimed light panel."""
    t = (frame - 1) / 48
    reach = sin(pi*t)**2
    return 18*reach, -32 + 24*reach, 53 + 29*reach, -49 + 39*reach


def recipe():
    foot = Part("Foot", 0)
    foot.turned("Ink", [(0, 85), (2, 87), (7, 87)], sides=48)
    foot.turned("Lagoon", [(6, 90), (8, 93), (17, 93), (21, 91), (25, 84), (26, 77)], sides=48)
    foot.turned("Brass", [(10, 93.3), (12, 93.3)], sides=48)
    foot.turned("Ink", [(26, 29), (30, 29)])
    foot.turned("Ink", [(26, 14), (29, 14)], x=56)
    foot.turned("Brass", [(29, 11), (36, 11), (37, 10)], x=56)
    foot.rounded("Ink", (62, 0, 37), (8, 1.7, .6), .8)
    foot.turned("Light", [(26, 2), (27, 2)], x=76, sides=12)

    swivel = Part("Swivel", 62, "Foot")
    swivel.turned("Brass", [(-32, 26), (-28, 26), (-26, 24)])
    swivel.rounded("Lagoon", (0, 0, -13), (39, 40, 31), 9, 3)
    swivel.rounded("Ink", (20, 0, -9), (54, 12, 10), 4, 1)
    swivel.pin(-9, 23, 6, 43)

    lower = Part("Shoulder", 62, "Swivel")
    lower.pin(0, 24, 18)
    lower.pin(160, 23, 7)
    for y in (-10, 10):
        lower.rounded("Ink", (0, y, 116), (20, 8, 232), 3, 1)
        lower.rounded("Lagoon", (0, 1.4*y, 116), (12, 2, 204), .9)

    upper = Part("Elbow", 294, "Shoulder")
    upper.pin(0, 22, 17)
    for x in (-10, 10):
        upper.rounded("Lagoon", (x, 0, 108), (9, 18, 216), 4, 1.5)
    upper.rounded("Brass", (0, 0, 39), (27, 19, 8), 3, 1)

    springs = Part("Tension", 53, "Swivel", offset=43)
    for y in (-18, 18):
        springs.spring(y)

    head = Part("Wrist", 510, "Elbow")
    head.pin(0, 18, 14)
    head.turned("Brass", [(-36, 10), (-15, 10), (-13, 8), (-6, 8)])
    head.rounded("Lagoon", (0, 0, -48), (108, 166, 36), 33, 6, steps=7)
    head.rounded("Brass", (0, 0, -63), (109, 167, 3), 33, 1, steps=7)
    head.rounded("Ink", (0, 0, -68), (104, 162, 8), 31, 2, steps=7)
    head.rounded("Light", (0, 0, -72), (92, 150, 5), 26, 2, steps=7)
    for side in (-1, 1):
        for i in range(5):
            head.rounded("Ink", (0, side*(26+7*i), -30), (47, 3, .6), 1.4)

    objects = [part.mesh for part in (foot, swivel, lower, upper, springs, head)]
    objects.append({"name": "Emitter", "kind": "empty", "location": metres(0, 0, 435), "parent": "Wrist"})
    keys = {name: [] for name in ("Swivel", "Shoulder", "Elbow", "Wrist", "Tension")}
    for frame in range(1, 50):
        yaw, a, b, c = pose(frame)
        dx, dz = 160*sin(radians(a)) - 43, 160*cos(radians(a)) + 9
        for name, angle in (("Shoulder", a), ("Elbow", b-a), ("Wrist", c-b)):
            keys[name].append({"frame": frame, "rotation_degrees": [0, angle, 0]})
        keys["Swivel"].append({"frame": frame, "rotation_degrees": [0, 0, yaw]})
        keys["Tension"].append({"frame": frame, "rotation_degrees": [0, degrees(atan2(dx, dz)), 0],
                                "scale": [1, 1, hypot(dx, dz)/160]})

    return {
        "schema_version": "1.0", "name": "Kestrel", "units": "meters",
        "objects": objects,
        "materials": {
            "Lagoon": {"pbr": {"base_color": [.008, .28, .26, 1], "roughness": .24, "coat": .35}},
            "Ink": {"pbr": {"base_color": [.017, .027, .045, 1], "roughness": .32, "metallic": .55}},
            "Brass": {"pbr": {"base_color": [.86, .45, .13, 1], "roughness": .26, "metallic": .88}},
            "Light": {"pbr": {"base_color": [1, .82, .54, 1], "emission_color": [1, .71, .38, 1],
                              "emission_strength": 3.5}},
        },
        "animation": [{"type": "keyframes", "target": name, "keyframes": values,
                       "frame_start": 1, "frame_end": 49} for name, values in keys.items()],
        "runtime": {
            "scene": {"id": "kestrel", "components": {}},
            "nodes": [{"name": obj["name"], "id": "kestrel." + obj["name"].lower(),
                       "components": {"game:socket": {"accepts": "light"}} if obj["name"] == "Emitter" else {}}
                      for obj in objects],
        },
    }


if __name__ == "__main__":
    print(json.dumps(recipe(), separators=(",", ":")))

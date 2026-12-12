#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lumen Lane: a compact stylized street block as portable Scene IR.

    python3 street.py --check
    python3 street.py --recipe storefront --finish ochre

The block is one north row of repeated storefronts and planters, and one
south row of sidewalk, curb trees and road. Scene IR is Z-up, with
the shop front on -Y. Published glTF and USD are Y-up metres, so that front
faces world +Z and collision boxes use the same mapping. Cell origins are
partitioned on X/Z. Only the storefront carries collision, so the south row
can be point-instanced while the north row stays individually collidable.

A finish revision recolors the awning and the sign. Geometry, runtime ids
and every other prototype stay put, so only shop cells need a new payload.

Limitations: pavers, trees and planters do not collide, glass is a thin
alpha stand-in rather than refraction, and the three shops share one mesh.
Roles live on the placement, not in unique geometry. There are no actors,
impostors or HLODs.

``recipe("storefront", entrance="open")`` omits the door leaf so the
doorway is clear. The default entrance is closed and matches the original
shell. Use ``collision_boxes("open")`` for its floor and display.
``recipe("interior")`` is a separate ground-floor prototype: two bookcases,
a counter and a lamp.
``instances()`` does not place it. ``furnish("shop.0")`` puts that prototype
on shop.0 only, in the same pose as the shell, so a repaint or a clear
replaces that prototype without rebaking the shop.
"""

import argparse
import json
import math
import sys

CELL_SIZE = 6.0
GLASS_ALPHA = 0.18
FINISHES = ("ochre", "lagoon")
PROTOTYPES = ("storefront", "planter", "tree", "sidewalk", "road")

_FACES = (
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (2, 3, 7, 6),
    (3, 0, 4, 7),
    (1, 2, 6, 5),
)


def num(value):
    value = round(float(value), 5)
    return 0.0 if value == 0 else value


def srgb(red, green, blue, alpha=1.0):
    def channel(value):
        value = value / 255.0
        if value <= 0.04045:
            return value / 12.92
        return ((value + 0.055) / 1.055) ** 2.4

    return [num(channel(red)), num(channel(green)), num(channel(blue)), num(alpha)]


def _pbr(color, roughness, metallic=0.0, emission=None, emission_strength=0.0, transmission=0.0):
    spec = {
        "base_color": color,
        "double_sided": True,
        "metallic": num(metallic),
        "roughness": num(roughness),
    }
    if emission is not None:
        spec["emission_color"] = emission
        spec["emission_strength"] = num(emission_strength)
    if transmission:
        spec["transmission"] = num(transmission)
    return spec


def materials(finish):
    if finish not in FINISHES:
        raise ValueError(f"Unknown finish {finish!r}")
    # Ochre is coral cloth and a dark fascia. Lagoon swaps those two colors only.
    awning, sign = {
        "ochre": (srgb(214, 96, 72), srgb(92, 48, 42)),
        "lagoon": (srgb(38, 128, 124), srgb(232, 196, 92)),
    }[finish]
    return {
        "Plaster": _pbr(srgb(236, 224, 204), 0.84),
        "Trim": _pbr(srgb(58, 72, 78), 0.62),
        "Sign": _pbr(sign, 0.48),
        "Brass": _pbr(srgb(212, 170, 96), 0.34, 0.85),
        "Awning": _pbr(awning, 0.64),
        "AwningCream": _pbr(srgb(250, 236, 214), 0.66),
        "Door": _pbr(srgb(36, 74, 64), 0.52),
        "Frame": _pbr(srgb(54, 46, 42), 0.58),
        "Glass": _pbr(srgb(214, 232, 226), 0.06, transmission=0.92),
        "Floor": _pbr(srgb(186, 112, 78), 0.72),
        "Interior": _pbr(srgb(248, 236, 214), 0.78),
        "Wood": _pbr(srgb(138, 92, 58), 0.58),
        "Tomato": _pbr(srgb(196, 64, 58), 0.46),
        "Gold": _pbr(srgb(228, 176, 64), 0.42),
        "Teal": _pbr(srgb(48, 140, 132), 0.44),
        "Lamp": _pbr(srgb(255, 214, 150), 0.32, emission=srgb(255, 186, 96), emission_strength=6.0),
        "Terracotta": _pbr(srgb(184, 102, 72), 0.7),
        "Pot": _pbr(srgb(150, 78, 56), 0.68),
        "Soil": _pbr(srgb(96, 68, 46), 0.9),
        "Trunk": _pbr(srgb(122, 82, 52), 0.74),
        "Leaf": _pbr(srgb(40, 116, 88), 0.72),
        "LeafLight": _pbr(srgb(134, 173, 78), 0.66),
        "Paver": _pbr(srgb(192, 177, 162), 0.86),
        "Joint": _pbr(srgb(164, 156, 146), 0.9),
        "Curb": _pbr(srgb(186, 182, 174), 0.8),
        "Road": _pbr(srgb(96, 108, 116), 0.92),
        "Stripe": _pbr(srgb(214, 206, 186), 0.8),
    }


def revision(finish):
    """Whole PBR replacements for the storefront colors a finish may change."""
    spec = materials(finish)
    return {name: {"pbr": spec[name]} for name in ("Awning", "Sign")}


class Mesh:
    def __init__(self):
        self.verts = []
        self.faces = []
        self.slots = []
        self.mats = []

    def add(self, material, verts, faces):
        if material not in self.slots:
            self.slots.append(material)
        slot = self.slots.index(material)
        base = len(self.verts)
        for vert in verts:
            self.verts.append([num(component) for component in vert])
        for face in faces:
            self.faces.append([base + index for index in face])
            self.mats.append(slot)

    def box(self, material, center, size):
        x, y, z = center
        dx, dy, dz = (component / 2 for component in size)
        if min(dx, dy, dz) <= 0:
            raise ValueError(f"Degenerate box for {material}")
        verts = [
            (x - dx, y - dy, z - dz), (x + dx, y - dy, z - dz),
            (x + dx, y + dy, z - dz), (x - dx, y + dy, z - dz),
            (x - dx, y - dy, z + dz), (x + dx, y - dy, z + dz),
            (x + dx, y + dy, z + dz), (x - dx, y + dy, z + dz),
        ]
        self.add(material, verts, _FACES)

    def prism(self, material, x0, x1, y_tip, y_wall, z_tip0, z_tip1, z_wall0, z_wall1):
        verts = [
            (x0, y_tip, z_tip0), (x1, y_tip, z_tip0), (x1, y_wall, z_wall0), (x0, y_wall, z_wall0),
            (x0, y_tip, z_tip1), (x1, y_tip, z_tip1), (x1, y_wall, z_wall1), (x0, y_wall, z_wall1),
        ]
        self.add(material, verts, _FACES)

    def sphere(self, material, center, radius, segments=10, rings=6):
        cx, cy, cz = center
        verts = [(cx, cy, cz + radius)]
        for ring in range(1, rings):
            polar = math.pi * ring / rings
            for step in range(segments):
                azimuth = math.tau * step / segments
                verts.append((
                    cx + radius * math.sin(polar) * math.cos(azimuth),
                    cy + radius * math.sin(polar) * math.sin(azimuth),
                    cz + radius * math.cos(polar),
                ))
        bottom = len(verts)
        verts.append((cx, cy, cz - radius))
        faces = []
        for step in range(segments):
            nxt = (step + 1) % segments
            faces.append((0, 1 + step, 1 + nxt))
        for ring in range(rings - 2):
            row = 1 + ring * segments
            above = row + segments
            for step in range(segments):
                nxt = (step + 1) % segments
                faces.append((row + step, above + step, above + nxt, row + nxt))
        last = 1 + (rings - 2) * segments
        for step in range(segments):
            nxt = (step + 1) % segments
            faces.append((bottom, last + nxt, last + step))
        self.add(material, verts, faces)

    def cylinder(self, material, center, radius, height, sides=8):
        cx, cy, cz = center
        half = height / 2
        verts = []
        for step in range(sides):
            azimuth = math.tau * step / sides
            x = cx + radius * math.cos(azimuth)
            y = cy + radius * math.sin(azimuth)
            verts.append((x, y, cz + half))
        for step in range(sides):
            azimuth = math.tau * step / sides
            x = cx + radius * math.cos(azimuth)
            y = cy + radius * math.sin(azimuth)
            verts.append((x, y, cz - half))
        verts.extend(((cx, cy, cz + half), (cx, cy, cz - half)))
        top, bot = sides * 2, sides * 2 + 1
        faces = []
        for step in range(sides):
            nxt = (step + 1) % sides
            faces.append((step, sides + step, sides + nxt, nxt))
            faces.append((top, step, nxt))
            faces.append((bot, sides + nxt, sides + step))
        self.add(material, verts, faces)


def yup_box(center, size):
    """Z-up scene box to the Y-up metres used by world collision."""
    x, y, z = center
    sx, sy, sz = size
    return [num(x), num(z), num(-y)], [num(sx), num(sz), num(sy)]


def _storefront_solids():
    """Collision shells. The door, window, awning and interior stay open."""
    height = 4.0
    return (
        ("pier_west", "Plaster", (-2.175, 0.0, height / 2), (0.85, 0.14, height)),
        ("pier_mid", "Plaster", (-0.05, 0.0, height / 2), (0.4, 0.14, height)),
        ("pier_east", "Plaster", (2.4, 0.0, height / 2), (0.4, 0.14, height)),
        ("header", "Plaster", (-1.0, 0.0, 3.2), (1.5, 0.14, 1.6)),
        ("sill", "Plaster", (1.175, 0.0, 0.45), (2.05, 0.14, 0.9)),
        ("win_head", "Plaster", (1.175, 0.0, 3.275), (2.05, 0.14, 1.45)),
        ("wall_west", "Plaster", (-2.45, 1.6, height / 2), (0.3, 3.2, height)),
        ("wall_east", "Plaster", (2.45, 1.6, height / 2), (0.3, 3.2, height)),
        ("wall_back", "Plaster", (0.0, 3.05, height / 2), (4.6, 0.3, height)),
        ("step_high", "Paver", (-1.0, -0.28, 0.18), (1.7, 0.36, 0.16)),
        ("step_low", "Paver", (-1.0, -0.66, 0.14), (1.9, 0.4, 0.08)),
    )


def collision_boxes(name="storefront"):
    if name == "storefront":
        solids = _storefront_solids()
    elif name == "open":
        solids = (*_storefront_solids(),
                  ("floor", "Floor", (0, 1.44, .13), (4.6, 2.88, .26)),
                  ("display", "Wood", (.95, .83, 1.32), (2.52, .42, 2.14)))
    elif name == "interior":
        solids = _interior_solids()
    else:
        raise ValueError(f"No collision boxes for {name!r}")
    boxes = []
    for ident, _material, center, size in solids:
        yup_center, yup_size = yup_box(center, size)
        boxes.append({"id": ident, "center": yup_center, "size": yup_size})
    boxes.sort(key=lambda box: box["id"])
    return boxes


def _upper_floor(mesh):
    """Street-facing clerestory, not a second navigable interior."""
    mesh.box("Plaster", (0, 1.56, 5.17), (5.9, 3.2, 2.36))
    mesh.box("Trim", (0, 1.54, 6.39), (5.99, 3.6, 0.16))
    mesh.box("AwningCream", (0, -0.14, 6.23), (5.96, 0.27, 0.14))
    for x in (-1.87, 0, 1.87):
        mesh.box("Trim", (x, -0.09, 5.13), (1.26, 0.15, 1.72))
        for dx in (-0.285, 0.285):
            mesh.box("Teal", (x + dx, -0.17, 5.13), (0.51, 0.035, 1.55))
        mesh.box("Trim", (x, -0.19, 5.5), (1.19, 0.07, 0.08))
        mesh.box("AwningCream", (x, -0.23, 6.02), (1.48, 0.42, 0.13))
        mesh.box("Wood", (x, -0.29, 4.32), (1.45, 0.52, 0.14))
        for i in range(-3, 4):
            mesh.box("Trim", (x + i * 0.22, -0.51, 4.63), (0.032, 0.035, 0.51))
        mesh.box("Trim", (x, -0.51, 4.9), (1.41, 0.06, 0.055))


def _marquee(mesh):
    mesh.box("Sign", (0, -0.14, 3.3), (5.35, 0.16, 0.79))
    for side in (-1, 1):
        mesh.box("Gold", (0, -0.23, 3.3 + side * 0.345), (5.27, 0.03, 0.028))
        for dz, length in ((0, 1.86), (-0.08, 1.4), (0.08, 1.4)):
            mesh.box("Gold", (side * 1.51, -0.23, 3.3 + dz), (length, 0.025, 0.022))
    # A faceted sunburst in relief. No font or external artwork needed.
    for i in range(12):
        angle = i * math.tau / 12
        mesh.add("AwningCream", [(0, -0.28, 3.3)] + [
            (radius * math.cos(a), -0.25, 3.3 + radius * math.sin(a))
            for radius, a in ((0.14, angle - 0.26), (0.31, angle), (0.14, angle + 0.26))
        ], [(0, 1, 2), (0, 2, 3)])
    for index in range(13):
        x0 = -2.47 + index * 0.38
        x1 = x0 + 0.38
        cloth = "Awning" if index % 2 == 0 else "AwningCream"
        mesh.prism(cloth, x0, x1, -1.22, -0.02, 2.38, 2.44, 2.78, 2.84)
        # Face the scalloped hem toward the street and tuck it under the canopy.
        edge = [(x0 + 0.19 * (1 + math.cos(i * math.pi / 6)), -1.21,
                 2.29 - 0.16 * math.sin(i * math.pi / 6)) for i in range(7)]
        mesh.add(cloth, [(x0, -1.21, 2.4), (x1, -1.21, 2.4), *edge], [tuple(reversed(range(9)))])


def _build_storefront(mesh, entrance="closed"):
    if entrance not in ("closed", "open"):
        raise ValueError(f"Unknown entrance {entrance!r}")
    for _ident, material, center, size in _storefront_solids():
        mesh.box(material, center, size)
    _upper_floor(mesh)
    _marquee(mesh)
    mesh.box("Trim", (0, 1.6, 3.9), (5.99, 3.85, 0.24))
    for side in (-1, 1):
        mesh.box("Trim", (side * 2.79, 1.53, 1.9), (0.4, 3.28, 3.8))
        mesh.box("AwningCream", (side * 2.79, -0.13, 1.91), (0.23, 0.12, 3.65))
    for x in (-1.75, -0.25, 0.15, 2.2):
        mesh.box("Frame", (x, -0.05, 1.29), (0.09, 0.18, 2.58))
    mesh.box("Wood", (1.175, -0.13, 0.9), (2.26, 0.38, 0.1))
    mesh.box("Frame", (1.175, -0.04, 2.54), (2.06, 0.16, 0.1))
    mesh.box("Floor", (0.0, 1.44, 0.13), (4.6, 2.88, 0.26))
    mesh.box("Interior", (0.0, 2.84, 1.7), (4.4, 0.06, 3.0))
    # Stock two display shelves, each with a different run of colored spines.
    for x in (-0.27, 2.17):
        mesh.box("Wood", (x, 0.83, 1.32), (0.08, 0.38, 2.14))
    for row, z in enumerate((1.04, 1.67)):
        mesh.box("Wood", (0.95, 0.83, z - 0.04), (2.38, 0.4, 0.08))
        for i in range(17):
            x = -0.14 + i * 0.137
            height = 0.25 + ((i * 7 + row * 3) % 9) * 0.021
            color = ("Tomato", "Gold", "Teal", "AwningCream", "Door")[(i * 3 + row) % 5]
            mesh.box(color, (x, 0.78, z + height / 2), (0.128, 0.27, height))
            mesh.box("Gold", (x, 0.64, z + 0.07), (0.12, 0.012, 0.019))
    for x in (0.65, 1.69):
        mesh.cylinder("Frame", (x, 0.36, 3.1), 0.013, 1.48)
        mesh.cylinder("Brass", (x, 0.36, 2.38), 0.12, 0.08)
        mesh.sphere("Lamp", (x, 0.36, 2.29), 0.099, segments=8, rings=5)
    if entrance == "closed":
        mesh.box("Door", (-1, 0.04, 1.25), (1.43, 0.08, 2.3))
        mesh.box("Teal", (-1, -0.02, 1.62), (1.1, 0.035, 1.08))
        mesh.box("Door", (-1, -0.05, 1.62), (0.05, 0.04, 1.08))
        mesh.box("Door", (-1, -0.05, 1.62), (1.1, 0.04, 0.05))
        mesh.box("Brass", (-0.39, -0.05, 1.05), (0.05, 0.1, 0.27))
        mesh.box("Brass", (-1, -0.025, 0.87), (0.41, 0.06, 0.074))
        for x in (-1.28, -0.72):
            mesh.box("Trim", (x, -0.02, 0.54), (0.51, 0.04, 0.38))
            mesh.box("Door", (x, -0.05, 0.54), (0.43, 0.03, 0.3))
    mesh.box("Glass", (1.175, -0.02, 1.725), (2.05, 0.02, 1.65))
    mesh.box("Frame", (1.175, -0.045, 1.725), (0.06, 0.04, 1.55))
    mesh.box("Frame", (1.175, -0.045, 1.725), (1.95, 0.04, 0.06))
    mesh.box("Trim", (-2.175, -0.09, 0.16), (0.95, 0.08, 0.32))
    mesh.box("Trim", (-0.05, -0.09, 0.16), (0.5, 0.08, 0.32))
    mesh.box("Trim", (2.4, -0.09, 0.16), (0.5, 0.08, 0.32))


def _interior_solids():
    """Full proxies in Z-up metres. Leave the aisle at local x=-1 open to the rear case."""
    return (
        ("case_west", "Wood", (-2.05, 1.36, 1.34), (.38, 1.94, 2.16)),
        ("case_back", "Wood", (0, 2.58, 1.55), (4.32, .38, 2.58)),
        ("counter", "Wood", (.62, 1.57, .72), (1.62, .56, .92)),
        ("lamp", "Lamp", (.19, 1.57, 1.48), (.4, .4, .6)),
        ("stack", "Wood", (.98, 1.57, 1.28), (.39, .33, .2)),
    )


_SPINES = ("Tomato", "Gold", "Teal", "Awning", "Sign", "Door")


def _bookcase(mesh, center, size, west):
    """One shelving unit. Books stay inside ``size`` so the collision box fits."""
    cx, cy, cz = center
    sx, sy, sz = size
    t = .04
    z0 = cz - sz / 2
    length, depth = (sy, sx) if west else (sx, sy)
    bays, rows = (2, 5) if west else (4, 6)
    pitch = (length - t) / bays

    def box(material, x, y, z, w, d, h):
        if west:
            mesh.box(material, (cx - y, cy + x, z0 + z), (d, w, h))
        else:
            mesh.box(material, (cx + x, cy + y, z0 + z), (w, d, h))

    def foil(x, y, z, width):
        # One gold strip instead of a six-face box for each stamped spine.
        points = [(x, z), (x + width, z), (x + width, z + .015), (x, z + .015)]
        mesh.add("Gold", [(cx - y, cy + u, z0 + v) if west else (cx + u, cy + y, z0 + v)
                          for u, v in points], [(0, 1, 2, 3)])

    box("Door", 0, (depth - t)/2, sz/2, length, t, sz)
    for i in range(bays + 1):
        box("Wood", (i - bays/2)*pitch, -t/2, sz/2, t, depth - t, sz)
    for bay in range(bays):
        mid = (bay - (bays - 1)/2) * pitch
        for row in range(rows + 1):
            z = t/2 + row * (sz - t) / rows
            box("Wood", mid, -t/2, z, pitch - t, depth - t, t)
            if row == rows:
                break
            # Vary color, width, height and setback without a random seed.
            cursor = mid - pitch/2 + t/2 + .012
            for i in range(8):
                n = row * 11 + bay * 19 + i * 7
                w = (.09 + (n % 5)*.012) * (pitch - t)
                h = .22 + ((n * 3 + row + 5*i) % 11)*.013
                front = -.155 + (n % 4)*.012
                box(_SPINES[(n + row + i//3) % len(_SPINES)], cursor + w/2, front + .13, z + t/2 + h/2, w, .26, h)
                if i % 3 != 1:
                    foil(cursor + .11*w, front - .001, z + .09 + .13*(n % 2), w*.78)
                cursor += w + .005


def _build_interior(mesh):
    for ident, _material, center, size in _interior_solids():
        if ident.startswith("case_"):
            _bookcase(mesh, center, size, ident == "case_west")
        elif ident == "counter":
            cx, cy, cz = center
            sx, sy, sz = size
            mesh.box("Door", (cx, cy, cz - .03), (sx - .09, sy - .09, sz - .06))
            mesh.box("Wood", (cx, cy, cz + sz/2 - .03), (sx, sy, .06))
            for z in (.38, 1.03):
                mesh.box("Gold", (cx - sx/2 + .04, cy, z), (.01, sy - .09, .015))
        elif ident == "lamp":
            cx, cy, cz = center
            _sx, _sy, sz = size
            z0 = cz - sz / 2
            mesh.cylinder("Brass", (cx, cy, z0 + .02), .12, .04, 12)
            mesh.cylinder("Brass", (cx, cy, z0 + .21), .022, .34)
            mesh.sphere("Lamp", (cx, cy, z0 + .45), .14, segments=12)
            mesh.cylinder("Teal", (cx, cy, z0 + .495), .19, .14, 12)
            mesh.cylinder("Brass", (cx, cy, z0 + .43), .193, .018, 12)
        elif ident == "stack":
            cx, cy, cz = center
            for i, cover in enumerate(("Tomato", "Teal", "Door")):
                z = cz - size[2]/2 + .033 + i*.066
                x, y = cx + (.01, -.016, .022)[i], cy + (.01, -.015, .01)[i]
                length = .35 - .02*i
                mesh.box("AwningCream", (x, y, z), (length - .012, .25, .05))
                mesh.box(cover, (x, y + .13, z), (length, .01, .05))
                for dz in (-.029, .029):
                    mesh.box(cover, (x, y, z + dz), (length, .27, .008))
        else:
            raise ValueError(ident)


def _build_planter(mesh):
    mesh.box("Terracotta", (0.0, 0.0, 0.38), (0.72, 0.72, 0.58))
    mesh.box("Pot", (0.0, 0.0, 0.7), (0.82, 0.82, 0.1))
    mesh.box("Soil", (0.0, 0.0, 0.745), (0.65, 0.65, 0.03))
    mesh.sphere("Leaf", (0.0, 0.0, 0.98), 0.3, segments=8, rings=5)
    mesh.sphere("LeafLight", (0.12, 0.08, 1.12), 0.16, segments=8, rings=4)
    for i in range(8):
        a = i * math.tau / 8
        x, y = 0.255 * math.cos(a), 0.255 * math.sin(a)
        mesh.sphere("LeafLight", (x, y, 0.87), 0.14, segments=6, rings=3)
        mesh.sphere("Terracotta" if i % 2 else "Pot", (x, y, 1.015), 0.08, segments=6, rings=3)


def _build_tree(mesh):
    mesh.cylinder("Soil", (0, 0, 0.12), 0.53, 0.12, sides=12)
    mesh.cylinder("Trunk", (0, 0, 1.24), 0.11, 2.2)
    mesh.sphere("Leaf", (0, 0, 2.65), 0.91)
    for i in range(5):
        a = i * math.tau / 5
        mesh.sphere("Leaf" if i % 2 else "LeafLight",
                    (0.56 * math.cos(a), 0.52 * math.sin(a), 2.48 + 0.16 * i),
                    0.48 + 0.08 * (i % 3), segments=7, rings=4)
    mesh.sphere("LeafLight", (-0.16, 0.08, 3.32), 0.63, segments=9, rings=5)


def _build_sidewalk(mesh):
    # Origin sits on the curb. The paver runs toward the shops, which is +Y
    # here and world -Z after export.
    mesh.box("Curb", (0, 0.07, 0.08), (2, 0.3, 0.16))
    mesh.box("Paver", (0, 3.11, 0.05), (2, 5.78, 0.1))
    for y in (1.7, 3.5, 5.3):
        mesh.box("Joint", (0, y, 0.1), (2, 0.021, 0.005))
    mesh.box("Joint", (0.99, 3.11, 0.1), (0.02, 5.78, 0.006))


def _build_road(mesh):
    mesh.box("Road", (0, -3, 0.04), (4.5, 6, 0.08))
    mesh.box("Stripe", (0, -3, 0.082), (2.25, 0.1, 0.004))


_BUILDERS = {
    "storefront": _build_storefront,
    "planter": _build_planter,
    "tree": _build_tree,
    "sidewalk": _build_sidewalk,
    "road": _build_road,
    "interior": _build_interior,
}


def recipe(name, finish="ochre", *, entrance="closed"):
    if entrance not in ("closed", "open"):
        raise ValueError(f"Unknown entrance {entrance!r}")
    if name not in _BUILDERS:
        raise ValueError(f"Unknown prototype {name!r}")
    if entrance != "closed" and name != "storefront":
        raise ValueError("entrance applies to the storefront only")
    mesh = Mesh()
    if name == "storefront":
        _build_storefront(mesh, entrance)
    else:
        _BUILDERS[name](mesh)
    library = materials(finish)
    scene = {"street:kind": name}
    return {
        "schema_version": "1.0",
        "name": f"LumenLane{name.title()}",
        "units": "meters",
        "qa_preset": "game_realtime",
        "auto_uv": True,
        "materials": {slot: {"pbr": library[slot]} for slot in mesh.slots},
        "objects": [{
            "kind": "mesh",
            "name": "Shell",
            "location": [0.0, 0.0, 0.0],
            "verts": mesh.verts,
            "faces": mesh.faces,
            "material_slots": mesh.slots,
            "face_materials": mesh.mats,
            "sharp_angle_deg": 32,
        }],
        "runtime": {
            "scene": {"id": f"street.{name}", "components": scene},
            "nodes": [{
                "name": "Shell",
                "id": f"street.{name}.shell",
                "components": {"street:part": "shell"},
            }],
        },
    }


def _place(ident, prototype, x, z, yaw=0.0, **components):
    item = {
        "id": ident,
        "prototype": prototype,
        "position": [num(x), 0.0, num(z)],
        "components": components,
    }
    if yaw:
        item["yaw_degrees"] = num(yaw)
    return item


def furnish(shop_id="shop.0"):
    """One replaceable interior instance in the same pose as that shop."""
    shop = next((item for item in instances() if item["id"] == shop_id and item["prototype"] == "storefront"), None)
    if shop is None:
        raise ValueError(f"No storefront {shop_id!r}")
    x, _y, z = shop["position"]
    return _place(f"{shop_id}.interior", "interior", x, z, role="interior", host=shop_id, block="north")


def instances():
    shops = (("shop.0", 3.0, "fiction"), ("shop.1", 9.0, "travel"), ("shop.2", 15.0, "art"))
    placed = []
    for ident, x, role in shops:
        placed.append(_place(ident, "storefront", x, 0.0, role=role, block="north"))
        placed.append(_place(f"planter.{ident}.west", "planter", x - 2.2, 2.0, role="planter", beside=ident))
        placed.append(_place(f"planter.{ident}.east", "planter", x + 2.2, 2.0, role="planter", beside=ident))
    for index, x in enumerate(range(1, 18, 2)):
        placed.append(_place(f"paver.{index}", "sidewalk", x, 6.0, role="sidewalk", block="south"))
    for index, (x, yaw) in enumerate(((0.94, 12.0), (6.45, 140.0), (13.0, -28.0))):
        placed.append(_place(f"tree.{index}", "tree", x, 6.0, yaw, role="tree", block="south"))
    for index, x in enumerate((2.25, 6.75, 11.25, 15.75)):
        placed.append(_place(f"road.{index}", "road", x, 6.08, role="road", block="south"))
    return placed


def partition(cell_size=CELL_SIZE):
    groups = {}
    for item in instances():
        x, _y, z = item["position"]
        key = (math.floor(x / cell_size), math.floor(z / cell_size))
        groups.setdefault(key, []).append(item)
    return dict(sorted(groups.items()))


def walk_boxes():
    """A walk east along the block. Each box is a streaming interest volume."""
    boxes = []
    for x in (0.0, 4.5, 9.0, 13.5):
        boxes.append([[num(x), 0.0, -4.0], [num(x + 7.0), 4.6, 9.0]])
    return boxes


def _segment_hits(center, size, start, end):
    low = [center[axis] - size[axis] / 2 for axis in range(3)]
    high = [center[axis] + size[axis] / 2 for axis in range(3)]
    enter, leave = 0.0, 1.0
    for axis in range(3):
        delta = end[axis] - start[axis]
        if abs(delta) <= 1e-9:
            if start[axis] < low[axis] or start[axis] > high[axis]:
                return False
            continue
        near = (low[axis] - start[axis]) / delta
        far = (high[axis] - start[axis]) / delta
        if near > far:
            near, far = far, near
        enter = max(enter, near)
        leave = min(leave, far)
        if enter > leave:
            return False
    return True


def _ray_hits(start, end, origin):
    found = []
    for box in collision_boxes():
        center = [origin[axis] + box["center"][axis] for axis in range(3)]
        if _segment_hits(center, box["size"], start, end):
            found.append(box["id"])
    return found


def probes():
    """World-space rays for the first shop. Yaw is zero, so boxes stay aligned."""
    origin = (3.0, 0.0, 0.0)
    pier = _ray_hits([0.825, 1.7, 1.6], [0.825, 1.7, -0.4], origin)
    door = _ray_hits([2.0, 1.25, 1.6], [2.0, 1.25, -0.45], origin)
    sill = _ray_hits([4.175, 0.45, 1.4], [4.175, 0.45, -0.4], origin)
    stoop = _ray_hits([2.0, 1.2, 0.66], [2.0, -0.2, 0.66], origin)
    back = _ray_hits([2.0, 1.25, 1.2], [2.0, 1.25, -4.2], origin)
    return {
        "hits": [
            {"from": [0.825, 1.7, 1.6], "to": [0.825, 1.7, -0.4], "id": "shop.0", "box": "pier_west", "expect": pier},
            {"from": [4.175, 0.45, 1.4], "to": [4.175, 0.45, -0.4], "id": "shop.0", "box": "sill", "expect": sill},
            {"from": [2.0, 1.2, 0.66], "to": [2.0, -0.2, 0.66], "id": "shop.0", "box": "step_low", "expect": stoop},
            {"from": [2.0, 1.25, 1.2], "to": [2.0, 1.25, -4.2], "id": "shop.0", "box": "wall_back", "expect": back},
        ],
        "misses": [
            {"from": [2.0, 1.25, 1.6], "to": [2.0, 1.25, -0.45], "expect": door},
            {"from": [8.0, 6.0, 4.0], "to": [8.5, 6.2, 4.4], "expect": []},
        ],
        "identity": {"id": "shop.0", "role": "fiction"},
        "collision_bodies": 3 * len(collision_boxes()),
        "point_cell": [0, 1],
        "cameras": [
            {
                "file": "street.png",
                "position": [1.9, 3.9, 12.1],
                "look": [6.9, 2.6, 1.5],
                "fov": 38,
                "expect": ["warm", "green"],
            },
            {
                "file": "facade.png",
                "position": [1.55, 1.62, 5.46],
                "look": [3.35, 2.04, 0.35],
                "fov": 43,
                "expect": ["warm"],
            },
        ],
    }


def _triangles(spec):
    count = 0
    for obj in spec["objects"]:
        for face in obj["faces"]:
            count += len(face) - 2
    return count


def check():
    """Validate the generator without the Blinder server, USD or a display."""
    ochre = recipe("storefront", "ochre")
    lagoon = recipe("storefront", "lagoon")
    if ochre["objects"] != lagoon["objects"]:
        raise AssertionError("Finish revision changed storefront geometry")
    if ochre["materials"]["Awning"] == lagoon["materials"]["Awning"]:
        raise AssertionError("Awning color did not change")
    if ochre["materials"]["Sign"] == lagoon["materials"]["Sign"]:
        raise AssertionError("Sign color did not change")
    for name in ochre["materials"]:
        if name not in ("Awning", "Sign") and ochre["materials"][name] != lagoon["materials"][name]:
            raise AssertionError(f"{name} changed in a finish-only revision")
    if recipe("tree") != recipe("tree"):
        raise AssertionError("Tree recipe is not deterministic")
    boxes = collision_boxes()
    if len({box["id"] for box in boxes}) != len(boxes):
        raise AssertionError("Collision ids are not unique")
    if any(min(box["size"]) <= 0 for box in boxes):
        raise AssertionError("Collision size must be positive")
    groups = partition()
    expected = {(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)}
    if set(groups) != expected:
        raise AssertionError(f"Unexpected cells {sorted(groups)}")
    for coord, items in groups.items():
        kinds = {item["prototype"] for item in items}
        if coord[1] == 0:
            if kinds != {"storefront", "planter"} or len(items) != 3:
                raise AssertionError(f"Shop cell {coord} has {kinds} x{len(items)}")
        else:
            if "storefront" in kinds or "planter" in kinds or len(items) < 5:
                raise AssertionError(f"Street cell {coord} is not a repeated point set: {kinds}")
    ids = [item["id"] for item in instances()]
    if len(ids) != len(set(ids)):
        raise AssertionError("Duplicate instance ids")
    view = probes()
    for probe in view["hits"]:
        if probe["expect"] != [probe["box"]]:
            raise AssertionError(f"{probe['box']} ray hit {probe['expect']}")
    for probe in view["misses"]:
        if probe["expect"]:
            raise AssertionError(f"Open ray hit {probe['expect']}")
    counts = {name: _triangles(recipe(name)) for name in PROTOTYPES}
    if counts["storefront"] > 4000 or sum(counts.values()) > 8000:
        raise AssertionError(counts)
    _check_interior()
    return {"cells": len(groups), "instances": len(ids), "collision_boxes": len(boxes), "triangles": counts}


def _extent(center, size):
    low = [center[axis] - size[axis] / 2 for axis in range(3)]
    high = [center[axis] + size[axis] / 2 for axis in range(3)]
    return low, high


def _separated(left, right):
    return any(left[1][axis] <= right[0][axis] or right[1][axis] <= left[0][axis] for axis in range(3))


def _check_interior():
    closed = recipe("storefront")
    opened = recipe("storefront", entrance="open")
    closed_verts = closed["objects"][0]["verts"]
    open_verts = opened["objects"][0]["verts"]
    if len(closed_verts) - len(open_verts) != 80:
        raise AssertionError("Open entrance should omit the ten door boxes")
    offset = next(i for i, (a, b) in enumerate(zip(closed_verts, open_verts)) if a != b)
    if closed_verts[offset + 80:] != open_verts[offset:]:
        raise AssertionError("Open entrance changed more than the door leaf")
    ochre = recipe("interior")
    lagoon = recipe("interior", "lagoon")
    if ochre["objects"] != lagoon["objects"]:
        raise AssertionError("Interior finish changed geometry")
    for name in ochre["materials"]:
        changed = ochre["materials"][name] != lagoon["materials"][name]
        if changed != (name in ("Awning", "Sign")):
            raise AssertionError(name)
    if _triangles(ochre) > 4800:
        raise AssertionError("Interior is too heavy")
    window = ([-0.32, 0.62, 0.24], [2.22, 1.04, 2.40])
    aisle = ([-1.65, 0.0, 0.30], [-0.35, 2.35, 2.10])
    verts = ochre["objects"][0]["verts"]
    boxes = []
    for ident, _material, center, size in _interior_solids():
        box = _extent(center, size)
        if not _separated(box, window):
            raise AssertionError(f"{ident} overlaps the window display")
        if not _separated(box, aisle):
            raise AssertionError(f"{ident} blocks the door aisle")
        boxes.append(box)
    for vert in verts:
        if not any(all(box[0][axis] - 1e-4 <= vert[axis] <= box[1][axis] + 1e-4 for axis in range(3)) for box in boxes):
            raise AssertionError(f"Interior vertex outside its furnishing {vert}")
    placed = furnish("shop.0")
    if placed["prototype"] != "interior" or placed["position"] != [3.0, 0.0, 0.0] or placed["id"] != "shop.0.interior":
        raise AssertionError(placed)
    if any(item["prototype"] == "interior" for item in instances()):
        raise AssertionError("Default street places an interior")


def main(argv):
    parser = argparse.ArgumentParser(description="Generate the Lumen Lane street block")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--recipe", choices=(*PROTOTYPES, "interior"))
    parser.add_argument("--entrance", choices=("open", "closed"), default="closed")
    parser.add_argument("--furnish", choices=("shop.0", "shop.1", "shop.2"))
    parser.add_argument("--finish", choices=FINISHES, default="ochre")
    parser.add_argument("--layout", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        json.dump(check(), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    if args.recipe:
        json.dump(recipe(args.recipe, args.finish, entrance=args.entrance), sys.stdout)
        sys.stdout.write("\n")
        return 0
    if args.layout:
        payload = {
            "cell_size": CELL_SIZE,
            "instances": instances(),
            "collision_boxes": collision_boxes(),
            "walk": walk_boxes(),
        }
        if args.furnish:
            payload["instances"].append(furnish(args.furnish))
            payload["collision_boxes"] = collision_boxes("open")
            payload["interior_boxes"] = collision_boxes("interior")
        json.dump(payload, sys.stdout)
        sys.stdout.write("\n")
        return 0
    summary = check()
    summary["cell_size"] = CELL_SIZE
    summary["finishes"] = list(FINISHES)
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

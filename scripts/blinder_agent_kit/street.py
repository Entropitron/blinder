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
        "Leaf": _pbr(srgb(72, 142, 68), 0.72),
        "LeafLight": _pbr(srgb(142, 184, 86), 0.66),
        "Paver": _pbr(srgb(210, 202, 190), 0.86),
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
        ("step_high", "Paver", (-1.0, -0.28, 0.08), (1.7, 0.36, 0.16)),
        ("step_low", "Paver", (-1.0, -0.66, 0.04), (1.9, 0.4, 0.08)),
    )


def collision_boxes():
    boxes = []
    for ident, _material, center, size in _storefront_solids():
        yup_center, yup_size = yup_box(center, size)
        boxes.append({"id": ident, "center": yup_center, "size": yup_size})
    boxes.sort(key=lambda box: box["id"])
    return boxes


def _build_storefront(mesh):
    for _ident, material, center, size in _storefront_solids():
        mesh.box(material, center, size)
    mesh.box("Trim", (0.0, 1.6, 3.9), (5.35, 3.45, 0.24))
    mesh.box("Floor", (0.0, 1.55, 0.04), (4.5, 2.8, 0.08))
    mesh.box("Interior", (0.0, 2.84, 1.7), (4.4, 0.06, 3.0))
    mesh.box("Wood", (1.15, 0.85, 0.48), (1.15, 0.42, 0.82))
    mesh.box("Tomato", (0.82, 0.84, 1.05), (0.22, 0.2, 0.28))
    mesh.box("Gold", (1.15, 0.86, 1.12), (0.18, 0.18, 0.36))
    mesh.box("Teal", (1.46, 0.84, 1.0), (0.22, 0.18, 0.2))
    mesh.box("Frame", (-0.48, 1.35, 0.72), (0.7, 0.28, 0.08))
    mesh.box("Tomato", (-0.62, 1.32, 1.05), (0.08, 0.18, 0.32))
    mesh.box("Teal", (-0.48, 1.34, 1.12), (0.07, 0.16, 0.4))
    mesh.box("Gold", (-0.34, 1.32, 1.0), (0.08, 0.16, 0.28))
    mesh.box("Frame", (1.15, 1.15, 2.55), (0.04, 0.04, 0.28))
    mesh.sphere("Lamp", (1.15, 1.15, 2.32), 0.1, segments=8, rings=5)
    mesh.box("Door", (-1.2, 0.06, 1.15), (0.96, 0.06, 2.2))
    mesh.box("Glass", (-1.2, -0.02, 1.62), (0.46, 0.02, 0.52))
    mesh.box("Brass", (-0.82, -0.05, 1.05), (0.05, 0.05, 0.22))
    mesh.box("Glass", (1.175, -0.02, 1.725), (1.9, 0.02, 1.5))
    mesh.box("Frame", (1.175, -0.045, 1.725), (0.06, 0.04, 1.55))
    mesh.box("Frame", (1.175, -0.045, 1.725), (1.95, 0.04, 0.06))
    mesh.box("Trim", (-2.175, -0.09, 0.16), (0.95, 0.08, 0.32))
    mesh.box("Trim", (-0.05, -0.09, 0.16), (0.5, 0.08, 0.32))
    mesh.box("Trim", (2.4, -0.09, 0.16), (0.5, 0.08, 0.32))
    mesh.box("Sign", (0.35, -0.18, 3.28), (3.5, 0.08, 0.46))
    mesh.box("Brass", (0.35, -0.24, 3.28), (0.28, 0.04, 0.28))
    span = 4.9
    stripes = 8
    width = span / stripes
    for index in range(stripes):
        x0 = -2.45 + index * width - 0.004
        x1 = x0 + width + 0.008
        cloth = "Awning" if index % 2 == 0 else "AwningCream"
        mesh.prism(cloth, x0, x1, -1.22, -0.02, 2.32, 2.4, 2.68, 2.78)
        mesh.box(cloth, ((x0 + x1) / 2, -1.16, 2.12), (width * 0.72, 0.08, 0.32))


def _build_planter(mesh):
    mesh.box("Terracotta", (0.0, 0.0, 0.38), (0.72, 0.72, 0.58))
    mesh.box("Pot", (0.0, 0.0, 0.7), (0.82, 0.82, 0.1))
    mesh.box("Soil", (0.0, 0.0, 0.66), (0.62, 0.62, 0.06))
    mesh.sphere("Leaf", (0.0, 0.0, 0.98), 0.3, segments=8, rings=5)
    mesh.sphere("LeafLight", (0.12, 0.08, 1.12), 0.16, segments=8, rings=4)


def _build_tree(mesh):
    mesh.box("Soil", (0.0, 0.0, 0.12), (1.05, 1.05, 0.08))
    mesh.cylinder("Trunk", (0.0, 0.0, 0.95), 0.09, 1.45, sides=8)
    mesh.sphere("Leaf", (0.0, 0.0, 2.15), 0.72, segments=10, rings=6)
    mesh.sphere("LeafLight", (0.32, 0.14, 2.48), 0.46, segments=8, rings=5)
    mesh.sphere("Leaf", (-0.28, -0.1, 1.82), 0.4, segments=8, rings=5)


def _build_sidewalk(mesh):
    # Origin sits on the curb. The paver runs toward the shops, which is +Y
    # here and world -Z after export.
    mesh.box("Curb", (0.0, 0.07, 0.08), (1.9, 0.3, 0.16))
    mesh.box("Paver", (0.0, 2.68, 0.05), (1.9, 4.92, 0.1))
    mesh.box("Joint", (0.0, 1.7, 0.105), (1.7, 0.045, 0.02))
    mesh.box("Joint", (0.0, 3.5, 0.105), (1.7, 0.045, 0.02))


def _build_road(mesh):
    mesh.box("Road", (0.0, -2.35, 0.04), (4.2, 4.7, 0.08))
    mesh.box("Stripe", (0.0, -1.15, 0.085), (0.16, 0.7, 0.015))
    mesh.box("Stripe", (0.0, -3.15, 0.085), (0.16, 0.7, 0.015))


_BUILDERS = {
    "storefront": _build_storefront,
    "planter": _build_planter,
    "tree": _build_tree,
    "sidewalk": _build_sidewalk,
    "road": _build_road,
}


def recipe(name, finish="ochre"):
    if name not in _BUILDERS:
        raise ValueError(f"Unknown prototype {name!r}")
    mesh = Mesh()
    _BUILDERS[name](mesh)
    library = materials(finish)
    scene = {"street:kind": name}
    if name == "storefront":
        scene["street:finish"] = finish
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


def instances():
    shops = (("shop.0", 3.0, "bakery"), ("shop.1", 9.0, "books"), ("shop.2", 15.0, "florist"))
    placed = []
    for ident, x, role in shops:
        placed.append(_place(ident, "storefront", x, 0.0, role=role, block="north"))
        placed.append(_place(f"planter.{ident}.west", "planter", x - 2.2, 2.0, role="planter", beside=ident))
        placed.append(_place(f"planter.{ident}.east", "planter", x + 2.2, 2.0, role="planter", beside=ident))
    for index, x in enumerate((1.0, 2.9, 4.8, 6.7, 8.6, 10.5, 12.4, 14.3, 16.2)):
        placed.append(_place(f"paver.{index}", "sidewalk", x, 6.0, role="sidewalk", block="south"))
    for index, (x, yaw) in enumerate(((2.2, 12.0), (8.0, 140.0), (14.4, -28.0))):
        placed.append(_place(f"tree.{index}", "tree", x, 6.2, yaw, role="tree", block="south"))
    for index, x in enumerate((2.0, 6.2, 10.4, 14.6)):
        placed.append(_place(f"road.{index}", "road", x, 6.45, role="road", block="south"))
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
        "identity": {"id": "shop.0", "role": "bakery"},
        "collision_bodies": 3 * len(collision_boxes()),
        "point_cell": [0, 1],
        "cameras": [
            {
                "file": "street.png",
                "position": [-0.7, 2.62, 13.8],
                "look": [8.8, 1.5, 0.5],
                "fov": 36,
                "expect": ["warm", "green"],
            },
            {
                "file": "facade.png",
                "position": [0.85, 1.72, 5.6],
                "look": [3.35, 1.55, 0.35],
                "fov": 36,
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
    return {"cells": len(groups), "instances": len(ids), "collision_boxes": len(boxes), "triangles": counts}


def main(argv):
    parser = argparse.ArgumentParser(description="Generate the Lumen Lane street block")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--recipe", choices=PROTOTYPES)
    parser.add_argument("--finish", choices=FINISHES, default="ochre")
    parser.add_argument("--layout", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        json.dump(check(), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    if args.recipe:
        json.dump(recipe(args.recipe, args.finish), sys.stdout)
        sys.stdout.write("\n")
        return 0
    if args.layout:
        payload = {
            "cell_size": CELL_SIZE,
            "instances": instances(),
            "collision_boxes": collision_boxes(),
            "walk": walk_boxes(),
        }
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

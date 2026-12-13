#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate Sable, an original low-poly courier, as portable Scene IR.

    python3 courier.py > sable.blinder.json
    python3 courier.py --audit
    python3 courier.py --roll > sable-roll.blinder.json
    python3 courier.py --roll --coat > sable-coat.blinder.json
    python3 courier.py --styles /work/palettes
    python3 courier.py --lod-request /work/sable.blinder.json /work/mobile.blinder.json

Sable is a stylized parcel walker: teal wool coat, clay skin, ink hair with one
loose lock, a cognac satchel, and a kraft parcel. Dimensions below are millimetres. The bind
pose is straight and vertical, Z-up, facing +Y. Each object origin is its pivot.

Walk is frames 1–25 and Wave is frames 25–49. Frame 1, frame 25 and frame 49
are the same double-support pose, so each clip loops. Keys are dense parent-local
Euler XYZ degrees. A location channel, where present, is the basis translation
used at bind (world position before parenting), not a parent-space offset.

Limitations, stated so a consumer does not treat this as a deforming body:

* Except for the optional four-bone coat tail, parts are rigid. The tail
  has authored follow-through, not simulated cloth. Only the eyes morph.
* Walk loops in place. Apply game:locomotion in the engine to plant feet.
  One cycle travels 0.44 m. The rolling variant keeps that translation.
* By default the whole sole meets the ground together. ``recipe(roll=True)``
  or ``--roll`` pitches the rigid shoe: heel strike, flat, then toe-off.
  The swing cancels body travel so its world horizontal speed matches the
  plant. Wave eases both feet flat over frames 25–31 and back over 43–49,
  on the same contact vertices, so the seam still matches Walk.
* Smile and raised brows are hinges and translations. Each body vertex
  uses a single joint.
"""

import json
import sys
from functools import cache
from math import acos, atan2, cos, degrees, hypot, pi, radians, sin


WALK_END = 25
WAVE_END = 49
CYCLE = 24

HIP_X = 72
HIP_Z = 800
THIGH = 360
SHIN = 340
BOOT_PROFILE = [(-346, 46), (-235, 49), (-230, 53), (-210, 53)]
ANKLE_Z = HIP_Z - THIGH - SHIN
SOLE = 100
STRIDE = 110
LIFT = 65
HIP_LOW = 758
BOB = 16
PITCH = 16
# Rigid roll, in degrees of sole pitch. Heel strike holds the toe up; toe-off
# holds the heel up. The flat portion of stance sits between the two fractions.
# Keys meet the sole. A linear blend between them can miss by a fraction of a
# millimetre; the roll test allows less than 0.4 mm of that chord.
ROLL_HEEL = 12
ROLL_TOE = 16
ROLL_HEEL_END = 3 / 12
ROLL_TOE_START = 8 / 12
ROLL_SETTLE = 6
SHOE_FRONT = 85
SHOE_BACK = -61
TOE_FRONT = 101

HIP_X_M = HIP_X / 1000
THIGH_M = THIGH / 1000
SHIN_M = SHIN / 1000
SOLE_M = SOLE / 1000
STRIDE_M = STRIDE / 1000
LIFT_M = LIFT / 1000


def loc_mm(x, y, z):
    return [round(v * 0.001, 7) for v in (x, y, z)]


def rot(x, y, z=0.0):
    return [round(x, 6), round(y, 6), round(z, 6)]


class Part:
    """Closed lofts. Caps are triangle fans so tangents can be generated."""

    def __init__(self, name, location, parent=None):
        self.mesh = {
            "kind": "mesh", "name": name, "location": loc_mm(*location),
            "verts": [], "faces": [], "material_slots": [], "face_materials": [],
            "sharp_angle_deg": 50,
        }
        if parent:
            self.mesh["parent"] = parent

    def solid(self, material, rings):
        slots = self.mesh["material_slots"]
        if material not in slots:
            slots.append(material)
        faces = self.mesh["faces"]
        start = len(faces)
        verts = self.mesh["verts"]

        def cap(indices):
            center = len(verts)
            verts.append([sum(verts[i][k] for i in indices) / len(indices) for k in range(3)])
            faces.extend([center, indices[i - 1], v] for i, v in enumerate(indices))

        previous = None
        for ring in rings:
            indices = list(range(len(verts), len(verts) + len(ring)))
            verts.extend(loc_mm(*p) for p in ring)
            if previous is None:
                cap(indices[::-1])
            else:
                for i in range(len(indices)):
                    faces.append([previous[i - 1], previous[i], indices[i], indices[i - 1]])
            previous = indices
        cap(previous)
        self.mesh["face_materials"].extend([slots.index(material)] * (len(faces) - start))

    def turned(self, material, profile, x=0, y=0, z=0, *, axle=False, sides=8):
        def point(radius, height, angle):
            u, v = radius * cos(angle), radius * sin(angle)
            return (x + u, y + height, z - v) if axle else (x + u, y + v, z + height)

        step = 2 * pi / sides
        self.solid(material, [[point(radius, height, step * i) for i in range(sides)] for height, radius in profile])

    def rounded(self, material, center, size, radius, bevel=0, steps=2):
        x, y, z = center
        w, d, h = (v / 2 for v in size)
        levels = [(-h, bevel), (h, bevel)]
        if bevel:
            levels[1:1] = [(-h + bevel, 0), (h - bevel, 0)]
        rings = []
        for level, inset in levels:
            ring = []
            for quadrant, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
                for j in range(steps + 1):
                    angle = (quadrant + j / steps) * pi / 2
                    ring.append((x + sx * (w - radius) + (radius - inset) * cos(angle),
                                 y + sy * (d - radius) + (radius - inset) * sin(angle), z + level))
            rings.append(ring)
        self.solid(material, rings)

    def box(self, material, center, size, radius=4, bevel=0, steps=2):
        radius = min(radius, *(component * 0.45 for component in size))
        if bevel:
            bevel = min(bevel, min(size) * 0.4)
        self.rounded(material, center, size, max(radius, 0.4), bevel, steps)

    def taper(self, material, length, root, tip, sides=8):
        # Loft toward +Z so the shell's signed volume stays positive.
        self.turned(material, [
            (-length, tip),
            (-length * 0.6, (root + tip) * 0.46),
            (-length * 0.14, root * 0.94),
            (0, root),
        ], sides=sides)

    def globe(self, material, center, radius, sides=8, rings=3):
        x, y, z = center
        profile = []
        for i in range(rings + 1):
            angle = -pi / 2 + pi * i / rings
            profile.append((radius * sin(angle), max(abs(radius * cos(angle)), radius * 0.14)))
        self.turned(material, profile, x=x, y=y, z=z, sides=sides)


def motion_t(frame):
    """Walk phase and wave envelope phase. Endpoints are exactly zero."""
    if frame <= WALK_END:
        return ((frame - 1) % CYCLE) / CYCLE, 0.0
    step = frame - WALK_END
    if step >= CYCLE:
        return 0.0, 0.0
    return 0.0, step / CYCLE


def foot_state(t, phase):
    """Ankle y/z in metres and the foot's world X pitch. u<=0.5 is planted."""
    u = (t + phase) % 1.0
    if u <= 0.5:
        span = u / 0.5
        return STRIDE_M * (1 - 2 * span), SOLE_M, 0.0
    span = (u - 0.5) / 0.5
    lift = sin(pi * span)
    return STRIDE_M * (-1 + 2 * span), SOLE_M + LIFT_M * lift, -radians(PITCH) * lift


def _smooth(u):
    """Zero slope at both ends, so a plant can meet the swing without a corner."""
    u = 0.0 if u < 0.0 else 1.0 if u > 1.0 else u
    return u * u * (3.0 - 2.0 * u)


@cache
def shoe_pivots():
    """Heel and toe on the sole, measured from the ankle and ball meshes.

    Points are ankle-local metres. The heel is the rearmost sole vertex and
    the toe is the foremost. ``points`` includes every shoe vertex, so a
    pitched pose can be tested for ground clearance.
    """
    layout = joints()
    ankle_at = layout["Ankle_L"][0]
    ankle = Part("Ankle_L", ankle_at)
    fill(ankle, "Ankle_L")
    ball_at = layout["Ball_L"][0]
    ball = Part("Ball_L", ball_at, "Ankle_L")
    fill(ball, "Ball_L")
    ankle_basis = loc_mm(*ankle_at)
    ball_basis = loc_mm(*ball_at)
    offset = [ball_basis[i] - ankle_basis[i] for i in range(3)]
    points = [(vert[1], vert[2]) for vert in ankle.mesh["verts"]]
    points.extend((vert[1] + offset[1], vert[2] + offset[2]) for vert in ball.mesh["verts"])
    floor = min(point[1] for point in points)
    sole = [point for point in points if point[1] <= floor + 1e-6]
    heel = min(sole, key=lambda point: point[0])
    toe = max(sole, key=lambda point: point[0])
    if toe[0] - heel[0] < 0.05 or abs(heel[1] - toe[1]) > 1e-4:
        raise RuntimeError(f"shoe contacts are not a planted sole: heel {heel} toe {toe}")
    return {"heel": heel, "toe": toe, "points": points}


def _stance_roll(span, amount=1.0):
    """Plant the measured contact. The body travels two strides across stance."""
    shoe = shoe_pivots()
    heel, toe = shoe["heel"], shoe["toe"]
    if span < ROLL_HEEL_END:
        pitch = radians(ROLL_HEEL) * (1.0 - _smooth(span / ROLL_HEEL_END))
        contact = heel
    elif span > ROLL_TOE_START:
        pitch = -radians(ROLL_TOE) * _smooth((span - ROLL_TOE_START) / (1.0 - ROLL_TOE_START))
        contact = toe
    else:
        pitch, contact = 0.0, heel
    pitch *= amount
    # World-fixed on this vertex: body position slides back at the cycle speed.
    contact_y = STRIDE_M + contact[0] - 2.0 * STRIDE_M * span
    ankle_y = contact_y - contact[0] * cos(pitch) + contact[1] * sin(pitch)
    ankle_z = -contact[0] * sin(pitch) - contact[1] * cos(pitch)
    return ankle_y, ankle_z, pitch


def foot_roll(t, phase):
    """Heel strike, flat sole, toe-off, then a swing whose world speed matches.

    ``u <= 0.5`` is stance, matching ``foot_state``. The swing eases from the
    toe-off ankle toward the next heel strike plus one body-travel of two
    strides, then subtracts that travel. The blend is flat at both ends, so
    the remaining horizontal speed is the plant's and world speed is continuous.
    """
    u = (t + phase) % 1.0
    if u <= 0.5:
        return _stance_roll(u / 0.5)
    span = (u - 0.5) / 0.5
    start = _stance_roll(1.0)
    end = _stance_roll(0.0)
    weight = _smooth(span)
    lift = LIFT_M * sin(pi * span) ** 2
    return (
        start[0] + (end[0] + 2.0 * STRIDE_M - start[0]) * weight - 2.0 * STRIDE_M * span,
        start[1] + (end[1] - start[1]) * weight + lift,
        start[2] + (end[2] - start[2]) * weight,
    )


def rolled_foot(frame, phase):
    """Walk roll, then Wave pitches eased to zero about the seam contacts."""
    if frame <= WALK_END:
        return foot_roll(motion_t(frame)[0], phase)
    settle = _smooth(min(frame - WALK_END, WAVE_END - frame) / ROLL_SETTLE)
    return _stance_roll(phase / .5, 1 - settle)


def leg_angles(hip_z, ankle_y, ankle_z, pitch, lean):
    """Local X degrees. The knee bends toward +Y. lean is the pelvis pitch."""
    dy = ankle_y
    dz = ankle_z - hip_z
    distance = hypot(dy, dz)
    reach = THIGH_M + SHIN_M
    if distance >= reach - 1e-4:
        raise RuntimeError(f"leg reach {distance:.4f} m exceeds {reach:.4f} m")
    direction = atan2(dy, -dz)
    cosine = (THIGH_M * THIGH_M + distance * distance - SHIN_M * SHIN_M) / (2 * THIGH_M * distance)
    cosine = max(-1.0, min(1.0, cosine))
    thigh_world = direction + acos(cosine)
    knee_y = THIGH_M * sin(thigh_world)
    knee_z = hip_z - THIGH_M * cos(thigh_world)
    shin_world = atan2(ankle_y - knee_y, -(ankle_z - knee_z))
    return (
        degrees(thigh_world - lean),
        degrees(shin_world - thigh_world),
        degrees(pitch - shin_world),
    )


def channels_at(frame, roll=False):
    """Parent-local channels for one integer frame."""
    t, wave_s = motion_t(frame)
    envelope = sin(pi * wave_s) ** 2
    wag = sin(4 * pi * wave_s)
    lean_deg = 3.5 + 2.5 * sin(2 * pi * t)
    lean = radians(lean_deg)
    pelvis_z = (HIP_LOW + BOB * sin(2 * pi * t) ** 2) / 1000
    out = {
        "Pelvis": {"location": [0, 0, round(pelvis_z, 7)], "rotation_degrees": rot(lean_deg, 0, 0)},
        "Spine": {"rotation_degrees": rot(-0.5 * lean_deg, -2 * sin(2 * pi * t), 0)},
        "Head": {"rotation_degrees": rot(-2 * sin(4 * pi * t) - 7 * envelope, 0, 0)},
        "Lock": {"rotation_degrees": rot(0, 12 * sin(4 * pi * t) + 8 * envelope * sin(6 * pi * wave_s), 0)},
        "Bag": {"rotation_degrees": rot(7 * sin(2 * pi * t), 0, 4 * sin(2 * pi * t))},
        "Scarf": {"rotation_degrees": rot(0, 0, 8 * sin(2 * pi * t))},
    }
    smile = 18 * envelope
    attend = 7 * envelope
    for side, phase, sign in ((-1, 0.0, "L"), (1, 0.5, "R")):
        if roll:
            ankle_y, ankle_z, pitch = rolled_foot(frame, phase)
        else:
            ankle_y, ankle_z, pitch = foot_state(t, phase)
        hip, knee, ankle = leg_angles(pelvis_z, ankle_y, ankle_z, pitch, lean)
        out[f"Hip_{sign}"] = {"rotation_degrees": rot(hip, 0, 0)}
        out[f"Knee_{sign}"] = {"rotation_degrees": rot(knee, 0, 0)}
        out[f"Ankle_{sign}"] = {"rotation_degrees": rot(ankle, 0, 0)}
        brow = joints()[f"Brow_{sign}"][0]
        out[f"Brow_{sign}"] = {"location": loc_mm(brow[0], brow[1], brow[2] + attend)}
    out["Mouth_L"] = {"rotation_degrees": rot(0, smile, 0)}
    out["Mouth_R"] = {"rotation_degrees": rot(0, -smile, 0)}

    swing = 24 * cos(2 * pi * t)
    elbow = 22 + 6 * cos(2 * pi * t)
    # Left foot is forward at t=0, so the free arm is back (negative X) and,
    # during the wave, rises toward -X (positive Y on a down-hanging limb).
    raise_arm = 1 - (1 - envelope) ** 3
    out["Shoulder_L"] = {"rotation_degrees": rot(-swing * (1 - raise_arm), 9 + 101 * raise_arm, 0)}
    out["Elbow_L"] = {"rotation_degrees": rot(elbow * (1 - raise_arm), (59 + 19 * wag) * raise_arm, 0)}
    out["Wrist_L"] = {"rotation_degrees": rot(-8 * cos(2 * pi * t), 32 * raise_arm * wag)}
    out["Shoulder_R"] = {"rotation_degrees": rot(swing, 0, 0)}
    out["Elbow_R"] = {"rotation_degrees": rot(elbow, 0, 0)}
    out["Wrist_R"] = {"rotation_degrees": rot(8 * cos(2 * pi * t), 0, 0)}
    return out


def joints():
    """Bind pivots in millimetres and their parents. Origins are the hinges."""
    left, right = -1, 1
    items = {
        "Pelvis": ((0, 0, HIP_Z), None),
        "Spine": ((0, 0, 980), "Pelvis"),
        "Chest": ((0, 0, 1140), "Spine"),
        "Neck": ((0, 0, 1320), "Chest"),
        "Head": ((0, 0, 1400), "Neck"),
        "Hair": ((0, 0, 1400), "Head"),
        "Cap": ((0, 0, 1400), "Head"),
        "Lock": ((-94, 58, 1580), "Head"),
        "Mouth": ((0, 104, 1444), "Head"),
        "Eyes": ((0, 104, 1503), "Head"),
        "Bag": ((-105, 104, 1260), "Chest"),
        "Scarf": ((50, 101, 1335), "Chest"),
        "SocketHat": ((0, 18, 1644), "Head"),
        "SocketTag": ((-97, 156, 1045), "Bag"),
    }
    for side, sign in ((left, "L"), (right, "R")):
        hip = (side * HIP_X, 0, HIP_Z)
        knee = (side * HIP_X, 0, HIP_Z - THIGH)
        ankle = (side * HIP_X, 0, ANKLE_Z)
        shoulder = (side * 156, 8, 1220)
        elbow = (side * 156, 8, 960)
        wrist = (side * 156, 8, 730)
        items[f"Hip_{sign}"] = (hip, "Pelvis")
        items[f"Knee_{sign}"] = (knee, f"Hip_{sign}")
        items[f"Ankle_{sign}"] = (ankle, f"Knee_{sign}")
        items[f"Ball_{sign}"] = ((ankle[0], 68, 0), f"Ankle_{sign}")
        items[f"Contact_{sign}"] = ((ankle[0], 0, 0), f"Ankle_{sign}")
        items[f"Shoulder_{sign}"] = (shoulder, "Chest")
        items[f"Elbow_{sign}"] = (elbow, f"Shoulder_{sign}")
        items[f"Wrist_{sign}"] = (wrist, f"Elbow_{sign}")
        items[f"Brow_{sign}"] = ((side * 42, 104, 1534), "Head")
        items[f"Ear_{sign}"] = ((side * 101, 4, 1494), "Head")
        items[f"Mouth_{sign}"] = ((side * 12, 104, 1444), "Head")
    items["Parcel"] = ((156, 50, 678), "Wrist_R")
    items["SocketGrip"] = ((156, 50, 678), "Parcel")
    return items


def fill(part, name):
    side = -1 if name.endswith("_L") else 1
    kind = name.split("_", 1)[0]
    if name == "Pelvis":
        part.box("Wool", (0, 0, 16), (285, 195, 188), 30, 6)
        part.box("Leather", (0, 0, 78), (293, 201, 30), 12, 2)
        part.turned("Brass", [(-3, 12), (3, 12)], y=102, z=78, axle=True, sides=8)
    elif name == "Spine":
        part.box("Wool", (0, 3, 20), (238, 148, 276), 30, 8)
        for height in (-35, 19, 73):
            part.turned("Brass", [(-2, 7), (2, 7)], y=78, z=height, axle=True)
    elif name == "Chest":
        part.box("Wool", (0, 8, 72), (286, 164, 196), 38, 13)
        part.box("Poppy", (0, 8, 194), (204, 190, 72), 53, 14)
        part.box("Poppy", (0, 11, 222), (196, 182, 40), 54, 9)
        part.box("Leather", (-105, 67, 138), (22, 82, 50), 7, 4)
        for height in (36, 74, 112):
            part.turned("Brass", [(-2, 6.5), (2, 6.5)], y=90, z=height, axle=True, sides=6)
    elif name == "Neck":
        part.turned("Clay", [(-18, 42), (64, 43), (96, 38)], sides=8)
    elif name == "Head":
        part.box("Clay", (0, 4, 87), (204, 198, 211), 51, 22, steps=4)
        part.box("Clay", (0, 110, 74), (22, 26, 25), 7, 4)
    elif name == "Hair":
        part.box("Ink", (0, -42, 102), (215, 142, 185), 36, 16)
        part.box("Ink", (0, 57, 171), (200, 103, 44), 18, 5)
    elif name == "Cap":
        part.turned("Wool", [(176, 113), (220, 132), (234, 116), (244, 80)], sides=16)
        part.turned("Leather", [(173, 114), (192, 122)], sides=16)
        part.box("Wool", (0, 112, 170), (205, 120, 14), 32, 4)
        part.turned("Brass", [(-6, 16), (4, 16)], y=126, z=210, axle=True, sides=12)
    elif name == "Lock":
        part.turned("Ink", [(-108, 3.5), (-46, 10), (0, 13)], sides=6)
    elif name == "Mouth":
        part.box("Ink", (0, 0, 0), (26, 8, 10), 2, 0, steps=1)
    elif kind == "Mouth":
        part.box("Ink", (side * 10, 0, 0), (20, 8, 9), 2, 0, steps=1)
    elif name == "Eyes":
        for x in (-42, 42):
            part.box("Ink", (x, 0, 0), (17, 10, 31), 4, 2)
        verts = part.mesh["verts"]
        part.mesh["morph_targets"] = [
            {"name": label, "deltas": [{"vertex": i, "offset": offset(v)} for i, v in enumerate(verts)],
             "keyframes": [{"frame": frame, "value": weight} for frame, weight in keys]}
            for label, offset, keys in [
                ("Blink", lambda v: [0, 0, -.89 * v[2]],
                 [(1, 0), (9, 0), (10, 1), (12, 0), (25, 0), (29, 0), (30, 1), (32, 0), (49, 0)]),
                ("Glance", lambda v: [-.009, 0, 0], [(1, 0), (25, 0), (31, 1), (43, 1), (49, 0)]),
            ]
        ]
    elif kind == "Brow":
        part.box("Ink", (0, 0, 0), (36, 8, 8), 2, 0, steps=1)
    elif kind == "Ear":
        part.box("Clay", (side * 6, 0, 0), (18, 28, 40), 4, 1, steps=1)
    elif kind == "Hip":
        part.taper("Ink", THIGH + 12, 58, 50)
    elif kind == "Knee":
        part.globe("Ink", (0, 0, 0), 49)
        part.taper("Ink", SHIN + 8, 49, 34)
        part.turned("Leather", BOOT_PROFILE)
    elif kind == "Ankle":
        part.box("Ink", (0, 12, -94), (104, 146, 12), 5, 1)
        part.box("Leather", (0, 14, -45), (99, 142, 91), 26, 10)
    elif kind == "Ball":
        part.box("Leather", (0, 11, 29), (95, 44, 58), 16, 7)
    elif kind == "Shoulder":
        part.globe("Wool", (0, 0, 0), 60)
        part.taper("Wool", 270, 59, 42)
    elif kind == "Elbow":
        part.globe("Wool", (0, 0, 0), 42)
        part.taper("Wool", 230, 41, 36)
        part.turned("Leather", [(-232, 40), (-192, 41)], sides=8)
    elif kind == "Wrist":
        part.box("Clay", (0, 10, -32), (62, 41, 88), 16, 10)
        part.box("Clay", (side * -30, 18, -26), (24, 25, 45), 8, 4)
    elif name == "Bag":
        part.box("Leather", (0, 0, -72), (23, 14, 274), 3, 0, steps=1)
        part.box("Leather", (8, 12, -268), (132, 62, 168), 10, 3)
        part.box("Leather", (8, 40, -198), (122, 14, 72), 4, 1)
        part.turned("Brass", [(-2, 8), (2, 8)], x=8, y=48, z=-210, axle=True, sides=8)
    elif name == "Parcel":
        part.box("Paper", (0, 26, 0), (134, 94, 98), 4, 1)
        part.box("Poppy", (0, 26, 0), (136, 96, 10), 2, 0, steps=1)
        part.box("Poppy", (0, 26, 0), (10, 98, 100), 2, 0, steps=1)
    elif name == "Scarf":
        part.box("Poppy", (0, 4, -88), (59, 22, 208), 8, 4)
        for z in (-165, -176):
            part.box("Paper", (0, 4, z), (60, 24, 5), 2, 0, steps=1)


def _foot_fk(pelvis_z, lean, hip, knee, ankle):
    """World ankle y/z and sole pitch from stored X degrees."""
    hip_sum = lean + hip
    knee_sum = hip_sum + knee
    foot = knee_sum + ankle
    hip_r, knee_r, foot_r = radians(hip_sum), radians(knee_sum), radians(foot)
    knee_y = THIGH_M * sin(hip_r)
    knee_z = pelvis_z - THIGH_M * cos(hip_r)
    return knee_y + SHIN_M * sin(knee_r), knee_z - SHIN_M * cos(knee_r), foot_r


def validate(tracks, roll=False):
    """Rebuild each ankle from stored degrees and reject a missed plant or a dip.

    The check is at authored keys. Linear chords between rolled keys are left
    to the roll test, which allows less than 0.4 mm under the sole.
    """
    keyed = {track["target"]: track["keyframes"] for track in tracks}
    points = shoe_pivots()["points"] if roll else [
        (y / 1000, -SOLE_M) for y in (0, SHOE_BACK, SHOE_FRONT, TOE_FRONT)]
    worst = 0.0
    lowest = 1.0

    def at(name, frame):
        for key in keyed[name]:
            if key["frame"] == frame:
                return key
        raise KeyError((name, frame))

    for frame in range(1, WAVE_END + 1):
        t, _ = motion_t(frame)
        pelvis = at("Pelvis", frame)
        lean = pelvis["rotation_degrees"][0]
        _, _, pelvis_z = pelvis["location"]
        for side, phase, sign in ((-1, 0.0, "L"), (1, 0.5, "R")):
            if roll:
                ankle_y, ankle_z, pitch = rolled_foot(frame, phase)
            else:
                ankle_y, ankle_z, pitch = foot_state(t, phase)
            got_y, got_z, foot_r = _foot_fk(
                pelvis_z, lean,
                at(f"Hip_{sign}", frame)["rotation_degrees"][0],
                at(f"Knee_{sign}", frame)["rotation_degrees"][0],
                at(f"Ankle_{sign}", frame)["rotation_degrees"][0],
            )
            worst = max(worst, hypot(got_y - ankle_y, got_z - ankle_z))
            if abs(foot_r - pitch) > 1e-3:
                raise RuntimeError(f"frame {frame} {sign} pitch {degrees(foot_r):.4f} != {degrees(pitch):.4f}")
            floor = min(got_z + y * sin(foot_r) + z * cos(foot_r) for y, z in points)
            lowest = min(lowest, floor)
            if floor < -1e-4 or ((t + phase) % 1.0 <= .5 and abs(floor) > 2e-4):
                raise RuntimeError(f"frame {frame} {sign} sole {floor * 1000:.3f} mm")
        pose = {name: {k: v for k, v in at(name, frame).items() if k != "frame"} for name in keyed}
        if frame in (1, WALK_END, WAVE_END):
            pose_id = json.dumps(pose, sort_keys=True)
            if frame == 1:
                loop_pose = pose_id
            elif pose_id != loop_pose:
                raise RuntimeError(f"frame {frame} does not match the loop pose")
    if worst > 2e-4:
        raise RuntimeError(f"ankle target error {worst * 1000:.3f} mm")
    return {"ankle_error_mm": round(worst * 1000, 4), "lowest_sole_mm": round(lowest * 1000, 4)}


def assert_soles(objects):
    for name, low, high in (("Ankle_L", -0.100002, -0.0999), ("Ankle_R", -0.100002, -0.0999),
                            ("Ball_L", -1e-5, 1e-4), ("Ball_R", -1e-5, 1e-4)):
        verts = next(obj["verts"] for obj in objects if obj["name"] == name)
        zmin = min(vert[2] for vert in verts)
        if not low <= zmin <= high:
            raise RuntimeError(f"{name} sole z {zmin} outside {low}..{high}")


def coat_tail(document, posed):
    """Loft a lined wool panel, pin its yoke to the back of the pelvis and animate the hem."""
    part = Part("CoatTail", (0, 0, 0))
    # Height above hip, depth, half width/thickness, locked joint contributions.
    stations = [
        (-240, -172, 12, 4.5, {"Tip": .78, "Tail": .22}),
        (-190, -156, 24, 5.5, {"Tip": .46, "Tail": .40, "Hem": .14}),
        (-140, -140, 38, 6, {"Tail": .58, "Hem": .30, "Tip": .12}),
        (-90, -126, 52, 6.5, {"Hem": .52, "Tail": .33, "Waist": .15}),
        (-35, -116, 64, 6.5, {"Hem": .62, "Waist": .38}),
        (30, -103, 68, 5.5, {"Waist": 1}),
    ]
    rings, locks = [], []
    for dz, y, w, t, weights in stations:
        rings.append([(x, y + depth, HIP_Z + dz) for x, depth in
                      ((w, -t), (w, t), (0, t), (-w, t), (-w, -t), (0, -t))])
        # Include both cap centers in their station's weight lock.
        locks.append({"vertices": [], "weights": weights})
    part.solid("Wool", rings)
    for index, (_, _, z) in enumerate(part.mesh["verts"]):
        row = next(i for i, ring in enumerate(rings) if ring[0][2] == round(z * 1000))
        locks[row]["vertices"].append(index)
    part.mesh["material_slots"].append("Poppy")
    for i, face in enumerate(part.mesh["faces"]):
        # Red lining on the inner side and a contrasting tip.
        if (len(face) == 4 and i % 6 in (2, 3)) or i < 6:
            part.mesh["face_materials"][i] = 1

    def at(y, z):
        return loc_mm(0, y, HIP_Z + z)

    bones = [
        {"name": "Waist", "head": at(0, 0), "tail": at(50, 0)},
        {"name": "Hem", "head": at(-113, 0), "tail": at(-128, -90), "parent": "Waist"},
        {"name": "Tail", "head": at(-128, -90), "tail": at(-150, -170), "parent": "Hem", "connected": True},
        {"name": "Tip", "head": at(-150, -170), "tail": at(-174, -245), "parent": "Tail", "connected": True},
    ]
    poses = []
    for frame, channels in posed.items():
        walk, wave = motion_t(frame)
        swing = sin(2 * pi * walk)
        flutter = 5 * sin(pi * wave) ** 2 * sin(2 * pi * wave)
        pelvis = channels["Pelvis"]
        offset = round(pelvis["location"][2] - HIP_Z / 1000, 7)
        poses.append({"frame": frame, "poses": {
            "Waist": {"location": [0, 0, offset], "rotation_degrees": pelvis["rotation_degrees"]},
            "Hem": {"rotation_degrees": rot(8 * swing, 0)},
            "Tail": {"rotation_degrees": rot(7 * swing, 0)},
            "Tip": {"rotation_degrees": rot(6 * swing + flutter, 0)},
        }})
    document["objects"].append(part.mesh)
    document["rigs"] = [{"name": "SableCoat", "bones": bones, "poses": poses, "interpolation": "LINEAR",
                         "bindings": [{"mesh": "CoatTail", "method": "envelope", "max_influences": 3,
                                       "weight_locks": locks}]}]
    document["runtime"]["nodes"].append({"name": "CoatTail", "id": "sable.coattail",
                                         "components": {"game:deform": {"root": "Waist"}}})


def recipe(roll=False, coat=False):
    if ANKLE_Z != SOLE:
        raise RuntimeError("straight bind must put the ankle one sole-drop above the ground")
    posed = {frame: channels_at(frame, roll) for frame in range(1, WAVE_END + 1)}
    order = list(posed[1])
    tracks = []
    for name in order:
        keys = []
        for frame in range(1, WAVE_END + 1):
            keys.append({"frame": frame, **posed[frame][name]})
        tracks.append({
            "type": "keyframes", "target": name, "interpolation": "LINEAR", "keyframes": keys,
            "frame_start": 1, "frame_end": WAVE_END,
        })
    stats = validate(tracks, roll)

    objects = []
    layout = joints()
    empties = {"Contact_L", "Contact_R", "SocketGrip", "SocketHat", "SocketTag"}
    for name, (location, parent) in layout.items():
        if name in empties:
            obj = {"kind": "empty", "name": name, "location": loc_mm(*location)}
            if parent:
                obj["parent"] = parent
            objects.append(obj)
            continue
        part = Part(name, location, parent)
        fill(part, name)
        if not part.mesh["faces"]:
            raise RuntimeError(f"{name} has no faces")
        objects.append(part.mesh)
    assert_soles(objects)

    sockets = {
        "SocketGrip": {"game:socket": {"accepts": "parcel"}},
        "SocketHat": {"game:socket": {"accepts": "hat"}},
        "SocketTag": {"game:socket": {"accepts": "tag"}},
    }
    contacts = {
        "Contact_L": {"game:contact": {"side": "left", "surface": "sole"}},
        "Contact_R": {"game:contact": {"side": "right", "surface": "sole"}},
    }
    document = {
        "schema_version": "1.0", "name": "Sable", "units": "meters",
        "objects": objects,
        "materials": {
            "Clay": {"pbr": {"base_color": [.55, .34, .26, 1], "roughness": .58}},
            "Wool": {"pbr": {"base_color": [.045, .20, .22, 1], "roughness": .74}},
            "Poppy": {"pbr": {"base_color": [.76, .065, .026, 1], "roughness": .83}},
            "Ink": {"pbr": {"base_color": [.012, .011, .016, 1], "roughness": .42}},
            "Leather": {"pbr": {"base_color": [.26, .09, .04, 1], "roughness": .5}},
            "Paper": {"pbr": {"base_color": [.64, .52, .32, 1], "roughness": .72}},
            "Brass": {"pbr": {"base_color": [.58, .34, .1, 1], "roughness": .3, "metallic": .86}},
        },
        "animation": tracks,
        "runtime": {
            "scene": {"id": "sable", "components": {
                "game:actor": {"kind": "courier", "name": "Sable"},
                "game:expressions": {"node": "sable.eyes", "targets": ["Blink", "Glance"]},
                "game:locomotion": {"Walk": {"translation_m_yup": [0, 0, -4 * STRIDE_M],
                                             "stance_phase": {"L": [0, .5], "R": [.5, 1]}}},
                "game:clips": {"Walk": [1, WALK_END], "Wave": [WALK_END, WAVE_END]},
            }},
            "nodes": [{
                "name": obj["name"],
                "id": "sable." + obj["name"].lower(),
                "components": {**sockets.get(obj["name"], {}), **contacts.get(obj["name"], {})},
            } for obj in objects],
        },
    }
    if roll:
        shoe = shoe_pivots()
        stats["roll"] = {
            "heel_ankle_local_m_yup": [0, shoe["heel"][1], -shoe["heel"][0]],
            "toe_ankle_local_m_yup": [0, shoe["toe"][1], -shoe["toe"][0]],
            "flat_stance_fraction": [ROLL_HEEL_END, ROLL_TOE_START],
            "wave_flat_frames": [WALK_END + ROLL_SETTLE, WAVE_END - ROLL_SETTLE],
        }
    document["runtime"]["scene"]["components"]["game:motion"] = stats
    if coat:
        coat_tail(document, posed)
    return document


def style_requests(directory):
    """MCP style arguments for a screen-printed evening palette, one ramp per finish."""
    ramps = {
        "Clay": ("81464e", "c77560", "f4ac7e", "ffe1b5"),
        "Wool": ("162640", "17495a", "207778", "5cafa0"),
        "Poppy": ("842c48", "bc3c37", "f16337", "ffa84c"),
        "Ink": ("141426", "232036", "382d42", "544258"),
        "Leather": ("47253b", "713739", "aa5736", "de8850"),
        "Paper": ("845244", "bc8157", "e9b976", "ffdf9d"),
        "Brass": ("9e4936", "d88236", "ffbc3e", "fff4a2"),
    }
    return {
        name: {"profile": "toon", "bands": 4, "name": name, "output_dir": directory,
               "palette": [[c / 255 for c in bytes.fromhex(hex_rgb)] for hex_rgb in colors],
               "wrap": .32, "rim": .13, "rim_power": 3.5, "highlight": .38 if name == "Brass" else .025}
        for name, colors in ramps.items()
    }


def triangle_count(document):
    count = 0
    for obj in document["objects"]:
        for face in obj.get("faces", ()):
            count += max(len(face) - 2, 0)
    return count


def _profile_pins(verts):
    """Protect the outline at both ends and three wide rings of a loft."""
    rings = {}
    for i, (_, _, z) in enumerate(verts):
        rings.setdefault(round(z, 3), []).append(i)
    widest = sorted(rings, key=lambda z: max(hypot(*verts[i][:2]) for i in rings[z]), reverse=True)
    pins = set()
    for z in {min(rings), max(rings), *widest[:3]}:
        for spoke in range(8):
            x, y = cos(spoke * pi / 4), sin(spoke * pi / 4)
            pins.add(max(rings[z], key=lambda i: x * verts[i][0] + y * verts[i][1]))
    return sorted(pins)


def lod_request(document, source, output):
    """Reduce the actual courier's rigid parts without detaching a skinned coat."""
    # Spend more of the 60% budget on the outline, less on the partially
    # concealed ears and neck. Each pair is (ratio, error_limit).
    policy = {
        "Chest": (.52, .06), "Pelvis": (.48, .06), "Spine": (.35, .06),
        "Cap": (.59, .06), "Bag": (.64, .06), "Scarf": (.50, .06), "Hair": (.48, .06),
        "Knee": (.60, .05), "Hip": (.50, .09), "Neck": (.42, .08), "Ear": (.38, .07),
        "Shoulder": (.35, .06), "Elbow": (.35, .06), "Ankle": (.72, .02), "Ball": (.72, .02),
        "Eyes": (.70, .025), "Parcel": (.75, .03),
    }
    bound = {b["mesh"] for rig in document.get("rigs", []) for b in rig.get("bindings", [])}
    parts = []
    for part in document["objects"]:
        if part["kind"] != "mesh" or part["name"] in bound:
            continue
        name = part["name"]
        kind = name.removesuffix("_L").removesuffix("_R")
        ratio, error = policy.get(kind, (.55, .04))
        request = {"name": name, "ratio": ratio, "error_limit": error}
        if kind in {"Ankle", "Ball"}:
            floor = min(z for x, y, z in part["verts"])
            request["protect"] = [i for i, vert in enumerate(part["verts"]) if vert[2] <= floor + 1e-5]
        elif kind in {"Chest", "Pelvis", "Cap", "Bag"}:
            request["protect"] = _profile_pins(part["verts"])
            if kind == "Pelvis" and "CoatTail" in bound:
                # The belt projects farther than the wool. Silhouette pins
                # alone miss all four corners of the panel under the yoke.
                wool = part["material_slots"].index("Wool")
                vertices = {i for face, slot in zip(part["faces"], part["face_materials"]) if slot == wool for i in face}
                back = min(part["verts"][i][1] for i in vertices)
                pins = {i for i in vertices if part["verts"][i][1] == back}
                request["protect"] = sorted(pins.union(request["protect"]))
        elif kind == "Hip":
            # Collapsing a thigh end ring exposes the knee through the cuff.
            heights = [z for _, _, z in part["verts"]]
            ends = (min(heights), max(heights))
            request["protect"] = [i for i, z in enumerate(heights) if z in ends]
        elif kind == "Knee":
            rims = (0, BOOT_PROFILE[0][0] / 1000, BOOT_PROFILE[-1][0] / 1000)
            request["protect"] = [i for i, vert in enumerate(part["verts"]) if vert[2] in rims]
            request["max_deviation"] = .012
        parts.append(request)
    return {"filepath": str(source), "output": str(output), "frames": [1, 10, 13, 19, 31, 43],
            "parts": parts, "small_material_triangles": 24}


if __name__ == "__main__":
    if sys.argv[1:2] == ["--styles"]:
        if len(sys.argv) != 3:
            sys.exit("Usage: courier.py --styles OUTPUT_DIR")
        print(json.dumps(style_requests(sys.argv[2]), separators=(",", ":")))
        sys.exit(0)
    if sys.argv[1:2] == ["--lod-request"]:
        if len(sys.argv) != 4:
            sys.exit("Usage: courier.py --lod-request SOURCE.blinder.json OUTPUT.blinder.json")
        with open(sys.argv[2], encoding="utf-8") as source:
            spec = json.load(source)
        print(json.dumps(lod_request(spec, *sys.argv[2:]), separators=(",", ":")))
        sys.exit(0)
    spec = recipe(roll="--roll" in sys.argv[1:], coat="--coat" in sys.argv[1:])
    if "--audit" in sys.argv:
        motion = spec["runtime"]["scene"]["components"]["game:motion"]
        print(f"triangles {triangle_count(spec)}")
        print(f"objects {len(spec['objects'])} tracks {len(spec['animation'])}")
        print(f"ankle error {motion['ankle_error_mm']} mm, lowest sole {motion['lowest_sole_mm']} mm")
    else:
        print(json.dumps(spec, separators=(",", ":")))

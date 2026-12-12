#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate Pebble, an original stylized river otter, as portable Scene IR.

    python3 quadruped.py > pebble.blinder.json
    python3 quadruped.py --audit

Pebble is a wide-stanced otter pup: russet coat, cream bib, amber eyes, a
long tail, and four paws. Dimensions are metres. The bind pose is Z-up,
facing +Y, with a slight knee bend so the trot has reach. One mesh is
diffusion-skinned to a real armature so the spine, tail, and legs deform
continuously. Walk is frames 1–25 and Idle is frames 25–49. Those three
frames share one double-support pose, so each clip loops.

Limitations:

* The trot is in place. Apply game:locomotion in the engine to travel.
* While a paw is planted its sole stays level. The toe lifts only in swing.
* Weights are automatic diffusion from bone distance, not a painted map.
  Hips and shoulders sit inside the torso so the limbs stay attached.
* A Clock empty holds the scene range. It is not part of the animal.
* Paw contacts are small meshes bone-parented to the toe, not a physics sim.
"""

import json
import sys
from math import acos, atan2, cos, degrees, hypot, pi, radians, sin


WALK_END = 25
IDLE_END = 49
CYCLE = 24

HIP_X = 0.11
HIP_Z = 0.20
ANKLE_Z = 0.046
BEND = 0.05
KNEE_Z = 0.11
BALL = 0.030
TOE = 0.058
STRIDE = 0.034
LIFT = 0.026
DROP = ANKLE_Z

HIND_Y = -0.02
FORE_Y = 0.11


def _round(value, places=6):
    return round(float(value), places)


def _v(x, y, z):
    return (_round(x), _round(y), _round(z))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a):
    length = hypot(a[0], hypot(a[1], a[2]))
    if length < 1e-12:
        raise RuntimeError("zero-length vector")
    return (a[0] / length, a[1] / length, a[2] / length), length


def _mul(a, b):
    return tuple(
        tuple(a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] for j in range(3))
        for i in range(3)
    )


def _apply(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _transpose(m):
    return (
        (m[0][0], m[1][0], m[2][0]),
        (m[0][1], m[1][1], m[2][1]),
        (m[0][2], m[1][2], m[2][2]),
    )


def _rx(angle):
    c, s = cos(angle), sin(angle)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def _rz(angle):
    c, s = cos(angle), sin(angle)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def _bone_basis(direction):
    """Blender vec_roll_to_mat3 at roll 0. Columns are local X, Y, Z."""
    (x, y, z), _ = _norm(direction)
    theta = 1.0 + y
    alt = x * x + z * z
    if theta > 6.1e-3 or alt > 6.25e-8:
        if theta <= 6.1e-3:
            theta = alt * 0.5 + alt * alt * 0.125
        return (
            (1.0 - x * x / theta, x, -x * z / theta),
            (-x, y, -z),
            (-x * z / theta, z, 1.0 - z * z / theta),
        )
    return ((-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0))


def _aim(direction):
    """World orientation whose Y axis is direction and whose X axis is +X."""
    y, _ = _norm(direction)
    z, _ = _norm(_cross((1.0, 0.0, 0.0), y))
    x = _cross(y, z)
    return (
        (x[0], y[0], z[0]),
        (x[1], y[1], z[1]),
        (x[2], y[2], z[2]),
    )


def _euler_xyz(m):
    """Intrinsic XYZ degrees, matching Blender's pose euler."""
    if abs(m[2][0]) < 0.999999:
        x = atan2(m[2][1], m[2][2])
        y = atan2(-m[2][0], hypot(m[2][1], m[2][2]))
        z = atan2(m[1][0], m[0][0])
    else:
        x = atan2(-m[1][2], m[1][1])
        y = -pi / 2 if m[2][0] > 0 else pi / 2
        z = 0.0
    return [_round(degrees(x), 6), _round(degrees(y), 6), _round(degrees(z), 6)]


def _local_from_want(rest, want, parent_rest, parent_pose):
    """Bone-local rotation whose armature-space result is `want`."""
    if parent_pose is None:
        return _mul(_transpose(rest), want)
    return _mul(_transpose(rest), _mul(parent_rest, _mul(_transpose(parent_pose), want)))


def _column(m, index):
    return (m[0][index], m[1][index], m[2][index])


class Mesh:
    def __init__(self, name, location=(0.0, 0.0, 0.0)):
        self.name = name
        self.location = location
        self.verts = []
        self.faces = []
        self.slots = []
        self.face_materials = []

    def solid(self, material, rings):
        if material not in self.slots:
            self.slots.append(material)
        slot = self.slots.index(material)
        start = len(self.faces)
        verts = self.verts

        def cap(indices, reverse):
            center = len(verts)
            acc = [0.0, 0.0, 0.0]
            for index in indices:
                for axis in range(3):
                    acc[axis] += verts[index][axis]
            verts.append([_round(v / len(indices)) for v in acc])
            order = indices[::-1] if reverse else indices
            self.faces.extend([center, order[i - 1], order[i]] for i in range(len(order)))

        previous = None
        for ring in rings:
            indices = list(range(len(verts), len(verts) + len(ring)))
            verts.extend([_round(c) for c in point] for point in ring)
            if previous is None:
                cap(indices, True)
            else:
                for i in range(len(indices)):
                    self.faces.append([previous[i - 1], previous[i], indices[i], indices[i - 1]])
            previous = indices
        cap(previous, False)
        self.face_materials.extend([slot] * (len(self.faces) - start))
        self._outward(start)

    def _outward(self, start):
        volume = 0.0
        for face in self.faces[start:]:
            a = self.verts[face[0]]
            for i in range(1, len(face) - 1):
                b = self.verts[face[i]]
                c = self.verts[face[i + 1]]
                volume += (
                    a[0] * (b[1] * c[2] - b[2] * c[1])
                    - a[1] * (b[0] * c[2] - b[2] * c[0])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])
                )
        if volume < 0:
            self.faces[start:] = [face[::-1] for face in self.faces[start:]]

    def recolor(self, predicate, material):
        chosen = []
        for index, face in enumerate(self.faces):
            acc = [0.0, 0.0, 0.0]
            for vert in face:
                for axis in range(3):
                    acc[axis] += self.verts[vert][axis]
            center = [value / len(face) for value in acc]
            if predicate(center):
                chosen.append(index)
        if not chosen:
            return
        if material not in self.slots:
            self.slots.append(material)
        slot = self.slots.index(material)
        for index in chosen:
            self.face_materials[index] = slot

    def document(self):
        mesh = {
            "kind": "mesh",
            "name": self.name,
            "location": [_round(v) for v in self.location],
            "verts": self.verts,
            "faces": self.faces,
            "sharp_angle_deg": 48,
        }
        if len(self.slots) == 1:
            mesh["material"] = self.slots[0]
        else:
            mesh["material_slots"] = list(self.slots)
            mesh["face_materials"] = list(self.face_materials)
            mesh["material"] = self.slots[0]
        return mesh


def _ring(center, radius, normal, sides, *, scale_z=1.0):
    normal, _ = _norm(normal)
    helper = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
    u, _ = _norm(_cross(helper, normal))
    v = _cross(normal, u)
    step = 2 * pi / sides
    ring = []
    for i in range(sides):
        angle = step * i
        offset = _add(_scale(u, cos(angle) * radius), _scale(v, sin(angle) * radius * scale_z))
        ring.append(_add(center, offset))
    return ring


def _tube(mesh, material, points, radii, sides=8, scale_z=1.0):
    rings = []
    for point, radius in zip(points, radii):
        if len(rings) == 0:
            normal = _sub(points[1], points[0])
        elif point is points[-1]:
            normal = _sub(points[-1], points[-2])
        else:
            index = points.index(point)
            normal = _sub(points[min(index + 1, len(points) - 1)], points[max(index - 1, 0)])
        rings.append(_ring(point, radius, normal, sides, scale_z=scale_z))
    mesh.solid(material, rings)


def _sphere(mesh, material, center, radius, sides=6, bands=4):
    rings = []
    for i in range(1, bands):
        angle = -pi / 2 + pi * i / bands
        rings.append(_ring(
            (center[0], center[1], center[2] + radius * sin(angle)),
            max(abs(radius * cos(angle)), radius * 0.12),
            (0.0, 0.0, 1.0),
            sides,
        ))
    mesh.solid(material, rings)


def phases(frame):
    """Walk phase and idle envelope. Both are exactly zero on the loop frames."""
    if frame <= WALK_END:
        return ((frame - 1) % CYCLE) / CYCLE, 0.0
    step = frame - WALK_END
    if step >= CYCLE:
        return 0.0, 0.0
    return 0.0, step / CYCLE


def foot_delta(t, phase):
    """Along-track offset, lift, and toe-up pitch. u <= 0.5 is planted."""
    u = (t + phase) % 1.0
    if u <= 0.5:
        span = u / 0.5
        return STRIDE * (1.0 - 2.0 * span), 0.0, 0.0
    span = (u - 0.5) / 0.5
    lift = sin(pi * span)
    return STRIDE * (-1.0 + 2.0 * span), LIFT * lift, radians(22) * lift


def _leg_points(hip, ankle, bend):
    dy = ankle[1] - hip[1]
    dz = ankle[2] - hip[2]
    dist = hypot(dy, dz)
    thigh = hypot(BEND, HIP_Z - KNEE_Z)
    shin = hypot(BEND, KNEE_Z - ANKLE_Z)
    reach = thigh + shin
    if dist >= reach - 1e-6:
        raise RuntimeError(f"leg reach {dist:.4f} m exceeds {reach:.4f} m")
    direction = atan2(dy, -dz)
    cosine = (thigh * thigh + dist * dist - shin * shin) / (2 * thigh * dist)
    cosine = max(-1.0, min(1.0, cosine))
    thigh_abs = direction + bend * acos(cosine)
    knee = (
        hip[0],
        hip[1] + thigh * sin(thigh_abs),
        hip[2] - thigh * cos(thigh_abs),
    )
    return knee, thigh, shin


def _skeleton():
    """Rest joints. Legs are slightly bent so a stride still reaches."""
    spine = {
        "Pelvis": ((0.0, -0.05, HIP_Z), (0.0, 0.02, 0.210)),
        "Spine": ((0.0, 0.02, 0.210), (0.0, 0.08, 0.218)),
        "Chest": ((0.0, 0.08, 0.218), (0.0, 0.15, 0.232)),
        "Neck": ((0.0, 0.15, 0.232), (0.0, 0.21, 0.262)),
        "Head": ((0.0, 0.21, 0.262), (0.0, 0.30, 0.248)),
        "Tail1": ((0.0, -0.05, HIP_Z), (0.0, -0.12, 0.182)),
        "Tail2": ((0.0, -0.12, 0.182), (0.0, -0.19, 0.150)),
        "Tail3": ((0.0, -0.19, 0.150), (0.0, -0.26, 0.118)),
        "Tail4": ((0.0, -0.26, 0.118), (0.0, -0.33, 0.092)),
    }
    parents = {
        "Pelvis": None,
        "Spine": "Pelvis",
        "Chest": "Spine",
        "Neck": "Chest",
        "Head": "Neck",
        "Tail1": "Pelvis",
        "Tail2": "Tail1",
        "Tail3": "Tail2",
        "Tail4": "Tail3",
    }
    connected = {name: name not in ("Pelvis", "Tail1") for name in spine}
    legs = {}
    for label, sign, y, bend in (
        ("HL", -1, HIND_Y, 1),
        ("HR", 1, HIND_Y, 1),
        ("FL", -1, FORE_Y, -1),
        ("FR", 1, FORE_Y, -1),
    ):
        hip = (sign * HIP_X, y, HIP_Z)
        knee = (hip[0], hip[1] + bend * BEND, KNEE_Z)
        ankle = (hip[0], hip[1], ANKLE_Z)
        ball = (hip[0], hip[1] + BALL, ANKLE_Z)
        toe = (hip[0], hip[1] + TOE, ANKLE_Z)
        legs[f"Hip_{label}"] = (hip, knee, f"Pelvis" if y == HIND_Y else "Chest", False, bend, label)
        legs[f"Knee_{label}"] = (knee, ankle, f"Hip_{label}", True, bend, label)
        legs[f"Ankle_{label}"] = (ankle, ball, f"Knee_{label}", True, bend, label)
        legs[f"Toe_{label}"] = (ball, toe, f"Ankle_{label}", True, bend, label)
    bones = []
    order = ["Pelvis", "Spine", "Chest", "Neck", "Head", "Tail1", "Tail2", "Tail3", "Tail4"]
    for name in order:
        head, tail = spine[name]
        bones.append({
            "name": name,
            "head": head,
            "tail": tail,
            "parent": parents[name],
            "connected": connected[name],
            "basis": _bone_basis(_sub(tail, head)),
            "bend": 0,
            "paw": None,
        })
    for name, (head, tail, parent, link, bend, paw) in legs.items():
        bones.append({
            "name": name,
            "head": head,
            "tail": tail,
            "parent": parent,
            "connected": link,
            "basis": _bone_basis(_sub(tail, head)),
            "bend": bend,
            "paw": paw,
        })
    return bones


BONES = _skeleton()
BY_NAME = {bone["name"]: bone for bone in BONES}


def _ornament():
    """World-space extra rotation on top of each bone's rest orientation."""
    def at(frame):
        t, u = phases(frame)
        walk = sin(2 * pi * t)
        breath = sin(2 * pi * u)
        wag = sin(2 * pi * u)
        bob = 0.0045 * sin(4 * pi * t) + 0.0025 * breath
        hinge = {
            "Pelvis": radians(3.2) * walk + radians(1.1) * breath,
            "Spine": radians(-2.2) * walk + radians(1.8) * breath,
            "Chest": radians(1.6) * walk,
            "Neck": radians(-1.2) * walk + radians(2.4) * breath,
            "Head": radians(2.2) * walk + radians(-1.6) * breath,
            "Tail1": radians(-5.0) * walk,
            "Tail2": radians(-7.0) * walk,
            "Tail3": radians(-9.0) * walk,
            "Tail4": radians(-11.0) * walk,
        }
        yaw = {
            "Tail1": radians(8) * wag,
            "Tail2": radians(14) * wag,
            "Tail3": radians(20) * wag,
            "Tail4": radians(26) * wag,
        }
        return bob, hinge, yaw
    return at


ORNAMENT = _ornament()


def solve_frame(frame):
    """Parent-local channels plus posed joints for one integer frame."""
    t, _ = phases(frame)
    bob, hinge, yaw = ORNAMENT(frame)
    posed = {}
    channels = {}
    paws = {}
    for bone in BONES:
        parent = posed.get(bone["parent"]) if bone["parent"] else None
        parent_pose = None if parent is None else parent["rot"]
        parent_rest = None if parent is None else BY_NAME[bone["parent"]]["basis"]
        if parent is None:
            head = _add(bone["head"], _apply(bone["basis"], _apply(_transpose(bone["basis"]), (0.0, 0.0, bob))))
        else:
            delta = _mul(parent["rot"], _transpose(parent_rest))
            head = _add(parent["head"], _apply(delta, _sub(bone["head"], BY_NAME[bone["parent"]]["head"])))
        if bone["paw"] and bone["name"].startswith("Hip_"):
            label = bone["paw"]
            phase = 0.0 if label in ("FL", "HR") else 0.5
            dy, lift, pitch = foot_delta(t, phase)
            ankle = (bone["head"][0], bone["head"][1] + dy, ANKLE_Z + lift)
            knee, _, _ = _leg_points(head, ankle, bone["bend"])
            paws[label] = {"hip": head, "knee": knee, "ankle": ankle, "pitch": pitch, "phase": phase}
            want = _aim(_sub(knee, head))
        elif bone["paw"] and bone["name"].startswith("Knee_"):
            paw = paws[bone["paw"]]
            want = _aim(_sub(paw["ankle"], paw["knee"]))
        elif bone["paw"] and bone["name"].startswith("Ankle_"):
            paw = paws[bone["paw"]]
            direction = (0.0, cos(paw["pitch"]), sin(paw["pitch"]))
            paw["foot"] = direction
            want = _aim(direction)
        elif bone["paw"]:
            paw = paws[bone["paw"]]
            extra = paw["pitch"] * 0.45
            direction = (0.0, cos(paw["pitch"] + extra), sin(paw["pitch"] + extra))
            paw["toe"] = direction
            want = _aim(direction)
        else:
            extra = _mul(_rz(yaw.get(bone["name"], 0.0)), _rx(hinge.get(bone["name"], 0.0)))
            want = _mul(extra, bone["basis"])
        local = _local_from_want(bone["basis"], want, parent_rest, parent_pose)
        rot = _mul(bone["basis"], local) if parent is None else _mul(
            _mul(parent["rot"], _transpose(parent_rest)), _mul(bone["basis"], local)
        )
        length = hypot(*_sub(bone["tail"], bone["head"]))
        tail = _add(head, _scale(_column(rot, 1), length))
        posed[bone["name"]] = {"head": head, "tail": tail, "rot": rot}
        channel = {"rotation_degrees": _euler_xyz(local)}
        if bone["name"] == "Pelvis":
            channel["location"] = [_round(v) for v in _apply(_transpose(bone["basis"]), (0.0, 0.0, bob))]
        channels[bone["name"]] = channel
    contacts = {}
    for label, paw in paws.items():
        toe = posed[f"Toe_{label}"]
        mid = _scale(_add(toe["head"], toe["tail"]), 0.5)
        down = _scale(_column(toe["rot"], 2), -1.0)
        contacts[label] = _add(mid, _scale(down, DROP))
    return channels, posed, contacts


def _rest_error():
    """The bind pose is the IK solution with both feet under the hips."""
    worst = 0.0
    for bone in BONES:
        if not bone["name"].startswith("Hip_"):
            continue
        knee, _, _ = _leg_points(
            bone["head"], (bone["head"][0], bone["head"][1], ANKLE_Z), bone["bend"],
        )
        rest_knee = BY_NAME[f"Knee_{bone['paw']}"]["head"]
        worst = max(worst, hypot(knee[1] - rest_knee[1], knee[2] - rest_knee[2]))
    return worst


def validate(frame_solves):
    loop = json.dumps(frame_solves[1][0], sort_keys=True)
    worst_ankle = 0.0
    lowest = 1.0
    highest_swing = 0.0
    for frame in range(1, IDLE_END + 1):
        channels, posed, contacts = frame_solves[frame]
        if frame in (1, WALK_END, IDLE_END) and json.dumps(channels, sort_keys=True) != loop:
            raise RuntimeError(f"frame {frame} does not match the loop pose")
        t, _ = phases(frame)
        for label, point in contacts.items():
            phase = 0.0 if label in ("FL", "HR") else 0.5
            dy, lift, pitch = foot_delta(t, phase)
            ankle = posed[f"Ankle_{label}"]["head"]
            target_y = BY_NAME[f"Hip_{label}"]["head"][1] + dy
            worst_ankle = max(worst_ankle, hypot(ankle[1] - target_y, ankle[2] - (ANKLE_Z + lift)))
            lowest = min(lowest, point[2])
            planted = (t + phase) % 1.0 <= 0.5
            if planted and abs(point[2]) > 2e-4:
                raise RuntimeError(f"frame {frame} {label} contact {point[2] * 1000:.3f} mm")
            if not planted:
                highest_swing = max(highest_swing, point[2])
            if point[2] < -1e-4:
                raise RuntimeError(f"frame {frame} {label} penetrated {point[2] * 1000:.3f} mm")
    if _rest_error() > 1e-4:
        raise RuntimeError(f"rest knee mismatch {_rest_error() * 1000:.3f} mm")
    if worst_ankle > 2e-4:
        raise RuntimeError(f"ankle target error {worst_ankle * 1000:.3f} mm")
    if highest_swing < 0.012:
        raise RuntimeError(f"swing contact only rose {highest_swing * 1000:.2f} mm")
    return {
        "ankle_error_mm": _round(worst_ankle * 1000, 4),
        "lowest_contact_mm": _round(lowest * 1000, 4),
        "swing_contact_mm": _round(highest_swing * 1000, 4),
        "rest_knee_mm": _round(_rest_error() * 1000, 4),
    }


# Torso stations are wider than the hip joints so shoulders and hips stay inside the body.
HIND_RADIUS = 0.132
FORE_RADIUS = 0.136
LEG_RADII = (0.062, 0.052, 0.046, 0.040, 0.038, 0.042, 0.026)


def _segment_distance(point, head, tail):
    span = _sub(tail, head)
    length2 = _dot(span, span)
    if length2 < 1e-12:
        return hypot(point[0] - head[0], hypot(point[1] - head[1], point[2] - head[2]))
    t = max(0.0, min(1.0, _dot(_sub(point, head), span) / length2))
    closest = _add(head, _scale(span, t))
    return hypot(point[0] - closest[0], hypot(point[1] - closest[1], point[2] - closest[2]))


def _leg_chain(label):
    """One centerline from inside the hip through a pad that surrounds the ankle."""
    hip = BY_NAME[f"Hip_{label}"]["head"]
    knee = BY_NAME[f"Knee_{label}"]["head"]
    ankle = BY_NAME[f"Ankle_{label}"]["head"]
    toe = BY_NAME[f"Toe_{label}"]["tail"]
    mid_thigh = _scale(_add(hip, knee), 0.5)
    mid_shin = _scale(_add(knee, ankle), 0.5)
    paw = (ankle[0], (ankle[1] + toe[1]) * 0.5, 0.030)
    return [hip, mid_thigh, knee, mid_shin, ankle, paw, toe]


def _body_mesh():
    mesh = Mesh("Body")
    stations = [
        (BY_NAME["Tail4"]["head"], 0.014),
        (BY_NAME["Tail3"]["head"], 0.028),
        (BY_NAME["Tail2"]["head"], 0.042),
        (BY_NAME["Tail1"]["head"], 0.064),
        (BY_NAME["Pelvis"]["head"], 0.118),
        ((0.0, HIND_Y, HIP_Z), HIND_RADIUS),
        (BY_NAME["Spine"]["head"], 0.124),
        (BY_NAME["Chest"]["head"], 0.128),
        ((0.0, FORE_Y, 0.214), FORE_RADIUS),
        (BY_NAME["Neck"]["head"], 0.072),
        (BY_NAME["Head"]["head"], 0.042),
        (BY_NAME["Head"]["tail"], 0.018),
    ]
    _tube(mesh, "Coat", [point for point, _ in stations], [radius for _, radius in stations], sides=8)
    torso_count = len(mesh.verts)
    for label in ("HL", "HR", "FL", "FR"):
        _tube(mesh, "Coat", _leg_chain(label), LEG_RADII, sides=6)
    _sphere(mesh, "Nose", BY_NAME["Head"]["tail"], 0.016, sides=6, bands=3)
    for sign in (-1, 1):
        eye = (sign * 0.016, 0.268, 0.270)
        _sphere(mesh, "Eye", eye, 0.011, sides=6, bands=3)
        _sphere(mesh, "Pupil", (eye[0], eye[1] + 0.008, eye[2] + 0.002), 0.005, sides=5, bands=3)
        _tube(
            mesh, "Ear",
            [(sign * 0.022, 0.228, 0.292), (sign * 0.016, 0.214, 0.348)],
            [0.014, 0.006],
            sides=5,
        )
    mesh.recolor(
        lambda c: -0.04 < c[1] < 0.16 and c[2] < 0.12 and abs(c[0]) < 0.045,
        "Bib",
    )
    mesh.recolor(
        lambda c: c[2] < 0.05 and abs(c[0]) > 0.06,
        "Pad",
    )
    mesh.torso_count = torso_count
    return mesh


def assert_overlap(mesh, solves):
    """Hips stay inside the torso, and each pad stays wrapped around its ankle."""
    torso = mesh.verts[:mesh.torso_count]
    for label, radius in (("HL", HIND_RADIUS), ("HR", HIND_RADIUS), ("FL", FORE_RADIUS), ("FR", FORE_RADIUS)):
        hip = BY_NAME[f"Hip_{label}"]["head"]
        parent = "Pelvis" if label[0] == "H" else "Chest"
        rest_dist = _segment_distance(hip, BY_NAME[parent]["head"], BY_NAME[parent]["tail"])
        if rest_dist > radius - 0.015:
            raise RuntimeError(f"{label} hip is {rest_dist:.3f} m from the spine, torso radius {radius:.3f}")
        chain = _leg_chain(label)
        for start, end, r0, r1 in zip(chain, chain[1:], LEG_RADII, LEG_RADII[1:]):
            gap = hypot(end[0] - start[0], hypot(end[1] - start[1], end[2] - start[2]))
            if gap > r0 + r1 - 0.008:
                raise RuntimeError(f"{label} limb gap {gap:.3f} m between radii {r0:.3f} and {r1:.3f}")
        ankle = BY_NAME[f"Ankle_{label}"]["head"]
        nearby = [
            vert for vert in mesh.verts
            if hypot(vert[0] - ankle[0], vert[1] - ankle[1]) < 0.06
        ]
        if not nearby or min(vert[2] for vert in nearby) > 0.012 or max(vert[2] for vert in nearby) < ANKLE_Z:
            raise RuntimeError(f"{label} pad does not wrap the ankle")
        covered = [
            vert for vert in torso
            if abs(vert[1] - hip[1]) < 0.045 and abs(vert[0]) > abs(hip[0]) + 0.012
        ]
        if len(covered) < 4:
            raise RuntimeError(f"{label} shoulder/hip is outside the torso shell")
    for frame, (_, posed, _) in solves.items():
        for label, radius in (("HL", HIND_RADIUS), ("HR", HIND_RADIUS), ("FL", FORE_RADIUS), ("FR", FORE_RADIUS)):
            hip = posed[f"Hip_{label}"]["head"]
            rest = BY_NAME[f"Hip_{label}"]["head"]
            parent = "Pelvis" if label[0] == "H" else "Chest"
            bone = BY_NAME[parent]
            posed_parent = posed[parent]
            dist = _segment_distance(hip, posed_parent["head"], posed_parent["tail"])
            rest_dist = _segment_distance(rest, bone["head"], bone["tail"])
            if abs(hip[0] - rest[0]) > 1e-4 or abs(dist - rest_dist) > 1e-3 or dist > radius - 0.015:
                raise RuntimeError(f"frame {frame} {label} left the torso ({dist:.3f} m)")


def _contact_mesh(label):
    hip = BY_NAME[f"Hip_{label}"]["head"]
    mid_y = hip[1] + (BALL + TOE) * 0.5
    mesh = Mesh(f"Contact_{label}", (hip[0], mid_y, 0.0))
    rings = []
    for z, radius in ((0.0, 0.008), (0.006, 0.008), (0.012, 0.005)):
        rings.append(_ring((0.0, 0.0, z), radius, (0.0, 0.0, 1.0), 5))
    mesh.solid("Pad", rings)
    return mesh


def recipe():
    solves = {frame: solve_frame(frame) for frame in range(1, IDLE_END + 1)}
    stats = validate(solves)
    order = [bone["name"] for bone in BONES]
    poses = []
    for frame in range(1, IDLE_END + 1):
        channels = solves[frame][0]
        poses.append({
            "frame": frame,
            "interpolation": "LINEAR",
            "poses": {name: channels[name] for name in order},
        })
    rig_bones = []
    for bone in BONES:
        entry = {
            "name": bone["name"],
            "head": [_round(v) for v in bone["head"]],
            "tail": [_round(v) for v in bone["tail"]],
            "roll": 0.0,
            "rotation_mode": "XYZ",
            "connected": bone["connected"],
        }
        if bone["parent"]:
            entry["parent"] = bone["parent"]
        rig_bones.append(entry)
    body = _body_mesh()
    assert_overlap(body, solves)
    contacts = [_contact_mesh(label) for label in ("FL", "FR", "HL", "HR")]
    clock_keys = [{"frame": frame, "location": [0, 0, 0]} for frame in range(1, IDLE_END + 1)]
    limbs = {"FL": "fore", "FR": "fore", "HL": "hind", "HR": "hind"}
    sides = {"FL": "left", "FR": "right", "HL": "left", "HR": "right"}
    document = {
        "schema_version": "1.0",
        "name": "Pebble",
        "units": "meters",
        "materials": {
            "Coat": {"pbr": {"base_color": [0.30, 0.11, 0.045, 1], "roughness": 0.72}},
            "Bib": {"pbr": {"base_color": [0.64, 0.50, 0.34, 1], "roughness": 0.66}},
            "Ear": {"pbr": {"base_color": [0.42, 0.18, 0.12, 1], "roughness": 0.7}},
            "Nose": {"pbr": {"base_color": [0.035, 0.016, 0.014, 1], "roughness": 0.38}},
            "Eye": {"pbr": {"base_color": [0.58, 0.32, 0.06, 1], "roughness": 0.28}},
            "Pupil": {"pbr": {"base_color": [0.012, 0.010, 0.012, 1], "roughness": 0.22}},
            "Pad": {"pbr": {"base_color": [0.14, 0.045, 0.03, 1], "roughness": 0.8}},
        },
        "objects": [
            body.document(),
            *[item.document() for item in contacts],
            {"kind": "empty", "name": "Clock", "location": [0, 0, 0]},
        ],
        "animation": [{
            "type": "keyframes",
            "target": "Clock",
            "interpolation": "LINEAR",
            "frame_start": 1,
            "frame_end": IDLE_END,
            "keyframes": clock_keys,
        }],
        "rigs": [{
            "name": "Pebble",
            "interpolation": "LINEAR",
            "bones": rig_bones,
            "bindings": [
                {"mesh": "Body", "method": "diffusion", "falloff": 2.0, "max_influences": 4},
                *[
                    {"mesh": f"Contact_{label}", "bone": f"Toe_{label}", "method": "bone_parent", "keep_transform": True}
                    for label in ("FL", "FR", "HL", "HR")
                ],
            ],
            "poses": poses,
        }],
        "runtime": {
            "scene": {"id": "pebble", "components": {
                "game:actor": {"kind": "quadruped", "name": "Pebble", "species": "river otter"},
                "game:clips": {"Walk": [1, WALK_END], "Idle": [WALK_END, IDLE_END]},
                "game:locomotion": {
                    "Walk": {
                        "gait": "trot",
                        "translation_m_yup": [0, 0, _round(-4 * STRIDE)],
                        "stance_phase": {"FL": [0, 0.5], "HR": [0, 0.5], "FR": [0.5, 1], "HL": [0.5, 1]},
                    },
                },
                "game:motion": stats,
            }},
            "nodes": [{
                "name": "Body",
                "id": "pebble.body",
                "components": {"game:deform": {"armature": "Pebble", "method": "diffusion"}},
            }] + [{
                "name": f"Contact_{label}",
                "id": "pebble.contact_" + label.lower(),
                "components": {"game:contact": {
                    "side": sides[label], "limb": limbs[label], "surface": "paw", "bone": f"Toe_{label}",
                }},
            } for label in ("FL", "FR", "HL", "HR")],
        },
    }
    return document, solves


def triangle_count(document):
    count = 0
    for obj in document["objects"]:
        for face in obj.get("faces", ()):
            count += max(len(face) - 2, 0)
    return count


if __name__ == "__main__":
    spec, _solves = recipe()
    if "--audit" in sys.argv:
        motion = spec["runtime"]["scene"]["components"]["game:motion"]
        print(f"triangles {triangle_count(spec)}")
        print(f"bones {len(spec['rigs'][0]['bones'])} poses {len(spec['rigs'][0]['poses'])}")
        print(
            f"ankle {motion['ankle_error_mm']} mm, lowest {motion['lowest_contact_mm']} mm, "
            f"swing {motion['swing_contact_mm']} mm"
        )
    else:
        print(json.dumps(spec, separators=(",", ":")))

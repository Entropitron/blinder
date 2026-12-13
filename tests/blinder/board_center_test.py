#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Off-center principal point, synthetic Brown-Conrady views, MCP only.

The generating camera is a proper rotation with image Y downward. Truth is
principal (676, 458) on a 1280x960 sensor, focal 980 px, k1=-0.24, k2=0.05.
No NumPy. Pass the blinder binary as the only argument.
"""

import json
import math
import sys

from agent_e2e_test import McpClient

RES = [1280, 960]
CENTER = [640.0, 480.0]
PRINCIPAL = (676.0, 458.0)
FOCAL = 980.0
K1, K2 = -0.24, 0.05
# yaw, pitch, roll, distance, board-plane look target. Six oblique orbits.
POSES = (
    ("a", -0.72, 0.82, 0.18, 1.18, (0.08, -0.05)),
    ("b", 0.95, -0.70, -0.22, 1.32, (-0.10, 0.06)),
    ("c", -0.28, 1.02, 0.36, 1.08, (0.12, 0.08)),
    ("d", 1.18, 0.48, -0.16, 1.42, (-0.06, -0.10)),
    ("e", -1.02, -0.58, 0.28, 1.22, (0.04, 0.11)),
    ("f", 0.42, -0.98, -0.40, 1.15, (-0.12, -0.04)),
)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def matvec(m, v):
    return tuple(dot(row, v) for row in m)


def matmul(a, b):
    columns = list(zip(*b))
    return tuple(tuple(dot(row, col) for col in columns) for row in a)


def rot_x(angle):
    c, s = math.cos(angle), math.sin(angle)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def rot_y(angle):
    c, s = math.cos(angle), math.sin(angle)
    return ((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c))


def rot_z(angle):
    c, s = math.cos(angle), math.sin(angle)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def pose(yaw, pitch, roll, distance, target):
    world = matmul(matmul(rot_y(yaw), rot_x(pitch)), rot_z(roll))
    rotation = tuple(zip(*world))
    center = tuple(target[i] + matvec(world, (0.0, 0.0, -distance))[i] for i in range(3))
    translation = tuple(-dot(row, center) for row in rotation)
    return {"rotation": rotation, "translation": translation, "center": center}


def project(rotation, translation, xy):
    cam = tuple(dot(row, (xy[0], xy[1], 0.0)) + translation[i] for i, row in enumerate(rotation))
    ray = (cam[0] / cam[2], cam[1] / cam[2])
    r2 = ray[0] ** 2 + ray[1] ** 2
    gain = 1.0 + r2 * (K1 + K2 * r2)
    return [PRINCIPAL[0] + FOCAL * ray[0] * gain, PRINCIPAL[1] + FOCAL * ray[1] * gain], cam[2], math.sqrt(r2)


def grid():
    return [(i * 0.12, j * 0.10) for i in range(-3, 4) for j in range(-2, 3)]


def scene(hold):
    marks = grid()
    views, truth, radii = [], {}, []
    for name, yaw, pitch, roll, distance, target in POSES:
        body = pose(yaw, pitch, roll, distance, (target[0], target[1], 0.0))
        truth[name] = body
        xy, pixels, held = [], [], []
        for index, point in enumerate(marks):
            pixel, depth, radius = project(body["rotation"], body["translation"], point)
            assert depth > 0.05, (name, index, depth)
            assert 0 <= pixel[0] < RES[0] and 0 <= pixel[1] < RES[1], (name, pixel)
            radii.append(radius)
            held.append(pixel)
            if index not in hold:
                xy.append(list(point))
                pixels.append(pixel)
        assert len(xy) >= 6
        views.append({"name": name, "board_xy": xy, "pixels": pixels, "held": held})
    assert len(views) >= 5 and sorted(radii)[int(len(radii) * 0.9)] >= 0.25
    return marks, views, truth


def solve(client, views, **options):
    payload = [{"name": v["name"], "board_xy": v["board_xy"], "pixels": v["pixels"]} for v in views]
    return client.tool("blinder_fit_board", {"views": payload, "resolution": RES, **options})[0]


def call(client, views, **options):
    payload = [{"name": v["name"], "board_xy": v["board_xy"], "pixels": v["pixels"]} for v in views]
    return client.call("tools/call", {"name": "blinder_fit_board",
                                      "arguments": {"views": payload, "resolution": RES, **options}})


def expect_error(client, views, needle, **options):
    reply = call(client, views, **options)
    assert reply["result"]["isError"], reply
    text = reply["result"]["content"][0]["text"]
    assert needle in text, text
    return text


def predict(model, view, xy):
    hom = [xy[0], xy[1], 0.0, 1.0]
    x, y, w = [sum(a * b for a, b in zip(row, hom)) for row in view["projection"]]
    cx, cy = model["principal_px"]
    dx, dy = x / w - cx, y / w - cy
    coeff = model.get("distortion") or {"k1": 0.0, "k2": 0.0}
    r2 = (dx * dx + dy * dy) / model["focal_px"] ** 2
    gain = 1.0 + r2 * (coeff["k1"] + r2 * coeff["k2"])
    return [cx + dx * gain, cy + dy * gain]


def rms(errors):
    return math.sqrt(sum(e * e for e in errors) / len(errors))


def withheld(model, views, marks, hold):
    by_name = {v["name"]: v for v in model["views"]}
    errors = []
    for view in views:
        rec = by_name.get(view["name"])
        if rec is None:
            continue
        for index in hold:
            errors.append(math.dist(predict(model, rec, marks[index]), view["held"][index]))
    assert errors
    return rms(errors), max(errors)


def pose_error(truth, rec):
    delta = math.sqrt(sum((a - b) ** 2 for row, got in zip(truth["rotation"], rec["rotation"])
                          for a, b in zip(row, got)))
    return delta, math.dist(truth["center"], rec["center"]), math.dist(truth["translation"], rec["translation"])


def check(client):
    hold = {i for i in range(len(grid())) if i % 7 == 4}
    marks, views, truth = scene(hold)

    opt = solve(client, views, estimate_distortion=True, estimate_principal_point=True, sigma_px=0.5)
    centered = solve(client, views, estimate_distortion=True, sigma_px=0.5)
    pinhole_reply = call(client, views)
    assert opt["rejected_views"] == {} and centered["rejected_views"] == {}
    assert all(v["rejected_indices"] == [] for v in opt["views"])

    assert opt["principal_px"] == [opt["intrinsics"]["cx"], opt["intrinsics"]["cy"]]
    assert abs(opt["principal_px"][0] - PRINCIPAL[0]) < 0.05
    assert abs(opt["principal_px"][1] - PRINCIPAL[1]) < 0.05
    assert abs(opt["focal_px"] - FOCAL) < 0.05
    assert abs(opt["distortion"]["k1"] - K1) < 1e-4 and abs(opt["distortion"]["k2"] - K2) < 1e-4
    assert opt["intrinsics"]["skew"] == 0 and opt["distortion"]["p1"] == opt["distortion"]["p2"] == 0
    sigma = opt["lens"]["sigma_principal_px"]
    assert len(sigma) == 2 and all(0.2 < s < 30 for s in sigma), sigma
    assert "estimated" in opt["limitations"]
    wider = solve(client, views, estimate_distortion=True, estimate_principal_point=True, sigma_px=1.0)
    assert all(math.isclose(a, 2 * b, rel_tol=1e-6) for a, b in zip(wider["lens"]["sigma_principal_px"], sigma))

    opt_hold, _ = withheld(opt, views, marks, hold)
    cen_hold, _ = withheld(centered, views, marks, hold)
    assert opt_hold < 0.05 < 0.25 < cen_hold, (opt_hold, cen_hold)
    assert centered["principal_px"] == [centered["intrinsics"]["cx"], centered["intrinsics"]["cy"]] == CENTER
    assert "centered" in centered["limitations"]

    for view in opt["views"]:
        rot, center, trans = pose_error(truth[view["name"]], view)
        assert rot < 1e-4 and center < 1e-4 and trans < 1e-4, (view["name"], rot, center, trans)
    centered_trans = [pose_error(truth[v["name"]], v)[2] for v in centered["views"]]
    assert min(centered_trans) > 0.02, centered_trans

    if pinhole_reply["result"]["isError"]:
        text = pinhole_reply["result"]["content"][0]["text"]
        assert "consistent" in text or "disagree" in text, text
    else:
        pinhole = json.loads(pinhole_reply["result"]["content"][0]["text"])
        assert pinhole["principal_px"] == CENTER
        pin_hold, pin_max = withheld(pinhole, views, marks, hold)
        assert pin_hold > 2 and pin_hold > 10 * opt_hold, (pin_hold, pin_max, opt_hold)

    expect_error(client, views, "requires estimate_distortion", estimate_principal_point=True)
    expect_error(client, views[:2], "at least three",
                 estimate_distortion=True, estimate_principal_point=True)
    tiny = []
    for view in views[:4]:
        body = truth[view["name"]]
        pts = [(x, y) for x in (-0.02, 0.0, 0.02) for y in (-0.02, 0.0, 0.02)]
        tiny.append({"name": view["name"], "board_xy": [list(p) for p in pts],
                     "pixels": [project(body["rotation"], body["translation"], p)[0] for p in pts]})
    expect_error(client, tiny, "too central", estimate_distortion=True, estimate_principal_point=True)
    weak = []
    for name, yaw, pitch, roll, distance, target in (
            ("w0", 0.04, 0.05, 0.0, 1.40, (0.0, 0.0)),
            ("w1", -0.05, 0.02, 0.01, 1.45, (0.01, -0.01)),
            ("w2", 0.02, -0.04, -0.02, 1.35, (-0.01, 0.02))):
        body = pose(yaw, pitch, roll, distance, (target[0], target[1], 0.0))
        weak.append({"name": name, "board_xy": [list(p) for p in marks],
                     "pixels": [project(body["rotation"], body["translation"], p)[0] for p in marks]})
    expect_error(client, weak, "weakly constrained", estimate_distortion=True, estimate_principal_point=True)


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client)
    finally:
        client.close()

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fixed-lens pose of one flat board, including a 180 degree roll."""

import math
import sys

from agent_e2e_test import McpClient

DISTORTION = {"k1": -0.22, "k2": 0.04, "p1": 0.03, "p2": -0.02, "k3": 0.015}
WITHHELD = ((0.05, -0.08, 0.16), (-0.12, 0.1, -0.11), (0.2, 0.04, 0.22))


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _rot_x(angle):
    c, s = math.cos(angle), math.sin(angle)
    return [[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]]


def _rot_z(angle):
    c, s = math.cos(angle), math.sin(angle)
    return [[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]


def _front():
    return [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]]


def _translation(rotation, target, distance):
    forward = (rotation[2][0], rotation[2][1], rotation[2][2])
    center = tuple(target[i] - distance * forward[i] for i in range(3))
    return tuple(-sum(rotation[i][j] * center[j] for j in range(3)) for i in range(3))


def _camera(point, rotation, translation, intrinsics):
    fx, skew, cx, fy, cy = intrinsics
    camera = [sum(rotation[i][j] * point[j] for j in range(3)) + translation[i] for i in range(3)]
    x, y = camera[0] / camera[2], camera[1] / camera[2]
    return (fx * x + skew * y + cx, fy * y + cy), camera[2]


def _distort(pixel, intrinsics, coeff):
    fx, skew, cx, fy, cy = intrinsics
    k1, k2, p1, p2, k3 = coeff
    y = (pixel[1] - cy) / fy
    x = (pixel[0] - cx - skew * y) / fx
    r2 = x * x + y * y
    radial = 1.0 + r2 * (k1 + r2 * (k2 + r2 * k3))
    xd = x * radial + 2.0 * p1 * x * y + p2 * (r2 + 2.0 * x * x)
    yd = y * radial + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * x * y
    return fx * xd + skew * yd + cx, fy * yd + cy


def _marks(count=4, step=0.22):
    origin = -(count - 1) * step / 2.0
    return [(origin + i * step, origin + j * step, 0.0) for j in range(count) for i in range(count)]


def _view(name, rotation, translation, intrinsics, points, distortion=(), outliers=()):
    coeff = tuple(distortion[key] for key in ("k1", "k2", "p1", "p2", "k3")) if distortion else ()
    board, pixels, shift = [], [], 0.0
    for index, point in enumerate(points):
        ideal, depth = _camera(point, rotation, translation, intrinsics)
        assert depth > 0.2, depth
        pixel = _distort(ideal, intrinsics, coeff) if coeff else ideal
        if index in outliers:
            pixel = (pixel[0] + 80.0, pixel[1] - 65.0)
        else:
            shift = max(shift, math.dist(pixel, ideal))
        board.append([point[0], point[1]])
        pixels.append([pixel[0], pixel[1]])
    return {"name": name, "board_xy": board, "pixels": pixels}, shift


def _intrinsics(fx, fy, cx, cy, skew=0.0):
    values = (fx, skew, cx, fy, cy)
    documented = {"fx": fx, "fy": fy, "cx": cx, "cy": cy}
    if skew:
        documented["skew"] = skew
    return values, documented


def _apply(projection, point):
    homogeneous = (*point, 1.0)
    mapped = [sum(row[i] * homogeneous[i] for i in range(4)) for row in projection]
    return mapped[0] / mapped[2], mapped[1] / mapped[2]


def _close(got, truth, tol):
    if isinstance(truth, (list, tuple)):
        assert len(got) == len(truth)
        for left, right in zip(got, truth):
            _close(left, right, tol)
        return
    assert abs(got - truth) < tol, (got, truth)


def pose(client, view, intrinsics, distortion=None, threshold=None):
    arguments = {"view": view, "intrinsics": intrinsics}
    if distortion is not None:
        arguments["distortion"] = distortion
    if threshold is not None:
        arguments["threshold_px"] = threshold
    report, _ = client.tool("blinder_pose_board", arguments)
    return report


def refuse(client, view, intrinsics):
    reply = client.call("tools/call", {"name": "blinder_pose_board", "arguments": {
        "view": view, "intrinsics": intrinsics,
    }})
    assert reply["result"]["isError"], reply
    return reply["result"]["content"][0]["text"]


def check_pose(report, rotation, translation, intrinsics, shift):
    assert report["rejected_indices"] == []
    assert report["rms_px"] < 1e-4, report["rms_px"]
    assert max(report["errors_px"]) < 1e-4
    _close(report["rotation"], rotation, 1e-5)
    _close(report["translation"], translation, 1e-5)
    center = tuple(-sum(rotation[j][i] * translation[j] for j in range(3)) for i in range(3))
    _close(report["center"], center, 1e-5)
    for point in WITHHELD:
        ideal, depth = _camera(point, rotation, translation, intrinsics)
        assert depth > 0.2
        assert math.dist(_apply(report["projection"], point), ideal) < 1e-4
    if shift:
        assert shift > 1.0, shift


def check(client):
    square, raw = _intrinsics(900.0, 900.0, 640.0, 400.0)
    uneven, skewed = _intrinsics(780.0, 940.0, 610.0, 390.0, skew=18.0)
    tilted = _mul(_rot_x(0.55), _front())
    plane = _marks()
    for name, rotation, intrinsics, camera in (
        ("tilted", tilted, square, raw),
        ("front", _front(), square, raw),
        ("rolled", _mul(_rot_z(math.pi), _front()), square, raw),
        ("skew", _mul(_rot_x(-0.35), _front()), uneven, skewed),
    ):
        translation = _translation(rotation, (0.02, -0.03, 0.0), 1.8)
        view, _ = _view(name, rotation, translation, intrinsics, plane)
        report = pose(client, view, camera, threshold=2.0)
        assert report["name"] == name and len(report["errors_px"]) == len(plane)
        check_pose(report, rotation, translation, intrinsics, 0.0)
    print("tilted, front-on, 180 degree roll, and skew agree off the plane")

    rotation, intrinsics = tilted, square
    translation = _translation(rotation, (0.0, 0.0, 0.0), 1.7)
    view, shift = _view("lens", rotation, translation, uneven, plane, DISTORTION)
    report = pose(client, view, skewed, DISTORTION)
    check_pose(report, rotation, translation, uneven, shift)
    assert not report["warnings"] and report["radial_residual_rms_px"] < 1e-4
    assert all(0 < value < .01 for value in report["sigma_rotation_rad"] + report["sigma_translation"])
    print(f"distorted residuals stay in raw pixels; lens shift {shift:.2f} px")

    # A loose cutoff can keep every mark under the wrong pinhole model.
    # Warn on coherent radial error instead of assuming that establishes the lens.
    radial = {**DISTORTION, "p1": 0., "p2": 0.}
    view, _ = _view("wrong", rotation, translation, intrinsics, _marks(7, .15), radial)
    wrong = pose(client, view, raw, threshold=25)
    assert not wrong["rejected_indices"] and wrong["radial_residual_rms_px"] > 1
    assert any("radial" in warning for warning in wrong["warnings"])
    small, _ = _view("far", _front(), (0., 0., 15.), intrinsics, plane)
    assert any("orientation" in warning for warning in pose(client, small, raw)["warnings"])

    # An accurate fit at one minimum does not exclude another plausible
    # orientation. A board filling more of the same frame resolves the tilt.
    rotation_far = _mul(_rot_x(.25), _front())
    for distance, ambiguous in ((20., True), (1.8, False)):
        view, _ = _view("mirror", rotation_far, (0., 0., distance), intrinsics, plane)
        report = pose(client, view, raw)
        assert report["rms_px"] < 1e-5 and bool(report["alternate_pose"]) == ambiguous
        if ambiguous:
            other = report["alternate_pose"]
            assert other["rotation_delta_rad"] > .45 and other["rms_px"] < .4
            assert any("Ambiguous planar" in warning for warning in report["warnings"])
            point = (0, 0, .25)
            assert math.dist(_apply(report["projection"], point), _apply(other["projection"], point)) > 4

    outliers = {1, 6, 9, 14}
    view, _ = _view("outliers", rotation, translation, intrinsics, plane, outliers=outliers)
    report = pose(client, view, raw)
    assert set(report["rejected_indices"]) == outliers
    assert report["rms_px"] < 1e-4
    assert all(report["errors_px"][index] > 40.0 for index in outliers)
    _close(report["rotation"], rotation, 1e-5)
    print(f"rejected {sorted(outliers)}")
    view, _ = _view("weak", rotation, translation, intrinsics, plane, outliers=outliers | {2, 3})
    assert any("marks rejected" in warning for warning in pose(client, view, raw)["warnings"])

    line = [(i * 0.05, 0.0, 0.0) for i in range(8)]
    view, _ = _view("line", rotation, translation, intrinsics, line)
    text = refuse(client, view, raw)
    assert "majority" in text or "Degenerate" in text, text
    copied = [(-0.2, -0.1, 0.0), (0.0, 0.0, 0.0), (0.2, 0.1, 0.0), (0.0, 0.2, 0.0), (0.15, -0.05, 0.0), (0.0, 0.0, 0.0)]
    view, _ = _view("duplicate", rotation, translation, intrinsics, copied)
    assert "distinct" in refuse(client, view, raw)


def main():
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client)
    finally:
        client.close()


if __name__ == "__main__":
    main()

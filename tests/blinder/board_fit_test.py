#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Camera calibration without known poses, focal length or non-planar anchors."""

import json
import math
import random
import sys

from agent_e2e_test import McpClient

RESOLUTION = [1360, 920]
CX, CY = 680.0, 460.0
SPECS = (
    ("north", 0.70, 0.40, 0.85),
    ("east", -0.55, 1.10, 0.95),
    ("south", 0.95, -0.80, 0.75),
    ("west", -0.20, 2.20, 1.05),
)


def camera(name, tilt, yaw, *, focal=1437, noise=.2, units=1):
    rng = random.Random(name)
    s, c = math.sin(tilt), math.cos(tilt)
    u, v = math.sin(yaw), math.cos(yaw)

    def project(x, y, z=0):
        x, y = v*x-u*y, u*x+v*y
        scale = focal / (.86 + s*y + c*z)
        return [680 + scale*(x+.01), 460 + scale*(c*y-s*z-.02)]

    xy = [[.053*i, .072*j] for i in range(-4, 5) for j in range(-2, 3)]
    pixels = [[k+rng.gauss(0, noise) for k in project(*p)] for p in xy]
    for i in range(2, 12):
        pixels[i] = [rng.uniform(0, 1360), rng.uniform(0, 920)]
    return {"name": name, "board_xy": [[x*units, y*units] for x, y in xy], "pixels": pixels}, project


def check(client):
    def solve(views, **options):
        return client.tool("blinder_fit_board", {"views": views, "resolution": [1360, 920], **options})[0]

    for units in (1, 1000):
        views, projections = zip(*(camera(str(i), tilt, i*.9, units=units)
                                   for i, tilt in enumerate((.75, -.65, 1.08, 0))))
        result = solve(views, sigma_px=.2)
        assert abs(result["focal_px"] - 1437) < 2 and result["rms_px"] < .4, result
        assert 0 < result["sigma_focal_px"] < 2
        assert len(result["views"]) == 4 and not result["rejected_views"]
        assert "distortion" not in result and "intrinsics" not in result and "lens" not in result
        assert result["limitations"].startswith("Square pixels, centered lens, no distortion")
        for view, project in zip(result["views"], projections):
            assert view["rejected_indices"] == list(range(2, 12))
            # No points off the board were used at fit time.
            point = [.064, -.03, -.24]
            x, y, z = [sum(a*b for a, b in zip(row, [*(p*units for p in point), 1]))
                       for row in view["projection"]]
            assert math.dist(project(*point), [x/z, y/z]) < 1
        assert math.isclose(solve(views, sigma_px=.6)["sigma_focal_px"], 3*result["sigma_focal_px"])
        bad, _ = camera("zoom", .75, .5, focal=2050, units=units)
        mixed = solve([*views, bad])
        assert set(mixed["rejected_views"]) == {"zoom"}, mixed
        assert abs(mixed["focal_px"] - 1437) < 2

    flat = [camera(str(i), 0, i, noise=0)[0] for i in range(2)]
    for invalid in (flat, [views[0], views[0]], [views[0], bad],
                    [views[0], dict(bad, pixels=bad["pixels"][:9])]):
        reply = client.call("tools/call", {"name": "blinder_fit_board",
                            "arguments": {"views": invalid, "resolution": [1360, 920]}})
        assert reply["result"]["isError"], reply


def project_lens(x, y, tilt, yaw, distance, focal, k1, k2, z=0.0):
    sine, cosine = math.sin(tilt), math.cos(tilt)
    yaw_s, yaw_c = math.sin(yaw), math.cos(yaw)
    xr, yr = yaw_c * x - yaw_s * y, yaw_s * x + yaw_c * y
    depth = distance + sine * yr + cosine * z
    uc = focal * (xr + 0.01) / depth
    vc = focal * (cosine * yr - sine * z - 0.02) / depth
    xn, yn = uc / focal, vc / focal
    r2 = xn * xn + yn * yn
    radial = 1.0 + k1 * r2 + k2 * r2 * r2
    return [CX + uc * radial, CY + vc * radial]


def wide_board():
    return [[0.07 * i, 0.08 * j] for i in range(-5, 6) for j in range(-3, 4)]


def band_board():
    """Narrow radial band: k1 is visible, k2 is a rescaling of k1."""
    step = 0.035
    points = []
    for i in range(-10, 11):
        for j in range(-10, 11):
            x, y = step * i, step * j
            if 0.28 <= math.hypot(x, y) <= 0.32:
                points.append([x, y])
    return points


def marked_view(name, tilt, yaw, distance, xy, focal, k1, k2, *, noise, outliers, hold, rng):
    kept, pixels, held = [], [], []
    stop = len(xy) - hold
    for index, (x, y) in enumerate(xy):
        pix = project_lens(x, y, tilt, yaw, distance, focal, k1, k2)
        if index >= stop:
            held.append((x, y, pix))
            continue
        kept.append([x, y])
        pixels.append([pix[0] + rng.gauss(0, noise), pix[1] + rng.gauss(0, noise)])
    for index in range(outliers):
        pixels[index] = [8.0 + 3.0 * index, 12.0]
    return {"name": name, "board_xy": kept, "pixels": pixels}, held


def build(xy, specs, focal, k1, k2, *, noise, outliers, hold, seed):
    views, held = [], []
    for name, tilt, yaw, distance in specs:
        view, hidden = marked_view(
            name, tilt, yaw, distance, xy, focal, k1, k2,
            noise=noise, outliers=outliers, hold=hold, rng=random.Random(f"{seed}-{name}"))
        views.append(view)
        held.append((name, hidden))
    return views, held


def solve(client, views, **options):
    payload, _ = client.tool("blinder_fit_board", {"views": views, "resolution": RESOLUTION, **options})
    return payload


def tool_error(client, arguments):
    reply = client.call("tools/call", {"name": "blinder_fit_board", "arguments": arguments})
    result = reply["result"]
    body = json.loads(result["content"][0]["text"])
    if result.get("isError") is not True or body.get("code") != -32602:
        raise AssertionError(body)
    return body["error"]


def reproject(projection, x, y, focal, k1, k2):
    homogeneous = (x, y, 0.0, 1.0)
    u, v, w = (sum(a * b for a, b in zip(row, homogeneous)) for row in projection)
    u, v = u / w, v / w
    xn, yn = (u - CX) / focal, (v - CY) / focal
    r2 = xn * xn + yn * yn
    radial = 1.0 + k1 * r2 + k2 * r2 * r2
    return CX + focal * xn * radial, CY + focal * yn * radial


def assert_coeffs(result, *, focal, k1, k2, estimated, focal_tol, k_tol):
    got = result["distortion"]
    if (abs(result["focal_px"] - focal) > focal_tol or abs(got["k1"] - k1) > k_tol
            or abs(got["k2"] - k2) > k_tol or result["lens"]["k2_estimated"] is not estimated):
        raise AssertionError((result["focal_px"], got, result["rms_px"], result["lens"], result["rejected_views"]))
    if set(got) != {"k1", "k2", "p1", "p2", "k3"} or (got["p1"], got["p2"], got["k3"]) != (0.0, 0.0, 0.0):
        raise AssertionError(got)
    intrinsics = result["intrinsics"]
    if (intrinsics["fx"], intrinsics["fy"], intrinsics["skew"]) != (result["focal_px"], result["focal_px"], 0.0):
        raise AssertionError(intrinsics)
    if abs(intrinsics["cx"] - CX) > 1e-9 or abs(intrinsics["cy"] - CY) > 1e-9:
        raise AssertionError(intrinsics)


def assert_outliers(result, count):
    expected = list(range(count))
    for view in result["views"]:
        if view["rejected_indices"][:count] != expected:
            raise AssertionError((view["name"], view["rejected_indices"]))


def held_error(result, held):
    by_name = {view["name"]: view for view in result["views"]}
    k1, k2 = result["distortion"]["k1"], result["distortion"]["k2"]
    worst = 0.0
    for name, points in held:
        projection = by_name[name]["projection"]
        for x, y, pix in points:
            worst = max(worst, math.dist(reproject(projection, x, y, result["focal_px"], k1, k2), pix))
    return worst


def check_lens(client):
    tools = client.call("tools/list")["result"]["tools"]
    names = {tool["name"] for tool in tools}
    if "blinder_run_python" in names or "blinder_fit_board" not in names:
        raise AssertionError("fit_board missing or Python execution still listed")
    schema = next(tool for tool in tools if tool["name"] == "blinder_fit_board")["inputSchema"]
    if "estimate_distortion" not in schema["properties"] or "estimate_distortion" in schema["required"]:
        raise AssertionError(schema)
    if schema["properties"]["estimate_distortion"]["type"] != "boolean":
        raise AssertionError(schema["properties"]["estimate_distortion"])

    wide = wide_board()
    views, held = build(wide, SPECS, 1100.0, -0.22, 0.12, noise=0.12, outliers=4, hold=5, seed="wide")
    shared = solve(client, views, estimate_distortion=True)
    assert_coeffs(shared, focal=1100.0, k1=-0.22, k2=0.12, estimated=True, focal_tol=8.0, k_tol=0.025)
    assert_outliers(shared, 4)
    span = max(math.dist(a["center"], b["center"]) for a in shared["views"] for b in shared["views"])
    if span < 0.3 or len(shared["views"]) != 4 or shared["rejected_views"]:
        raise AssertionError((span, shared["rejected_views"]))
    withheld = held_error(shared, held)
    if withheld > 1.0 or shared["rms_px"] > 0.6:
        raise AssertionError((withheld, shared["rms_px"], shared["distortion"]))
    print(f"wide focal={shared['focal_px']:.3f} k1={shared['distortion']['k1']:.5f} "
          f"k2={shared['distortion']['k2']:.5f} held_px={withheld:.3f} rms={shared['rms_px']:.3f}")

    band, _ = build(band_board(), SPECS, 1100.0, -0.22, 0.0, noise=0.08, outliers=2, hold=0, seed="band")
    radial = solve(client, band, estimate_distortion=True)
    assert_coeffs(radial, focal=1100.0, k1=-0.22, k2=0.0, estimated=False, focal_tol=12.0, k_tol=0.04)
    if "k2 was not identifiable" not in radial["limitations"] or radial["distortion"]["k2"] != 0.0:
        raise AssertionError((radial["distortion"], radial["limitations"]))
    print(f"k1-only focal={radial['focal_px']:.3f} k1={radial['distortion']['k1']:.5f} "
          f"k2_estimated={radial['lens']['k2_estimated']}")

    zoom, _ = marked_view(
        "zoom", 0.70, 0.50, 0.85, wide, 2400.0, -0.22, 0.12,
        noise=0.12, outliers=4, hold=0, rng=random.Random("zoom"))
    mixed = solve(client, [*views, zoom], estimate_distortion=True)
    if set(mixed["rejected_views"]) != {"zoom"} or any(view["name"] == "zoom" for view in mixed["views"]):
        raise AssertionError(mixed["rejected_views"])
    assert_coeffs(mixed, focal=1100.0, k1=-0.22, k2=0.12, estimated=True, focal_tol=8.0, k_tol=0.025)
    print(f"dropped zoom reason={mixed['rejected_views']['zoom']!r} focal={mixed['focal_px']:.3f}")

    folded, _ = build(wide, SPECS, 800.0, -0.55, 0.0, noise=0.05, outliers=0, hold=0, seed="fold")
    message = tool_error(client, {"views": folded, "resolution": RESOLUTION, "estimate_distortion": True})
    if "Folded" not in message:
        raise AssertionError(message)
    print(f"folded error={message!r}")

    plain, _ = build(wide, SPECS, 1100.0, 0.0, 0.0, noise=0.1, outliers=4, hold=0, seed="plain")
    omitted = solve(client, plain)
    explicit = solve(client, plain, estimate_distortion=False)
    if "distortion" in omitted or "distortion" in explicit:
        raise AssertionError("pinhole path returned a lens")
    if not omitted["limitations"].startswith("Square pixels, centered lens, no distortion"):
        raise AssertionError(omitted["limitations"])
    if abs(omitted["focal_px"] - 1100.0) > 3 or abs(explicit["focal_px"] - omitted["focal_px"]) > 1e-6:
        raise AssertionError((omitted["focal_px"], explicit["focal_px"]))
    if omitted["rms_px"] > 0.4 or set(omitted["rejected_views"]):
        raise AssertionError((omitted["rms_px"], omitted["rejected_views"]))
    opted = solve(client, plain, estimate_distortion=True)
    if abs(opted["focal_px"] - 1100.0) > 6 or abs(opted["distortion"]["k1"]) > 0.02 or abs(opted["distortion"]["k2"]) > 0.03:
        raise AssertionError((opted["focal_px"], opted["distortion"], opted["lens"]))
    print(f"pinhole focal={omitted['focal_px']:.3f} opted k1={opted['distortion']['k1']:.5f} "
          f"k2={opted['distortion']['k2']:.5f}")


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client)
        check_lens(client)
    finally:
        client.close()
    print("board_fit_test ok")

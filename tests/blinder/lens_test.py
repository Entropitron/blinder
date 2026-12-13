#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undistort one reference image and check it against an independent warp.

The host process stays on the standard library and talks to Blender over MCP
with Python execution disabled. NumPy runs only inside ``--python-expr``, where
it checks the Brown-Conrady map, premultiplied filtering, and the boundary dust
that a non-integer skewed camera leaves just outside the frame.
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

WIDTH = 64
HEIGHT = 48
IDENTITY = (80.5, 63.25, 31.5, 23.75, 0.125)
SIMPLE = (80.0, 80.0, 32.0, 24.0, 0.0)
SKEWED = (80.0, 96.0, 32.5, 23.5, 0.125)
ZERO = (0.0, 0.0, 0.0, 0.0, 0.0)
RADIAL = (0.375, -0.0625, 0.0, 0.0, 0.03125)
TANGENTIAL = (0.0, 0.0, 0.0625, -0.0625, 0.0)
MIXED = (0.125, 0.0, 0.03125, -0.03125, 0.0)
_CYCLE = (0, 1, 2, 16, 127, 128, 200, 254, 255)


def mask_pixel(x, y):
    return (x, y, 0, 255)


def color_pixel(x, y):
    if (x, y) == (0, 0):
        return (255, 0, 0, 0)
    if (x, y) == (WIDTH - 1, HEIGHT - 1):
        return (0, 0, 255, 0)
    return tuple(_CYCLE[(x + 3 * y + 5 * channel) % 9] for channel in range(3)) + (255,)


def fringe_pixel(x, y):
    # The steps sit away from the principal point so the radial warp straddles them.
    if x < 16:
        return (255, 0, 0, 0)
    if x < 48:
        return (0, 0, 0, 255)
    return (255, 255, 255, 255)


def _chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)


def write_png(path, pixel, *, srgb):
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(WIDTH)) for y in range(HEIGHT)
    )
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0))
    if srgb:
        png += _chunk(b"sRGB", b"\x00")
    png += _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def read_png(path):
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    pos = 8
    width = height = color = None
    srgb = False
    raw = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, color, comp, filt, inter = struct.unpack(">IIBBBBB", chunk)
            if (depth, comp, filt, inter) != (8, 0, 0, 0):
                raise AssertionError(f"unexpected PNG header in {path}")
        elif tag == b"sRGB":
            srgb = True
        elif tag == b"IDAT":
            raw += chunk
        elif tag == b"IEND":
            break
    channels = {0: 1, 2: 3, 6: 4}[color]
    inflated = zlib.decompress(raw)
    stride = 1 + width * channels
    if len(inflated) != height * stride or any(inflated[i] != 0 for i in range(0, len(inflated), stride)):
        raise AssertionError(f"expected filter-0 rows in {path}")
    packed = b"".join(inflated[i + 1:i + stride] for i in range(0, len(inflated), stride))
    pixels = [tuple(packed[i:i + channels]) for i in range(0, len(packed), channels)]
    return width, height, channels, srgb, pixels


def assert_image(path, pixel, *, srgb, label):
    width, height, channels, got_srgb, pixels = read_png(path)
    if (width, height, channels, got_srgb) != (WIDTH, HEIGHT, 4, srgb):
        raise AssertionError(f"{label} header {(width, height, channels, got_srgb)}")
    for y in range(height):
        for x in range(width):
            got = pixels[y * width + x]
            want = pixel(x, y)
            if got != want:
                raise AssertionError(f"{label} pixel {(x, y)} is {got}, expected {want}")


def assert_mask(path, *, filled):
    width, height, channels, srgb, pixels = read_png(path)
    if (width, height, channels, srgb) != (WIDTH, HEIGHT, 1, False):
        raise AssertionError(f"validity header {(width, height, channels, srgb)} for {path}")
    if any(pixel not in ((0,), (255,)) for pixel in pixels):
        raise AssertionError(f"validity is not a binary mask: {path}")
    count = sum(pixel == (255,) for pixel in pixels)
    if filled and count != WIDTH * HEIGHT:
        raise AssertionError(f"expected a full validity mask, got {count}")
    if not filled and (count == 0 or count == WIDTH * HEIGHT or pixels[0] != (0,)):
        raise AssertionError(f"expected partial coverage with an invalid corner, got {count}")
    return count


def run_expr(binary, expr):
    proc = subprocess.run(
        [binary, "--python-exit-code", "1", "--python-expr", expr],
        check=False, capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        raise AssertionError(f"embedded python exited {proc.returncode}\n{(proc.stdout + proc.stderr)[-4000:]}")


def _arguments(image, dest, camera, coeff, categorical):
    fx, fy, cx, cy, skew = camera
    intrinsics = {"fx": fx, "fy": fy, "cx": cx, "cy": cy}
    if skew:
        intrinsics["skew"] = skew
    k1, k2, p1, p2, k3 = coeff
    arguments = {
        "image": str(image),
        "output_dir": str(dest),
        "intrinsics": intrinsics,
        "distortion": {"k1": k1, "k2": k2, "p1": p1, "p2": p2, "k3": k3},
    }
    if categorical:
        arguments["categorical"] = True
    return arguments


def _close(got, want):
    if isinstance(want, (list, tuple)):
        if len(got) != len(want):
            raise AssertionError((got, want))
        for item, expected in zip(got, want):
            _close(item, expected)
        return
    if not math.isclose(float(got), float(want), rel_tol=0.0, abs_tol=1e-9):
        raise AssertionError((got, want))


def check_contract(client):
    tools = client.call("tools/list")["result"]["tools"]
    names = {tool["name"] for tool in tools}
    if "blinder_undistort_reference" not in names or "blinder_run_python" in names:
        raise AssertionError("undistort tool missing or Python execution still listed")
    tool = next(item for item in tools if item["name"] == "blinder_undistort_reference")
    if "Brown-Conrady" not in tool["description"] or "premultiplied" not in tool["description"]:
        raise AssertionError(tool["description"])
    if tool["annotations"]["readOnlyHint"] is not False:
        raise AssertionError(tool["annotations"])
    schema = tool["inputSchema"]
    if schema["additionalProperties"] is not False:
        raise AssertionError(schema)
    if set(schema["required"]) != {"image", "output_dir", "intrinsics", "distortion"}:
        raise AssertionError(schema["required"])
    distortion = schema["properties"]["distortion"]
    intrinsics = schema["properties"]["intrinsics"]
    if distortion["additionalProperties"] is not False or set(distortion["required"]) != {"k1", "k2", "p1", "p2", "k3"}:
        raise AssertionError(distortion)
    if intrinsics["additionalProperties"] is not False or "skew" not in intrinsics["properties"]:
        raise AssertionError(intrinsics)
    if "skew" in intrinsics["required"]:
        raise AssertionError(intrinsics["required"])
    refused = client.call("tools/call", {"name": "blinder_run_python", "arguments": {"code": "result = 1"}})
    if refused["result"]["isError"] is not True or "disabled" not in refused["result"]["content"][0]["text"]:
        raise AssertionError(refused)


def check_camera(payload, camera, coeff, categorical):
    ideal = payload["ideal_camera"]
    if ideal["model"] != "pinhole" or ideal["distortion"] is not None:
        raise AssertionError(ideal)
    if ideal["pixel_origin"] != "top-left" or ideal["pixel_centers"] != "half-integers":
        raise AssertionError(ideal)
    if (ideal["width"], ideal["height"], payload["width"], payload["height"]) != (WIDTH, HEIGHT, WIDTH, HEIGHT):
        raise AssertionError(payload)
    if payload["categorical"] is not categorical:
        raise AssertionError(payload["categorical"])
    _close([ideal["intrinsics"][key] for key in ("fx", "fy", "cx", "cy", "skew")], camera)
    fx, fy, cx, cy, skew = camera
    _close(ideal["camera_matrix"], [[fx, skew, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]])
    echoed = payload["distortion"]
    if echoed["model"] != "brown-conrady":
        raise AssertionError(echoed)
    _close([echoed[key] for key in ("k1", "k2", "p1", "p2", "k3")], coeff)
    if "premultiplied" not in payload["limitations"] or "HDR" not in payload["limitations"]:
        raise AssertionError(payload["limitations"])


def fail(client, arguments, needle):
    reply = client.call("tools/call", {"name": "blinder_undistort_reference", "arguments": arguments})
    result = reply["result"]
    if result.get("isError") is not True:
        raise AssertionError(reply)
    body = json.loads(result["content"][0]["text"])
    if body.get("code") != -32602 or needle not in body.get("error", ""):
        raise AssertionError(body)
    return body["error"]


def main(binary):
    from agent_e2e_test import McpClient

    with tempfile.TemporaryDirectory(prefix="lens-test-") as tmp:
        root = Path(tmp)
        mask = root / "mask.png"
        color = root / "color.png"
        fringe = root / "fringe.png"
        write_png(mask, mask_pixel, srgb=False)
        write_png(color, color_pixel, srgb=True)
        write_png(fringe, fringe_pixel, srgb=True)
        script = str(Path(__file__).resolve())
        run_expr(binary, f"import runpy; runpy.run_path({script!r})['write_hdr']({str(root)!r})")
        if not (root / "hdr.exr").is_file():
            raise AssertionError("HDR fixture missing")

        cases = []
        client = McpClient(binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            check_contract(client)

            def succeed(name, image, camera, coeff, *, categorical, kind, srgb):
                dest = root / name
                payload, _ = client.tool(
                    "blinder_undistort_reference",
                    _arguments(image, dest, camera, coeff, categorical),
                )
                check_camera(payload, camera, coeff, categorical)
                if sorted(path.name for path in dest.iterdir()) != ["image.png", "validity.png"]:
                    raise AssertionError(sorted(dest.iterdir()))
                if list(root.glob(".lens-*")):
                    raise AssertionError("staging directory was left behind")
                count = assert_mask(payload["validity"], filled=(kind == "identity"))
                if payload["valid_pixels"] != count:
                    raise AssertionError((payload["valid_pixels"], count))
                if not math.isclose(payload["coverage"], count / (WIDTH * HEIGHT), rel_tol=0.0, abs_tol=1e-12):
                    raise AssertionError(payload["coverage"])
                width, height, channels, got_srgb, _ = read_png(payload["image"])
                if (width, height, channels, got_srgb) != (WIDTH, HEIGHT, 4, srgb):
                    raise AssertionError((name, width, height, channels, got_srgb))
                cases.append({
                    "name": name,
                    "kind": kind,
                    "camera": list(camera),
                    "coeff": list(coeff),
                    "source": str(image),
                    "image": payload["image"],
                    "validity": payload["validity"],
                    "valid_pixels": count,
                })
                return payload

            succeed("identity-mask", mask, IDENTITY, ZERO, categorical=True, kind="identity", srgb=False)
            succeed("identity-color", color, IDENTITY, ZERO, categorical=False, kind="identity", srgb=True)
            succeed("radial-mask", mask, SIMPLE, RADIAL, categorical=True, kind="moved", srgb=False)
            succeed("tangential-mask", mask, SIMPLE, TANGENTIAL, categorical=True, kind="moved", srgb=False)
            succeed("skew-mask", mask, SKEWED, MIXED, categorical=True, kind="moved", srgb=False)
            succeed("fringe-color", fringe, SIMPLE, RADIAL, categorical=False, kind="fringe", srgb=True)
            assert_image((root / "identity-mask" / "image.png"), mask_pixel, srgb=False, label="identity mask")
            assert_image((root / "identity-color" / "image.png"), color_pixel, srgb=True, label="identity color")
            # Top row is y=0, left column is x=0, so a flipped image cannot pass as identity.
            if mask_pixel(0, 0)[0] != 0 or mask_pixel(0, HEIGHT - 1)[1] != HEIGHT - 1:
                raise AssertionError("label image does not encode orientation")

            base = _arguments(mask, root / "unused", SIMPLE, ZERO, True)
            missing = root / "missing.png"
            fail(client, {**base, "output_dir": str(root / "bad-missing"), "image": str(missing)}, "Invalid image path")
            fail(client, {**base, "output_dir": str(root / "bad-dir"), "image": str(root)}, "Invalid image path")
            notes = root / "notes.txt"
            notes.write_text("not an image")
            fail(client, {**base, "output_dir": str(root / "bad-text"), "image": str(notes)}, "Invalid image path")
            kept = root / "already"
            kept.mkdir()
            (kept / "sentinel").write_text("keep")
            fail(client, {**base, "output_dir": str(kept)}, "output_dir")
            if (kept / "sentinel").read_text() != "keep":
                raise AssertionError("existing output_dir was modified")
            fail(client, {**base, "output_dir": str(root / "bad-focal"),
                  "intrinsics": {"fx": -80, "fy": 80, "cx": 32, "cy": 24}}, "positive")
            fail(client, {**base, "output_dir": str(root / "bad-fold"),
                  "distortion": {"k1": -8, "k2": 0, "p1": 0, "p2": 0, "k3": 0}}, "Folded")
            fail(client, {**base, "output_dir": str(root / "bad-gross"),
                  "distortion": {"k1": 16, "k2": 0, "p1": 0, "p2": 0, "k3": 0}}, "Grossly")
            fail(client, {**base, "output_dir": str(root / "bad-infinite"),
                  "distortion": {"k1": 0, "k2": 0, "p1": 0, "p2": 0, "k3": 1e300}}, "Nonfinite")
            omitted = dict(base["distortion"])
            del omitted["k3"]
            fail(client, {**base, "output_dir": str(root / "bad-schema"), "distortion": omitted}, "missing")
            fail(client, {**base, "output_dir": str(root / "bad-extra"),
                  "distortion": {**base["distortion"], "k4": 0}}, "unexpected")
            fail(client, {**base, "output_dir": str(root / "bad-hdr"), "image": str(root / "hdr.exr"),
                  "categorical": False}, "HDR")
            for name in ("bad-missing", "bad-dir", "bad-text", "bad-focal", "bad-fold", "bad-gross",
                         "bad-infinite", "bad-schema", "bad-extra", "bad-hdr"):
                if (root / name).exists():
                    raise AssertionError(f"{name} was created")
        finally:
            client.close()

        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"width": WIDTH, "height": HEIGHT, "cases": cases}))
        run_expr(binary, f"import runpy; runpy.run_path({script!r})['verify']({str(manifest)!r})")
    print("lens_test ok")


def write_hdr(root):
    """Author a float OpenEXR fixture. Called inside Blender, not by the host."""
    import array
    import blinder

    path = str(Path(root) / "hdr.exr")
    image = blinder.data.images.new("hdr_probe", 8, 8, alpha=True, float_buffer=True)
    try:
        flat = array.array("f", [0.0] * (8 * 8 * 4))
        flat[0] = 4.0
        flat[3] = 1.0
        image.pixels.foreach_set(flat)
        image.filepath_raw = path
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)
    if not Path(path).is_file() or Path(path).stat().st_size < 32:
        raise RuntimeError("HDR fixture was not written")


def verify(manifest_path):
    """Independent warp, premultiplied color, and boundary dust. Runs inside Blender."""
    import numpy as np
    from blinder.lens import _bilinear, _center_span, _nearest

    bound = 1e-8
    manifest = json.loads(Path(manifest_path).read_text())
    width, height = manifest["width"], manifest["height"]

    def load(path, channels):
        got_w, got_h, got_c, srgb, pixels = read_png(path)
        if (got_w, got_h, got_c) != (width, height, channels):
            raise AssertionError((path, got_w, got_h, got_c))
        flat = np.array(pixels, dtype=np.uint8).reshape(height, width, channels)
        return flat, srgb

    def distort(camera, coeff):
        fx, fy, cx, cy, skew = camera
        k1, k2, p1, p2, k3 = coeff
        u = np.arange(width, dtype=np.float64) + 0.5
        v = np.arange(height, dtype=np.float64) + 0.5
        uu, vv = np.meshgrid(u, v)
        y = (vv - cy) / fy
        x = (uu - cx - skew * y) / fx
        r2 = x * x + y * y
        radial = 1.0 + k1 * r2 + k2 * r2 * r2 + k3 * r2 ** 3
        xd = x * radial + 2.0 * p1 * x * y + p2 * (r2 + 2.0 * x * x)
        yd = y * radial + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * x * y
        return fx * xd + skew * yd + cx, fy * yd + cy, uu, vv

    def snap(coord, limit):
        upper = float(limit) - 1.0
        coord = np.where((coord < 0.0) & (coord >= -bound), 0.0, coord)
        coord = np.where((coord > upper) & (coord <= upper + bound), upper, coord)
        nearest = np.rint(coord)
        inside = (coord >= 0.0) & (coord <= upper)
        return np.where(inside & (np.abs(coord - nearest) <= bound), nearest, coord)

    def span(coord, limit):
        return (coord >= -bound) & (coord <= float(limit) - 1.0 + bound)

    def linearize(rgb):
        return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)

    def encode(rgb):
        rgb = np.clip(rgb, 0.0, 1.0)
        return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(rgb, 1.0 / 2.4) - 0.055)

    def resample(source, ud, vd, mode):
        loaded = (source.astype(np.float32) / np.float32(255.0)).astype(np.float64)
        raw_s, raw_t = ud - 0.5, vd - 0.5
        valid = span(raw_s, width) & span(raw_t, height)
        s, t = snap(raw_s, width), snap(raw_t, height)
        x0 = np.floor(s).astype(np.int32)
        y0 = np.floor(t).astype(np.int32)
        tx, ty = s - np.floor(s), t - np.floor(t)
        x0s, x1s = np.clip(x0, 0, width - 1), np.clip(x0 + 1, 0, width - 1)
        y0s, y1s = np.clip(y0, 0, height - 1), np.clip(y0 + 1, 0, height - 1)
        taps = (loaded[y0s, x0s], loaded[y0s, x1s], loaded[y1s, x0s], loaded[y1s, x1s])
        weights = ((1.0 - tx) * (1.0 - ty), tx * (1.0 - ty), (1.0 - tx) * ty, tx * ty)
        prepared = []
        for tap in taps:
            rgb, alpha = tap[..., :3], tap[..., 3:4]
            if mode == "premul":
                prepared.append(np.concatenate((linearize(rgb) * alpha, alpha), axis=-1))
            elif mode == "straight":
                prepared.append(np.concatenate((linearize(rgb), alpha), axis=-1))
            elif mode == "gamma":
                prepared.append(tap)
            else:
                raise AssertionError(mode)
        mixed = np.zeros(prepared[0].shape, dtype=np.float64)
        for tap, weight in zip(prepared, weights):
            mixed += tap * weight[..., None]
        alpha = np.clip(mixed[..., 3], 0.0, 1.0)
        if mode == "premul":
            rgb = np.zeros(mixed[..., :3].shape, dtype=np.float64)
            np.divide(mixed[..., :3], alpha[..., None], out=rgb, where=alpha[..., None] > bound)
            rgb = encode(rgb)
        elif mode == "straight":
            rgb = encode(mixed[..., :3])
        else:
            rgb = np.clip(mixed[..., :3], 0.0, 1.0)
        encoded = np.concatenate((rgb, alpha[..., None]), axis=-1)
        on_center = valid & (tx <= bound) & (ty <= bound)
        encoded = np.where(on_center[..., None], loaded[y0s, x0s], encoded)
        encoded = np.where(valid[..., None], encoded, 0.0)
        return np.clip(np.rint(encoded * 255.0), 0, 255).astype(np.uint8), valid

    def nearest(source, ud, vd):
        nudged_u = np.where((ud < 0.0) & (ud >= -bound), 0.0, ud)
        nudged_v = np.where((vd < 0.0) & (vd >= -bound), 0.0, vd)
        valid = (nudged_u >= 0.0) & (nudged_v >= 0.0) & (nudged_u < width) & (nudged_v < height)
        ix = np.clip(np.floor(nudged_u), 0, width - 1).astype(np.int32)
        iy = np.clip(np.floor(nudged_v), 0, height - 1).astype(np.int32)
        picked = np.where(valid[..., None], source[iy, ix], 0).astype(np.uint8)
        return picked, valid

    xs = np.array([-1e-14, -1e-6, 0.0, width - 1.0, width - 1.0 + 1e-14, width - 1.0 + 1e-4])
    if _center_span(xs, width).tolist() != [True, False, True, True, True, False]:
        raise AssertionError(_center_span(xs, width).tolist())
    probe = np.zeros((4, 4, 4), np.float64)
    probe[0, 0] = (1.0, 0.0, 0.0, 1.0)
    probe[0, 1] = (0.0, 1.0, 0.0, 1.0)
    probe[0, 3] = (0.0, 0.0, 1.0, 1.0)
    kept, kept_valid = _bilinear(
        probe, np.array([[0.5 - 1e-14, 3.5 + 1e-14]]), np.array([[0.5, 0.5]]), True)
    if kept_valid.tolist() != [[True, True]] or kept[0, 0, 0] != 255 or kept[0, 1, 2] != 255:
        raise AssertionError((kept.tolist(), kept_valid.tolist()))
    lost, lost_valid = _bilinear(probe, np.array([[0.5 - 1e-6]]), np.array([[0.5]]), True)
    if bool(lost_valid[0, 0]) or int(lost[0, 0, 0]) != 0:
        raise AssertionError((lost.tolist(), lost_valid.tolist()))
    near, near_valid = _nearest(probe, np.array([[-1e-14]]), np.array([[0.1]]))
    if not bool(near_valid[0, 0]) or int(near[0, 0, 0]) != 255:
        raise AssertionError((near.tolist(), near_valid.tolist()))
    whole, whole_valid = _nearest(probe, np.array([[0.999]]), np.array([[0.1]]))
    if not bool(whole_valid[0, 0]) or int(whole[0, 0, 0]) != 255 or int(whole[0, 0, 1]) != 0:
        raise AssertionError(whole.tolist())

    for case in manifest["cases"]:
        source, _ = load(case["source"], 4)
        image, _ = load(case["image"], 4)
        validity, validity_srgb = load(case["validity"], 1)
        if validity_srgb:
            raise AssertionError(case["name"])
        ud, vd, uu, vv = distort(case["camera"], case["coeff"])
        if case["kind"] == "fringe":
            premul, valid = resample(source, ud, vd, "premul")
            straight, _ = resample(source, ud, vd, "straight")
            gamma, _ = resample(source, ud, vd, "gamma")
            delta = np.abs(image.astype(np.int16) - premul.astype(np.int16))
            if int(delta.max()) > 1:
                raise AssertionError(f"{case['name']} differs from premultiplied filtering by {int(delta.max())}")
            straight_gap = int(np.max(np.abs(image.astype(np.int16) - straight.astype(np.int16))[..., :3]))
            gamma_gap = int(np.max(np.abs(image.astype(np.int16) - gamma.astype(np.int16))[..., :3]))
            if straight_gap < 8 or gamma_gap < 8:
                raise AssertionError(f"{case['name']} fringe gaps straight={straight_gap} gamma={gamma_gap}")
        else:
            expected, valid = nearest(source, ud, vd)
            if not np.array_equal(image, expected):
                mismatch = np.argwhere(np.any(image != expected, axis=-1))
                y, x = (int(mismatch[0, 0]), int(mismatch[0, 1]))
                raise AssertionError(f"{case['name']} at {(x, y)}: {image[y, x].tolist()} != {expected[y, x].tolist()}")
        mask = validity[..., 0] == 255
        if not np.array_equal(mask, valid) or int(mask.sum()) != case["valid_pixels"]:
            raise AssertionError(f"{case['name']} coverage {int(mask.sum())} != {case['valid_pixels']}")
        moved = float(max(np.max(np.abs(ud - uu)), np.max(np.abs(vd - vv))))
        if case["kind"] == "identity":
            if moved > 1e-6 or not bool(valid.all()):
                raise AssertionError(f"{case['name']} moved {moved} or dropped a pixel")
            if float((ud - 0.5).min()) >= 0.0:
                raise AssertionError(f"{case['name']} did not produce boundary dust")
        elif moved < 0.25 or bool(valid.all()):
            raise AssertionError(f"{case['name']} did not move and crop the frame ({moved})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: lens_test.py <blinder>")
    main(sys.argv[1])

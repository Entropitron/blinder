#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Python-disabled MCP bake of a far, prelit tree impostor.

The numeric check projects the authored boxes with the standard library.
Compare that projection with Cycles tiles, including a held-out azimuth
midway between two views.
"""

import argparse
import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


TRUNK = ((0.0, 0.0, 1.0), (0.5, 0.5, 2.0))
CANOPY = ((0.9, 0.0, 1.55), (1.2, 0.9, 0.5))
VIEWS = 8
RESOLUTION = 48
PADDING = 2
HOLDOUT = 22.5


def aabb(center, size):
    return tuple(center[axis] - size[axis] * 0.5 for axis in range(3)), tuple(
        center[axis] + size[axis] * 0.5 for axis in range(3)
    )


BOXES = (aabb(*TRUNK), aabb(*CANOPY))


def union_bounds(boxes):
    low = [min(box[0][axis] for box in boxes) for axis in range(3)]
    high = [max(box[1][axis] for box in boxes) for axis in range(3)]
    center = [(low[axis] + high[axis]) * 0.5 for axis in range(3)]
    half = [(high[axis] - low[axis]) * 0.5 for axis in range(3)]
    scale = 2.0 * max(math.hypot(half[0], half[1]), half[2])
    return low, high, center, scale


def cross(left, right):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def norm(vector):
    length = math.sqrt(sum(value * value for value in vector))
    return tuple(value / length for value in vector)


def basis(azimuth):
    radians = math.radians(azimuth)
    direction = (math.sin(radians), -math.cos(radians), 0.0)
    forward = (-direction[0], -direction[1], 0.0)
    right = norm(cross(forward, (0.0, 0.0, 1.0)))
    up = norm(cross(right, forward))
    return direction, right, up


def hits_box(origin, direction, box):
    low, high = box
    start = -1e30
    end = 1e30
    for axis in range(3):
        if abs(direction[axis]) < 1e-12:
            if origin[axis] < low[axis] or origin[axis] > high[axis]:
                return False
            continue
        inverse = 1.0 / direction[axis]
        enter = (low[axis] - origin[axis]) * inverse
        leave = (high[axis] - origin[axis]) * inverse
        if enter > leave:
            enter, leave = leave, enter
        start = max(start, enter)
        end = min(end, leave)
        if start > end:
            return False
    return True


def project(azimuth, resolution, center, scale):
    _direction, right, up = basis(azimuth)
    forward = tuple(-value for value in _direction)
    mask = []
    for y in range(resolution):
        vertical = 0.5 - (y + 0.5) / resolution
        for x in range(resolution):
            horizontal = (x + 0.5) / resolution - 0.5
            point = tuple(
                center[axis] + right[axis] * horizontal * scale + up[axis] * vertical * scale
                for axis in range(3)
            )
            mask.append(any(hits_box(point, forward, box) for box in BOXES))
    return mask


def select_view(yaw, step, count):
    wrapped = float(yaw) % 360.0
    return int(math.floor(wrapped / step + 0.5)) % count


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def read_png(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("not a png")
    pos = 8
    width = height = color = None
    parts = []
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, compression, filtr, interlace = struct.unpack(">IIBBBBB", chunk)
            assert (bit, compression, filtr, interlace, color) == (8, 0, 0, 0, 6), (bit, color, interlace)
        elif tag == b"IDAT":
            parts.append(chunk)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(b"".join(parts))
    stride = width * 4
    rows = bytearray()
    previous = bytearray(stride)
    cursor = 0
    for _ in range(height):
        kind = raw[cursor]
        cursor += 1
        row = bytearray(raw[cursor : cursor + stride])
        cursor += stride
        if kind != 0:
            for index in range(stride):
                left = row[index - 4] if index >= 4 else 0
                above = previous[index]
                if kind == 1:
                    row[index] = (row[index] + left) & 255
                elif kind == 2:
                    row[index] = (row[index] + above) & 255
                elif kind == 3:
                    row[index] = (row[index] + ((left + above) // 2)) & 255
                elif kind == 4:
                    upper_left = previous[index - 4] if index >= 4 else 0
                    estimate = left + above - upper_left
                    choices = (
                        (abs(estimate - left), left),
                        (abs(estimate - above), above),
                        (abs(estimate - upper_left), upper_left),
                    )
                    row[index] = (row[index] + min(choices)[1]) & 255
                else:
                    raise AssertionError(f"png filter {kind}")
        previous = row
        rows.extend(row)
    return width, height, bytes(rows)


def write_png(width, height, rgba):
    raw = bytearray()
    row = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * row : (y + 1) * row])
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def codec_roundtrip():
    pixels = bytes([10, 20, 30, 255, 0, 0, 0, 0, 1, 2, 3, 4, 255, 255, 255, 128])
    width, height, decoded = read_png(write_png(2, 2, pixels))
    assert (width, height, decoded) == (2, 2, pixels)


def iou(left, right):
    overlap = sum(1 for a, b in zip(left, right) if a and b)
    union = sum(1 for a, b in zip(left, right) if a or b)
    return overlap / union if union else 0.0


def centroid_x(mask, resolution):
    total = count = 0.0
    for index, covered in enumerate(mask):
        if covered:
            total += (index % resolution) + 0.5
            count += 1
    return (total / count) / resolution


def luma(rgba, atlas_width, rect):
    total = count = 0.0
    for y in range(rect["height"]):
        for x in range(rect["width"]):
            pixel = (rect["y"] + y) * atlas_width + rect["x"] + x
            red, green, blue, alpha = rgba[pixel * 4 : pixel * 4 + 4]
            if alpha >= 128:
                total += 0.2126 * red + 0.7152 * green + 0.0722 * blue
                count += 1
    return total / count if count else 0.0


def tile_mask(rgba, atlas_width, rect):
    mask = []
    for y in range(rect["height"]):
        for x in range(rect["width"]):
            pixel = ((rect["y"] + y) * atlas_width + rect["x"] + x) * 4
            mask.append(rgba[pixel + 3] >= 128)
    return mask


def sample(rgba, width, x, y):
    pixel = (y * width + x) * 4
    return rgba[pixel : pixel + 4]


class McpClient:
    def __init__(self, binary, log):
        self._err = open(log, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [binary, "-c", "mcp", "--no-python", "--default-timeout", "300"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._err,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method, params=None):
        self._id += 1
        request = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            self._err.flush()
            raise AssertionError(f"MCP EOF during {method}. log={self._err.name}")
        response = json.loads(line)
        assert response.get("id") == self._id, response
        return response

    def tool(self, name, arguments):
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        result = response["result"]
        if result.get("isError"):
            raise AssertionError(result["content"][0]["text"])
        return json.loads(result["content"][0]["text"])

    def close(self):
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)
        self._err.close()


def reject(client, arguments):
    response = client.call("tools/call", {"name": "blinder_bake_impostor", "arguments": arguments})
    result = response["result"]
    assert result["isError"], result
    return json.loads(result["content"][0]["text"])["error"]


def stage_leftovers(path: Path) -> list[str]:
    prefix = "." + path.name + ".impostor-stage-"
    parent = path.parent
    if not parent.is_dir():
        return []
    return sorted(child.name for child in parent.iterdir() if child.name.startswith(prefix))


def scene_key(report):
    meshes = tuple(
        sorted(
            (item["name"], tuple(item["transform"]["location"]), item["counts"]["vertices"])
            for item in report["meshes"]
        )
    )
    others = tuple(sorted((item["name"], item["type"]) for item in report["other_objects"]))
    return (report["object_count"], report["render_engine"], report["active_camera"], meshes, others)


def cube(name, center, size, material, parent=None):
    spec = {
        "kind": "cube",
        "name": name,
        "location": list(center),
        "scale": list(size),
        "material": material,
        "params": {"size": 1},
    }
    if parent:
        spec["parent"] = parent
    return spec


def compile_scene(client, name, objects, animation=None):
    spec = {
        "schema_version": "1.0",
        "name": name,
        "units": "meters",
        "materials": {
            "Bark": {"pbr": {"base_color": [0.16, 0.08, 0.04, 1], "metallic": 0, "roughness": 1}},
            "Leaf": {"pbr": {"base_color": [0.08, 0.32, 0.06, 1], "metallic": 0, "roughness": 1}},
        },
        "objects": objects,
    }
    if animation:
        spec["animation"] = animation
    client.tool("blinder_compile_scene", {"clear": True, "spec": spec})


def walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_strings(item)


def check_manifest(root, body, rgba, width, height):
    low, high, center, scale = union_bounds(BOXES)
    for axis in range(3):
        assert abs(body["bounds"]["min"][axis] - low[axis]) < 1e-4, body["bounds"]
        assert abs(body["bounds"]["max"][axis] - high[axis]) < 1e-4, body["bounds"]
        assert abs(body["pivot"]["card_center"][axis] - center[axis]) < 1e-4
    assert abs(body["scale"]["width_m"] - scale) < 1e-4, (body["scale"], scale)
    assert body["scale"]["height_m"] == body["scale"]["width_m"]
    assert body["pivot"]["mesh_origin"] == [0.0, 0.0, 1.0]
    assert body["lighting"]["relightable"] is False
    assert body["lighting"]["baked"] == "prelit"
    assert body["lighting"]["display"] == "unlit"
    assert "Lumen Lane" in body["use"]
    assert body["up"] == "Z" and body["basis"]["up"] == [0, 0, 1]
    assert body["basis"]["azimuth_zero_camera"] == [0, -1, 0]
    assert body["basis"]["image_right_at_zero"] == [1, 0, 0]
    assert body["renderer"]["camera"] == "orthographic"
    assert body["renderer"]["transparent"] is True
    assert body["renderer"]["denoising"] is False
    assert body["frame_padding"] == 0
    assert body["texel_padding"] == PADDING
    assert body["members"] == ["Tree", "Canopy"]
    assert body["atlas"]["file"] == "atlas.png"
    assert body["atlas"]["algorithm"] == "sha256"
    assert body["atlas"]["digest"] == hashlib.sha256((root / "atlas.png").read_bytes()).hexdigest()
    receipt = body.pop("receipt")
    assert receipt == hashlib.sha256(canonical(body)).hexdigest()
    assert "signature" not in canonical(body).decode()
    for text in walk_strings(body):
        assert not text.startswith("/") and not text.startswith("\\") and "tmp" not in text.lower()
    step = body["selection"]["step_degrees"]
    azimuths = body["selection"]["azimuths"]
    assert azimuths == [index * step for index in range(VIEWS)]
    assert select_view(0, step, VIEWS) == 0
    assert select_view(HOLDOUT, step, VIEWS) == 1
    assert select_view(180, step, VIEWS) == 4
    assert select_view(337.5, step, VIEWS) == 0
    pitch = body["grid"]["pitch"]
    assert pitch == RESOLUTION + 2 * PADDING
    assert body["grid"]["columns"] == 3 and body["grid"]["rows"] == 3
    assert (width, height) == (pitch * 3, pitch * 3)
    masks = []
    for view in body["views"]:
        rect = view["rect"]
        assert rect["width"] == rect["height"] == RESOLUTION
        assert view["uv"]["origin"] == "top_left" and view["uv"]["v"] == "down"
        direction, right, up = basis(view["azimuth_deg"])
        for got, expect in (
            (view["camera_direction"], direction),
            (view["image_right"], right),
            (view["image_up"], up),
        ):
            assert all(abs(a - b) < 1e-5 for a, b in zip(got, expect)), (got, expect)
        for x in range(RESOLUTION):
            assert sample(rgba, width, rect["x"] + x, rect["y"] - 1) == sample(rgba, width, rect["x"] + x, rect["y"])
            assert sample(rgba, width, rect["x"] + x, rect["y"] + RESOLUTION) == sample(
                rgba, width, rect["x"] + x, rect["y"] + RESOLUTION - 1
            )
        masks.append(tile_mask(rgba, width, rect))
        analytic = project(view["azimuth_deg"], RESOLUTION, center, scale)
        score = iou(masks[-1], analytic)
        assert score >= 0.8, (view["azimuth_deg"], score)
    assert any(sample(rgba, width, body["views"][0]["rect"]["x"] + x, body["views"][0]["rect"]["y"])[3] > 200 for x in range(RESOLUTION))
    empty = pitch * 2
    assert all(sample(rgba, width, empty + x, empty + y)[3] == 0 for y in range(pitch) for x in range(pitch))
    front = centroid_x(masks[0], RESOLUTION)
    back = centroid_x(masks[4], RESOLUTION)
    # The tall trunk sits left of the card center at azimuth 0, and flips at 180.
    assert front < 0.45 and back > 0.55, (front, back)
    assert luma(rgba, width, body["views"][0]["rect"]) > luma(rgba, width, body["views"][4]["rect"])
    return masks, center, scale, step


def check_holdout(root, body, masks, center, scale, step, holdout_rgba):
    hold_mask = [holdout_rgba[index * 4 + 3] >= 128 for index in range(RESOLUTION * RESOLUTION)]
    analytic = project(HOLDOUT, RESOLUTION, center, scale)
    hold_iou = iou(hold_mask, analytic)
    assert hold_iou >= 0.8, hold_iou
    chosen = select_view(HOLDOUT, step, VIEWS)
    opposite = (chosen + VIEWS // 2) % VIEWS
    seam = iou(hold_mask, masks[chosen])
    far = iou(hold_mask, masks[opposite])
    assert seam > far + 0.05, (seam, far, chosen, opposite)
    covered = sum(1 for pixel, card in zip(hold_mask, masks[chosen]) if pixel and card)
    recall = covered / sum(hold_mask)
    assert recall >= 0.7, recall
    assert not (root / "impostor.json").read_text(encoding="utf-8").count("holdout")
    return hold_iou, seam, recall


def main():
    assert "numpy" not in sys.modules
    codec_roundtrip()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--sample", default="", help="Copy the finished bake here for a consumer.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_impostor_") as tmp:
        root = Path(tmp)
        log = root / "mcp.log"
        client = McpClient(args.binary, log)
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            listed = client.call("tools/list")["result"]["tools"]
            names = {tool["name"] for tool in listed}
            assert "blinder_run_python" not in names
            assert "blinder_bake_impostor" in names
            description = next(tool["description"] for tool in listed if tool["name"] == "blinder_bake_impostor")
            assert "not relightable" in description
            disabled = client.call(
                "tools/call", {"name": "blinder_run_python", "arguments": {"code": "result = 1"}}
            )["result"]
            assert disabled["isError"] and "disabled" in disabled["content"][0]["text"]

            compile_scene(
                client,
                "Rejects",
                [cube("Marker", (0, 0, 0.5), (1, 1, 1), "Bark"), {"kind": "empty", "name": "Empty"}],
            )
            assert "minimum" in reject(client, {"output_dir": str(root / "low"), "target": "Marker", "views": 2})
            assert "not found" in reject(client, {"output_dir": str(root / "miss"), "target": "Missing"})
            assert "static mesh" in reject(client, {"output_dir": str(root / "empty"), "target": "Empty"})
            assert not (root / "low").exists() and not (root / "miss").exists()

            compile_scene(
                client,
                "Modified",
                [{**cube("Marker", (0, 0, 0.5), (1, 1, 1), "Bark"), "modifiers": [{"type": "SUBSURF"}]}],
            )
            assert "modifiers" in reject(client, {"output_dir": str(root / "mod"), "target": "Marker"})

            compile_scene(
                client,
                "Animated",
                [cube("Marker", (0, 0, 0.5), (1, 1, 1), "Bark")],
                animation=[{
                    "type": "keyframes",
                    "target": "Marker",
                    "keyframes": [
                        {"frame": 1, "location": [0, 0, 0.5]},
                        {"frame": 6, "location": [0.4, 0, 0.5]},
                    ],
                }],
            )
            before = scene_key(client.tool("blinder_inspect_scene", {}))
            untouched = root / "anim"
            untouched.mkdir()
            assert "must not already exist" in reject(client, {"output_dir": str(untouched), "target": "Marker"})
            assert list(untouched.iterdir()) == []
            missing = root / "animated-out"
            assert "animated" in reject(client, {"output_dir": str(missing), "target": "Marker"})
            assert not missing.exists() and stage_leftovers(missing) == []
            assert scene_key(client.tool("blinder_inspect_scene", {})) == before

            compile_scene(client, "Static", [cube("Marker", (0, 0, 0.5), (1, 1, 1), "Bark")])
            occupied = root / "occupied"
            occupied.mkdir()
            (occupied / "keep.txt").write_text("keep", encoding="utf-8")
            assert "must not already exist" in reject(client, {"output_dir": str(occupied), "target": "Marker"})
            assert (occupied / "keep.txt").read_text(encoding="utf-8") == "keep"
            fresh = root / "hold-clash"
            assert "matches a baked view" in reject(
                client, {"output_dir": str(fresh), "target": "Marker", "holdout_azimuths": [360]}
            )
            assert not fresh.exists() and stage_leftovers(fresh) == []

            compile_scene(
                client,
                "Tree",
                [
                    cube("Tree", TRUNK[0], TRUNK[1], "Bark"),
                    cube("Canopy", CANOPY[0], CANOPY[1], "Leaf", parent="Tree"),
                ],
            )
            before = scene_key(client.tool("blinder_inspect_scene", {}))
            interrupted = root / "interrupted"
            assert "timed out" in reject(
                client,
                {
                    "output_dir": str(interrupted),
                    "target": "Tree",
                    "views": 16,
                    "resolution": 128,
                    "padding": PADDING,
                    "samples": 4,
                    "timeout_s": 0.05,
                },
            )
            assert scene_key(client.tool("blinder_inspect_scene", {})) == before
            assert not interrupted.exists() and stage_leftovers(interrupted) == []
            out = root / "baked"
            report = client.tool(
                "blinder_bake_impostor",
                {
                    "output_dir": str(out),
                    "target": "Tree",
                    "views": VIEWS,
                    "resolution": RESOLUTION,
                    "padding": PADDING,
                    "samples": 1,
                    "holdout_azimuths": [HOLDOUT],
                    "timeout_s": 300,
                },
            )
            assert scene_key(client.tool("blinder_inspect_scene", {})) == before
            assert report["scene_unchanged"] is True and report["relightable"] is False
            assert report["lighting"] == "prelit"
            assert sorted(path.name for path in out.iterdir()) == ["atlas.png", "holdout_0.png", "impostor.json"]
            manifest_bytes = (out / "impostor.json").read_bytes()
            manifest_text = manifest_bytes.decode()
            assert manifest_bytes.endswith(b"\n")
            assert "/tmp" not in manifest_text and "\\" not in manifest_text
            body = json.loads(manifest_text)
            assert body["receipt"] == report["receipt"]
            assert "manifest_digest" not in body
            assert report["manifest_digest"] == hashlib.sha256(manifest_bytes).hexdigest()
            assert report["manifest_digest"] != report["receipt"]
            assert body["atlas"]["digest"] == report["atlas_digest"]
            width, height, rgba = read_png((out / "atlas.png").read_bytes())
            masks, center, scale, step = check_manifest(out, body, rgba, width, height)
            hold_width, hold_height, hold_rgba = read_png((out / report["holdouts"][0]["file"]).read_bytes())
            assert (hold_width, hold_height) == (RESOLUTION, RESOLUTION)
            hold_iou, seam, recall = check_holdout(out, body, masks, center, scale, step, hold_rgba)
            front = luma(rgba, width, body["views"][0]["rect"])
            back = luma(rgba, width, body["views"][4]["rect"])
            again = reject(client, {"output_dir": str(out), "target": "Tree"})
            assert "must not already exist" in again
            assert (out / "atlas.png").is_file()
            assert stage_leftovers(out) == []
            if args.sample:
                shutil.copytree(out, args.sample)
        finally:
            client.close()
    assert "numpy" not in sys.modules
    print(
        "impostor ok "
        f"holdout_iou={hold_iou:.3f} seam_iou={seam:.3f} recall={recall:.3f} "
        f"front_luma={front:.1f} back_luma={back:.1f} "
        f"atlas_digest={report['atlas_digest']} "
        f"manifest_digest={report['manifest_digest']} "
        f"receipt={report['receipt']}"
    )


if __name__ == "__main__":
    main()

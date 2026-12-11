#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check that vase and teapot texture pixels, color space, and UVs survive export.

Usage:
    python3 tests/blinder/texture_pixels_test.py /path/to/blinder

The scenes are the vendored CC0 teapot and antique ceramic vase. Nothing here
writes a reference image; each render is compared with the source render from
the same run.

glTF channel packing is read from
scripts/addons_core/io_scene_gltf2/blender/exp/material/image.py
(__get_image_data_mapping and the destination-channel rewrite). A texture
plugged straight into Metallic is taken from source channel B and written to
destination B. Roughness is taken from source channel G and written to
destination G. Occlusion, when present, is destination R; the vase has no
occlusion map, and that channel is filled white. The vase metal and rough
EXRs are grayscale, so those source channels match the red channel too.

Measured on Blinder 0.2.1 (7d3d64f1), Linux x64, against these two scenes:

- Vase and teapot JPEGs embedded in the GLB were byte-identical to the source
  files. AUTO export keeps the original JPEG when the file magic matches.
- The vase USDZ stored all four source files byte-for-byte, and the teapot
  USDZ stored both JPEGs byte-for-byte. EXR stayed EXR.
- The vase metal/rough EXRs become one PNG. Mean absolute error of the packed
  G channel against the roughness EXR was 1.94e-5, and of B against the metal
  EXR was 1.38e-6. The normal PNG against the normal EXR was 8.76e-5.
  image.pixels returns the samples stored in the file. Reading that PNG as
  sRGB did not change the buffer, so this comparison is of stored samples
  against the linear EXR. An sRGB-encoded data PNG would miss by far more
  than one 8-bit step. TEXTURE_MAE_LIMIT is 0.004, just above 1/255.
- Beauty renders used view front, 48x48, 4 samples, CPU, denoising off, Cycles
  seed 0, and the studio_three_point preset. Mean absolute error against the
  source render was 0.000666 (vase GLB), 0.000166 (vase USDZ), 0.002208
  (teapot GLB), and 0.000620 (teapot USDZ). Flipping V on the vase UVs before
  export raised the GLB error to 0.0186. RENDER_MAE_LIMIT is 0.008: above the
  measured round trip, below that flip. Inverting the normal map's green
  channel raised that channel's error from 7.59e-6 to 0.00558, which also
  misses TEXTURE_MAE_LIMIT.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any


RPC_TIMEOUT_S = 180.0
ROOT = Path(__file__).resolve().parents[2]

# See the module docstring for the measured run these limits come from.
TEXTURE_MAE_LIMIT = 0.004
RENDER_MAE_LIMIT = 0.008

SCENES: list[dict[str, Any]] = [
    {
        "label": "antique_ceramic_vase_01",
        "path": ROOT / "tests/scenes/antique_ceramic_vase_01/antique_ceramic_vase_01_1k.usdc",
        "mesh": "Cylinder_006",
        "textures": ROOT / "tests/scenes/antique_ceramic_vase_01/textures",
        "byte_copies": [
            "antique_ceramic_vase_01_diff_1k.jpg",
        ],
        "usd_byte_copies": [
            "antique_ceramic_vase_01_diff_1k.jpg",
            "antique_ceramic_vase_01_metal_1k.exr",
            "antique_ceramic_vase_01_rough_1k.exr",
            "antique_ceramic_vase_01_nor_gl_1k.exr",
        ],
        "usd_color_space": {
            "antique_ceramic_vase_01_diff_1k.jpg": "sRGB",
            "antique_ceramic_vase_01_metal_1k.exr": "raw",
            "antique_ceramic_vase_01_rough_1k.exr": "raw",
            "antique_ceramic_vase_01_nor_gl_1k.exr": "raw",
        },
        "packed_channels": [
            {
                "name_has": "rough_1k",
                "dst": 1,
                "source": "antique_ceramic_vase_01_rough_1k.exr",
                "src": 1,
            },
            {
                "name_has": "metal_1k",
                "dst": 2,
                "source": "antique_ceramic_vase_01_metal_1k.exr",
                "src": 2,
            },
        ],
        "packed_white_channel": {"name_has": "metal_1k", "channel": 0},
        "rgb_maps": [
            {
                "name_has": "nor_gl",
                "source": "antique_ceramic_vase_01_nor_gl_1k.exr",
            }
        ],
    },
    {
        "label": "teapot",
        "path": ROOT / "tests/scenes/teapot/Teapot.usd",
        "mesh": "Geometry",
        "textures": ROOT / "tests/scenes/teapot/textures",
        "byte_copies": [
            "tea_set_01_diff_2k.jpg",
            "tea_set_01_arm_2k.jpg",
        ],
        "usd_byte_copies": [
            "tea_set_01_diff_2k.jpg",
            "tea_set_01_arm_2k.jpg",
        ],
        "usd_color_space": {
            "tea_set_01_diff_2k.jpg": "sRGB",
            "tea_set_01_arm_2k.jpg": "raw",
        },
        "packed_channels": [],
        "packed_white_channel": None,
        "rgb_maps": [],
    },
]


class StdioJsonRpcClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._next_id = 0

        def _pump_stdout() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _pump_stderr() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr_lines.append(line)

        threading.Thread(target=_pump_stdout, daemon=True).start()
        threading.Thread(target=_pump_stderr, daemon=True).start()

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def call(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self._next_id += 1
            payload["id"] = self._next_id
        if params is not None:
            payload["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        if notify:
            return {}
        try:
            line = self._stdout_q.get(timeout=RPC_TIMEOUT_S)
        except queue.Empty as exc:
            raise AssertionError(f"Timed out waiting for {method}.\nSTDERR:\n{self.stderr_text}") from exc
        if line is None:
            raise AssertionError(f"EOF waiting for {method}.\nSTDERR:\n{self.stderr_text}")
        return json.loads(line)

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, f"{name} failed: {resp}\nSTDERR:\n{self.stderr_text}"
        result = resp["result"]
        text = result["content"][0]["text"]
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = text
        result["data"] = data
        return result

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def _require_ok(reply: dict[str, Any], label: str) -> dict[str, Any]:
    assert reply["isError"] is False, f"{label}: {reply['data']}"
    data = reply["data"]
    assert isinstance(data, dict), data
    return data


COMPARE_CODE = r"""
import json, os, struct, zipfile
import numpy as np
import blinder
from pxr import Usd, UsdShade

spec = json.loads(os.environ["TEXTURE_PIXEL_SPEC"])

def load_rgb(path, space):
    img = blinder.data.images.load(path, check_existing=False)
    img.colorspace_settings.name = space
    img.colorspace_settings.is_data = space == "Non-Color"
    w, h = img.size
    buf = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(buf)
    blinder.data.images.remove(img)
    return np.flipud(buf.reshape(h, w, 4)[:, :, :3])

def mae(a, b):
    err = np.abs(a.astype(np.float64) - b.astype(np.float64))
    return float(err.mean())

def glb_images(path):
    data = open(path, "rb").read()
    offset = 12
    doc = None
    blob = b""
    while offset + 8 <= len(data):
        length, ctype = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset:offset + length]
        offset += length
        if ctype == 0x4E4F534A:
            doc = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            blob = chunk
    found = []
    for image in doc.get("images") or []:
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        raw = blob[start:start + view["byteLength"]]
        found.append({"name": image.get("name") or "", "mime": image.get("mimeType"), "raw": raw})
    return found

def usd_files(path):
    found = {}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            found[os.path.basename(info.filename)] = archive.read(info.filename)
    return found

def usd_color_spaces(path):
    stage = Usd.Stage.Open(path)
    spaces = {}
    for prim in stage.Traverse():
        shader = UsdShade.Shader(prim)
        if not shader:
            continue
        ident = shader.GetShaderId() if hasattr(shader, "GetShaderId") else None
        if not ident:
            attr = shader.GetIdAttr()
            ident = attr.Get() if attr else None
        if str(ident or "") != "UsdUVTexture":
            continue
        file_in = shader.GetInput("file")
        asset = file_in.Get() if file_in else None
        path_attr = getattr(asset, "path", None)
        filename = os.path.basename(str(path_attr if path_attr else asset or ""))
        space_in = shader.GetInput("sourceColorSpace")
        spaces[filename] = str(space_in.Get()) if space_in and space_in.Get() is not None else ""
    return spaces

report = {}
for label, scene in spec["scenes"].items():
    images = glb_images(scene["glb"])
    embedded = usd_files(scene["usdz"])
    entry = {"byte_copies": {}, "usd_bytes": {}, "channels": [], "rgb": [], "renders": {}, "usd_color_space": usd_color_spaces(scene["usdz"])}
    texdir = scene["textures"]
    for name in scene["byte_copies"]:
        src = open(os.path.join(texdir, name), "rb").read()
        hits = [image for image in images if image["raw"] == src]
        entry["byte_copies"][name] = len(hits) == 1
    for name in scene["usd_byte_copies"]:
        src = open(os.path.join(texdir, name), "rb").read()
        entry["usd_bytes"][name] = embedded.get(name) == src
    cache = {}
    def source_rgb(name):
        if name not in cache:
            cache[name] = load_rgb(os.path.join(texdir, name), "Non-Color")
        return cache[name]
    decoded = []
    for image in images:
        if image["mime"] == "image/png":
            dest = os.path.join(spec["tmp"], label + "_" + image["name"].replace("/", "_") + ".png")
            open(dest, "wb").write(image["raw"])
            decoded.append((image["name"], load_rgb(dest, "Non-Color")))
    for check in scene["packed_channels"]:
        src = source_rgb(check["source"])
        matched = [(name, rgb) for name, rgb in decoded if check["name_has"] in name]
        dst_name, rgb = matched[0]
        entry["channels"].append({
            "image": dst_name,
            "source": check["source"],
            "dst": check["dst"],
            "src": check["src"],
            "mae": mae(rgb[:, :, check["dst"]], src[:, :, check["src"]]),
        })
    white = scene.get("packed_white_channel")
    if white:
        matched = [rgb for name, rgb in decoded if white["name_has"] in name]
        entry["white_mean"] = float(matched[0][:, :, white["channel"]].mean())
    for check in scene["rgb_maps"]:
        src = source_rgb(check["source"])
        matched = [(name, rgb) for name, rgb in decoded if check["name_has"] in name]
        dst_name, rgb = matched[0]
        entry["rgb"].append({
            "image": dst_name,
            "source": check["source"],
            "mae": mae(rgb, src),
            "green_mae": mae(rgb[:, :, 1], src[:, :, 1]),
            "flipped_green_mae": mae(1.0 - rgb[:, :, 1], src[:, :, 1]),
        })
    src_render = load_rgb(scene["renders"]["source"], "sRGB")
    for kind in ("glb", "usdz"):
        entry["renders"][kind] = mae(src_render, load_rgb(scene["renders"][kind], "sRGB"))
    report[label] = entry

result = report
"""


def _set_seed(client: StdioJsonRpcClient) -> None:
    reply = client.tool(
        "blinder_run_python",
        {"code": "import blinder\nblinder.context.scene.cycles.seed = 0\nresult = 0\n"},
    )
    data = _require_ok(reply, "set seed")
    assert data["ok"] is True, data


def _render(client: StdioJsonRpcClient, path: str) -> None:
    _set_seed(client)
    reply = client.tool(
        "blinder_render_view",
        {
            "filepath": path,
            "view": "front",
            "resolution": [48, 48],
            "samples": 4,
            "device": "CPU",
            "use_denoising": False,
            "inline_image": False,
            "lighting_preset": "studio_three_point",
        },
    )
    data = _require_ok(reply, f"render {path}")
    view = data.get("view") if isinstance(data.get("view"), dict) else {}
    assert view.get("width") == 48 and view.get("height") == 48, data
    assert os.path.isfile(path), path


def _assert_report(report: dict[str, Any]) -> None:
    for scene in SCENES:
        label = scene["label"]
        entry = report[label]
        for name, copied in entry["byte_copies"].items():
            assert copied, f"{label} GLB dropped or recompressed {name}: {entry['byte_copies']}"
        for name, copied in entry["usd_bytes"].items():
            assert copied, f"{label} USDZ dropped or recompressed {name}: {entry['usd_bytes']}"
        for name, expected in scene["usd_color_space"].items():
            actual = entry["usd_color_space"].get(name)
            assert actual == expected, f"{label} {name} sourceColorSpace {actual!r} != {expected!r}: {entry['usd_color_space']}"
        for channel in entry["channels"]:
            assert channel["mae"] <= TEXTURE_MAE_LIMIT, channel
            print(
                f"[MEASURED] {label} {channel['source']} -> GLB channel {channel['dst']} "
                f"MAE {channel['mae']:.6g} (limit {TEXTURE_MAE_LIMIT})"
            )
        if scene["packed_white_channel"] is not None:
            assert entry["white_mean"] > 0.99, entry
        for rgb in entry["rgb"]:
            assert rgb["mae"] <= TEXTURE_MAE_LIMIT, rgb
            assert rgb["green_mae"] <= TEXTURE_MAE_LIMIT, rgb
            # A DirectX-style green flip of this normal map clears the same limit.
            assert rgb["flipped_green_mae"] > TEXTURE_MAE_LIMIT, rgb
            print(
                f"[MEASURED] {label} {rgb['source']} RGB MAE {rgb['mae']:.6g}, "
                f"green MAE {rgb['green_mae']:.6g}, "
                f"green-flipped MAE {rgb['flipped_green_mae']:.6g} (limit {TEXTURE_MAE_LIMIT})"
            )
        for kind, value in entry["renders"].items():
            assert value <= RENDER_MAE_LIMIT, f"{label} {kind} render MAE {value} > {RENDER_MAE_LIMIT}"
            print(f"[MEASURED] {label} {kind} render MAE {value:.6g} (limit {RENDER_MAE_LIMIT})")


def test_texture_pixels(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_texture_pixels_")
    client = StdioJsonRpcClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "texture-pixels", "version": "1"},
            },
        )
        assert "result" in init, init
        client.call("notifications/initialized", notify=True)

        spec_scenes: dict[str, Any] = {}
        for scene in SCENES:
            label = scene["label"]
            _require_ok(client.tool("blinder_scene_reset", {}), "reset")
            imported = _require_ok(client.tool("blinder_import_asset", {"filepath": str(scene["path"])}), label)
            names = [obj["name"] for obj in imported["imported_objects"] if obj["type"] == "MESH"]
            assert names == [scene["mesh"]], imported["imported_objects"]

            glb = os.path.join(tmp, f"{label}.glb")
            usdz = os.path.join(tmp, f"{label}.usdz")
            _require_ok(
                client.tool("blinder_export_asset", {"filepath": glb, "profile": "gltf_glb", "targets": [scene["mesh"]]}),
                f"{label} glb",
            )
            _require_ok(
                client.tool("blinder_export_asset", {"filepath": usdz, "profile": "usd_arkit", "targets": [scene["mesh"]]}),
                f"{label} usdz",
            )
            source_render = os.path.join(tmp, f"{label}_source.png")
            _render(client, source_render)

            _require_ok(client.tool("blinder_scene_reset", {}), "reset")
            _require_ok(client.tool("blinder_import_asset", {"filepath": glb}), f"{label} reimport glb")
            glb_render = os.path.join(tmp, f"{label}_glb.png")
            _render(client, glb_render)

            _require_ok(client.tool("blinder_scene_reset", {}), "reset")
            _require_ok(client.tool("blinder_import_asset", {"filepath": usdz}), f"{label} reimport usdz")
            usdz_render = os.path.join(tmp, f"{label}_usdz.png")
            _render(client, usdz_render)

            spec_scenes[label] = {
                "glb": glb,
                "usdz": usdz,
                "textures": str(scene["textures"]),
                "byte_copies": scene["byte_copies"],
                "usd_byte_copies": scene["usd_byte_copies"],
                "packed_channels": scene["packed_channels"],
                "packed_white_channel": scene["packed_white_channel"],
                "rgb_maps": scene["rgb_maps"],
                "renders": {"source": source_render, "glb": glb_render, "usdz": usdz_render},
            }

        spec_path = os.path.join(tmp, "spec.json")
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump({"tmp": tmp, "scenes": spec_scenes}, fh)
        code = f"import os\nos.environ['TEXTURE_PIXEL_SPEC'] = open({json.dumps(spec_path)}, encoding='utf-8').read()\n" + COMPARE_CODE
        reply = client.tool("blinder_run_python", {"code": code})
        data = _require_ok(reply, "compare")
        assert data["ok"] is True, data
        report = data["result"]
        assert isinstance(report, dict), data
        _assert_report(report)
        print("[PASS] texture pixels, color space, and UV placement")
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare exported vase and teapot textures to their sources.")
    parser.add_argument("blinder_bin", help="Path to the Blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2
    test_texture_pixels(args.blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

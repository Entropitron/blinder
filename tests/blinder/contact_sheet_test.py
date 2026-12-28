#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for blinder_contact_sheet.

There is no local blinder binary in the unit checkout. This file is the proof
the plan names; py_compile is the local check. It is not claimed to have run.
Cells are 64 px and render with Cycles at 4 samples through render_view.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "180"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            request["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        is_error, payload = self.tool_raw(name, arguments)
        assert is_error is False, payload
        return payload

    def tool_raw(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        assert "result" in response, response
        result = response["result"]
        payload = json.loads(result["content"][0]["text"])
        return bool(result["isError"]), payload

    def python(self, code: str) -> Any:
        payload = self.tool("blinder_run_python", {"code": code, "timeout_s": 180})
        assert payload["ok"] is True, payload
        return payload["result"]

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)



_STATE = r"""
import hashlib
import numpy as np
import blinder

obj = blinder.data.objects["Sphere"]
count = len(obj.data.vertices)
coords = np.empty(count * 3, dtype=np.float32)
obj.data.vertices.foreach_get("co", coords)
result = {
    "objects": len(blinder.data.objects),
    "digest": hashlib.sha256(coords.tobytes()).hexdigest(),
    "location": [float(v) for v in obj.location],
}
"""

_SETUP = r"""
import blinder

blinder.clear_scene()
sphere = blinder.create_uv_sphere("Sphere", radius=0.5, segments=32, rings=16, calc_uvs=False)
sphere.location = (0.0, 0.0, 0.0)
result = {"verts": len(sphere.data.vertices)}
"""

# Loads a sheet top-down (row 0 at the top, like the returned rectangles) and
# evaluates `ANALYSIS`, which sets `result`.
_ANALYZE = r"""
import numpy as np
import blinder

def load_top_down(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return np.flipud(buf.reshape((h, w, 4)))[:, :, :3].copy()
    finally:
        blinder.data.images.remove(img)

def crop(arr, rect):
    x, y, w, h = rect
    return arr[y:y + h, x:x + w]

LEVEL = 1.0 / 255.0 + 1e-4
arr = load_top_down(PATH)
bg = arr[0, 0]
"""


def _analyze(path: str, body: str, **names: Any) -> Any:
    header = f"PATH = {path!r}\n" + "".join(f"{key} = {json.loads(json.dumps(value))!r}\n" for key, value in names.items())
    return header + _ANALYZE + body


def test_contact_sheet(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="contact_sheet_test_")
    client = McpClient(blinder_bin)
    try:
        client.call("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "contact-sheet-test", "version": "1"},
        })
        client.notify("notifications/initialized")

        # 1. Listed, described, read only.
        tools = client.call("tools/list")["result"]["tools"]
        listed = next(tool for tool in tools if tool["name"] == "blinder_contact_sheet")
        description = listed["description"].lower()
        assert "label" in description and "scale bar" in description, description
        assert listed["annotations"]["readOnlyHint"] is True

        client.python(_SETUP)
        before = client.python(_STATE)

        base = {
            "items": ["Sphere", "Sphere"],
            "views": [{"preset": "front"}],
            "layout": {"columns": 2, "cell_px": [64, 64], "gap_px": 8, "margin_px": 8,
                       "background": [0.06, 0.06, 0.07]},
            "samples": 4,
        }

        # 2. The same sphere twice: equal cells within 1 level per channel.
        off_path = os.path.join(tmp, "off.png")
        off = client.tool("blinder_contact_sheet", {**base, "labels": {"show": False}, "output": {"path": off_path}})
        assert off["ok"] is True, off
        assert off["committed"] is False
        assert off["paths"]["sheet"] == off_path and os.path.isfile(off_path)
        cells = off["layout"]["cells"]
        assert len(cells) == 2
        same = client.python(_analyze(
            off_path,
            """
a = crop(arr, RECT_A)
b = crop(arr, RECT_B)
result = {
    "max_diff": float(np.abs(a - b).max()),
    "spread": float(a.std()),
    "level": LEVEL,
}
""",
            RECT_A=cells[0]["rect"], RECT_B=cells[1]["rect"],
        ))
        print(f"cell diff={same['max_diff']} spread={same['spread']}")
        assert same["spread"] > 0.01, "cell is blank"
        assert same["max_diff"] <= same["level"], same

        # 3. Labels on: the label strip has non-background pixels. Off: it is all background.
        on_path = os.path.join(tmp, "on.png")
        on = client.tool("blinder_contact_sheet", {
            **base,
            "items": [{"object": "Sphere", "label": "Sphere A"}, {"object": "Sphere", "label": "Sphere B"}],
            "labels": {"show": True, "font_px": 16},
            "output": {"path": on_path},
        })
        assert on["ok"] is True, on
        assert on["layout"]["cells"] == off["layout"]["cells"], "label strips are reserved either way"
        strip = on["layout"]["cells"][0]["label_rect"]
        strip_check = """
s = crop(arr, STRIP)
result = {"non_bg": int((np.abs(s - bg).max(axis=2) > 0.2).sum()), "bg": [float(v) for v in bg]}
"""
        with_labels = client.python(_analyze(on_path, strip_check, STRIP=strip))
        without_labels = client.python(_analyze(off_path, strip_check, STRIP=strip))
        print(f"label pixels on={with_labels['non_bg']} off={without_labels['non_bg']}")
        assert with_labels["non_bg"] > 0
        assert without_labels["non_bg"] == 0
        cells_still_equal = client.python(_analyze(
            on_path,
            "result = float(np.abs(crop(arr, A) - crop(arr, B)).max())",
            A=on["layout"]["cells"][0]["rect"], B=on["layout"]["cells"][1]["rect"],
        ))
        assert cells_still_equal <= 1.0 / 255.0 + 1e-4

        # 4. Scale bar. length_px == round(scale_bar_m / scale_m_per_px), where
        # scale_m_per_px = 2 * distance_m * (sensor_mm / 2 / lens_mm) / max(cell_w, cell_h).
        bar_path = os.path.join(tmp, "bar.png")
        bar = client.tool("blinder_contact_sheet", {
            **base,
            "annotate": ["scale_bar"],
            "scale_bar_m": 0.5,
            "output": {"path": bar_path},
        })
        assert bar["ok"] is True, bar
        scale = bar["scale_m_per_px"][0]
        setup = bar["setup"]
        formula = 2.0 * setup["distance_m"][0] * (setup["sensor_mm"] / 2.0 / setup["lens_mm"]) / 64.0
        assert abs(scale - formula) <= 1e-6 * formula + 1e-9, (scale, formula)
        expected = int(round(0.5 / scale))
        info = bar["scale_bar"]
        assert info["width_m"] == 0.5
        assert info["length_px"] == expected, (info, expected)
        cell_bottom = max(c["label_rect"][1] + c["label_rect"][3] for c in bar["layout"]["cells"])
        assert info["rect"][1] >= cell_bottom, "the bar sits below the cells"
        measured = client.python(_analyze(
            bar_path,
            """
x, y, w, h = RECT
row = arr[y + h // 2]
white = row.min(axis=1) > 0.9
run = 0
while x + run < len(white) and white[x + run]:
    run += 1
result = {"run": run, "left_white": bool(white[x - 1]) if x > 0 else False}
""",
            RECT=info["rect"],
        ))
        print(f"scale_m_per_px={scale} bar px expected={expected} measured={measured['run']}")
        assert measured["run"] == expected, measured
        assert measured["left_white"] is False

        # 5. dry_run writes nothing and leaves the scene alone.
        dry_path = os.path.join(tmp, "dry.png")
        dry = client.tool("blinder_contact_sheet", {
            **base,
            "annotate": ["scale_bar"],
            "dry_run": True,
            "output": {"path": dry_path},
        })
        assert dry["ok"] is True and dry["committed"] is False and dry["dry_run"] is True
        assert not os.path.exists(dry_path)
        assert dry["layout"]["cells"] and dry["setup"]["setup_hash"]
        assert client.python(_STATE) == before

        # Layout formula (spec test d): 7 cells, 4 columns. One view, so the
        # default front/three_quarter/side set does not multiply the cells.
        seven = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"] * 7,
            "views": [{"preset": "front"}],
            "layout": {"columns": 4, "cell_px": [64, 48], "gap_px": 5, "margin_px": 3},
            "dry_run": True,
        })
        label_h = seven["layout"]["label_h"]
        assert seven["layout"]["rows"] == 2 and len(seven["layout"]["cells"]) == 7
        assert seven["size_px"] == [2 * 3 + 4 * 64 + 3 * 5, 2 * 3 + 2 * (48 + label_h) + 5]

        # Omitted views are front, three-quarter, and side, one row when columns follow the view count.
        defaults = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "layout": {"cell_px": [64, 64]},
            "dry_run": True,
        })
        assert defaults["ok"] is True, defaults
        assert [cam["name"] for cam in defaults["setup"]["cameras"]] == ["front", "three_quarter", "side"]
        assert defaults["layout"]["columns"] == 3 and defaults["layout"]["rows"] == 1
        assert len(defaults["layout"]["cells"]) == 3

        # Explicit azimuth/elevation views are named by their angles. The old
        # name "custom" was drawn as "CUSTOM |" and clipped the object label.
        explicit = client.tool("blinder_contact_sheet", {
            "items": [{"object": "Sphere", "label": "Sphere A"}],
            "views": [
                {"azimuth_deg": 38, "elevation_deg": 20},
                {"azimuth_deg": 90, "elevation_deg": 0},
            ],
            "layout": {"cell_px": [48, 48], "columns": 2},
            "labels": {"font_px": 16},
            "dry_run": True,
        })
        assert explicit["ok"] is True, explicit
        assert [cam["name"] for cam in explicit["setup"]["cameras"]] == ["38/20", "90/0"], explicit
        captions = client.python(r"""
from blinder.render import _sheet_caption
from blinder.meshtools.font import text_width
narrow = _sheet_caption("Sphere A", "custom", 2, 48)
angles = _sheet_caption("Sphere A", "38/20", 2, 48)
wide = _sheet_caption("Sphere A", "38/20", 2, 400)
result = {
    "narrow": narrow,
    "angles": angles,
    "wide": wide,
    "wide_fits": text_width(wide, 2) <= 400,
}
""")
        assert captions["narrow"] == "Sphere A", captions
        assert captions["angles"] == "Sphere A", captions
        assert captions["wide"] == "38/20 | Sphere A", captions
        assert captions["wide_fits"] is True
        assert "custom" not in captions["wide"].lower()

        # A 1.5 px line fills a dense mesh. Width tracks the median edge and
        # stays at 1.5 px when that edge is many pixels long.
        wire = client.python(r"""
from blinder.render import _wire_pixel_size, _median_edge_world_m
coarse = _wire_pixel_size(0.05, 0.001)
dense = _wire_pixel_size(0.0004, 0.001)
edge = _median_edge_world_m(["Sphere"])
result = {"coarse": coarse, "dense": dense, "edge": edge}
""")
        assert wire["coarse"] == 1.5, wire
        assert abs(wire["dense"] - 0.14) < 1e-9, wire
        assert wire["edge"] > 0.0, wire

        # 6. Errors.
        missing = client.tool("blinder_contact_sheet", {"items": ["Sphere", "NoSuchObject"], "dry_run": True})
        assert missing["ok"] is False and missing["committed"] is False
        assert missing["error"]["code"] == "ITEM_NOT_FOUND"
        is_error, _ = client.tool_raw("blinder_contact_sheet", {"items": ["Sphere"], "not_a_field": 1})
        assert is_error is True
        turned = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "views": [{"turntable": {"frames": 36}}],
            "dry_run": True,
        })
        assert turned["ok"] is True, turned
        assert len(turned["setup"]["cameras"]) == 36, turned
        heat = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "heatmap": {"field": "d"},
            "dry_run": True,
        })
        assert heat["ok"] is True and heat["setup"]["mode"] == "heatmap", heat
        shaded = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "shading": {"mode": "heatmap"},
            "dry_run": True,
        })
        assert shaded["ok"] is True and shaded["setup"]["mode"] == "heatmap", shaded
        later = client.tool("blinder_contact_sheet", {
            "items": ["Sphere"],
            "output": {"format": "gif"},
            "dry_run": True,
        })
        assert later["ok"] is False, later
        assert later["error"]["code"] == "INVALID_PARAM"
        assert "later" in later["error"]["message"]
        assert client.python(_STATE) == before

        # Orthographic cube: front-face pixel width is independent of depth,
        # front and back silhouettes match when one is mirrored, and reports
        # include ortho true plus a positive scale_m_per_px.
        client.python(r"""
import blinder
blinder.clear_scene()
cube = blinder.create_cube("Cube", size=1.0, calc_uvs=False)
cube.location = (0.0, 0.0, 0.0)
result = {"size": 1.0}
""")
        ortho_dir = os.path.join(tmp, "ortho")
        os.makedirs(ortho_dir, exist_ok=True)
        # Lock the camera. Auto-framing would hide a perspective size change.
        locked = {
            "targets": ["Cube"],
            "views": ["front"],
            "resolution": [64, 64],
            "samples": 4,
            "contact_sheet": False,
            "transparent": True,
            "inline_image": False,
            "look_at": [0.0, 0.0, 0.0],
            "distance": 6.0,
        }
        near = client.tool("blinder_render_multiview", {
            **locked,
            "output_dir": os.path.join(ortho_dir, "near"),
            "projection": "orthographic",
            "ortho_scale": 2.5,
        })
        assert near["views"][0]["ortho"] is True, near
        assert near["views"][0]["scale_m_per_px"] > 0.0, near
        client.python(r"""
import blinder
blinder.data.objects["Cube"].location = (0.0, 1.5, 0.0)
result = [float(v) for v in blinder.data.objects["Cube"].location]
""")
        far = client.tool("blinder_render_multiview", {
            **locked,
            "output_dir": os.path.join(ortho_dir, "far"),
            "projection": "orthographic",
            "ortho_scale": 2.5,
        })
        widths = client.python(r"""
import numpy as np
import blinder

def silhouette_width(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        alpha = buf.reshape((h, w, 4))[:, :, 3]
        cols = np.where(alpha.max(axis=0) > 0.1)[0]
        if cols.size == 0:
            return 0
        return int(cols[-1] - cols[0] + 1)
    finally:
        blinder.data.images.remove(img)

result = {
    "near": silhouette_width(NEAR),
    "far": silhouette_width(FAR),
}
""".replace("NEAR", repr(near["views"][0]["filepath"])).replace("FAR", repr(far["views"][0]["filepath"])))
        print(f"ortho depth widths near={widths['near']} far={widths['far']}")
        assert widths["near"] > 8, widths
        assert widths["near"] == widths["far"], widths
        client.python(r"""
import blinder
blinder.data.objects["Cube"].location = (0.0, 0.0, 0.0)
result = True
""")
        persp_near = client.tool("blinder_render_multiview", {
            **locked,
            "output_dir": os.path.join(ortho_dir, "persp_near"),
            "projection": "perspective",
        })
        client.python(r"""
import blinder
blinder.data.objects["Cube"].location = (0.0, 1.5, 0.0)
result = True
""")
        persp_far = client.tool("blinder_render_multiview", {
            **locked,
            "output_dir": os.path.join(ortho_dir, "persp_far"),
            "projection": "perspective",
        })
        persp_widths = client.python(r"""
import numpy as np
import blinder

def silhouette_width(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        alpha = buf.reshape((h, w, 4))[:, :, 3]
        cols = np.where(alpha.max(axis=0) > 0.1)[0]
        if cols.size == 0:
            return 0
        return int(cols[-1] - cols[0] + 1)
    finally:
        blinder.data.images.remove(img)

result = {
    "near": silhouette_width(NEAR),
    "far": silhouette_width(FAR),
}
""".replace("NEAR", repr(persp_near["views"][0]["filepath"])).replace("FAR", repr(persp_far["views"][0]["filepath"])))
        print(f"perspective depth widths near={persp_widths['near']} far={persp_widths['far']}")
        assert persp_widths["near"] != persp_widths["far"], persp_widths

        pair = client.tool("blinder_render_multiview", {
            "output_dir": os.path.join(ortho_dir, "pair"),
            "targets": ["Cube"],
            "views": ["front", "back"],
            "projection": "orthographic",
            "resolution": [64, 64],
            "samples": 4,
            "contact_sheet": False,
            "transparent": True,
            "inline_image": False,
        })
        assert all(view["ortho"] is True and view["scale_m_per_px"] > 0.0 for view in pair["views"]), pair
        mirrored = client.python(r"""
import numpy as np
import blinder

def mask(path):
    img = blinder.data.images.load(path, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[:, :, 3] > 0.1
    finally:
        blinder.data.images.remove(img)

front = mask(FRONT)
back = mask(BACK)
flipped = np.fliplr(back)
inter = np.logical_and(front, flipped).sum()
union = np.logical_or(front, flipped).sum()
result = {
    "iou": float(inter) / float(union) if union else 0.0,
    "front_px": int(front.sum()),
    "back_px": int(back.sum()),
}
""".replace("FRONT", repr(pair["views"][0]["filepath"])).replace("BACK", repr(pair["views"][1]["filepath"])))
        print(f"front/back mirror iou={mirrored['iou']}")
        assert mirrored["front_px"] > 16 and mirrored["back_px"] > 16, mirrored
        assert mirrored["iou"] >= 0.95, mirrored

        grouped = client.tool("blinder_render_multiview", {
            "output_dir": os.path.join(ortho_dir, "group"),
            "targets": ["Cube"],
            "views": ["front_side_back"],
            "projection": "orthographic",
            "resolution": [32, 32],
            "samples": 2,
            "contact_sheet": False,
            "inline_image": False,
        })
        assert [view["name"] for view in grouped["views"]] == ["front", "right", "back"], grouped
        assert all(view.get("ortho") is True and view.get("scale_m_per_px", 0) > 0 for view in grouped["views"]), grouped

        sheet = client.tool("blinder_contact_sheet", {
            "items": ["Cube"],
            "views": [{"preset": "front_side_back"}],
            "layout": {"columns": 3, "cell_px": [48, 48]},
            "framing": {"projection": "orthographic"},
            "samples": 2,
            "labels": {"show": False},
            "output": {"path": os.path.join(ortho_dir, "sheet.png")},
        })
        assert sheet["ok"] is True, sheet
        assert sheet["ortho"] is True, sheet
        assert all(cam["ortho"] is True for cam in sheet["setup"]["cameras"]), sheet
        assert [cam["name"] for cam in sheet["setup"]["cameras"]] == ["front", "side", "back"], sheet
        assert all(scale > 0.0 for scale in sheet["scale_m_per_px"]), sheet
        assert all(view["ortho"] is True and view["scale_m_per_px"] > 0.0 for view in sheet["views"]), sheet
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: contact_sheet_test.py BLINDER", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 1
    test_contact_sheet(blinder_bin)
    print("[PASS] contact_sheet_test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

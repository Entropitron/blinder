#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP coverage for fit_silhouette, silhouette_iou, and the goal solvers.

``match_measurements`` matches cylinder girth (``2 * pi`` times the mean radial
distance about Z) within 0.1 percent. ``match_volume`` matches signed volume
within 0.1 percent. ``fit_mesh`` fits a mesh to a displaced copy and drops
mean chamfer by more than 95 percent. A goal that cannot improve is refused
with ``GOAL_WORSE`` and the mesh digest stays at the start.

Views match the visual-hull tests: each one is ``{mask, projection}`` with a
full-rank 3x4 world-to-pixel matrix. The orthographic cameras are the same
arrangement as ``reconstruct_test.py`` (pixel = scale * axis + center), framed
so a 0.5 m sphere and a mild ellipsoid stay inside a 160x160 mask. The
calibrated-camera check uses that file's cube correspondences.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from itertools import product
from pathlib import Path
from typing import Any


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "600"],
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


def digest(client: McpClient, name: str) -> str:
    return client.python(
        "import hashlib\n"
        "import numpy as np\n"
        "import blinder\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty(count * 3, dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords)\n"
        "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
    )


def projection(axis: int, scale: float, center: float) -> list[list[float]]:
    """Orthographic world-to-pixel matrix. ``axis`` is the view direction."""
    matrix = [[0.0, 0.0, 0.0, 0.0] for _ in range(3)]
    free = [index for index in range(3) if index != axis]
    matrix[0][free[0]] = scale
    matrix[1][free[1]] = -scale
    matrix[0][3] = center
    matrix[1][3] = center
    matrix[2][3] = 1.0
    return matrix


def project_mask(client: McpClient, target: str, camera: list[list[float]], resolution: list[int], path: Path) -> None:
    result = client.tool(
        "blinder_project_silhouette",
        {
            "targets": [target],
            "projection": camera,
            "resolution": resolution,
            "output": str(path),
        },
    )
    assert result["foreground_pixels"] > 0, result


def run(binary: str) -> None:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        tools = client.call("tools/list")["result"]["tools"]
        sculpt = next(item for item in tools if item["name"] == "blinder_sculpt")
        measure_tool = next(item for item in tools if item["name"] == "blinder_sculpt_measure")
        for phrase in (
            "fit_silhouette",
            "allow_worse",
            "GOAL_WORSE",
            "project_silhouette",
            "match_measurements",
            "match_volume",
            "fit_mesh",
            "girth",
            "volume_m3",
            "chamfer",
        ):
            assert phrase in sculpt["description"], phrase
        assert "silhouette_iou" in measure_tool["description"]
        assert sculpt["inputSchema"]["additionalProperties"] is False
        assert measure_tool["inputSchema"]["additionalProperties"] is False

        # Same cube correspondences as tests/blinder/reconstruct_test.py.
        world = [list(corner) for corner in product((-1, 1), repeat=3)]
        pixels = [[32 + x * 50 / (z + 4), 24 - y * 50 / (z + 4)] for x, y, z in world]
        calibrated = client.tool("blinder_calibrate_camera", {"world": world, "pixels": pixels})
        assert calibrated["rms_px"] < 1e-6, calibrated
        assert len(calibrated["projection"]) == 3 and all(len(row) == 4 for row in calibrated["projection"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _fit(client, root)
            _goals(client)
    finally:
        client.close()


def _fit(client: McpClient, root: Path) -> None:
    scale = 100.0
    center = 80.0
    resolution = [160, 160]
    cameras = [projection(axis, scale, center) for axis in range(3)]
    client.python(
        "import blinder\n"
        "import numpy as np\n"
        "blinder.clear_scene()\n"
        "for name in ('Sphere', 'Ellipsoid', 'Stuck', 'Allow', 'Hold'):\n"
        "    blinder.create_uv_sphere(name, segments=64, rings=32, radius=0.5, calc_uvs=False)\n"
        "obj = blinder.data.objects['Ellipsoid']\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "coords[:, 0] *= np.float32(0.54 / 0.5)\n"
        "coords[:, 1] *= np.float32(0.60 / 0.5)\n"
        "coords[:, 2] *= np.float32(0.52 / 0.5)\n"
        "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords).ravel())\n"
        "obj.data.update()\n"
        "result = True\n"
    )
    ellipsoid_views = []
    for index, camera in enumerate(cameras):
        path = root / f"ellipsoid_{index}.png"
        project_mask(client, "Ellipsoid", camera, resolution, path)
        ellipsoid_views.append({"mask": str(path), "projection": camera})

    sphere_views = []
    for index in (0, 1):
        path = root / f"sphere_{index}.png"
        project_mask(client, "Stuck", cameras[index], resolution, path)
        sphere_views.append({"mask": str(path), "projection": cameras[index]})
    blob = root / "blob.png"
    written = client.python(
        "from blinder.textures import _write_png\n"
        "import numpy as np\n"
        "mask = np.zeros((160, 160))\n"
        "mask[8:36, 120:150] = 1\n"
        f"_write_png({str(blob)!r}, mask, depth=8)\n"
        "result = True\n"
    )
    assert written is True
    unreachable_views = sphere_views + [{"mask": str(blob), "projection": cameras[2]}]

    sphere_before = digest(client, "Sphere")
    stuck_before = digest(client, "Stuck")
    allow_before = digest(client, "Allow")
    hold_before = digest(client, "Hold")

    fitted = client.tool(
        "blinder_sculpt",
        {
            "object": "Sphere",
            "checkpoint": False,
            "ops": [{
                "op": "fit_silhouette",
                "views": ellipsoid_views,
                "iterations": 30,
            }],
        },
    )
    assert fitted["ok"] is True, fitted
    report = fitted["per_op"][0]
    assert report["op"] == "fit_silhouette"
    assert report["goal"]["committed_iterations"] >= 1
    assert report["goal"]["committed_iterations"] <= 30
    assert len(report["loss"]) == len(report["silhouette_iou"]) >= 1
    assert all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in report["loss"])
    committed_index = report["goal"]["committed_iterations"] - 1
    assert report["silhouette_iou"][committed_index] >= 0.97, report
    assert digest(client, "Sphere") != sphere_before

    measured = client.tool(
        "blinder_sculpt_measure",
        {"object": "Sphere", "measure": [{"silhouette_iou": {"views": ellipsoid_views}}]},
    )
    assert measured["ok"] is True, measured
    iou = measured["measure"][0]
    assert iou["kind"] == "silhouette_iou"
    assert iou["value"] >= 0.97, measured
    assert len(iou["views"]) == 3
    assert all(view["iou"] >= 0.97 for view in iou["views"]), iou
    assert abs(iou["loss"] - (1.0 - iou["value"])) < 1e-9

    stuck = client.tool(
        "blinder_sculpt",
        {
            "object": "Stuck",
            "checkpoint": False,
            "ops": [{"op": "fit_silhouette", "views": unreachable_views, "iterations": 30}],
        },
    )
    assert stuck["ok"] is True, stuck
    stuck_goal = stuck["per_op"][0]["goal"]
    assert stuck_goal["code"] == "GOAL_WORSE", stuck
    assert stuck_goal["committed_iterations"] == 0
    assert stuck_goal["allow_worse"] is False
    assert len(stuck["per_op"][0]["loss"]) >= 1
    assert any(item.get("code") == "GOAL_WORSE" for item in stuck["warnings"]), stuck["warnings"]
    assert digest(client, "Stuck") == stuck_before

    allowed = client.tool(
        "blinder_sculpt",
        {
            "object": "Allow",
            "checkpoint": False,
            "ops": [{
                "op": "fit_silhouette",
                "views": unreachable_views,
                "iterations": 1,
                "allow_worse": True,
            }],
        },
    )
    assert allowed["ok"] is True, allowed
    allow_goal = allowed["per_op"][0]["goal"]
    assert allow_goal.get("code") is None, allowed
    assert allow_goal["allow_worse"] is True
    assert allow_goal["committed_iterations"] == 1
    assert len(allowed["per_op"][0]["loss"]) == 1
    assert digest(client, "Allow") != allow_before

    bad_view = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{
                "op": "fit_silhouette",
                "views": [{
                    "mask": str(blob),
                    "projection": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 0]],
                }],
            }],
        },
    )
    assert bad_view["ok"] is False and bad_view["error"]["code"] == "INVALID_PARAM", bad_view
    missing_mask = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{
                "op": "fit_silhouette",
                "views": [{
                    "mask": str(root / "missing.png"),
                    "projection": cameras[0],
                }],
            }],
        },
    )
    assert missing_mask["ok"] is False and missing_mask["error"]["code"] == "INVALID_PARAM", missing_mask
    assert "missing" in missing_mask["error"]["message"].lower() or "Missing" in missing_mask["error"]["message"]
    unknown = client.tool(
        "blinder_sculpt_measure",
        {"object": "Hold", "measure": [{"not_a_measure": 1}]},
    )
    assert unknown["ok"] is False and unknown["error"]["code"] == "INVALID_PARAM", unknown
    valid = unknown["error"]["details"]["valid_keys"]
    for key in ("distance", "volume", "area", "width", "height", "depth", "silhouette_iou"):
        assert key in valid, valid
    assert digest(client, "Hold") == hold_before
    print(
        f"[PASS] sculpt_fit_test iou {iou['value']:.4f}"
        f" views {[round(view['iou'], 4) for view in iou['views']]}"
        f" iterations {report['goal']['committed_iterations']}"
    )


def _mesh_facts(client: McpClient, name: str) -> dict[str, Any]:
    return client.python(
        "import blinder\n"
        "from blinder.sculpt.measure import girth_m\n"
        "from blinder.sculpt.mesh import from_object, signed_volume\n"
        f"obj = blinder.data.objects[{name!r}]\n"
        "mesh = from_object(obj)\n"
        "result = {\n"
        "    'girth_z': girth_m(mesh.positions, 'z'),\n"
        "    'volume_m3': signed_volume(mesh.positions, mesh.triangles),\n"
        "    'vertices': int(mesh.vertex_count),\n"
        "    'polygons': int(len(obj.data.polygons)),\n"
        "}\n"
    )


def _chamfer(client: McpClient, source: str, target: str) -> float:
    compared = client.tool(
        "blinder_mesh_compare",
        {"a": source, "b": target, "metrics": ["chamfer"]},
    )
    assert compared["ok"] is True, compared
    return float(compared["stats"]["distance"]["chamfer_m"])


def _goals(client: McpClient) -> None:
    """Cylinder girth, signed volume, and chamfer to a displaced copy."""
    import math

    radius = 0.25
    client.python(
        "import blinder\n"
        "import numpy as np\n"
        "blinder.clear_scene()\n"
        "for name in ('Girth', 'Volume', 'Stuck', 'Allow', 'Hold'):\n"
        "    blinder.create_cylinder(name, radius=0.25, depth=1.0, segments=32, cap_ends=True, cap_tris=False, calc_uvs=False)\n"
        "blinder.create_uv_sphere('Source', segments=24, rings=12, radius=0.4, calc_uvs=False)\n"
        "blinder.create_uv_sphere('Copy', segments=24, rings=12, radius=0.4, calc_uvs=False)\n"
        "obj = blinder.data.objects['Copy']\n"
        "count = len(obj.data.vertices)\n"
        "coords = np.empty((count, 3), dtype=np.float32)\n"
        "obj.data.vertices.foreach_get('co', coords.ravel())\n"
        "coords += np.array([0.03, -0.02, 0.015], dtype=np.float32)\n"
        "obj.data.vertices.foreach_set('co', np.ascontiguousarray(coords).ravel())\n"
        "obj.data.update()\n"
        "result = True\n"
    )
    girth_before = _mesh_facts(client, "Girth")
    analytic_girth = 2.0 * math.pi * radius
    assert abs(girth_before["girth_z"] - analytic_girth) / analytic_girth < 1e-4, girth_before
    target_girth = 2.0 * math.pi * 0.31
    girth_digest = digest(client, "Girth")
    fitted_girth = client.tool(
        "blinder_sculpt",
        {
            "object": "Girth",
            "checkpoint": False,
            "ops": [{
                "op": "match_measurements",
                "measurements": [{"girth": {"target_m": target_girth}}],
                "iterations": 8,
            }],
        },
    )
    assert fitted_girth["ok"] is True, fitted_girth
    girth_report = fitted_girth["per_op"][0]
    assert girth_report["op"] == "match_measurements"
    assert girth_report["goal"]["committed_iterations"] >= 1
    assert girth_report["goal"].get("code") is None, fitted_girth
    assert len(girth_report["loss"]) >= 1
    girth_after = _mesh_facts(client, "Girth")
    girth_error = abs(girth_after["girth_z"] - target_girth) / target_girth
    assert girth_error <= 0.001, girth_after
    assert girth_after["vertices"] == girth_before["vertices"]
    assert girth_after["polygons"] == girth_before["polygons"]
    assert digest(client, "Girth") != girth_digest

    volume_before = _mesh_facts(client, "Volume")
    volume_target = float(volume_before["volume_m3"]) * 1.4
    volume_digest = digest(client, "Volume")
    fitted_volume = client.tool(
        "blinder_sculpt",
        {
            "object": "Volume",
            "checkpoint": False,
            "ops": [{"op": "match_volume", "volume_m3": volume_target, "iterations": 8}],
        },
    )
    assert fitted_volume["ok"] is True, fitted_volume
    volume_report = fitted_volume["per_op"][0]
    assert volume_report["goal"]["committed_iterations"] >= 1
    assert volume_report["goal"].get("code") is None, fitted_volume
    volume_after = _mesh_facts(client, "Volume")
    volume_error = abs(volume_after["volume_m3"] - volume_target) / abs(volume_target)
    assert volume_error <= 0.001, volume_after
    assert volume_after["vertices"] == volume_before["vertices"]
    assert volume_after["polygons"] == volume_before["polygons"]
    assert digest(client, "Volume") != volume_digest

    chamfer_before = _chamfer(client, "Source", "Copy")
    assert chamfer_before > 0.0
    source_faces = _mesh_facts(client, "Source")
    fitted_mesh = client.tool(
        "blinder_sculpt",
        {
            "object": "Source",
            "checkpoint": False,
            "ops": [{"op": "fit_mesh", "target": "Copy", "iterations": 8}],
        },
    )
    assert fitted_mesh["ok"] is True, fitted_mesh
    mesh_report = fitted_mesh["per_op"][0]
    assert mesh_report["op"] == "fit_mesh"
    assert mesh_report["goal"]["committed_iterations"] >= 1
    assert len(mesh_report["loss"]) >= 1
    assert all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in mesh_report["loss"])
    chamfer_after = _chamfer(client, "Source", "Copy")
    drop = (chamfer_before - chamfer_after) / chamfer_before
    assert drop > 0.95, (chamfer_before, chamfer_after, drop)
    source_after = _mesh_facts(client, "Source")
    assert source_after["vertices"] == source_faces["vertices"]
    assert source_after["polygons"] == source_faces["polygons"]

    stuck_facts = _mesh_facts(client, "Stuck")
    stuck_before = digest(client, "Stuck")
    refused = client.tool(
        "blinder_sculpt",
        {
            "object": "Stuck",
            "checkpoint": False,
            "ops": [{
                "op": "match_volume",
                "volume_m3": stuck_facts["volume_m3"],
                "iterations": 1,
            }],
        },
    )
    assert refused["ok"] is True, refused
    refused_goal = refused["per_op"][0]["goal"]
    assert refused_goal["code"] == "GOAL_WORSE", refused
    assert refused_goal["committed_iterations"] == 0
    assert refused_goal["allow_worse"] is False
    assert len(refused["per_op"][0]["loss"]) >= 1
    warning = next(item for item in refused["warnings"] if item.get("code") == "GOAL_WORSE")
    assert "volume loss" in warning["message"], warning
    assert digest(client, "Stuck") == stuck_before

    allow_before = digest(client, "Allow")
    allowed = client.tool(
        "blinder_sculpt",
        {
            "object": "Allow",
            "checkpoint": False,
            "ops": [{
                "op": "match_volume",
                "volume_m3": _mesh_facts(client, "Allow")["volume_m3"],
                "iterations": 1,
                "allow_worse": True,
            }],
        },
    )
    assert allowed["ok"] is True, allowed
    allow_goal = allowed["per_op"][0]["goal"]
    assert allow_goal.get("code") is None, allowed
    assert allow_goal["allow_worse"] is True
    assert allow_goal["committed_iterations"] == 1
    assert digest(client, "Allow") != allow_before

    hold_before = digest(client, "Hold")
    unknown_volume = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{"op": "match_volume", "volume_m3": 0.01, "nope": 1}],
        },
    )
    assert unknown_volume["ok"] is False and unknown_volume["error"]["code"] == "INVALID_PARAM", unknown_volume
    assert "nope" in unknown_volume["error"]["message"]
    for key in ("op", "volume_m3", "iterations", "allow_worse", "region", "strength", "label"):
        assert key in unknown_volume["error"]["details"]["valid_keys"], unknown_volume
    unknown_girth = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{"op": "match_measurements", "measurements": [{"girth": {"target_m": 1.0, "nope": 1}}]}],
        },
    )
    assert unknown_girth["ok"] is False and unknown_girth["error"]["code"] == "INVALID_PARAM", unknown_girth
    assert "target_m" in unknown_girth["error"]["details"]["valid_keys"]
    assert "axis" in unknown_girth["error"]["details"]["valid_keys"]
    unknown_mesh = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{"op": "fit_mesh", "target": "Copy", "extra": True}],
        },
    )
    assert unknown_mesh["ok"] is False and unknown_mesh["error"]["code"] == "INVALID_PARAM", unknown_mesh
    assert "target" in unknown_mesh["error"]["details"]["valid_keys"]
    missing_target = client.tool(
        "blinder_sculpt",
        {
            "object": "Hold",
            "checkpoint": False,
            "ops": [{"op": "fit_mesh", "target": "NoSuchMesh"}],
        },
    )
    assert missing_target["ok"] is False and missing_target["error"]["code"] == "OBJECT_NOT_FOUND", missing_target
    assert digest(client, "Hold") == hold_before
    print(
        f"[PASS] sculpt_fit_goals girth_err {girth_error:.3e}"
        f" volume_err {volume_error:.3e}"
        f" chamfer {chamfer_before:.6f}->{chamfer_after:.6e} drop {drop:.4f}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sculpt_fit_test.py <blinder>")
    run(sys.argv[1])

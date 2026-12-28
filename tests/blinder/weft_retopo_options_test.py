#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""blinder_retopo Weft options: weft_model, weft_field, and flow.guides.

Usage:
    python3 tests/blinder/weft_retopo_options_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_WEFT_RETOPO_OPTIONS_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    return subprocess.run(
        [blinder_bin, "--threads", "1", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 600) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_weft_retopo_options_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_SCRIPT = r'''
import hashlib
import json
import os
import tempfile

import numpy as np

import blinder
from blinder.api import create_cube
from blinder.meshtools.retopo import retopo
from blinder.production import TOOLS
from blinder.weft.onnx_predict import ModelError, sha256_file, verify_model
from blinder.weft.paths import model_path
from blinder.weft.onnx_predict import predict_mesh
from blinder.weft.pipeline import WeftError, load_direction_field, remesh_triangles

MARKER = __MARKER__

assert "blinder_retopo" in TOOLS
schema = TOOLS["blinder_retopo"].schema()
assert "weft_model" in schema["properties"], schema["properties"].keys()
assert "weft_field" in schema["properties"], schema["properties"].keys()
assert "guides" in TOOLS["blinder_retopo"].properties["flow"]["description"]

blinder.ops.wm.read_factory_settings(use_empty=True)


def triangles_of(obj):
    mesh = obj.data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", coords)
    mesh.calc_loop_triangles()
    tris = np.empty((len(mesh.loop_triangles), 3), dtype=np.int64)
    mesh.loop_triangles.foreach_get("vertices", tris.ravel())
    return coords.reshape(-1, 3), tris


def _varint(value):
    out = bytearray()
    number = int(value)
    while number > 127:
        out.append((number & 0x7F) | 0x80)
        number >>= 7
    out.append(number)
    return bytes(out)


def _key(field, wire):
    return _varint((field << 3) | wire)


def _bytes_field(field, payload):
    return _key(field, 2) + _varint(len(payload)) + payload


def _int_field(field, value):
    return _key(field, 0) + _varint(value)


def _string_field(field, text):
    return _bytes_field(field, text.encode("utf-8"))


def write_mismatch_onnx(path):
    """Minimal Identity ONNX whose I/O names do not match MODEL_SPEC.json."""
    dim = _int_field(1, 1)
    shape = _bytes_field(1, dim)
    tensor = _int_field(1, 1) + _bytes_field(2, shape)
    type_proto = _bytes_field(1, tensor)
    inp = _string_field(1, "x") + _bytes_field(2, type_proto)
    out = _string_field(1, "y") + _bytes_field(2, type_proto)
    node = _string_field(1, "x") + _string_field(2, "y") + _string_field(4, "Identity")
    graph = _string_field(2, "mismatch") + _bytes_field(1, node) + _bytes_field(11, inp) + _bytes_field(12, out)
    opset = _string_field(1, "") + _int_field(2, 18)
    model = _int_field(1, 8) + _bytes_field(7, graph) + _bytes_field(8, opset)
    with open(path, "wb") as handle:
        handle.write(model)


work = tempfile.mkdtemp(prefix="weft_retopo_options_")
cube = create_cube("GuideCube", size=2.0)
bundled = model_path()
digest = sha256_file(bundled)
assert digest == hashlib.sha256(bundled.read_bytes()).hexdigest()

# --- weft_model validation ---
verified = verify_model(bundled, digest)
assert verified.is_file(), verified
ok_model = retopo(
    None,
    source=cube.name,
    dry_run=True,
    target={"faces": 24},
    weft_model={"path": str(bundled), "sha256": digest},
)
assert ok_model["ok"] is True, ok_model

copied = os.path.join(work, "custom.onnx")
with open(bundled, "rb") as src, open(copied, "wb") as dst:
    dst.write(src.read())
ok_copy = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_model={"path": copied})
assert ok_copy["ok"] is True, ok_copy

mismatch = retopo(
    None,
    source=cube.name,
    dry_run=True,
    target={"faces": 24},
    weft_model={"path": str(bundled), "sha256": "0" * 64},
)
assert mismatch["ok"] is False and mismatch["error"]["code"] == "INVALID_PARAM", mismatch
assert "sha256" in mismatch["error"]["message"], mismatch

missing = retopo(
    None,
    source=cube.name,
    dry_run=True,
    target={"faces": 24},
    weft_model={"path": os.path.join(work, "missing.onnx")},
)
assert missing["ok"] is False and missing["error"]["code"] == "INVALID_PARAM", missing
assert "missing" in missing["error"]["message"].lower() or "not a file" in missing["error"]["message"].lower(), missing

bad_file = os.path.join(work, "not_a_model.onnx")
with open(bad_file, "w", encoding="utf-8") as handle:
    handle.write("not an onnx model\n")
invalid = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_model={"path": bad_file})
assert invalid["ok"] is False and invalid["error"]["code"] == "INVALID_PARAM", invalid

mismatch_onnx = os.path.join(work, "mismatch.onnx")
write_mismatch_onnx(mismatch_onnx)
try:
    verify_model(mismatch_onnx)
    raise AssertionError("mismatch ONNX passed MODEL_SPEC check")
except ModelError as exc:
    spec_message = str(exc)
assert "MODEL_SPEC" in spec_message or "do not match" in spec_message, spec_message
spec_fail = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_model={"path": mismatch_onnx})
assert spec_fail["ok"] is False and spec_fail["error"]["code"] == "INVALID_PARAM", spec_fail

# --- weft_field validation ---
verts, tris = triangles_of(cube)
field_path = os.path.join(work, "cube_field.npz")
direction = np.tile(np.array([[1.0, 0.0, 0.0]], dtype=np.float32), (len(tris), 1))
np.savez(
    field_path,
    direction_u=direction,
    confidence=np.ones(len(tris), dtype=np.float32),
    density_scale=np.ones(len(tris), dtype=np.float32),
)
loaded = load_direction_field(field_path, face_count=len(tris))
assert loaded["faces"] == len(tris), loaded
ok_field = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_field=field_path)
assert ok_field["ok"] is True, ok_field

missing_field = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_field=os.path.join(work, "nope.npz"))
assert missing_field["ok"] is False and missing_field["error"]["code"] == "INVALID_PARAM", missing_field

wrong_suffix = os.path.join(work, "field.txt")
with open(wrong_suffix, "w", encoding="utf-8") as handle:
    handle.write("nope\n")
bad_suffix = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_field=wrong_suffix)
assert bad_suffix["ok"] is False and bad_suffix["error"]["code"] == "INVALID_PARAM", bad_suffix
assert ".npz" in bad_suffix["error"]["message"], bad_suffix

empty_npz = os.path.join(work, "empty.npz")
np.savez(empty_npz, other=np.zeros(3, dtype=np.float32))
missing_key = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_field=empty_npz)
assert missing_key["ok"] is False and missing_key["error"]["code"] == "INVALID_PARAM", missing_key
assert "direction_u" in missing_key["error"]["message"], missing_key

bad_shape = os.path.join(work, "bad_shape.npz")
np.savez(bad_shape, direction_u=np.ones((len(tris), 2), dtype=np.float32))
shape_fail = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, weft_field=bad_shape)
assert shape_fail["ok"] is False and shape_fail["error"]["code"] == "INVALID_PARAM", shape_fail

try:
    load_direction_field(field_path, face_count=len(tris) + 3)
    raise AssertionError("face-count mismatch was accepted")
except WeftError as exc:
    assert "faces" in str(exc) and "triangles" in str(exc), exc

# --- flow.guides parsing ---
guides_true = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, flow={"guides": True})
assert guides_true["ok"] is True, guides_true
guides_obj = retopo(
    None,
    source=cube.name,
    dry_run=True,
    target={"faces": 24},
    flow={"guides": {"sharp": True, "edges": [[0, 1]], "polylines": [[[-1, -1, -1], [1, -1, -1]]]}},
)
assert guides_obj["ok"] is True, guides_obj
bad_guides = retopo(None, source=cube.name, dry_run=True, target={"faces": 24}, flow={"guides": {"sharp": "yes"}})
assert bad_guides["ok"] is False and bad_guides["error"]["code"] == "INVALID_PARAM", bad_guides
qf_guides = retopo(
    None,
    source=cube.name,
    backend="quadriflow",
    dry_run=True,
    target={"faces": 24},
    flow={"guides": True},
)
assert qf_guides["ok"] is False and qf_guides["error"]["code"] == "INVALID_PARAM", qf_guides

# --- remesh: custom model, precomputed field, sharp-feature guides ---
pred = predict_mesh(verts, tris, model_file=copied)
np.savez(
    field_path,
    direction_u=np.asarray(pred["direction"], dtype=np.float32),
    confidence=np.asarray(pred["confidence"], dtype=np.float32),
    density_scale=np.asarray(pred["density_scale"], dtype=np.float32),
)
model_remesh = remesh_triangles(
    verts,
    tris,
    target_quads=24,
    symmetry="off",
    weft_model={"path": copied, "sha256": sha256_file(copied)},
)
assert model_remesh["info"]["weft_model"], model_remesh["info"]
assert int(model_remesh["info"]["faces"]) >= 6, model_remesh["info"]

field_remesh = remesh_triangles(
    verts,
    tris,
    target_quads=24,
    symmetry="off",
    weft_field=field_path,
)
assert field_remesh["info"]["weft_field"] == field_path, field_remesh["info"]
assert int(field_remesh["info"]["faces"]) >= 6, field_remesh["info"]

guide_remesh = remesh_triangles(
    verts,
    tris,
    target_quads=24,
    symmetry="off",
    sharp_edges=False,
    guides={"sharp": True, "creases": True, "angle": None, "edges": [], "polylines": []},
)
assert guide_remesh["info"]["guides"] is True, guide_remesh["info"]
assert int(guide_remesh["info"]["sharp_edges_written"]) >= 12, guide_remesh["info"]
locked = int((guide_remesh["info"].get("solve") or {}).get("sharp_edges_locked") or 0)
assert locked >= 1 or int(guide_remesh["info"]["sharp_edges_written"]) >= 12, guide_remesh["info"]

polyline_remesh = remesh_triangles(
    verts,
    tris,
    target_quads=24,
    symmetry="off",
    sharp_edges=False,
    guides={
        "sharp": False,
        "creases": False,
        "edges": [],
        "polylines": [[[-1.0, -1.0, -1.0], [1.0, -1.0, -1.0], [1.0, 1.0, -1.0]]],
        "angle": None,
    },
)
assert int(polyline_remesh["info"]["guide_segments"]) == 2, polyline_remesh["info"]
assert int(polyline_remesh["info"]["sharp_edges_written"]) >= 2, polyline_remesh["info"]

print(MARKER + json.dumps({
    "model_ok": True,
    "sha256": digest,
    "field_faces": int(loaded["faces"]),
    "guide_edges_written": int(guide_remesh["info"]["sharp_edges_written"]),
    "guide_locked": locked,
    "polyline_segments": int(polyline_remesh["info"]["guide_segments"]),
    "model_faces": int(model_remesh["info"]["faces"]),
    "field_faces_out": int(field_remesh["info"]["faces"]),
}))
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    payload = launch_script(args.blinder, _SCRIPT.replace("__MARKER__", json.dumps(MARKER)))
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

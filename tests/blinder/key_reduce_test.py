#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Dense game-clip key reduction: long-arc quaternions, STEP plateaus, size fallback."""

import argparse
import subprocess
import tempfile
from pathlib import Path


def exercise(root):
    import json
    import struct
    import numpy as np
    from blinder.key_reduce import reduce_keys

    root = Path(root)
    kinds = {"SCALAR": 1, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dtypes = {5121: "u1", 5123: "<u2", 5126: "<f4"}

    def quat(deg):
        half = np.radians(deg) / 2
        return np.array([0, np.sin(half), 0, np.cos(half)], np.float32)

    def pack(path, doc, blob):
        blob = bytes(blob) + bytes((-len(blob)) % 4)
        doc = json.loads(json.dumps(doc))
        doc["buffers"] = [{"byteLength": len(blob)}]
        text = json.dumps(doc, separators=(",", ":")).encode()
        text += b" " * ((-len(text)) % 4)
        with path.open("wb") as out:
            out.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(text) + len(blob), len(text), b"JSON"))
            out.write(text)
            out.write(struct.pack("<I4s", len(blob), b"BIN\0"))
            out.write(blob)

    def load(path):
        raw = path.read_bytes()
        _, _, _, length, _ = struct.unpack_from("<4sIII4s", raw)
        doc = json.loads(raw[20:20 + length])
        size, tag = struct.unpack_from("<I4s", raw, 20 + length)
        if tag != b"BIN\0":
            raise AssertionError("expected a GLB binary chunk")
        return doc, raw[28 + length:28 + length + size]

    def read_acc(doc, blob, index):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        off = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        data = np.frombuffer(blob, dtypes[acc["componentType"]], acc["count"] * kinds[acc["type"]], off)
        return data.reshape(acc["count"], kinds[acc["type"]]).copy()

    def tracks(doc, blob, anim):
        clip = doc["animations"][anim]
        paths = {ch["sampler"]: ch["target"]["path"] for ch in clip["channels"]}
        return {paths[i]: (read_acc(doc, blob, s["input"]).ravel(), read_acc(doc, blob, s["output"]))
                for i, s in enumerate(clip["samplers"])}

    def write(path, samples):
        frames = len(samples[0][1])
        blob, views, accs = bytearray(), [], []

        def add(array, typ, ctype, normalized=False, extrema=False, target=None):
            array = np.ascontiguousarray(array)
            blob.extend(b"\0" * ((-len(blob)) % 4))
            view = {"buffer": 0, "byteOffset": len(blob), "byteLength": array.nbytes}
            if target:
                view["target"] = target
            views.append(view)
            item = {"bufferView": len(views) - 1, "componentType": ctype, "count": len(array), "type": typ}
            if normalized:
                item["normalized"] = True
            if extrema:
                cols = array.reshape(len(array), -1)
                item["min"] = [float(v) for v in cols.min(0)]
                item["max"] = [float(v) for v in cols.max(0)]
            accs.append(item)
            blob.extend(array.tobytes())
            return len(accs) - 1

        eye = np.eye(4, dtype=np.float32).ravel()
        # Eight normalized influences, raw bytes summing to 255 so the floats sum to 1.
        weights = np.array([32, 32, 32, 31, 32, 32, 32, 32], np.uint8)
        attrs = {
            "POSITION": add(np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32), "VEC3", 5126, extrema=True, target=34962),
            "JOINTS_0": add(np.tile([0, 1, 2, 3], (3, 1)).astype(np.uint8), "VEC4", 5121, target=34962),
            "WEIGHTS_0": add(np.tile(weights[:4], (3, 1)), "VEC4", 5121, True, target=34962),
            "JOINTS_1": add(np.tile(np.array([4, 5, 6, 7], np.uint16), (3, 1)), "VEC4", 5123, target=34962),
            "WEIGHTS_1": add(np.tile(weights[4:], (3, 1)), "VEC4", 5121, True, target=34962),
        }
        loose = {
            "POSITION": add(np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32), "VEC3", 5126, extrema=True, target=34962),
            "JOINTS_0": add(np.zeros((3, 4), np.uint8), "VEC4", 5121, target=34962),
            "WEIGHTS_0": add(np.tile([255, 0, 0, 0], (3, 1)).astype(np.uint8), "VEC4", 5121, True, target=34962),
        }
        joint_ids = list(range(1, 9))
        skins = [
            {"name": "Body", "skeleton": 0, "joints": joint_ids,
             "inverseBindMatrices": add(np.tile(eye, (8, 1)), "MAT4", 5126)},
            {"name": "Loose", "skeleton": 0, "joints": joint_ids[:2],
             "inverseBindMatrices": add(np.tile(eye, (2, 1)), "MAT4", 5126)},
        ]
        times = add(np.linspace(0, 1, frames, dtype=np.float32), "SCALAR", 5126, extrema=True)
        channel = lambda path: {"sampler": int(path == "translation"), "target": {"node": 1, "path": path}}
        animations = []
        for name, rot, trans, interp in samples:
            animations.append({"name": name, "channels": [channel("rotation"), channel("translation")], "samplers": [
                {"input": times, "output": add(rot, "VEC4", 5126), "interpolation": interp},
                {"input": times, "output": add(trans, "VEC3", 5126), "interpolation": "LINEAR"},
            ]})
        nodes = [{"name": "Root", "children": joint_ids}]
        nodes += [{"name": f"J{i}"} for i in range(8)]
        nodes += [{"name": "Mesh", "mesh": 0, "skin": 0}, {"name": "LooseMesh", "mesh": 1, "skin": 1}]
        pack(path, {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, *range(len(nodes) - 2, len(nodes))]}],
                    "nodes": nodes, "skins": skins,
                    "meshes": [{"primitives": [{"attributes": attrs}]}, {"primitives": [{"attributes": loose}]}],
                    "animations": animations, "accessors": accs, "bufferViews": views}, blob)

    def geometry(path):
        doc, blob = load(path)
        attrs = {}
        for mi, mesh in enumerate(doc["meshes"]):
            for name, index in mesh["primitives"][0]["attributes"].items():
                attrs[f"{mi}:{name}"] = (read_acc(doc, blob, index), doc["accessors"][index].get("normalized"))
        ibms = [read_acc(doc, blob, skin["inverseBindMatrices"]) for skin in doc["skins"]]
        return attrs, ibms, [(skin.get("name"), skin["joints"]) for skin in doc["skins"]]

    frames = 31
    angles = np.linspace(0, 270, frames)
    arc = np.stack([quat(a) for a in angles])
    flip = arc.copy()
    flip[1::2] *= -1
    step = np.tile(quat(0), (frames, 1))
    step[10:], step[20:] = quat(25), -quat(50)
    trans = np.stack((np.linspace(0, 0.4, frames), np.zeros(frames), np.zeros(frames)), 1).astype(np.float32)
    path = root / "motion.glb"
    write(path, [("Arc", arc, trans, "LINEAR"), ("Flip", flip, trans, "LINEAR"), ("Step", step, trans, "STEP")])
    before = geometry(path)
    clips = [{"name": name, "frame_start": 1, "frame_end": frames} for name in ("Arc", "Flip", "Step")]
    # Frame 6 sits inside the first STEP hold, so only protection keeps that sample.
    report = reduce_keys(path, clips, rotation_degrees=5, translation_m=1, protected_frames=[6])
    if not report["applied"] or report["candidate_max_error"]["rotation"] > 5:
        raise AssertionError(report)
    doc, blob = load(path)
    grid = np.linspace(0, 1, frames, dtype=np.float32)

    def indices(times):
        return [int(np.flatnonzero(grid == np.float32(stamp))[0]) for stamp in times]

    counts = []
    for anim, source in ((0, arc), (1, flip)):
        times, values = tracks(doc, blob, anim)["rotation"]
        idx = indices(times)
        counts.append(len(idx))
        span = np.diff(angles[idx])
        if not np.array_equal(values, source[idx]) or span.size == 0 or float(span.max()) >= 180 or 5 not in idx:
            raise AssertionError((anim, idx, span.tolist()))
    if counts[0] != counts[1]:
        raise AssertionError(f"sign flips changed key count {counts[0]} -> {counts[1]}")
    step_times, step_values = tracks(doc, blob, 2)["rotation"]
    kept = indices(step_times)
    if kept != [0, 5, 10, 20, frames - 1] or not np.array_equal(step_values, step[kept]):
        raise AssertionError(kept)
    if indices(tracks(doc, blob, 2)["translation"][0]) != [0, 5, frames - 1]:
        raise AssertionError("protected frame missing from the linear translation")
    after = geometry(path)
    if before[2] != after[2] or before[0]["0:WEIGHTS_0"][1] is not True or before[0]["0:WEIGHTS_1"][1] is not True:
        raise AssertionError(before[2])
    for name in before[0]:
        same = np.array_equal(before[0][name][0], after[0][name][0]) and before[0][name][1] == after[0][name][1]
        if not same:
            raise AssertionError(name)
    for left, right in zip(before[1], after[1]):
        if not np.array_equal(left, right):
            raise AssertionError("inverse bind matrix changed")

    tiny = root / "tiny.glb"
    spec = [{"name": "Still", "frame_start": 1, "frame_end": 2}]
    write(tiny, [("Still", np.tile(quat(0), (2, 1)), np.zeros((2, 3), np.float32), "LINEAR")])
    reduce_keys(tiny, spec, rotation_degrees=180, translation_m=1)
    raw = tiny.read_bytes()
    copy = root / "tiny-again.glb"
    copy.write_bytes(raw)
    second = reduce_keys(copy, spec, rotation_degrees=180, translation_m=1)
    if second["applied"] or copy.read_bytes() != raw or copy.with_suffix(".reduced.glb").exists():
        raise AssertionError(second)

    def preflight():
        import blinder
        from blinder import delivery

        scene = blinder.context.scene
        scene.frame_start, scene.frame_end = 1, frames
        if "Preflight" not in blinder.data.objects:
            scene.collection.objects.link(blinder.data.objects.new("Preflight", None))
        takes = [{"name": name, "frame_start": 1, "frame_end": frames} for name in ("Arc", "Flip")]

        def invalid(settings):
            blocked = delivery.plan(profile="gltf_game", clips=takes, key_reduction=settings)["blocked"]
            return [item for item in blocked if item.startswith("Invalid key reduction")]

        if invalid({"rotation_degrees": 180, "translation_m": 0, "scale": 0, "weights": 0}):
            raise AssertionError("finite tolerances within range were blocked")
        cases = (
            ("rotation_degrees", (-1, 181, float("nan"), float("inf"))),
            ("translation_m", (-1e-9, float("-inf"))),
            ("scale", (float("nan"),)),
            ("weights", (-2, True, "1")),
        )
        for name, values in cases:
            for value in values:
                found = invalid({name: value})
                if found != [f"Invalid key reduction {name}"]:
                    raise AssertionError((name, value, found))

    preflight()
    print("key reduction ok", counts, "step", kept)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        code = f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['exercise']({tmp!r})"
        subprocess.run([args.binary, "--python-exit-code", "1", "--python-expr", code], check=True, timeout=90)

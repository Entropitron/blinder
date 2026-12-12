#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Independent unlit readback of ring_photos.py --paint. Requires NumPy and Pillow.

Run with the extracted capture directory and the corresponding replay output.
Only handles these single-mesh GLBs. No registration, exposure fitting or relighting.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ring_photos import accessor_values, cameras, read_glb  # noqa: E402


def load(path, expected):
    doc, blob = read_glb(path)
    node, = doc["nodes"]
    assert node["mesh"] == 0 and not {"matrix", "translation", "rotation", "scale"}.intersection(node)
    prim, = doc["meshes"][0]["primitives"]
    pbr = doc["materials"][prim["material"]]["pbrMetallicRoughness"]
    assert "baseColorFactor" not in pbr and pbr["baseColorTexture"] == {"index": 0}
    texture, = doc["textures"]
    sampler = doc["samplers"][texture["sampler"]]
    assert sampler["magFilter"] == 9729 and all(sampler.get(key, 10497) == 10497 for key in ("wrapS", "wrapT"))
    view = doc["bufferViews"][doc["images"][texture["source"]]["bufferView"]]
    start = view.get("byteOffset", 0)
    data = blob[start:start + view["byteLength"]]
    assert hashlib.sha256(data).hexdigest() == expected
    rgb = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=float) / 255
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)

    def values(index):
        assert "byteStride" not in doc["bufferViews"][doc["accessors"][index]["bufferView"]]
        flat, width = accessor_values(doc, blob, index)
        return np.asarray(flat).reshape(-1, width)

    # Undo glTF's Y-up conversion to the original calibrated capture frame.
    x, y, z = values(prim["attributes"]["POSITION"]).T
    points = np.column_stack((x, -z, y, np.ones_like(x)))
    return points, values(prim["attributes"]["TEXCOORD_0"]), values(prim["indices"]).reshape(-1, 3), linear


def rasterize(points, uvs, faces, projection, shape):
    """Use reciprocal depth for both visibility and perspective-correct interpolation."""
    projected = points @ np.asarray(projection).T
    assert np.all(projected[:, 2] > 0)
    inv = 1 / projected[:, 2]
    xy = projected[:, :2] * inv[:, None]
    tex = uvs * inv[:, None]
    depth = np.zeros(shape)
    coords = np.zeros((*shape, 2))
    for ids in faces:
        corners = xy[ids]
        x0, y0 = np.maximum(0, np.floor(corners.min(axis=0)).astype(int))
        x1, y1 = np.minimum(shape[::-1], np.ceil(corners.max(axis=0)).astype(int))
        if x1 <= x0 or y1 <= y0:
            continue
        a, b, c = corners
        dx, dy = a - c
        ex, ey = b - c
        det = dx * ey - dy * ex
        if abs(det) < 1e-12:
            continue
        x = np.arange(x0, x1) + .5 - c[0]
        y = np.arange(y0, y1)[:, None] + .5 - c[1]
        u, v = (ey*x - ex*y) / det, (dx*y - dy*x) / det
        weights = np.stack((u, v, 1 - u - v), axis=-1)
        candidate = weights @ inv[ids]
        window = np.s_[y0:y1, x0:x1]
        visible = (weights.min(axis=-1) >= -1e-9) & (candidate > depth[window])
        if visible.any():
            depth[window][visible] = candidate[visible]
            coords[window][visible] = (weights[visible] @ tex[ids]) / candidate[visible, None]
    return coords, depth > 0


def sample(atlas, coords):
    """Bilinear level zero in linear light, with the glTF default repeat wrap."""
    h, w = atlas.shape[:2]
    xy = coords * [w, h] - .5
    base = np.floor(xy).astype(int)
    x, y = base.T
    u, v = (xy - base).T[:, :, None]
    top = atlas[y % h, x % w] * (1 - u) + atlas[y % h, (x + 1) % w] * u
    bottom = atlas[(y + 1) % h, x % w] * (1 - u) + atlas[(y + 1) % h, (x + 1) % w] * u
    rgb = top * (1 - v) + bottom * v
    return 255 * np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - .055)


def score(folder, root):
    report = json.loads((root / "report.json").read_text())
    appearance = report["Consensus"]["appearance"]
    prefix = "dinoR" if (folder / "dinoR_par.txt").is_file() else "templeR"
    matrices, _ = cameras(folder, prefix)
    points, uvs, faces, atlas = load(root / "Consensus.glb", appearance["sha256"])
    results = {}
    for frame in range(3, 49, 6):
        name = f"{prefix}{frame:04}.png"
        assert name not in appearance["training"]
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == report["sha256"][name]
        photo = np.asarray(Image.open(folder / name).convert("RGB"), dtype=float)
        mask = Image.open(root / name).convert("L")
        interior = np.asarray(mask.filter(ImageFilter.MinFilter(9))) >= 128
        uv, covered = rasterize(points, uvs, faces, matrices[name], interior.shape)
        hit = covered & interior
        assert hit.any() and photo.shape[:2] == hit.shape
        truth = photo[hit]
        predicted = sample(atlas, uv[hit])
        # Per-channel medians minimize absolute error for a constant color.
        control = np.median(truth, axis=0)
        results[name] = {"coverage": float(hit.sum() / interior.sum()),
                         "mae": float(abs(truth - predicted).mean()),
                         "solid_mae": float(abs(truth - control).mean())}
    return {"views": results, "mean": {k: float(np.mean([r[k] for r in results.values()]))
                                       for k in ("coverage", "mae", "solid_mae")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("replay", type=Path)
    args = parser.parse_args()
    print(json.dumps(score(args.captures, args.replay), indent=2))

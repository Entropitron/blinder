#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline Middlebury replay. Supply the original extracted dinoRing or templeRing directory.

Uses supplied K[R|t] and bounds, restricting DinoRing to its recommended
silhouette images. Eight evenly spaced frames are excluded from both meshes.
Scores are agreements with thresholded photographs, not the private laser scan.
No downloads, arbitrary Python in the server, or external Python dependencies.
"""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import statistics
import tempfile

from agent_e2e_test import McpClient
from quadruped_test import accessor_values, read_glb


BOUNDS = {
    "dinoR": [[-.021897, .021126, -.017845], [.050897, .108227, .055495]],
    "templeR": [[-.023121, -.038009, -.091940], [.078626, .121636, -.017395]],
}


def cameras(folder, prefix):
    files = [f"{prefix}_par.txt"]
    lines = (folder / files[0]).read_text().splitlines()
    good = None
    if prefix == "dinoR":
        files.append("dinoR_good_silhouette_images.txt")
        good = set((folder / files[-1]).read_text().split())
    matrices = {}
    for line in lines[1:]:
        name, *tokens = line.split()
        if good is not None and name not in good:
            continue
        assert name.startswith(prefix) and name[len(prefix):-4].isdigit() and name.endswith(".png")
        k = list(map(float, tokens[:9]))
        rt = list(map(float, tokens[9:]))
        rows = [rt[i:i+3] + [rt[9 + i//3]] for i in (0, 3, 6)]
        matrices[name] = [[sum(a*b for a, b in zip(k[i:i+3], col)) for col in zip(*rows)]
                          for i in (0, 3, 6)]
    assert len(matrices) == (43 if good else 47)
    return matrices, [*files, *matrices]


def check_delivery(path, triangle_count):
    """Check the actual GLB, separating UV/normal seams from geometric holes."""
    document, blob = read_glb(path)
    mesh, = document["meshes"]
    primitive, = mesh["primitives"]
    assert primitive.get("mode", 4) == 4
    xyz, width = accessor_values(document, blob, primitive["attributes"]["POSITION"])
    indices, _ = accessor_values(document, blob, primitive["indices"])
    assert width == 3 and len(indices) == 3 * triangle_count
    points = list(zip(*[iter(xyz)] * 3, strict=True))
    edges = Counter()
    for i, j, k in zip(*[iter(indices)] * 3, strict=True):
        a, b, c = points[i], points[j], points[k]
        assert len({a, b, c}) == 3
        edges.update(((a, b), (b, c), (c, a)))
    assert all(count == edges[b, a] == 1 for (a, b), count in edges.items())
    return {"render_vertices": len(points), "unique_positions": len(set(points)), "triangles": triangle_count}


def reconstruct(client, root, label, views, bounds, **options):
    client.tool("blinder_scene_reset")
    hull = client.tool("blinder_visual_hull", {
        "name": label, "views": views, "bounds": bounds, "resolution": 160,
        "surface": "nets", **options,
    })[0]
    # One resolution element of resampling resolves edge and point contacts
    # in noisy occupancy grids before collapsing the mesh to a game budget.
    remesh = client.tool("blinder_optimize_mesh", {
        "action": "remesh", "target": label, "voxel_size": max(hull["voxel_size"]),
        "project_uvs": False,
    })[0]
    reduced = client.tool("blinder_optimize_mesh", {
        "action": "decimate", "target": label, "target_triangles": 8000,
        "triangulate": True, "preserve_uvs": False,
    })[0]
    # Both reference objects are one piece; don't keep disconnected flecks.
    repair = client.tool("blinder_optimize_mesh", {
        "action": "repair", "target": label, "min_island_faces": 8001,
        "dissolve_degenerate": False, "fill_holes": False,
    })[0]
    client.tool("blinder_uv", {"action": "smart_project", "target": label, "angle_limit_deg": 40})
    # A neutral preview material, not an estimate of the photographed finish.
    client.tool("blinder_build_shader", {"preset": "ceramic", "name": "Preview", "assign_to": [label]})
    report = client.tool("blinder_inspect_mesh", {"name": label})[0]
    path = root / f"{label}.glb"
    exported = client.tool("blinder_export_asset", {"filepath": str(path), "profile": "gltf_glb"})[0]
    print(label, reduced, report["topology"], path.stat().st_size, "bytes", flush=True)
    return {"grid": hull["grid"], "voxel_size": hull["voxel_size"], "confidence": hull["confidence"],
            "remesh": remesh, "reduction": reduced, "topology": report["topology"], "bytes": path.stat().st_size,
            "repair": repair, "delivery": check_delivery(path, repair["after"]["triangles"]),
            "findings": exported["qa"]["findings"]}


def score(client, root, label, views):
    client.tool("blinder_scene_reset")
    imported = client.tool("blinder_import_asset", {"filepath": str(root / f"{label}.glb")})[0]
    names = [obj["name"] for obj in imported["imported_objects"] if obj["type"] == "MESH"]
    assert len(names) == 1
    scores = {}
    for name, view in views.items():
        result = client.tool("blinder_project_silhouette", {
            "targets": names, "projection": view["projection"], "resolution": [640, 480],
            "output": str(root / f"{label}-{name}"),
        })[0]
        metrics = client.tool("blinder_compare_images", {
            "reference_path": view["mask"], "candidate_path": result["output"],
            "fit": False, "reference_envelope": view["envelope"],
        })[0]["metrics"]
        bounds = metrics["silhouette_iou_bounds"]
        assert bounds["minimum"] <= metrics["silhouette_iou"] <= bounds["maximum"]
        scores[name] = {"iou": metrics["silhouette_iou"], "chamfer_px": metrics["edges"]["chamfer_px"],
                        "bounds": bounds}
    print(label, scores, flush=True)
    return scores


def replay(client, folder, root):
    prefix = "dinoR" if (folder / "dinoR_par.txt").is_file() else "templeR"
    matrices, files = cameras(folder, prefix)
    held = [f"{prefix}{i:04}.png" for i in range(3, 49, 6)]
    assert set(held) <= matrices.keys()

    def view(name, tag="", threshold=.19, **options):
        mask = client.tool("blinder_extract_mask", {
            "image": str(folder / name), "output": str(root / (tag + name)), "threshold": threshold, **options,
        })[0]
        assert mask["resolution"] == [640, 480]
        return {"mask": mask["output"], "projection": matrices[name]}

    # Close shadow holes without inflating the training masks by a net
    # radius. The scoring masks below get no morphological operations.
    training = [view(name, dilate_px=7, erode_px=7) for name in matrices if name not in held]
    votes = {"min_support": math.ceil(.8 * len(training)), "max_background": 1}
    results = {
        "Strict": reconstruct(client, root, "Strict", training, BOUNDS[prefix]),
        "Consensus": reconstruct(client, root, "Consensus", training, BOUNDS[prefix], consensus=votes),
    }
    # Keep the nominal threshold. Vary it by ±.07 only to isolate ambiguous
    # labels; neither bound is a measurement against ground truth.
    withheld = {}
    for name in held:
        envelope = {"inner": view(name, "inner-", .26)["mask"], "outer": view(name, "outer-", .12)["mask"]}
        withheld[name] = {**view(name), "envelope": envelope}
    for label, result in results.items():
        scores = score(client, root, label, withheld)
        result["holdout"] = scores
        result["mean_iou"] = statistics.mean(item["iou"] for item in scores.values())
        result["mean_bounds"] = [statistics.mean(item["bounds"][key] for item in scores.values())
                                 for key in ("minimum", "maximum")]
        result["mean_chamfer_px"] = statistics.mean(item["chamfer_px"] for item in scores.values())
        print(label, "mean IoU", result["mean_iou"], "mean contour distance", result["mean_chamfer_px"])
    results["sha256"] = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in files}
    (root / "report.json").write_text(json.dumps(results, indent=2) + "\n")
    for label in ("Strict", "Consensus"):
        result = results[label]
        assert result["reduction"]["after_triangles"] <= 8000
        assert result["topology"]["is_watertight"] and result["topology"]["connected_components"] == 1
        if result["mean_iou"] < .95:
            print(f"{label}: below the synthetic 0.95 benchmark; inspect masks for shadows and clutter.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, help="New directory to retain masks, GLBs and results")
    args = parser.parse_args()
    session = McpClient(args.binary, "--no-python")
    try:
        session.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        if args.output:
            args.output.mkdir(parents=True)
            replay(session, args.folder.resolve(), args.output.resolve())
        else:
            with tempfile.TemporaryDirectory() as tmp:
                replay(session, args.folder.resolve(), Path(tmp))
    finally:
        session.close()

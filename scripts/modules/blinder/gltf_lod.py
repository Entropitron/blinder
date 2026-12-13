# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bidirectional surface probes on actual glTF deliveries, in world metres."""

import numpy as np

from . import gltf_instances, gltf_vertices, world
from .gltf_data import item, open_asset, triangle_chunks
from .worker import check_request_timeout


def _edges(faces):
    pairs = np.column_stack((faces.ravel(), np.roll(faces, -1, axis=1).ravel()))
    return np.unique(np.sort(pairs, axis=1), axis=0)


class _Surface:
    def __init__(self, asset, selection, seconds):
        doc = asset.doc
        reason = world._document_blocker(doc)
        if reason not in (None, "animation", "skin"):
            raise ValueError(f"Cannot compare ambiguous glTF geometry: {reason}")
        self.asset = asset
        self.node = selection["node"]
        obj = item(doc, "nodes", self.node)
        mesh = item(doc, "meshes", obj.get("mesh"))
        self.prim = item(mesh, "primitives", selection.get("primitive", 0))
        self.skinned = "skin" in obj
        self.instance = None
        copies = obj.get("extensions", {}).get(gltf_instances.EXTENSION)
        if (copies is not None) != ("instance" in selection):
            raise ValueError("An instance index is required for GPU-instanced nodes only")
        if copies is not None:
            if self.skinned or gltf_instances.EXTENSION not in doc.get("extensionsRequired", []):
                raise ValueError("Expected required GPU instances without a skin")
            self.instance = gltf_instances.instance_matrix(asset, copies["attributes"], selection["instance"])
        positions = asset.accessor(self.prim["attributes"]["POSITION"], self.prim)
        if positions.kind != "VEC3":
            raise ValueError("Expected VEC3 positions")
        self.count = positions.count
        n = asset.accessor(self.prim["indices"], self.prim).count if "indices" in self.prim else self.count
        if self.count * len(seconds) > 1_000_000 or n * len(seconds) > 1_500_000:
            raise ValueError("Select fewer times: at most 1M vertex-poses and 500k triangle-poses per side")
        self.faces = np.concatenate(list(triangle_chunks(asset, self.prim, self.count)))
        self.vertices = np.unique(self.faces)
        self.edges = _edges(self.faces)
        try:
            roots = world._scene_roots(doc)
        except world._Unknown as exc:
            raise ValueError("Missing or invalid default glTF scene") from exc
        self.poses = gltf_vertices.scene_poses(asset, roots, selection.get("animation"), seconds)

    def evaluate(self):
        pose = next(self.poses)
        if self.node not in pose[1]:
            raise ValueError("Selected node is not in the default scene")
        points = gltf_vertices.posed_points(self.asset, pose, self.node, self.prim, self.count)
        if not self.skinned:
            matrix = pose[1][self.node][0]
            if self.instance is not None:
                matrix = matrix @ self.instance
            points = points @ matrix[:3, :3].T + matrix[:3, 3]
        if not np.isfinite(points).all():
            raise ValueError("Invalid world positions")
        points = points.astype(float, copy=False)
        # Degenerate connector triangles have no surface in either direction.
        triangles = points[self.faces]
        cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        self.visible = np.flatnonzero(np.any(cross != 0, axis=1))
        if not len(self.visible):
            raise ValueError("No nondegenerate triangles at the requested pose")
        self.active = self.faces if len(self.visible) == len(self.faces) else self.faces[self.visible]
        return points

    def probes(self, points):
        vertices = self.vertices if self.active is self.faces else np.unique(self.active)
        edges = self.edges if self.active is self.faces else _edges(self.active)
        for kind, indices in (("vertex", vertices), ("edge", edges), ("face", self.active)):
            for start in range(0, len(indices), 4096):
                check_request_timeout()
                rows = indices[start:start + 4096]
                samples = points[rows]
                yield kind, rows, samples if kind == "vertex" else samples.mean(axis=1)


def _distances(source, target, a, b):
    from mathutils.bvhtree import BVHTree

    # Recenter before converting to the float BVH so a distant common
    # translation does not erase differences in small local features.
    origin = b[target.active[0, 0]]
    local = b - origin
    tree = BVHTree.FromPolygons(local, target.active, all_triangles=True)
    distances = np.empty(len(source.vertices) + len(source.edges) + len(source.faces))
    peak = -1.
    offset = 0
    for kind, rows, samples in source.probes(a):
        for i, point in enumerate(samples - origin):
            nearest, _, face, distance = tree.find_nearest(point)
            if distance is None or not np.isfinite(distance):
                raise ValueError("Could not measure distance to the opposite surface")
            distances[offset + i] = distance
            if distance > peak:
                peak = distance
                witness = {"distance": distance, "probe": kind, "vertices": np.atleast_1d(rows[i]).tolist(),
                           "position": samples[i].tolist(), "nearest": (np.asarray(nearest) + origin).tolist(),
                           "opposite_triangle": int(target.visible[face])}
        offset += len(samples)
    return distances[:offset], witness


def compare(reference, candidate, seconds, max_distance):
    if not 1 <= len(seconds) <= 256 or not np.isfinite(seconds).all() or not 0 <= max_distance < np.inf:
        raise ValueError("Expected finite times and a nonnegative distance in metres")
    with open_asset(reference["filepath"]) as high, open_asset(candidate["filepath"]) as low:
        a = _Surface(high, reference, seconds)
        b = _Surface(low, candidate, seconds)
        distances = []
        worst = {"distance": -1.}
        frames = []
        for t in seconds:
            check_request_timeout()
            x, y = a.evaluate(), b.evaluate()
            frame = {"seconds": t}
            for direction, source, target, p, q in (("reference_to_candidate", a, b, x, y),
                                                    ("candidate_to_reference", b, a, y, x)):
                values, witness = _distances(source, target, p, q)
                distances.append(values)
                frame[direction] = witness["distance"]
                if frame[direction] > worst["distance"]:
                    worst = {**witness, "direction": direction, "seconds": t}
            frames.append(frame)
        values = np.concatenate(distances)
        return {"passed": worst["distance"] <= max_distance, "limit": max_distance, "unit": "m",
                "reference_triangles": len(a.faces), "candidate_triangles": len(b.faces),
                "samples": len(values), "p95_distance": float(np.percentile(values, 95)),
                "max_distance": worst["distance"], "worst": worst, "frames": frames,
                "limitations": "World-space vertices, edge midpoints and face centers only. "
                               "Not a continuous bound, correspondence, normal or material test."}

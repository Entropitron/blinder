# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile one composed USD point cache into a self-contained animated GLB."""

import hashlib
import os
from pathlib import Path
import tempfile

import numpy as np

from . import morph_basis, realtime, runtime_metadata, stage_edits, usd_morph_material, usd_package
from .gltf_data import FloatStreams


def _world_matrix(prim, time):
    from pxr import UsdGeom

    stage = prim.GetStage()
    for parent in prim.GetPath().GetPrefixes():
        xf = UsdGeom.Xformable(stage.GetPrimAtPath(parent))
        if xf and xf.GetTimeSamples():
            raise ValueError(f"Bake animated transforms into the points first: {parent}")
    matrix = np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(time))
    units = UsdGeom.GetStageMetersPerUnit(stage)
    if not np.isfinite(units) or units <= 0 or not np.isfinite(matrix).all() or not np.array_equal(
            matrix[:, 3], [0, 0, 0, 1]):
        raise ValueError("Expected positive metersPerUnit and a finite affine transform")
    # Gf matrices act on row vectors. Rotate Z up to Y up without reflection.
    if UsdGeom.GetStageUpAxis(stage) == "Z":
        matrix = matrix[:, [0, 2, 1, 3]]
        matrix[:, 2] *= -1
    return matrix[:, :3] * units


def _topology(mesh, count, mirrored):
    from pxr import UsdGeom

    prim = mesh.GetPrim()
    for key in ("faceVertexCounts", "faceVertexIndices", "holeIndices", "subdivisionScheme",
                "doubleSided", "orientation"):
        if prim.GetAttribute(key).GetNumTimeSamples():
            raise ValueError(f"Expected static topology and mesh settings: {key}")
    if mesh.GetSubdivisionSchemeAttr().Get() != "none" or mesh.GetHoleIndicesAttr().Get():
        raise ValueError("Tessellate subdivisions and holes before compiling")
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    if (counts.ndim != 1 or not counts.size or not np.isin(counts, [3, 4]).all()
            or indices.shape != (counts.sum(),) or indices.min() < 0 or indices.max() >= count):
        raise ValueError("Expected indexed triangles or quads with valid point indices")
    # Triangulate in corner space so UV seams can split GLB vertices after smoothing.
    offsets = np.cumsum(counts) - counts
    corners = np.concatenate((offsets[:, None] + [0, 1, 2], offsets[counts == 4, None] + [0, 2, 3]))
    if (mesh.GetOrientationAttr().Get() == "leftHanded") != mirrored:
        corners = corners[:, [0, 2, 1]]
    triangles = indices[corners]
    st = UsdGeom.PrimvarsAPI(prim).FindPrimvarWithInheritance("st")
    if not st or not st.HasValue():
        return triangles, triangles, np.arange(count), None
    if st.GetTimeSamples() or str(st.GetTypeName()) not in ("texCoord2f[]", "float2[]"):
        raise ValueError("Expected static float2 or texCoord2f st coordinates")
    uv = np.array(st.ComputeFlattened(), dtype=np.float32)
    domain = st.GetInterpolation()
    size = {"vertex": count, "varying": count, "faceVarying": len(indices)}.get(domain)
    if uv.shape != (size, 2) or not np.isfinite(uv).all():
        raise ValueError("Expected finite vertex, varying or faceVarying st coordinates")
    uv[:, 1] = 1 - uv[:, 1]
    if domain != "faceVarying":
        return triangles, triangles, np.arange(count), uv
    unique, inverse = np.unique(np.column_stack((indices, uv)), axis=0, return_inverse=True)
    return triangles, inverse.reshape(-1)[corners], unique[:, 0].astype(int), unique[:, 1:]


def _smooth(points, triangles):
    a, b, c = points[triangles.T]
    faces = np.cross(b - a, c - a)
    normals = np.zeros_like(points)
    for corner in triangles.T:
        np.add.at(normals, corner, faces)
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    if np.any(length == 0) or np.any(~faces.any(axis=1)) or not np.isfinite(length).all():
        raise ValueError("Degenerate triangle, undefined smooth normal or unused point")
    return normals / length


def _with_midpoints(times):
    samples = np.empty(2 * len(times) - 1)
    samples[::2] = times
    samples[1::2] = times[:-1] + np.diff(times) * .5
    return samples


def _sample(mesh):
    stage = mesh.GetPrim().GetStage()
    points = mesh.GetPointsAttr()
    times = np.asarray(points.GetTimeSamples())
    rate = stage.GetTimeCodesPerSecond()
    if not 2 <= len(times) <= 512 or not np.isfinite(rate) or rate <= 0:
        raise ValueError("Expected 2–512 point samples and a positive time code rate")
    seconds = (times - times[0]) / rate
    encoded = seconds.astype("<f4")
    if not np.isfinite(encoded).all() or np.any(np.diff(encoded) <= 0):
        raise ValueError("Sample times must remain finite and strictly increasing in float32 seconds")
    matrix = _world_matrix(mesh.GetPrim(), times[0])
    first = points.Get(times[0])
    if not first or len(first) * len(times) > 4_000_000:
        raise ValueError("Expected a nonempty cache with at most four million point samples")
    topology = _topology(mesh, len(first), np.linalg.det(matrix[:3]) < 0)
    samples = _with_midpoints(times)
    positions = np.empty((len(samples), len(first), 3))
    normals = np.empty_like(positions)
    # Query the original stage between keys too. In particular, value clips can
    # switch layers or remap time without a linear transition across the cut.
    for i, time in enumerate(samples):
        values = np.asarray(points.Get(time))
        if values.shape != positions.shape[1:] or not np.isfinite(values).all():
            raise ValueError(f"Missing, nonfinite or changing point count at {time}")
        positions[i] = values @ matrix[:3] + matrix[3]
        normals[i] = _smooth(positions[i], topology[0])
    return seconds, positions, normals, topology


def _measure(fit, times, positions, normals):
    """Check the stored float32 streams at source times and between keys."""
    encoded = times.astype("<f4").astype(float)
    weights = fit["weights"].astype(float)
    pos = fit["position_deltas"].reshape(len(weights[0]), -1).astype(float)
    norm = fit["normal_deltas"].reshape(len(weights[0]), -1).astype(float)
    distance = angle = 0.0
    samples = _with_midpoints(times)
    tracks = np.stack([np.interp(samples, encoded, channel) for channel in weights.T], axis=1)
    for w, reference, smooth in zip(tracks, positions, normals, strict=True):
        p = fit["positions"] + np.einsum("i,ij->j", w, pos).reshape(-1, 3)
        n = fit["normals"] + np.einsum("i,ij->j", w, norm).reshape(-1, 3)
        length = np.linalg.norm(n, axis=1, keepdims=True)
        if not np.isfinite(p).all() or not np.isfinite(length).all() or np.any(length == 0):
            return float("inf"), float("inf")  # Reject this fit; a later one may be valid.
        distance = max(distance, np.linalg.norm(p - reference, axis=1).max())
        cosine = np.sum(n / length * smooth, axis=1).min()
        angle = max(angle, np.degrees(np.arccos(np.clip(cosine, -1, 1))))
    return float(distance), float(angle)


def _fit(times, positions, normals, max_targets, metres, degrees):
    for fit in morph_basis.candidates(positions[::2], normals[::2], max_targets, metres, degrees):
        error, angle = _measure(fit, times, positions, normals)
        if error <= metres and angle <= degrees:
            return fit, error, angle
    # candidates raises a separate error if no fit passed even at the keys.
    raise ValueError(f"Key/midpoint error {error:g} m, {angle:g} degrees exceeds budget; sample more densely")


def _game_data(prim):
    extras = {}
    for attr in prim.GetAuthoredAttributes():
        if not attr.GetName().startswith("game:"):
            continue
        value = attr.Get()
        if attr.GetNumTimeSamples() or not isinstance(value, (str, int, float, bool)):
            raise ValueError(f"Expected a static scalar game attribute: {attr.GetPath()}")
        if isinstance(value, int) and abs(value) >= 2 ** 53:
            raise ValueError(f"Integer game attribute exceeds exact JSON consumer precision: {attr.GetPath()}")
        extras[attr.GetName()] = value
    return extras


def _tangents(positions, normals, indices, uv):
    """Build orthogonal +U tangents and the sign of +V on the split GLB mesh."""
    a, b, c = indices.T
    u, v = (uv[b] - uv[a]).T
    s, t = (uv[c] - uv[a]).T
    det = u * t - v * s
    if np.any(det == 0):
        raise ValueError("Degenerate st triangle on normal-mapped mesh")
    p, q = positions[b] - positions[a], positions[c] - positions[a]
    direction = (p * t[:, None] - q * v[:, None]) / det[:, None]
    tangent = np.zeros_like(positions, dtype=float)
    sign = np.zeros(len(uv))
    for corner in indices.T:
        np.add.at(tangent, corner, direction)
        sign[corner] = np.sign(det)
    if not np.all(sign[indices] == np.sign(det)[:, None]):
        raise ValueError("Split mirrored st charts before compiling a normal-mapped mesh")
    tangent -= normals * np.sum(normals * tangent, axis=1, keepdims=True)
    length = np.linalg.norm(tangent, axis=1, keepdims=True)
    if np.any(length == 0) or not np.isfinite(length).all():
        raise ValueError("Undefined smooth tangent on normal-mapped mesh")
    return np.column_stack((tangent / length, sign)).astype("<f4")


def _pack(prim, times, fit, topology, maps):
    _, indices, gather, uv = topology
    material = {"doubleSided": prim.GetAttribute("doubleSided").Get()}
    node = {"name": prim.GetName(), "mesh": 0, "extras": _game_data(prim)}
    doc = {"asset": {"version": "2.0", "generator": "Blinder"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [node], "materials": [material]}
    streams = FloatStreams(doc)

    def vertex(data, bounds=False):
        index = streams.add(data)
        streams.views[-1]["target"] = 34962
        if bounds:
            streams.accessors[index].update(min=data.min(axis=0).tolist(), max=data.max(axis=0).tolist())
        return index

    def attributes(p, n):
        return {"POSITION": vertex(p[gather], True), "NORMAL": vertex(n[gather])}

    def view(data):
        streams.blob.extend(b"\0" * (-len(streams.blob) % 4))
        streams.views.append({"buffer": 0, "byteOffset": len(streams.blob), "byteLength": len(data)})
        streams.blob.extend(data)
        return len(streams.views) - 1

    attrs = attributes(fit["positions"], fit["normals"])
    if uv is not None:
        attrs["TEXCOORD_0"] = vertex(uv)
    targets = [attributes(p, n) for p, n in zip(fit["position_deltas"], fit["normal_deltas"], strict=True)]
    if maps:
        if uv is None:
            raise ValueError("Textured cache has no st coordinates")
        base_p = fit["positions"][gather]
        base_n = fit["normals"][gather]
        tangent = _tangents(base_p, base_n, indices, uv)
        attrs["TANGENT"] = vertex(tangent)
        # glTF morphs XYZ only. Handedness remains on the base tangent.
        for target, dp, dn in zip(targets, fit["position_deltas"], fit["normal_deltas"], strict=True):
            posed = _tangents(base_p + dp[gather], base_n + dn[gather], indices, uv)
            target["TANGENT"] = vertex(posed[:, :3] - tangent[:, :3])
    seconds = streams.add(times[:, None], time=True)
    weights = streams.add(fit["weights"].reshape(-1, 1))
    dtype, component = ("<u2", 5123) if len(gather) <= 65535 else ("<u4", 5125)
    streams.accessors.append({"bufferView": view(indices.astype(dtype).tobytes()), "componentType": component,
                              "count": indices.size, "type": "SCALAR"})
    streams.views[-1]["target"] = 34963
    primitive = {"attributes": attrs, "indices": len(streams.accessors) - 1, "material": 0, "targets": targets}
    doc["meshes"] = [{"primitives": [primitive], "weights": fit["weights"][0].tolist()}]
    doc["animations"] = [{
        "name": prim.GetName(), "samplers": [{"input": seconds, "output": weights, "interpolation": "LINEAR"}],
        "channels": [{"sampler": 0, "target": {"node": 0, "path": "weights"}}],
    }]
    if maps:
        doc["images"] = [{"bufferView": view(maps[key]), "mimeType": "image/png"}
                         for key in ("base_color", "normal", "orm")]
        doc["textures"] = [{"source": i} for i in range(3)]
        material.update(pbrMetallicRoughness={"baseColorTexture": {"index": 0},
                                             "metallicRoughnessTexture": {"index": 2}},
                        normalTexture={"index": 1}, occlusionTexture={"index": 2})
    else:
        material["pbrMetallicRoughness"] = {"metallicFactor": 0.0}
    streams.buffers.append({"byteLength": len(streams.blob)})
    streams.blob.extend(b"\0" * (-len(streams.blob) % 4))
    return runtime_metadata._pack_glb(doc, [(0x004E4942, streams.blob)])


def compile_morph(filepath, prim_path, output_path, max_targets=8, max_error_m=.0005,
                  max_normal_degrees=3, allow_displacement_loss=False, budgets=None):
    from pxr import Usd, UsdGeom, UsdShade

    source = stage_edits._existing_stage_path(filepath)
    out = Path(output_path).absolute()
    if out.suffix.lower() != ".glb" or os.path.lexists(out):
        raise ValueError("Choose a new .glb output path")
    usd_package._dependencies(source)  # Missing clips can otherwise play as held values.
    stage = Usd.Stage.Open(source)
    prim = stage.GetPrimAtPath(stage_edits._canonical_prim(prim_path))
    if stage.GetCompositionErrors() or not prim or not prim.IsA(UsdGeom.Mesh):
        raise ValueError("Expected a composed USD Mesh")
    unsupported = {"normals", "primvars:normals", "skel:skeleton", "primvars:skel:jointIndices", "skel:blendShapes"}
    if (UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets()
            or any(prop.GetName() in unsupported for prop in prim.GetAuthoredProperties())):
        raise ValueError("Supply a single smooth point cache without skinning, normals or material subsets")
    times, positions, normals, topology = _sample(UsdGeom.Mesh(prim))
    maps = usd_morph_material.extract(prim)
    losses = maps["losses"] if maps else []
    if losses and not allow_displacement_loss:
        raise ValueError("Core glTF has no displacement; set allow_displacement_loss to omit it")
    fit, error, angle = _fit(times, positions, normals, max_targets, max_error_m, max_normal_degrees)
    # A linear blend can activate every target used at either end of an
    # interval, even when no key itself uses that many targets.
    weights = fit["weights"]
    active = np.count_nonzero((weights[:-1] != 0) | (weights[1:] != 0), axis=1)
    data = _pack(prim, times, fit, topology, maps)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        artifact = Path(tmp) / "asset.glb"
        artifact.write_bytes(data)
        report = realtime.analyze(artifact, budgets=budgets)
        if not report["ok"]:
            raise ValueError(f"GLB preflight failed: {(report['errors'] + report['budget_errors'])[:3]}")
        os.link(artifact, out)
    return {"filepath": str(out), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "vertices": len(topology[2]), "triangles": len(topology[1]), "samples": len(times),
            "estimated_draws": report["geometry"]["draws"],
            "estimated_texture_bytes": report["textures"]["resident_bytes"],
            "duration_seconds": float(np.float32(times[-1])), "targets": len(fit["position_deltas"]),
            "max_active_targets": int(active.max()), "normal_fit": fit["normal_fit"],
            "weight_range": [float(weights.min()), float(weights.max())],
            "max_error_m": error, "max_normal_degrees": angle, "losses": losses}

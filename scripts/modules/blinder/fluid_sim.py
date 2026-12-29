# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless Mantaflow liquid and gas setup, bake, and export.

Domain, flow, and effector settings are the Fluid modifier fields. The bake
writes the cache under the caller directory, then exports a liquid mesh
sequence or gas OpenVDB grids. glTF has no grid volume, so gas GLB is rejected.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

_DOMAIN_TYPES = {"liquid": "LIQUID", "gas": "GAS"}
_FLOW_TYPES = {"liquid": "LIQUID", "smoke": "SMOKE", "fire": "FIRE", "both": "BOTH"}
_FLOW_BEHAVIORS = {"inflow": "INFLOW", "outflow": "OUTFLOW", "geometry": "GEOMETRY"}
_EFFECTOR_TYPES = {"collision": "COLLISION", "guide": "GUIDE"}


def _vec3(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be three numbers")
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{name} must be three numbers")
        out.append(float(item))
    return out


def _require_fluid():
    import blinder

    if not getattr(blinder.app.build_options, "fluid", False):
        raise RuntimeError("fluid simulation requires a build with WITH_MOD_FLUID")


def _object(name):
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None:
        raise ValueError(f"object {name!r} was not found")
    return obj


def _fluid_modifier(obj, kind):
    for mod in obj.modifiers:
        if mod.type == "FLUID" and mod.fluid_type == kind:
            return mod
    mod = obj.modifiers.new(name="Fluid", type="FLUID")
    mod.fluid_type = kind
    return mod


def _mesh_object(name, location, size):
    import blinder

    bpy_mesh = blinder.data.meshes.new(name)
    obj = blinder.data.objects.new(name, bpy_mesh)
    blinder.context.scene.collection.objects.link(obj)
    sx, sy, sz = size
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    verts = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, hy, -hz),
        (-hx, hy, -hz),
        (-hx, -hy, hz),
        (hx, -hy, hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    # Outward winding. Mantaflow classifies liquid cells with a ray test that
    # needs the face normal to point out of the closed mesh.
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    bpy_mesh.from_pydata(verts, [], faces)
    bpy_mesh.update()
    obj.location = location
    return obj


def setup_domain(
    domain="liquid",
    resolution=32,
    bounds_min=(-1.0, -1.0, 0.0),
    bounds_max=(1.0, 1.0, 2.0),
    name="FluidDomain",
):
    """Create a liquid or gas domain cube covering ``bounds``."""
    _require_fluid()
    if domain not in _DOMAIN_TYPES:
        raise ValueError("domain must be 'liquid' or 'gas'")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 6 <= resolution <= 256:
        raise ValueError("resolution must be an integer from 6 to 256")
    low = _vec3(bounds_min, "bounds_min")
    high = _vec3(bounds_max, "bounds_max")
    if any(high[i] <= low[i] for i in range(3)):
        raise ValueError("bounds_max must be greater than bounds_min on every axis")
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a nonempty string")

    import blinder

    center = [(low[i] + high[i]) * 0.5 for i in range(3)]
    size = [high[i] - low[i] for i in range(3)]
    obj = _mesh_object(name, center, size)
    mod = _fluid_modifier(obj, "DOMAIN")
    settings = mod.domain_settings
    settings.domain_type = _DOMAIN_TYPES[domain]
    settings.resolution_max = resolution
    settings.use_mesh = domain == "liquid"
    settings.cache_data_format = "OPENVDB"
    if domain == "liquid":
        settings.cache_mesh_format = "BOBJECT"
    obj.display_type = "WIRE"
    blinder.context.view_layer.objects.active = obj
    return {
        "ok": True,
        "name": obj.name,
        "domain": domain,
        "resolution": resolution,
        "bounds_min": low,
        "bounds_max": high,
    }


def setup_flow(
    domain,
    name="FluidFlow",
    flow="liquid",
    behavior="geometry",
    location=(0.0, 0.0, 1.0),
    size=(0.4, 0.4, 0.4),
    object_name=None,
):
    """Add a liquid or smoke flow, using an existing mesh or a new cube."""
    _require_fluid()
    domain_obj = _object(domain)
    if _fluid_modifier(domain_obj, "DOMAIN").domain_settings is None:
        raise ValueError(f"{domain!r} is not a fluid domain")
    if flow not in _FLOW_TYPES:
        raise ValueError("flow must be 'liquid', 'smoke', 'fire', or 'both'")
    if behavior not in _FLOW_BEHAVIORS:
        raise ValueError("behavior must be 'inflow', 'outflow', or 'geometry'")
    if object_name:
        obj = _object(object_name)
    else:
        obj = _mesh_object(name, _vec3(location, "location"), _vec3(size, "size"))
    mod = _fluid_modifier(obj, "FLOW")
    mod.flow_settings.flow_type = _FLOW_TYPES[flow]
    mod.flow_settings.flow_behavior = _FLOW_BEHAVIORS[behavior]
    return {
        "ok": True,
        "name": obj.name,
        "domain": domain_obj.name,
        "flow": flow,
        "behavior": behavior,
    }


def setup_effector(
    domain,
    name="FluidEffector",
    effector="collision",
    location=(0.0, 0.0, 0.5),
    size=(0.4, 0.4, 0.4),
    object_name=None,
):
    """Add a collision or guide effector."""
    _require_fluid()
    domain_obj = _object(domain)
    if effector not in _EFFECTOR_TYPES:
        raise ValueError("effector must be 'collision' or 'guide'")
    if object_name:
        obj = _object(object_name)
    else:
        obj = _mesh_object(name, _vec3(location, "location"), _vec3(size, "size"))
    mod = _fluid_modifier(obj, "EFFECTOR")
    mod.effector_settings.effector_type = _EFFECTOR_TYPES[effector]
    return {
        "ok": True,
        "name": obj.name,
        "domain": domain_obj.name,
        "effector": effector,
    }


def _domain_settings(name):
    obj = _object(name)
    mod = None
    for item in obj.modifiers:
        if item.type == "FLUID" and item.fluid_type == "DOMAIN":
            mod = item
            break
    if mod is None or mod.domain_settings is None:
        raise ValueError(f"{name!r} is not a fluid domain")
    return obj, mod.domain_settings


def _evaluated_mesh(obj):
    import blinder

    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    verts = [tuple(v.co) for v in mesh.vertices]
    faces = [tuple(p.vertices) for p in mesh.polygons]
    evaluated.to_mesh_clear()
    return verts, faces


def _write_usd_mesh_sequence(path, frames):
    from pxr import Gf, Sdf, Usd, UsdGeom, Vt

    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    mesh = UsdGeom.Mesh.Define(stage, "/Liquid")
    start = frames[0][0]
    end = frames[-1][0]
    stage.SetStartTimeCode(start)
    stage.SetEndTimeCode(end)
    for frame, verts, faces in frames:
        counts = [len(face) for face in faces]
        indices = [index for face in faces for index in face]
        points = [Gf.Vec3f(*vert) for vert in verts]
        mesh.GetPointsAttr().Set(Vt.Vec3fArray(points), frame)
        mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray(counts), frame)
        mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray(indices), frame)
    stage.GetRootLayer().Save()
    return str(path)


def _write_glb_sequence(directory, frames):
    """Write one GLB per frame. Liquid topology changes, so a single morph GLB is not used."""
    import json
    import struct

    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for frame, verts, faces in frames:
        # Triangulate quads and n-gons for glTF.
        tris = []
        for face in faces:
            for i in range(1, len(face) - 1):
                tris.extend((face[0], face[i], face[i + 1]))
        positions = b"".join(struct.pack("<3f", *vert) for vert in verts)
        indices = b"".join(struct.pack("<I", index) for index in tris)
        blob = positions + indices
        while len(blob) % 4:
            blob += b"\x00"
        mins = [min(v[i] for v in verts) for i in range(3)] if verts else [0, 0, 0]
        maxs = [max(v[i] for v in verts) for i in range(3)] if verts else [0, 0, 0]
        gltf = {
            "asset": {"version": "2.0", "generator": "Blinder fluid"},
            "buffers": [{"byteLength": len(positions) + len(indices)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(positions), "target": 34962},
                {
                    "buffer": 0,
                    "byteOffset": len(positions),
                    "byteLength": len(indices),
                    "target": 34963,
                },
            ],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": len(verts),
                    "type": "VEC3",
                    "min": mins,
                    "max": maxs,
                },
                {
                    "bufferView": 1,
                    "componentType": 5125,
                    "count": len(tris),
                    "type": "SCALAR",
                },
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
            "nodes": [{"mesh": 0, "name": f"Liquid_{frame:04d}"}],
            "scenes": [{"nodes": [0]}],
            "scene": 0,
        }
        json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        while len(json_bytes) % 4:
            json_bytes += b" "
        total = 12 + 8 + len(json_bytes) + 8 + len(blob)
        header = struct.pack("<4sII", b"glTF", 2, total)
        json_chunk = struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
        bin_chunk = struct.pack("<I4s", len(blob), b"BIN\x00") + blob
        out = directory / f"liquid_{frame:04d}.glb"
        out.write_bytes(header + json_chunk + bin_chunk)
        paths.append(str(out))
    return paths


def _vdb_frames(cache_dir):
    data = Path(cache_dir) / "data"
    files = sorted(data.glob("fluid_data_*.vdb"))
    return files


def _write_usd_volume(path, vdb_files):
    from pxr import Sdf, Usd, UsdGeom, UsdVol

    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    volume = UsdVol.Volume.Define(stage, "/Gas")
    field = UsdVol.OpenVDBAsset.Define(stage, "/Gas/density")
    field.CreateFieldNameAttr("density")
    volume.CreateFieldRelationship("density", field.GetPath())
    frames = []
    for vdb in vdb_files:
        digits = vdb.stem.split("_")[-1]
        frame = int(digits)
        frames.append(frame)
        field.CreateFilePathAttr().Set(Sdf.AssetPath(str(vdb)), frame)
    if frames:
        stage.SetStartTimeCode(min(frames))
        stage.SetEndTimeCode(max(frames))
    stage.GetRootLayer().Save()
    return str(path), frames


def bake(
    domain,
    output_dir,
    frame_start=1,
    frame_end=4,
    resolution=None,
    time_limit=120.0,
    export="usd",
):
    """Bake the domain cache into ``output_dir`` and export the result."""
    _require_fluid()
    import blinder

    obj, settings = _domain_settings(domain)
    if isinstance(frame_start, bool) or not isinstance(frame_start, int):
        raise ValueError("frame_start must be an integer")
    if isinstance(frame_end, bool) or not isinstance(frame_end, int) or frame_end < frame_start:
        raise ValueError("frame_end must be an integer >= frame_start")
    if isinstance(time_limit, bool) or not isinstance(time_limit, (int, float)) or float(time_limit) <= 0:
        raise ValueError("time_limit must be a number > 0")
    if export not in ("usd", "glb", "both"):
        raise ValueError("export must be 'usd', 'glb', or 'both'")
    liquid = settings.domain_type == "LIQUID"
    if not liquid and export in ("glb", "both"):
        raise ValueError("gas export is USD-only; glTF has no grid volume support")
    if resolution is not None:
        if isinstance(resolution, bool) or not isinstance(resolution, int) or not 6 <= resolution <= 256:
            raise ValueError("resolution must be an integer from 6 to 256")
        settings.resolution_max = resolution

    out = Path(output_dir)
    cache = out / "cache"
    if cache.exists():
        shutil.rmtree(cache)
    cache.mkdir(parents=True, exist_ok=True)
    settings.cache_directory = str(cache)
    settings.cache_frame_start = frame_start
    settings.cache_frame_end = frame_end
    settings.cache_data_format = "OPENVDB"
    # Modular cache honors the baking flags. Replay only advances on playback.
    settings.cache_type = "MODULAR"
    settings.use_mesh = liquid
    if liquid:
        settings.cache_mesh_format = "BOBJECT"

    scene = blinder.context.scene
    scene.frame_start = frame_start
    scene.frame_end = frame_end
    blinder.context.view_layer.objects.active = obj
    obj.select_set(True)

    settings.is_cache_baking_data = True
    if liquid:
        settings.is_cache_baking_mesh = True
    started = time.monotonic()
    baked = []
    timed_out = False
    try:
        for frame in range(frame_start, frame_end + 1):
            if time.monotonic() - started > float(time_limit):
                timed_out = True
                break
            scene.frame_set(frame)
            blinder.context.view_layer.update()
            baked.append(frame)
    finally:
        settings.is_cache_baking_data = False
        settings.has_cache_baked_data = bool(baked) and not timed_out
        if liquid:
            settings.is_cache_baking_mesh = False
            settings.has_cache_baked_mesh = bool(baked) and not timed_out

    result = {
        "ok": bool(baked) and not timed_out,
        "domain": obj.name,
        "domain_type": "liquid" if liquid else "gas",
        "cache_directory": str(cache),
        "frames": baked,
        "frame_count": len(baked),
        "timed_out": timed_out,
        "elapsed": time.monotonic() - started,
        "progress": (len(baked) / max(1, frame_end - frame_start + 1)),
    }
    if not baked:
        result["ok"] = False
        result["error"] = "bake produced no frames before the time limit"
        return result

    if liquid:
        samples = []
        for frame in baked:
            scene.frame_set(frame)
            blinder.context.view_layer.update()
            verts, faces = _evaluated_mesh(obj)
            samples.append((frame, verts, faces))
        result["mesh_vertices"] = [len(item[1]) for item in samples]
        mesh_files = sorted((cache / "mesh").glob("fluid_mesh_*.bobj.gz"))
        result["mesh_cache"] = [str(path) for path in mesh_files]
        if len(mesh_files) < len(baked):
            raise RuntimeError(
                f"liquid mesh cache has {len(mesh_files)} frames, expected {len(baked)}"
            )
        if any(count <= 8 for count in result["mesh_vertices"]):
            raise RuntimeError("liquid bake did not produce a surface mesh")
        if export in ("usd", "both"):
            result["usd"] = _write_usd_mesh_sequence(out / "liquid.usda", samples)
        if export in ("glb", "both"):
            result["glb"] = _write_glb_sequence(out / "liquid_glb", samples)
    else:
        vdb_files = _vdb_frames(cache)
        result["vdb"] = [str(path) for path in vdb_files]
        if len(vdb_files) < len(baked):
            raise RuntimeError(f"gas cache has {len(vdb_files)} frames, expected {len(baked)}")
        if export in ("usd", "both"):
            usd_path, frames = _write_usd_volume(out / "gas.usda", vdb_files)
            result["usd"] = usd_path
            result["volume_frames"] = frames
    return result

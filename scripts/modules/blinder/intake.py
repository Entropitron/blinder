# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One-call AI-mesh intake: import, repair, retopo, UV, bake, LOD, export, QA, rig."""

from __future__ import annotations

import inspect
import os
import tempfile
from typing import Any

from .ops_registry.core import _error

_STAGES = ("import", "repair", "retopo", "uv", "bake", "lods", "export", "qa", "rig")
_STOP_AFTER = ("repair", "retopo", "uv", "bake", "export", "rig")
_RIG = ("none", "autorig", "skintokens")
_GENERATORS = ("direct3d", "trellis2")
_BAKE_MAPS = ("base_color", "metallic", "roughness", "normal", "ao", "opacity")
_RETOPO_KEYS = (
    "target",
    "symmetry",
    "sharp_angle",
    "backend",
    "dino_tier",
    "weft_checkpoint",
    "dino_cache_dir",
    "weft_model",
    "weft_field",
    "preset",
    "method",
    "sharp_edges",
    "min_crease",
    "quad_cleanup",
    "planar_simplify",
    "planar_angle_deg",
    "planar_min_quads",
    "density",
    "flow",
    "prep",
    "output",
    "focus",
    "seed",
    "max_hausdorff_m",
    "max_hausdorff_rel",
)
_UV_KEYS = ("preset", "seams", "unwrap", "scale", "pack", "layer", "verify", "request_id")
# 400 faces leaves poles_per_1k above the retopo gate on a repaired dense sphere.
_DEFAULT_RETOPO_TARGET = {"faces": 1200}


def intake_asset(worker: Any = None, **arguments: Any) -> dict[str, Any]:
    """Run the intake pipeline. ``worker`` is the live Blinder worker when dispatch provides it."""
    worker = _resolve_worker(worker)
    try:
        plan = _parse(arguments)
    except _IntakeError as exc:
        return exc.as_dict()

    stages = [_stage(name, "pending") for name in _planned_stages(plan)]
    result: dict[str, Any] = {
        "ok": True,
        "committed": False,
        "dry_run": plan["dry_run"],
        "source": plan["object"],
        "low": None,
        "generator": plan["generator"],
        "requested_generator": plan["generator"],
        "keep_source": plan["keep_source"],
        "stages": stages,
        "rig_job_id": None,
        "outputs": {},
    }
    if plan["dry_run"]:
        for stage in stages:
            stage["status"] = "planned"
        result["source"] = plan["object"] or plan["filepath"]
        return result

    created: list[str] = []
    try:
        return _run(worker, plan, result, created)
    except _IntakeError as exc:
        payload = exc.as_dict()
        payload["stages"] = result["stages"]
        payload["source"] = result.get("source")
        payload["low"] = result.get("low")
        payload["rig_job_id"] = result.get("rig_job_id")
        return payload
    except Exception as exc:
        payload = _error("INTAKE_FAILED", str(exc), {"exception": type(exc).__name__})
        payload["stages"] = result["stages"]
        payload["source"] = result.get("source")
        payload["low"] = result.get("low")
        return payload


class _IntakeError(Exception):
    def __init__(self, code: str, message: str, details: Any = None, *, hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.hint = hint

    def as_dict(self) -> dict[str, Any]:
        return _error(self.code, self.message, self.details, hint=self.hint)


def _resolve_worker(worker: Any) -> Any:
    if worker is not None and hasattr(worker, "providers"):
        return worker
    frame = inspect.currentframe()
    try:
        while frame is not None:
            candidate = frame.f_locals.get("self")
            if candidate is not None and hasattr(candidate, "providers") and hasattr(candidate, "dispatch"):
                return candidate
            candidate = frame.f_locals.get("worker")
            if candidate is not None and hasattr(candidate, "providers"):
                return candidate
            frame = frame.f_back
    finally:
        del frame
    return worker


def _parse(arguments: dict[str, Any]) -> dict[str, Any]:
    filepath = arguments.get("filepath")
    obj = arguments.get("object")
    has_path = isinstance(filepath, str) and bool(filepath.strip())
    has_obj = isinstance(obj, str) and bool(obj.strip())
    if has_path == has_obj:
        raise _IntakeError(
            "INVALID_PARAM",
            "Pass exactly one of filepath or object.",
            {"filepath": filepath, "object": obj},
        )
    generator = arguments.get("generator")
    if generator is not None and generator not in _GENERATORS:
        raise _IntakeError(
            "INVALID_PARAM",
            "generator must be direct3d, trellis2, or omitted.",
            {"generator": generator, "valid": list(_GENERATORS)},
        )
    keep_source = arguments.get("keep_source", True)
    if not isinstance(keep_source, bool):
        raise _IntakeError("INVALID_PARAM", "keep_source must be a boolean.", {"keep_source": keep_source})
    dry_run = arguments.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise _IntakeError("INVALID_PARAM", "dry_run must be a boolean.", {"dry_run": dry_run})
    stop_after = arguments.get("stop_after")
    if stop_after is not None and stop_after not in _STOP_AFTER:
        raise _IntakeError(
            "INVALID_PARAM",
            "stop_after must be repair, retopo, uv, bake, export, or rig.",
            {"stop_after": stop_after, "valid": list(_STOP_AFTER)},
        )
    rig = arguments.get("rig", "none")
    if rig not in _RIG:
        raise _IntakeError(
            "INVALID_PARAM",
            "rig must be none, autorig, or skintokens.",
            {"rig": rig, "valid": list(_RIG)},
        )
    repair = arguments.get("repair")
    if repair is not None and not isinstance(repair, (str, list)):
        raise _IntakeError("INVALID_PARAM", "repair must be a preset name or a list of steps.", {"repair": repair})
    retopo = arguments.get("retopo")
    if retopo is not None and not isinstance(retopo, dict):
        raise _IntakeError("INVALID_PARAM", "retopo must be an object.", {"retopo": retopo})
    uv = arguments.get("uv")
    if uv is not None and not isinstance(uv, dict):
        raise _IntakeError("INVALID_PARAM", "uv must be an object.", {"uv": uv})
    bake = arguments.get("bake")
    if bake is not None and not isinstance(bake, dict):
        raise _IntakeError("INVALID_PARAM", "bake must be an object.", {"bake": bake})
    lods = arguments.get("lods")
    if lods is not None and not isinstance(lods, list):
        raise _IntakeError("INVALID_PARAM", "lods must be a list.", {"lods": lods})
    export = arguments.get("export")
    if export is not None and not isinstance(export, (dict, list)):
        raise _IntakeError("INVALID_PARAM", "export must be an object or a list of objects.", {"export": export})
    qa = arguments.get("qa")
    if qa is not None and not isinstance(qa, (bool, dict)):
        raise _IntakeError("INVALID_PARAM", "qa must be a boolean or an object.", {"qa": qa})
    return {
        "filepath": filepath.strip() if has_path else None,
        "object": obj.strip() if has_obj else None,
        "generator": generator,
        "keep_source": keep_source,
        "repair": repair,
        "retopo": dict(retopo) if isinstance(retopo, dict) else {},
        "uv": dict(uv) if isinstance(uv, dict) else {},
        "bake": dict(bake) if isinstance(bake, dict) else None,
        "lods": list(lods) if isinstance(lods, list) else None,
        "export": export,
        "qa": qa,
        "rig": rig,
        "stop_after": stop_after,
        "dry_run": dry_run,
    }


def _planned_stages(plan: dict[str, Any]) -> list[str]:
    names = []
    if plan["filepath"]:
        names.append("import")
    names.extend(["repair", "retopo", "uv"])
    if plan["bake"] is not None:
        names.append("bake")
    if plan["lods"]:
        names.append("lods")
    if plan["export"] is not None:
        names.append("export")
    if plan["qa"] not in (None, False):
        names.append("qa")
    if plan["rig"] != "none":
        names.append("rig")
    return names


def _stage(name: str, status: str, **extra: Any) -> dict[str, Any]:
    payload = {"name": name, "status": status, "metrics": {}, "outputs": {}}
    payload.update(extra)
    return payload


def _mark(result: dict[str, Any], name: str, status: str, metrics: dict | None = None, outputs: dict | None = None) -> None:
    for stage in result["stages"]:
        if stage["name"] == name:
            stage["status"] = status
            if metrics:
                stage["metrics"] = metrics
            if outputs:
                stage["outputs"] = outputs
            return
    result["stages"].append(_stage(name, status, metrics=metrics or {}, outputs=outputs or {}))


def _skip_after(result: dict[str, Any], stop_after: str | None) -> bool:
    if not stop_after:
        return False
    seen = False
    stopped = False
    for stage in result["stages"]:
        if stopped:
            if stage["status"] == "pending":
                stage["status"] = "skipped"
            continue
        if stage["name"] == stop_after and stage["status"] in ("ok", "skipped"):
            stopped = True
            seen = True
    return seen or stopped


def _should_stop(plan: dict[str, Any], stage: str) -> bool:
    return plan["stop_after"] == stage


def _run(worker: Any, plan: dict[str, Any], result: dict[str, Any], created: list[str]) -> dict[str, Any]:
    from . import api

    source_name = plan["object"]
    if plan["filepath"]:
        source_name = _import_stage(plan, result)
        created.append(source_name)
    source = api.get_object(source_name)
    if source.type != "MESH":
        raise _IntakeError("INVALID_PARAM", f"Object {source_name!r} is not a mesh.", {"object": source_name})
    result["source"] = source.name
    result["committed"] = True
    result["source_digest"] = _source_digest(source.name)

    repair_name = _repair_stage(worker, plan, result, source)
    created.append(repair_name)
    if _should_stop(plan, "repair"):
        _skip_remaining(result, "repair")
        result["low"] = repair_name
        return result

    low_name = _retopo_stage(worker, plan, result, repair_name)
    created.append(low_name)
    result["low"] = low_name
    if _should_stop(plan, "retopo"):
        _skip_remaining(result, "retopo")
        return result

    _uv_stage(plan, result, low_name)
    if _should_stop(plan, "uv"):
        _skip_remaining(result, "uv")
        return result

    if plan["bake"] is not None:
        _bake_stage(plan, result, source.name, low_name)
        if _should_stop(plan, "bake"):
            _skip_remaining(result, "bake")
            return result

    lod_names: list[str] = []
    if plan["lods"]:
        lod_names = _lod_stage(plan, result, low_name)
        created.extend(lod_names)

    export_targets = [low_name, *lod_names]
    if plan["export"] is not None:
        _export_stage(plan, result, export_targets)
        if _should_stop(plan, "export"):
            _skip_remaining(result, "export")
            return result

    if plan["qa"] not in (None, False):
        _qa_stage(plan, result, low_name)

    if plan["rig"] != "none":
        _rig_stage(worker, plan, result, low_name)
        if _should_stop(plan, "rig"):
            _skip_remaining(result, "rig")

    if not plan["keep_source"] and source.name in {obj.name for obj in _scene_objects()}:
        api.delete(source.name)
    return result


def _scene_objects():
    import blinder

    return list(blinder.data.objects)


def _skip_remaining(result: dict[str, Any], after: str) -> None:
    seen = False
    for stage in result["stages"]:
        if seen and stage["status"] == "pending":
            stage["status"] = "skipped"
        if stage["name"] == after:
            seen = True


def _import_stage(plan: dict[str, Any], result: dict[str, Any]) -> str:
    from . import api

    filepath = plan["filepath"]
    generator = plan["generator"]
    imported_with = generator
    objects = None
    try:
        kwargs = {}
        if generator:
            kwargs["generator"] = generator
        objects = api.import_asset(filepath, **kwargs)
    except ValueError as exc:
        if generator == "trellis2":
            objects = api.import_asset(filepath)
            imported_with = None
            result["generator_fallback"] = {
                "requested": "trellis2",
                "imported_as": None,
                "reason": str(exc),
            }
        else:
            raise _IntakeError("IMPORT_FAILED", str(exc), {"filepath": filepath, "generator": generator}) from exc
    except Exception as exc:
        raise _IntakeError("IMPORT_FAILED", str(exc), {"filepath": filepath}) from exc
    meshes = [obj for obj in objects if getattr(obj, "type", None) == "MESH"]
    if not meshes:
        raise _IntakeError("IMPORT_FAILED", "Import produced no mesh objects.", {"filepath": filepath})
    if len(meshes) > 1:
        source = api.join(meshes, name=meshes[0].name)
    else:
        source = meshes[0]
    result["generator"] = imported_with
    result["requested_generator"] = generator
    metrics = _mesh_metrics(source.name)
    metrics.update(_source_digest(source.name))
    _mark(
        result,
        "import",
        "ok",
        metrics,
        {"filepath": os.path.abspath(filepath), "objects": [obj.name for obj in objects], "source": source.name},
    )
    return source.name


def _default_repair_steps() -> list[dict[str, Any]]:
    from .meshtools.retopo import _PREP_STEPS

    steps = [dict(step) for step in _PREP_STEPS]
    steps.append({"op": "fix_self_intersections", "method": "local_retriangulate"})
    steps.append({"op": "fill_holes"})
    steps.append({"op": "close_shell"})
    steps.append({"op": "fix_normals"})
    return steps


def _repair_stage(worker: Any, plan: dict[str, Any], result: dict[str, Any], source) -> str:
    from . import api
    from .meshtools.repair import repair

    dup = api.duplicate(source, name=_free_name(f"{source.name}_intake_repair"))
    kwargs: dict[str, Any] = {
        "object": dup.name,
        "dry_run": False,
        "checkpoint": False,
    }
    repair_spec = plan["repair"]
    if repair_spec is None:
        report = _repair_default(worker, dup.name)
    else:
        if isinstance(repair_spec, str):
            kwargs["preset"] = repair_spec
        else:
            kwargs["pipeline"] = repair_spec
        report = repair(worker, **kwargs)
        if not _repair_ok(report):
            _raise_repair(report)
        if not _repair_committed(report):
            raise _IntakeError(
                "REPAIR_FAILED",
                "Repair did not commit a cleaned duplicate.",
                {"report": _compact(report)},
            )
    _cleanup_repair_mesh(dup)
    metrics = _mesh_metrics(dup.name)
    source_after = _source_digest(source.name)
    metrics["source_unchanged"] = source_after == result.get("source_digest")
    metrics["source"] = source_after
    _mark(result, "repair", "ok", metrics, {"object": dup.name, "report": _compact(report)})
    if not metrics["source_unchanged"]:
        raise _IntakeError("SOURCE_MUTATED", "The source object changed during repair.", source_after)
    return dup.name


def _repair_default(worker: Any, object_name: str) -> dict[str, Any]:
    from .meshtools.repair import repair

    prep = [step for step in _default_repair_steps() if step.get("op") != "fix_self_intersections"]
    report = repair(worker, object=object_name, pipeline=prep, dry_run=False, checkpoint=False)
    if not _repair_ok(report):
        _raise_repair(report)
    if not _repair_committed(report):
        raise _IntakeError(
            "REPAIR_FAILED",
            "Repair did not commit a cleaned duplicate.",
            {"report": _compact(report)},
        )
    follow = repair(
        worker,
        object=object_name,
        pipeline=[
            {"op": "fix_self_intersections", "method": "local_retriangulate"},
            {"op": "fill_holes"},
            {"op": "close_shell"},
            {"op": "fix_normals"},
        ],
        dry_run=False,
        checkpoint=False,
    )
    if not _repair_ok(follow):
        _raise_repair(follow)
    if _repair_committed(follow):
        return follow
    # The no-worse guard can refuse the write after the op runs. Keep the prep
    # mesh and let the cleanup pass close whatever the refused write left open.
    kept = dict(report)
    kept["self_intersections"] = follow
    return kept


def _repair_ok(report: Any) -> bool:
    return isinstance(report, dict) and report.get("ok") is not False


def _repair_committed(report: dict[str, Any]) -> bool:
    if report.get("committed") is False:
        return False
    guards = (report.get("guards") or {}).get("tripped") or []
    return not any(isinstance(item, dict) and item.get("action") == "aborted" for item in guards)


def _raise_repair(report: Any) -> None:
    error = report.get("error") if isinstance(report, dict) else None
    raise _IntakeError(
        (error or {}).get("code", "REPAIR_FAILED") if isinstance(error, dict) else "REPAIR_FAILED",
        (error or {}).get("message", "Repair failed.") if isinstance(error, dict) else "Repair failed.",
        error if isinstance(error, dict) else {"report": report},
    )


def _cleanup_repair_mesh(obj) -> None:
    """Drop tiny leftover islands and close remaining boundary loops on the repair copy."""
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        seen: set[int] = set()
        components: list[list] = []
        for face in bm.faces:
            if face.index in seen:
                continue
            stack = [face]
            seen.add(face.index)
            group = []
            while stack:
                current = stack.pop()
                group.append(current)
                for vert in current.verts:
                    for linked in vert.link_faces:
                        if linked.index not in seen:
                            seen.add(linked.index)
                            stack.append(linked)
            components.append(group)
        if len(components) > 1:
            components.sort(key=len, reverse=True)
            doomed = [face for group in components[1:] if len(group) <= 8 for face in group]
            if doomed:
                bmesh.ops.delete(bm, geom=doomed, context="FACES")
        for _ in range(4):
            spike_faces = [face for face in bm.faces if any(len(vert.link_faces) <= 1 for vert in face.verts)]
            if not spike_faces:
                break
            bmesh.ops.delete(bm, geom=spike_faces, context="FACES")
        loose = [vert for vert in bm.verts if not vert.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        wire = [edge for edge in bm.edges if edge.is_wire]
        if wire:
            bmesh.ops.delete(bm, geom=wire, context="EDGES")
        boundary = [edge for edge in bm.edges if edge.is_boundary]
        if boundary:
            bmesh.ops.holes_fill(bm, edges=boundary, sides=0)
        if bm.faces:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            if bm.calc_volume(signed=True) < 0.0:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def _retopo_stage(worker: Any, plan: dict[str, Any], result: dict[str, Any], repair_name: str) -> str:
    from .meshtools.retopo import retopo

    options = {key: plan["retopo"][key] for key in _RETOPO_KEYS if key in plan["retopo"]}
    if "target" not in options:
        options["target"] = dict(_DEFAULT_RETOPO_TARGET)
    if "output" not in options:
        options["output"] = {"name": _free_name(f"{result['source']}_intake_low")}
    elif isinstance(options.get("output"), dict) and not options["output"].get("name"):
        options["output"] = {**options["output"], "name": _free_name(f"{result['source']}_intake_low")}
    options.setdefault("max_hausdorff_rel", 0.05)
    options.setdefault("prep", {"repair": True, "presimplify_tris": 100000})
    report = retopo(worker, source=repair_name, dry_run=False, **options)
    if not isinstance(report, dict) or report.get("ok") is False:
        error = report.get("error") if isinstance(report, dict) else None
        raise _IntakeError(
            (error or {}).get("code", "RETOPO_FAILED") if isinstance(error, dict) else "RETOPO_FAILED",
            (error or {}).get("message", "Retopo failed.") if isinstance(error, dict) else "Retopo failed.",
            error if isinstance(error, dict) else {"report": report},
        )
    objects = report.get("objects") or []
    low_name = objects[0]["name"] if objects else report.get("object") or options["output"]["name"]
    metrics = _mesh_metrics(low_name)
    hausdorff = ((report.get("fidelity") or {}).get("hausdorff_m"))
    if hausdorff is None:
        hausdorff = _hausdorff(repair_name, low_name)
    metrics["hausdorff_m"] = hausdorff
    metrics["quad_fraction"] = (report.get("quad_quality") or {}).get("quad_frac", metrics.get("quad_fraction"))
    _mark(result, "retopo", "ok", metrics, {"object": low_name, "report": _compact(report)})
    return low_name


def _uv_stage(plan: dict[str, Any], result: dict[str, Any], low_name: str) -> None:
    from .meshtools.uvpipe import uv_pipeline

    options = {key: plan["uv"][key] for key in _UV_KEYS if key in plan["uv"]}
    report = uv_pipeline(low_name, dry_run=False, **options)
    if not isinstance(report, dict) or report.get("ok") is False:
        error = report.get("error") if isinstance(report, dict) else None
        raise _IntakeError(
            (error or {}).get("code", "UV_FAILED") if isinstance(error, dict) else "UV_FAILED",
            (error or {}).get("message", "UV pipeline failed.") if isinstance(error, dict) else "UV pipeline failed.",
            error if isinstance(error, dict) else {"report": report},
        )
    metrics = _mesh_metrics(low_name)
    stretch = ((report.get("uv") or {}).get("stretch") or {})
    metrics["uv_stretch"] = stretch
    _mark(result, "uv", "ok", metrics, {"object": low_name, "layer": report.get("layer"), "report": _compact(report)})


def _bake_stage(plan: dict[str, Any], result: dict[str, Any], source_name: str, low_name: str) -> None:
    from .bake import bake_pbr

    spec = plan["bake"] or {}
    maps = spec.get("maps") or ["base_color"]
    for name in maps:
        if name not in _BAKE_MAPS:
            raise _IntakeError("INVALID_PARAM", f"Unsupported bake map {name!r}.", {"maps": maps, "valid": list(_BAKE_MAPS)})
    resolution = spec.get("resolution", 64)
    if isinstance(resolution, (list, tuple)) and len(resolution) == 2:
        width, height = int(resolution[0]), int(resolution[1])
    else:
        width = height = int(resolution)
    samples = int(spec.get("samples", 4))
    output_dir = spec.get("output_dir") or tempfile.mkdtemp(prefix="blinder_intake_bake_")
    os.makedirs(output_dir, exist_ok=True)
    report = bake_pbr(
        low_name,
        output_dir,
        maps=maps,
        width=width,
        height=height,
        samples=samples,
        source_objects=[source_name],
        pack=spec.get("pack"),
        check_coverage=True,
    )
    _assign_baked_material(low_name, report.get("maps") or {})
    paths = {name: info.get("filepath") for name, info in (report.get("maps") or {}).items() if isinstance(info, dict)}
    metrics = _mesh_metrics(low_name)
    coverage = report.get("coverage")
    metrics["bake_coverage"] = coverage
    result["outputs"]["bake"] = paths
    _mark(result, "bake", "ok", metrics, {"output_dir": os.path.abspath(output_dir), "maps": paths, "report": _compact(report)})


def _assign_baked_material(object_name: str, maps: dict[str, Any]) -> None:
    import blinder

    from . import api

    obj = api.get_object(object_name)
    paths = {}
    for key, info in maps.items():
        if isinstance(info, dict) and info.get("filepath"):
            paths[key] = info["filepath"]
    if "base_color" in paths:
        paths["albedo"] = paths["base_color"]
    if "opacity" in paths:
        paths["alpha"] = paths["opacity"]
    from .material_graph import baked_material

    material = baked_material(f"{object_name}_intake_baked", paths)
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(material)
    if obj.data.uv_layers:
        obj.data.uv_layers.active = obj.data.uv_layers[0]


def _lod_stage(plan: dict[str, Any], result: dict[str, Any], low_name: str) -> list[str]:
    from . import api
    from .optimize import decimate_mesh

    names = []
    reports = []
    for index, spec in enumerate(plan["lods"], start=1):
        ratio = None
        target_tris = None
        suffix = f"LOD{index}"
        if isinstance(spec, (int, float)) and not isinstance(spec, bool):
            if isinstance(spec, int) and spec >= 4 and float(spec) > 1:
                target_tris = int(spec)
            else:
                ratio = float(spec)
        elif isinstance(spec, dict):
            suffix = str(spec.get("name") or spec.get("suffix") or suffix)
            if "ratio" in spec:
                ratio = float(spec["ratio"])
            elif "target_tris" in spec or "tris" in spec:
                target_tris = int(spec.get("target_tris") or spec.get("tris"))
            elif "target_faces" in spec or "faces" in spec:
                target_tris = int(spec.get("target_faces") or spec.get("faces")) * 2
        else:
            raise _IntakeError("INVALID_PARAM", "Each lods entry must be a ratio, triangle count, or object.", {"lods": spec})
        lod_name = f"{low_name}_{suffix}"
        kwargs: dict[str, Any] = {"copy_name": lod_name, "preserve_uvs": True}
        if target_tris is not None:
            kwargs["target_triangles"] = target_tris
        else:
            kwargs["ratio"] = 1.0 if ratio is None else float(ratio)
        report = decimate_mesh(low_name, **kwargs)
        names.append(lod_name)
        reports.append({"name": lod_name, "report": _compact(report), "metrics": _mesh_metrics(lod_name)})
    _mark(result, "lods", "ok", {"count": len(names)}, {"objects": names, "levels": reports})
    return names


def _export_specs(export: Any) -> list[dict[str, Any]]:
    if isinstance(export, dict):
        return [export]
    specs = []
    for item in export:
        if not isinstance(item, dict):
            raise _IntakeError("INVALID_PARAM", "Each export entry must be an object.", {"export": item})
        specs.append(item)
    return specs


def _export_stage(plan: dict[str, Any], result: dict[str, Any], targets: list[str]) -> None:
    from .export import export_asset

    written = []
    for spec in _export_specs(plan["export"]):
        filepath = spec.get("filepath")
        if not isinstance(filepath, str) or not filepath:
            raise _IntakeError("INVALID_PARAM", "export.filepath must be a non-empty path.", {"export": spec})
        profile = spec.get("profile")
        report = export_asset(
            filepath,
            profile=profile,
            targets=targets,
            qa_enabled=True,
            qa_strict=False,
        )
        written.append({"filepath": os.path.abspath(filepath), "profile": profile, "report": _compact(report)})
    result["outputs"]["export"] = [item["filepath"] for item in written]
    _mark(result, "export", "ok", {"count": len(written)}, {"files": written})


def _qa_stage(plan: dict[str, Any], result: dict[str, Any], low_name: str) -> None:
    from .qa import validate_asset

    spec = plan["qa"] if isinstance(plan["qa"], dict) else {}
    kwargs = {key: spec[key] for key in spec if key != "targets"}
    report = validate_asset(targets=[low_name], **kwargs)
    audits = []
    for path in result.get("outputs", {}).get("export") or []:
        if str(path).lower().endswith((".glb", ".gltf")):
            from .gltf_audit import audit_gltf

            audits.append({"filepath": path, "report": _compact(audit_gltf(path))})
    status = "ok" if report.get("passed", True) else "failed"
    _mark(result, "qa", status, {"passed": report.get("passed"), "summary": report.get("summary")}, {"qa": report, "audits": audits})
    if status == "failed" and spec.get("fail_on_fail", False):
        raise _IntakeError("QA_FAILED", "QA validation failed.", {"qa": report})


def _rig_stage(worker: Any, plan: dict[str, Any], result: dict[str, Any], low_name: str) -> None:
    if plan["rig"] == "autorig":
        from .autorig import autorig

        report = autorig(action={"create": {"mesh": low_name}})
        if not isinstance(report, dict) or report.get("ok") is False:
            error = report.get("error") if isinstance(report, dict) else None
            raise _IntakeError(
                (error or {}).get("code", "RIG_FAILED") if isinstance(error, dict) else "RIG_FAILED",
                (error or {}).get("message", "Autorig failed.") if isinstance(error, dict) else "Autorig failed.",
                error if isinstance(error, dict) else {"report": report},
            )
        _mark(result, "rig", "ok", {}, {"mode": "autorig", "report": _compact(report)})
        return

    if worker is None or not hasattr(worker, "providers"):
        raise _IntakeError(
            "PROVIDER_UNAVAILABLE",
            "SkinTokens rigging needs the live worker provider pool.",
            {"provider": "skintokens"},
        )
    providers = worker.providers
    catalog = providers.catalog().get("providers") if hasattr(providers, "catalog") else {}
    ready = True
    if hasattr(providers, "provider_ready"):
        ready = bool(providers.provider_ready("skintokens"))
    if not isinstance(catalog, dict) or "skintokens" not in catalog or not ready:
        raise _IntakeError(
            "PROVIDER_UNAVAILABLE",
            "SkinTokens provider is missing.",
            {"provider": "skintokens", "catalog": sorted(catalog) if isinstance(catalog, dict) else []},
        )
    mesh_path = _export_low_mesh(low_name)
    try:
        submitted = providers.submit(
            "skintokens",
            "autorig",
            parameters={"mesh": low_name},
            inputs=[mesh_path],
        )
    except Exception as exc:
        raise _IntakeError(
            "PROVIDER_UNAVAILABLE",
            f"SkinTokens submit failed: {exc}",
            {"provider": "skintokens", "mesh": low_name},
        ) from exc
    job_id = submitted.get("job_id") if isinstance(submitted, dict) else None
    if not job_id:
        raise _IntakeError("RIG_FAILED", "SkinTokens submit did not return a job id.", {"report": submitted})
    note = getattr(worker, "note_provider_job", None)
    if callable(note):
        note(job_id)
    result["rig_job_id"] = job_id
    _mark(result, "rig", "ok", {}, {"mode": "skintokens", "rig_job_id": job_id, "mesh": mesh_path, "submit": _compact(submitted)})


def _export_low_mesh(low_name: str) -> str:
    from .api import export_gltf

    directory = tempfile.mkdtemp(prefix="blinder_intake_rig_")
    path = os.path.join(directory, f"{low_name}.glb")
    export_gltf(path, targets=[low_name], export_format="GLB")
    return os.path.abspath(path)


def _free_name(base: str) -> str:
    import blinder

    if blinder.data.objects.get(base) is None:
        return base
    index = 1
    while blinder.data.objects.get(f"{base}.{index:03d}") is not None:
        index += 1
    return f"{base}.{index:03d}"


def _source_digest(name: str) -> dict[str, Any]:
    import hashlib

    import numpy as np

    from . import api

    obj = api.get_object(name)
    count = len(obj.data.vertices)
    coords = np.empty(count * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", coords)
    return {
        "vertices": count,
        "digest": hashlib.sha256(coords.tobytes()).hexdigest(),
    }


def _mesh_metrics(name: str) -> dict[str, Any]:
    from .inspect import inspect_mesh_geometry

    report = inspect_mesh_geometry(name, evaluated=False)
    counts = report.get("counts") or {}
    topology = report.get("topology") or {}
    faces = int(counts.get("faces") or 0)
    quads = int(counts.get("quads") or 0)
    uvs = report.get("uvs") or {}
    return {
        "vertices": counts.get("vertices"),
        "faces": faces,
        "quads": quads,
        "triangles": counts.get("triangles"),
        "quad_fraction": (float(quads) / float(faces)) if faces else 0.0,
        "non_manifold_edges": topology.get("non_manifold_edges"),
        "non_manifold_verts": topology.get("non_manifold_verts"),
        "boundary_edges": topology.get("boundary_edges"),
        "is_manifold": topology.get("is_manifold"),
        "is_watertight": topology.get("is_watertight"),
        "has_uvs": uvs.get("has_uvs"),
        "uv_stretch": uvs.get("stretch"),
    }


def _hausdorff(a: str, b: str) -> float | None:
    from .meshtools.compare import compare

    report = compare(a, b, metrics=["hausdorff"])
    if not isinstance(report, dict) or report.get("ok") is False:
        return None
    stats = report.get("stats") or report.get("metrics") or report
    distance = stats.get("distance") if isinstance(stats, dict) else None
    if isinstance(distance, dict) and distance.get("hausdorff_m") is not None:
        return float(distance["hausdorff_m"])
    if isinstance(stats, dict) and stats.get("hausdorff_m") is not None:
        return float(stats["hausdorff_m"])
    return None


def _compact(value: Any) -> Any:
    if isinstance(value, dict):
        skip = {"traceback"}
        return {key: _compact(item) for key, item in value.items() if key not in skip}
    if isinstance(value, list):
        if len(value) > 32:
            return [_compact(item) for item in value[:32]]
        return [_compact(item) for item in value]
    return value

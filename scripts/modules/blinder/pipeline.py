# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Declarative multi-step MCP pipelines with content-hashed caching.

Steps form a DAG. Each successful step stores a result hash and a named
scene checkpoint on the existing undo stack. Later runs can reuse cached
results or branch from a checkpoint without inventing a second scene store.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .protocol import RpcError

_CACHE: dict[str, dict[str, Any]] = {}
_CHECKPOINTS: dict[str, dict[str, Any]] = {}
_FORBIDDEN_TOOLS = frozenset(
    {
        "blinder_run_pipeline",
        "blinder_session_jobs",
        "blinder_discover",
        "blinder_invoke",
        "blinder_discover_tools",
    }
)

# Core MCP tools whose worker methods are not production.TOOLS entries.
_CORE_TOOL_METHODS = {
    "blinder_info": "info",
    "blinder_scene_summary": "scene.summary",
    "blinder_scene_inspect": "scene.inspect",
    "blinder_inspect_mesh": "inspect.mesh",
    "blinder_inspect_scene": "inspect.scene",
    "blinder_scene_reset": "scene.reset",
    "blinder_import_asset": "scene.import_asset",
    "blinder_compile_scene": "scene_ir.compile",
    "blinder_save_scene": "scene_ir.save",
    "blinder_load_scene": "scene_ir.load",
    "blinder_patch_scene": "scene_ir.patch",
    "blinder_checkpoint_create": "checkpoint.create",
    "blinder_checkpoint_list": "checkpoint.list",
    "blinder_checkpoint_restore": "checkpoint.restore",
    "blinder_render_probe": "render.probe",
    "blinder_bake_pbr": "bake.pbr",
    "blinder_qa_validate": "qa.validate",
    "blinder_boolean": "boolean.apply",
    "blinder_set_normals": "mesh.set_normals",
    "blinder_make_texture": "texture.make",
    "blinder_edit_mesh": "mesh.edit",
    "blinder_collision": "collision.proxy",
    "blinder_shape_key": "shape.key",
    "blinder_bake_geometry": "bake.geometry",
    "blinder_process_texture": "texture.process",
    "blinder_reference": "reference.register",
    "blinder_remesh": "mesh.remesh",
    "blinder_cloth_drape": "cloth.drape",
    "blinder_rigidbody_bake": "rigidbody.bake",
    "blinder_wrap_surface": "surface.wrap",
    "blinder_sample_paint": "paint.sample",
    "blinder_fracture": "mesh.fracture",
    "blinder_render_video": "render.video",
    "blinder_groom": "groom.create",
    "blinder_groom_update": "groom.update",
    "blinder_groom_guides": "groom.guides",
    "blinder_hair_cards": "groom.cards",
    "blinder_fur_shells": "groom.shells",
    "blinder_generate_report": "report.generate",
    "blinder_export_asset": "export.asset",
    "blinder_build_geometry_nodes": "nodes.build_geometry",
    "blinder_inspect_nodes": "nodes.inspect",
    "blinder_patch_nodes": "nodes.patch",
    "blinder_run_python": "python.exec",
    "blinder_render_view": "render.view",
    "blinder_render_multiview": "render.multiview",
    "blinder_spatial_raycast": "spatial.raycast",
    "blinder_render_turntable": "anim.render_turntable",
}


class PipelineError(ValueError):
    """Invalid pipeline specification."""


def reset_state() -> None:
    """Clear in-process cache and named pipeline checkpoints."""
    _CACHE.clear()
    _CHECKPOINTS.clear()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _strip_reports(result: Any) -> Any:
    if isinstance(result, dict) and "reports" in result:
        trimmed = dict(result)
        trimmed.pop("reports", None)
        return trimmed
    return result


def result_hash(result: Any) -> str:
    return content_hash(_strip_reports(result))


def cache_key(tool_name: str, arguments: dict[str, Any], upstream_hashes: list[str]) -> str:
    return content_hash(
        {
            "tool": tool_name,
            "arguments": arguments,
            "upstream": upstream_hashes,
        }
    )


def _as_dep_list(raw: Any, step_id: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        if not raw:
            raise PipelineError(f"step {step_id!r} has an empty depends_on entry")
        return [raw]
    if isinstance(raw, list):
        deps: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item:
                raise PipelineError(f"step {step_id!r} depends_on entries must be non-empty strings")
            deps.append(item)
        return deps
    raise PipelineError(f"step {step_id!r} depends_on must be a string or array of strings")


def normalize_steps(steps: Any) -> list[dict[str, Any]]:
    if not isinstance(steps, list) or not steps:
        raise PipelineError("steps must be a non-empty array")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            raise PipelineError(f"steps[{index}] must be an object")
        step_id = raw.get("id")
        if not isinstance(step_id, str) or not step_id:
            raise PipelineError(f"steps[{index}] id must be a non-empty string")
        if step_id in seen:
            raise PipelineError(f"duplicate step id {step_id!r}")
        seen.add(step_id)
        tool = raw.get("tool")
        op = raw.get("op")
        if tool is not None and (not isinstance(tool, str) or not tool):
            raise PipelineError(f"step {step_id!r} tool must be a non-empty string")
        if op is not None and (not isinstance(op, str) or not op):
            raise PipelineError(f"step {step_id!r} op must be a non-empty string")
        if bool(tool) == bool(op):
            raise PipelineError(f"step {step_id!r} must set exactly one of tool or op")
        target = tool or op
        if target in _FORBIDDEN_TOOLS:
            raise PipelineError(f"step {step_id!r} cannot invoke {target}")
        arguments = raw.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise PipelineError(f"step {step_id!r} arguments must be an object")
        checkpoint = raw.get("checkpoint")
        if checkpoint is not None:
            if not isinstance(checkpoint, str) or not checkpoint:
                raise PipelineError(f"step {step_id!r} checkpoint must be a non-empty string")
            if len(checkpoint.encode("utf-8")) > 63:
                raise PipelineError(f"step {step_id!r} checkpoint must be at most 63 UTF-8 bytes")
        normalized.append(
            {
                "id": step_id,
                "tool": tool,
                "op": op,
                "target": target,
                "arguments": dict(arguments),
                "depends_on": _as_dep_list(raw.get("depends_on"), step_id),
                "checkpoint": checkpoint,
            }
        )
    ids = {step["id"] for step in normalized}
    for step in normalized:
        for dep in step["depends_on"]:
            if dep not in ids:
                raise PipelineError(f"step {step['id']!r} depends on unknown step {dep!r}")
            if dep == step["id"]:
                raise PipelineError(f"step {step['id']!r} cannot depend on itself")
    return normalized


def topological_order(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    remaining = {step["id"]: set(step["depends_on"]) for step in steps}
    by_id = {step["id"]: step for step in steps}
    ordered: list[dict[str, Any]] = []
    ready = [step["id"] for step in steps if not remaining[step["id"]]]
    while ready:
        step_id = ready.pop(0)
        ordered.append(by_id[step_id])
        for other in steps:
            deps = remaining[other["id"]]
            if step_id in deps:
                deps.remove(step_id)
                if not deps and other["id"] not in {item["id"] for item in ordered} and other["id"] not in ready:
                    ready.append(other["id"])
    if len(ordered) != len(steps):
        leftover = [step["id"] for step in steps if step["id"] not in {item["id"] for item in ordered}]
        raise PipelineError("pipeline contains a cycle involving: " + ", ".join(leftover))
    return ordered


def _checkpoint_token(name: str) -> str:
    encoded = name.encode("utf-8")
    if len(encoded) <= 63:
        return name
    digest = hashlib.sha256(encoded).hexdigest()[:16]
    return f"p{digest}"


def _auto_checkpoint_name(step_id: str, key: str) -> str:
    raw = f"pl_{step_id}_{key[:12]}"
    return _checkpoint_token(raw)


def _resolve_dispatch(step: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    from . import production

    arguments = dict(step["arguments"])
    if step["tool"]:
        tool = step["tool"]
        if tool in production.TOOLS:
            return production.TOOLS[tool].method, arguments
        if tool == "blinder_render_view":
            arguments.pop("inline_image", None)
            arguments.setdefault("resolution", [512, 512])
            arguments.setdefault("samples", 16)
            return "render.view", arguments
        if tool == "blinder_render_multiview":
            arguments.pop("inline_image", None)
            arguments.setdefault("resolution", [384, 384])
            arguments.setdefault("samples", 16)
            return "render.multiview", arguments
        method = _CORE_TOOL_METHODS.get(tool)
        if method:
            return method, arguments
        raise PipelineError(f"unknown tool {tool!r}")
    op = step["op"]
    if op in production.METHODS:
        return op, arguments
    if "." in op and op not in production.METHODS:
        # Worker RPC method (`scene.summary`) or Blender operator (`mesh.primitive_cube_add`).
        return op, arguments
    raise PipelineError(f"unknown op {op!r}")


def _is_failure(result: Any) -> bool:
    return isinstance(result, dict) and result.get("ok") is False


def _dispatch_step(worker: Any, step: dict[str, Any]) -> Any:
    method, arguments = _resolve_dispatch(step)
    try:
        return worker.dispatch(method, arguments)
    except RpcError as exc:
        if (
            step["op"]
            and method == step["op"]
            and "." in method
            and getattr(exc, "code", None) == -32601
        ):
            return worker.dispatch(
                "op.call",
                {"operator": method, "kwargs": arguments},
            )
        raise


def _restore_checkpoint(worker: Any, name: str) -> None:
    worker.dispatch("checkpoint.restore", {"name": name})


def _create_checkpoint(worker: Any, name: str) -> str:
    token = _checkpoint_token(name)
    worker.dispatch("checkpoint.create", {"name": token})
    return token


def run(
    worker: Any,
    steps: list[dict[str, Any]],
    *,
    from_checkpoint: str | None = None,
    use_cache: bool = True,
    save_checkpoints: bool = True,
) -> dict[str, Any]:
    """Execute a validated step DAG against the live worker scene."""
    try:
        normalized = normalize_steps(steps)
        if normalized and not any(step["depends_on"] for step in normalized):
            for index in range(1, len(normalized)):
                normalized[index]["depends_on"] = [normalized[index - 1]["id"]]
        order = topological_order(normalized)
    except PipelineError as exc:
        return {
            "ok": False,
            "error": {"code": "INVALID_PARAM", "message": str(exc), "details": {}},
        }

    if from_checkpoint is not None:
        if not isinstance(from_checkpoint, str) or not from_checkpoint:
            return {
                "ok": False,
                "error": {
                    "code": "INVALID_PARAM",
                    "message": "from_checkpoint must be a non-empty string",
                    "details": {"field": "from_checkpoint"},
                },
            }
        record = _CHECKPOINTS.get(from_checkpoint)
        if record is None:
            return {
                "ok": False,
                "error": {
                    "code": "CHECKPOINT",
                    "message": f"unknown pipeline checkpoint {from_checkpoint!r}",
                    "details": {"checkpoint": from_checkpoint},
                },
            }
        try:
            _restore_checkpoint(worker, record["scene_checkpoint"])
        except Exception as exc:
            return {
                "ok": False,
                "failed_step": None,
                "error": {
                    "code": "CHECKPOINT",
                    "message": f"failed to restore checkpoint {from_checkpoint!r}: {exc}",
                    "details": {"checkpoint": from_checkpoint},
                },
            }

    completed: dict[str, dict[str, Any]] = {}
    if from_checkpoint:
        seed = _CHECKPOINTS[from_checkpoint]
        for step_id, payload in seed.get("completed", {}).items():
            completed[step_id] = dict(payload)

    step_reports: list[dict[str, Any]] = []
    failed_step: str | None = None
    blocked: set[str] = set()

    for step in order:
        step_id = step["id"]
        if step_id in completed and from_checkpoint:
            report = dict(completed[step_id])
            report["status"] = "cached"
            report["cached"] = True
            report["branched"] = True
            step_reports.append(report)
            continue
        if any(dep not in completed or completed[dep].get("status") == "failed" for dep in step["depends_on"]):
            blocked.add(step_id)
            step_reports.append(
                {
                    "id": step_id,
                    "status": "blocked",
                    "cached": False,
                    "tool": step["target"],
                    "depends_on": list(step["depends_on"]),
                }
            )
            continue
        if failed_step is not None and any(
            dep == failed_step or dep in blocked or completed.get(dep, {}).get("status") in ("failed", "blocked")
            for dep in step["depends_on"]
        ):
            blocked.add(step_id)
            step_reports.append(
                {
                    "id": step_id,
                    "status": "blocked",
                    "cached": False,
                    "tool": step["target"],
                    "depends_on": list(step["depends_on"]),
                }
            )
            continue

        upstream_hashes = [completed[dep]["result_hash"] for dep in step["depends_on"]]
        key = cache_key(step["target"], step["arguments"], upstream_hashes)
        cached_entry = _CACHE.get(key) if use_cache else None
        if cached_entry is not None:
            restored = False
            scene_checkpoint = cached_entry.get("scene_checkpoint")
            if scene_checkpoint:
                try:
                    _restore_checkpoint(worker, scene_checkpoint)
                    restored = True
                except Exception:
                    restored = False
            if restored or cached_entry.get("read_only"):
                payload = {
                    "id": step_id,
                    "status": "cached",
                    "cached": True,
                    "tool": step["target"],
                    "cache_key": key,
                    "result_hash": cached_entry["result_hash"],
                    "result": cached_entry["result"],
                    "checkpoint": cached_entry.get("name"),
                    "depends_on": list(step["depends_on"]),
                }
                completed[step_id] = payload
                step_reports.append(payload)
                if step.get("checkpoint"):
                    _CHECKPOINTS[step["checkpoint"]] = {
                        "scene_checkpoint": scene_checkpoint or cached_entry.get("scene_checkpoint"),
                        "completed": {sid: dict(item) for sid, item in completed.items()},
                        "step_id": step_id,
                    }
                continue

        try:
            result = _dispatch_step(worker, step)
        except Exception as exc:
            failed_step = step_id
            message = exc.message if isinstance(exc, RpcError) else str(exc)
            payload = {
                "id": step_id,
                "status": "failed",
                "cached": False,
                "tool": step["target"],
                "cache_key": key,
                "error": message,
                "depends_on": list(step["depends_on"]),
            }
            completed[step_id] = payload
            step_reports.append(payload)
            continue

        if _is_failure(result):
            failed_step = step_id
            error = result.get("error") if isinstance(result, dict) else None
            if isinstance(error, dict):
                message = str(error.get("message") or error)
            else:
                message = str(error or "step returned ok=false")
            payload = {
                "id": step_id,
                "status": "failed",
                "cached": False,
                "tool": step["target"],
                "cache_key": key,
                "error": message,
                "result": result,
                "depends_on": list(step["depends_on"]),
            }
            completed[step_id] = payload
            step_reports.append(payload)
            continue

        hashed = result_hash(result)
        scene_checkpoint = None
        named = step.get("checkpoint")
        if save_checkpoints:
            scene_checkpoint = _create_checkpoint(
                worker,
                named or _auto_checkpoint_name(step_id, key),
            )
        payload = {
            "id": step_id,
            "status": "ok",
            "cached": False,
            "tool": step["target"],
            "cache_key": key,
            "result_hash": hashed,
            "result": result,
            "checkpoint": named or scene_checkpoint,
            "depends_on": list(step["depends_on"]),
        }
        completed[step_id] = payload
        step_reports.append(payload)
        _CACHE[key] = {
            "result": result,
            "result_hash": hashed,
            "scene_checkpoint": scene_checkpoint,
            "name": named or scene_checkpoint,
            "read_only": False,
        }
        record = {
            "scene_checkpoint": scene_checkpoint,
            "completed": {sid: dict(item) for sid, item in completed.items()},
            "step_id": step_id,
        }
        if named:
            _CHECKPOINTS[named] = record
        if scene_checkpoint:
            _CHECKPOINTS[scene_checkpoint] = record

    ok = failed_step is None and not blocked
    response: dict[str, Any] = {
        "ok": ok,
        "steps": step_reports,
        "failed_step": failed_step,
        "from_checkpoint": from_checkpoint,
        "checkpoints": sorted(_CHECKPOINTS),
    }
    if not ok:
        response["error"] = {
            "code": "STEP_FAILED" if failed_step else "BLOCKED",
            "message": (
                f"step {failed_step!r} failed"
                if failed_step
                else "pipeline stopped because a dependency failed"
            ),
            "details": {"failed_step": failed_step, "blocked": sorted(blocked)},
        }
    return response

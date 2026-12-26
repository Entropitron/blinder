# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Declarative pipelines and HTTP session job polling."""

from __future__ import annotations

from .core import Operation, _BOOL, _STRING

_STEP = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id"],
    "properties": {
        "id": {**_STRING, "description": "Unique step id within this pipeline."},
        "tool": {**_STRING, "description": "MCP tool name to invoke, for example blinder_compile_scene."},
        "op": {**_STRING, "description": "Worker method or operator name when tool is omitted."},
        "arguments": {
            "type": "object",
            "description": "Arguments passed to the tool or operator.",
        },
        "depends_on": {
            "description": "Step id or ids that must succeed before this step runs.",
            "anyOf": [
                _STRING,
                {"type": "array", "items": _STRING},
            ],
        },
        "checkpoint": {
            **_STRING,
            "description": "Optional checkpoint name saved after this step succeeds (max 63 UTF-8 bytes).",
        },
    },
}

TOOLS = {
    "blinder_run_pipeline": Operation(
        "pipeline.run",
        "Run a declarative step DAG against the live scene. Each step has id, tool or op, "
        "arguments, and optional depends_on. Cycles, unknown dependencies, and duplicate ids "
        "are rejected. Successful steps are cached by a content hash of tool name, canonical "
        "arguments, and upstream result hashes. Named checkpoints use the existing scene undo "
        "stack so a later run can branch with from_checkpoint without redoing cached work. "
        "A failed step stops its dependents and the report names failed_step.",
        {
            "steps": {
                "type": "array",
                "minItems": 1,
                "items": _STEP,
                "description": "Pipeline steps. Each item needs id and exactly one of tool or op.",
            },
            "from_checkpoint": {
                **_STRING,
                "description": "Restore this named pipeline checkpoint and skip steps already completed there.",
            },
            "use_cache": {
                **_BOOL,
                "default": True,
                "description": "Reuse content-hashed step results when the live scene can be restored.",
            },
            "save_checkpoints": {
                **_BOOL,
                "default": True,
                "description": "Write a scene checkpoint after each successful step.",
            },
        },
        ("steps",),
    ),
    "blinder_session_jobs": Operation(
        "session_queue.status",
        "Report Streamable HTTP session jobs as queued, running, done, or failed. "
        "Pass job_id for one job. include_result returns the stored JSON-RPC response "
        "after the job finishes. This read does not run scene work, so a second client "
        "can poll while a render, bake, or solve is in progress. GET /jobs and GET /jobs/{id} "
        "expose the same surface.",
        {
            "job_id": {
                **_STRING,
                "description": "Optional job id returned by an async HTTP request or a previous poll.",
            },
            "include_result": {
                **_BOOL,
                "default": False,
                "description": "When true, include the finished JSON-RPC response body.",
            },
        },
        (),
        read_only=True,
    ),
}

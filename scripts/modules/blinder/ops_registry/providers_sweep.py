# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image generation, provider jobs, and sweep tools."""

from __future__ import annotations

from ..sweep import DESCRIPTION as _SWEEP_DESCRIPTION
from .core import (
    Operation,
    _STRING,
    _BOOL,
    _UNIT,
    _NUMBER,
    _MAP_OR_SCALAR,
    _INT,
    _NAMES,
    _CONTROL,
    _BAKE,
    _vector,
    _INDEX,
    _USD_SHAPE,
    _GLTF_SURFACE,
    _CORNERS,
    _ANCHOR,
    _ANCHORS,
    _SAMPLE_FRAME,
    _FRAMES,
    _OBSTRUCTION_VIEW,
    _RENDER_MODE,
    _ATTRIBUTE_PROPS,
    _SCAN_VIEW,
    _SPECULAR_VIEW,
    _VIEW,
    _INTRINSICS,
    _DISTORTION,
    _BOARD_VIEW,
    _BUDGETS,
    _BASIS_TARGET,
    _DELIVERY,
    _SCULPT_RENDERS,
)


TOOLS = {
    "blinder_generate_image": Operation(
        "image_gen.generate",
        "Generate a reference image, concept sheet, or tileable texture with a host-configured "
        "HTTP endpoint or local CLI. Unconfigured, timed-out, and backend failures return "
        "ok false with a code and error. Pass load_image, material, or object to attach the "
        "written PNG or JPEG to the current scene.",
        {
            "prompt": {**_STRING, "description": "Image or texture prompt."},
            "negative_prompt": {**_STRING, "description": "Optional negative prompt forwarded to the backend."},
            "width": {"type": "integer", "minimum": 16, "maximum": 4096, "description": "Pixel width. Default 1024."},
            "height": {"type": "integer", "minimum": 16, "maximum": 4096, "description": "Pixel height. Default 1024."},
            "seed": {"type": "integer", "description": "Optional generation seed."},
            "tileable": {**_BOOL, "description": "Ask the backend for a tileable texture. Default false."},
            "reference_image": {**_STRING, "description": "Optional reference image path sent to the backend."},
            "output_path": {**_STRING, "description": "Optional PNG or JPEG path. A temporary file is used when omitted."},
            "url": {**_STRING, "description": "HTTP endpoint. Overrides BLINDER_IMAGE_GEN_URL. OpenAI-compatible /v1/images/generations or a local JSON endpoint."},
            "command": {**_STRING, "description": "Local CLI command. Overrides BLINDER_IMAGE_GEN_CMD."},
            "generator_timeout_s": {"type": "number", "exclusiveMinimum": 0, "description": "Seconds to wait for the generator. Overrides BLINDER_IMAGE_GEN_TIMEOUT. Default 120."},
            "load_image": {**_BOOL, "description": "Load the written image as a Blinder image datablock. Default false."},
            "image_name": {**_STRING, "description": "Optional image datablock name. Implies load_image."},
            "material": {**_STRING, "description": "Material to create or replace with the image as base color."},
            "object": {**_STRING, "description": "Mesh object that receives the material."},
        },
        ("prompt",),
    ),
    "blinder_providers": Operation(
        "providers.catalog", "List host-configured generators, supported tasks, output types and parameter schemas.",
        {}, (), read_only=True,
    ),
    "blinder_provider_doctor": Operation(
        "providers.doctor",
        "Diagnose discovered and registered providers. Reports adapter path, stub versus real, "
        "missing weights or paths, GPU lease state, and install_error. Does not download weights. "
        "Default smoke is stub or health only. smoke true still skips a full inference unless the "
        "backend is already installed, and this tool never fetches model files.",
        {
            "smoke": {**_BOOL, "description": "When true, allow a stub smoke check. Default false is health only."},
            "provider": {**_STRING, "description": "Optional provider or adapter name to inspect."},
            "gc": {**_BOOL, "description": "When true, remove incomplete or stale cache directories and leave unrelated files."},
        },
        (),
        read_only=False,
    ),
    "blinder_submit_job": Operation(
        "providers.submit", "Run an installed provider independently of the current scene. "
        "Returns a job ID for status and cancellation. Input files may be sent to an external model.",
        {"provider": _STRING, "task": _STRING, "parameters": {"type": "object"},
         "inputs": {"type": "array", "items": _STRING}},
        ("provider", "task"),
    ),
    "blinder_job_status": Operation(
        "providers.status",
        "Read a provider job's state and completed artifact paths relative to directory. "
        "Every status includes queued_ms, the milliseconds spent waiting before the provider started, "
        "and lease, which is \"gpu\" while that job holds the single GPU lease and null otherwise. "
        "Each completed artifact also includes absolute_path. "
        "A running job includes fraction from 0 to 1 when the provider writes progress. "
        "Direct3D-V3 also reports stage (starting, vecshape, enhance, sampling-512, "
        "sampling-1024, sampling-1536, or export) and, during sampling, step and steps. "
        "When that job's parameters set import_mesh, the first completed status imports "
        "the mesh into the current scene and returns imported_objects. "
        "A gnm_predict job imports the fitted head on the first completed status unless "
        "import_to_scene is false, and a later status returns the same imported_objects. "
        "An actionmesh_v2 job imports the animated mesh on the first completed status unless "
        "import_mesh is false, and a later status returns the same imported_objects. "
        "A unimate, kimodo, emage, or mocap_anything job retargets onto parameters.target when "
        "import_motion is true. A skintokens job binds parameters.mesh when import_rig is true. "
        "An audio2face job bakes curves onto parameters.target when import_curves is true. "
        "A pbr_maps job writes albedo, normal, roughness, metallic, and optional ao or height maps. "
        "Unless import_material is false, the first completed status builds a Principled BSDF "
        "material with sRGB base color and Non-Color data maps, assigns it when assign_to names "
        "a mesh, and returns material. A later status returns the same material.",
        {"job_id": _STRING}, ("job_id",), read_only=True,
    ),
    "blinder_cancel_job": Operation(
        "providers.cancel", "Request cancellation of a queued or running job. Poll status until terminal.",
        {"job_id": _STRING}, ("job_id",),
    ),
    "blinder_sweep": Operation(
        "sweep.run",
        _SWEEP_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "description": (
                    "Exactly one key: plan, start, status, resume, or rank. "
                    "plan and start carry the sweep spec. status, resume, and rank carry {sweep: directory}. "
                    "start accepts resume_from, the sweep directory of a previous start. "
                    "Unknown keys are INVALID_PARAM and list the valid keys."
                ),
            },
            "dry_run": {
                **_BOOL,
                "description": "When true, start validates and expands the grid and creates nothing.",
            },
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("action",),
    ),
}

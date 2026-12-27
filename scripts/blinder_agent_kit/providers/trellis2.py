#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""TRELLIS.2 provider adapter. Blinder Provider Protocol v1.

The host runs this executable in a fresh working directory that already
contains request.json. This script does not vendor weights and does not
download them. A real run shells out to ``BLINDER_TRELLIS2_PYTHON`` so
Blinder's Python does not need torch. That child loads
``Trellis2ImageTo3DPipeline`` from a TRELLIS.2 checkout, runs one image, and
exports a GLB.

Configuration comes from the environment or from ``--config path.json``.
Environment variables override the same fields in the config file. Request
parameters never carry paths to the install.

CI sets ``BLINDER_TRELLIS2_STUB``. Stub mode writes a small textured GLB
with opacity below 1 and does not import torch. ``--print-registry`` still
works in stub mode. A missing install without stub writes ``error.json``
and exits nonzero.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

DEFAULT_SEED = 42
DEFAULT_DEVICE = "cuda"
DEFAULT_MODEL = "microsoft/TRELLIS.2-4B"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
TASKS = ("generate_mesh",)
STUB_ALPHA = 0.45

_ENV_FROM_CONFIG = {
    "trellis2_dir": "BLINDER_TRELLIS2_DIR",
    "python": "BLINDER_TRELLIS2_PYTHON",
    "model": "BLINDER_TRELLIS2_MODEL",
    "device": "BLINDER_TRELLIS2_DEVICE",
    "stub": "BLINDER_TRELLIS2_STUB",
}

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "seed": {
            "type": "integer",
            "default": DEFAULT_SEED,
            "description": "Passed to Trellis2ImageTo3DPipeline.run. Default 42, the pipeline default.",
        },
        "import_mesh": {
            "type": "boolean",
            "default": True,
            "description": (
                "When true, the first completed blinder_job_status imports the GLB into the current scene. "
                "The provider process does not modify the scene."
            ),
        },
        "output_path": {
            "type": "string",
            "minLength": 1,
            "description": (
                "Absolute destination outside the provider cache. "
                "The GLB is copied to this file. Refuses to overwrite."
            ),
        },
    },
}


def fail(message: str, code: int = 1) -> None:
    text = " ".join(str(message).split()) or "TRELLIS.2 provider failed"
    try:
        Path("error.json").write_text(json.dumps({"error": text}) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(text, file=sys.stderr, flush=True)
    raise SystemExit(code)


def _env_value(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    text = raw.strip()
    return text or None


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def parse_cli(argv: list[str]) -> tuple[Path | None, bool]:
    config_path = None
    print_registry = False
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--print-registry":
            print_registry = True
            index += 1
            continue
        if item == "--config":
            index += 1
            if index >= len(argv) or not argv[index] or argv[index].startswith("--"):
                fail("--config requires a JSON file path")
            config_path = Path(argv[index])
            index += 1
            continue
        fail(f"Unknown argument {item!r}. Expected --config <path.json> or --print-registry.")
    return config_path, print_registry


def load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    if not path.is_file():
        fail(f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"Config file is not JSON: {path} ({exc})")
    if not isinstance(payload, dict):
        fail("Config file must be a JSON object")
    unknown = sorted(set(payload) - set(_ENV_FROM_CONFIG))
    if unknown:
        fail(
            "Unknown config keys "
            + ", ".join(unknown)
            + ". Expected "
            + ", ".join(sorted(_ENV_FROM_CONFIG))
            + "."
        )
    loaded: dict = {}
    for key in _ENV_FROM_CONFIG:
        if key not in payload or payload[key] is None:
            continue
        value = payload[key]
        if key == "stub":
            if isinstance(value, bool):
                loaded[key] = value
            elif isinstance(value, str) and value.strip():
                loaded[key] = _truthy(value)
            else:
                fail("Config key 'stub' must be a boolean")
            continue
        if not isinstance(value, str) or not value.strip():
            fail(f"Config key {key!r} must be a non-empty string")
        loaded[key] = value.strip()
    return loaded


def settings_from(config_path: Path | None) -> dict:
    """Environment variables override the same fields in ``--config``."""
    file_cfg = load_config(config_path)
    resolved: dict = {"stub": False}
    for key, env_name in _ENV_FROM_CONFIG.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = _truthy(env_value) if key == "stub" else env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    resolved.setdefault("device", DEFAULT_DEVICE)
    resolved.setdefault("model", DEFAULT_MODEL)
    return resolved


def _looks_like_checkout(root: Path) -> bool:
    if (root / "trellis2").is_dir():
        return True
    if (root / "trellis2" / "pipelines").is_dir():
        return True
    return (root / "example.py").is_file() and (root / "o-voxel").is_dir()


def install_error(settings: dict) -> str | None:
    if settings.get("stub"):
        return None
    problems: list[str] = []
    directory = settings.get("trellis2_dir")
    python = settings.get("python")
    if not directory:
        problems.append("BLINDER_TRELLIS2_DIR is not set")
    else:
        root = Path(directory)
        if not root.is_dir():
            problems.append(f"BLINDER_TRELLIS2_DIR is not a directory ({directory})")
        elif not _looks_like_checkout(root):
            problems.append(
                f"BLINDER_TRELLIS2_DIR is not a TRELLIS.2 checkout ({directory})"
            )
    if not python:
        problems.append("BLINDER_TRELLIS2_PYTHON is not set")
    else:
        executable = Path(python)
        if not executable.is_file():
            problems.append(f"BLINDER_TRELLIS2_PYTHON is not a file ({python})")
        elif not os.access(executable, os.X_OK):
            problems.append(f"BLINDER_TRELLIS2_PYTHON is not executable ({python})")
    if not problems:
        return None
    return (
        "TRELLIS.2 is not configured for Blinder. "
        + "; ".join(problems)
        + ". Set BLINDER_TRELLIS2_DIR to a clone of microsoft/TRELLIS.2, "
        "and set BLINDER_TRELLIS2_PYTHON to that environment's Python executable. "
        "Optional settings: BLINDER_TRELLIS2_MODEL, BLINDER_TRELLIS2_DEVICE, "
        "BLINDER_TRELLIS2_STUB, or --config <path.json> on the provider command. "
        "See TRELLIS2.md."
    )


def registry_document(config_path: Path | None) -> dict:
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path.resolve())])
    cache = _env_value("BLINDER_PROVIDER_CACHE") or str(
        Path(tempfile.gettempdir()) / "blinder-provider-cache"
    )
    settings = settings_from(config_path)
    hardware = "cpu" if settings.get("stub") else settings.get("device", DEFAULT_DEVICE)
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "trellis2": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 3600,
                "hardware": hardware,
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def _write_progress(fraction: float, stage: str) -> None:
    temporary = Path("progress.json.tmp")
    temporary.write_text(
        json.dumps({"fraction": round(float(fraction), 4), "stage": stage}),
        encoding="utf-8",
    )
    temporary.replace(Path("progress.json"))


def _read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("Provider request.json is missing. Blinder writes it before starting this command.")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not valid JSON ({exc})")
    if not isinstance(request, dict) or request.get("version") != 1:
        fail("Expected provider request version 1")
    if request.get("task") not in TASKS:
        fail(f"Unsupported task {request.get('task')!r}. Expected one of {list(TASKS)}.")
    parameters = request.get("parameters") or {}
    inputs = request.get("inputs") or []
    if not isinstance(parameters, dict):
        fail("parameters must be an object")
    if not isinstance(inputs, list):
        fail("inputs must be an array")
    return request


def _one_image(inputs: list) -> Path:
    images: list[Path] = []
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("Each input must be an object with a path")
        path = Path(item["path"])
        if not path.is_file():
            fail(f"Input is not a file: {item['path']}")
        ext = path.suffix.lower()
        if ext not in IMAGE_EXTS:
            fail(
                f"Unsupported input {path.name!r}. Expected one reference image "
                "(.png, .jpg, .jpeg, .webp)."
            )
        images.append(path)
    if not images:
        fail("generate_mesh needs one reference image (.png, .jpg, .jpeg, or .webp).")
    if len(images) > 1:
        fail(
            "TRELLIS.2 conditions on a single reference image per mesh. "
            "Pass one .png, .jpg, .jpeg, or .webp."
        )
    return images[0]


def _require_int(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        fail(f"{label} must be an integer")
    return value


def _resolve_parameters(parameters: dict) -> dict:
    unknown = sorted(set(parameters) - set(PARAMETER_SCHEMA["properties"]))
    if unknown:
        fail("Unknown parameters: " + ", ".join(unknown))
    if "seed" in parameters:
        seed = _require_int(parameters["seed"], "seed")
    else:
        seed = DEFAULT_SEED
    import_mesh = parameters.get("import_mesh", True)
    if not isinstance(import_mesh, bool):
        fail("import_mesh must be a boolean")
    output_path = parameters.get("output_path")
    if output_path is not None:
        if not isinstance(output_path, str) or not output_path.strip():
            fail("output_path must be an absolute path")
        output_path = str(Path(output_path))
        if not Path(output_path).is_absolute():
            fail("output_path must be an absolute path")
    return {"seed": seed, "import_mesh": import_mesh, "output_path": output_path}


def _png_rgba(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + pixels[row * width * 4 : (row + 1) * width * 4] for row in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def write_stub_glb(path: Path) -> None:
    """Write a small textured GLB with Principled PBR and opacity below 1."""
    positions = (
        (-0.5, 0.0, -0.5),
        (0.5, 0.0, -0.5),
        (0.5, 0.0, 0.5),
        (-0.5, 0.0, 0.5),
    )
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    indices = (0, 1, 2, 0, 2, 3)
    pos = b"".join(struct.pack("<3f", *vertex) for vertex in positions)
    uv = b"".join(struct.pack("<2f", *coord) for coord in uvs)
    idx = b"".join(struct.pack("<H", item) for item in indices)
    idx += b"\x00" * ((4 - len(idx) % 4) % 4)
    png = _png_rgba(
        2,
        2,
        bytes(
            [
                220, 48, 48, 115,
                48, 180, 72, 115,
                48, 72, 210, 115,
                230, 200, 40, 115,
            ]
        ),
    )
    blob = pos + uv + idx + png
    pos_len, uv_len, idx_len, png_len = len(pos), len(uv), len(idx), len(png)
    document = {
        "asset": {"version": "2.0", "generator": "blinder-trellis2-stub"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "Trellis2Stub"}],
        "meshes": [
            {
                "name": "Trellis2Stub",
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": "Trellis2StubPBR",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1.0, 1.0, 1.0, STUB_ALPHA],
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.45,
                },
                "alphaMode": "BLEND",
                "doubleSided": True,
            }
        ],
        "textures": [{"source": 0}],
        "images": [{"mimeType": "image/png", "bufferView": 3, "name": "Trellis2StubBaseColor"}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": pos_len, "target": 34962},
            {"buffer": 0, "byteOffset": pos_len, "byteLength": uv_len, "target": 34962},
            {"buffer": 0, "byteOffset": pos_len + uv_len, "byteLength": idx_len, "target": 34963},
            {"buffer": 0, "byteOffset": pos_len + uv_len + idx_len, "byteLength": png_len},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [-0.5, 0.0, -0.5],
                "max": [0.5, 0.0, 0.5],
            },
            {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
    }
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    padding = b"\x00" * ((4 - len(blob) % 4) % 4)
    json_chunk = struct.pack("<I", len(payload)) + b"JSON" + payload
    bin_chunk = struct.pack("<I", len(blob) + len(padding)) + b"BIN\x00" + blob + padding
    header = b"glTF" + struct.pack("<II", 2, 12 + len(json_chunk) + len(bin_chunk))
    path.write_bytes(header + json_chunk + bin_chunk)


# Runs inside BLINDER_TRELLIS2_PYTHON. Blinder's own Python never imports torch.
_GENERATE_LAUNCHER = r"""
import os
import sys
from pathlib import Path

checkout = Path(sys.argv[1])
image_path = Path(sys.argv[2])
output_path = Path(sys.argv[3])
seed = int(sys.argv[4])
model = sys.argv[5]
device = sys.argv[6]

sys.path.insert(0, str(checkout))
os.chdir(checkout)

from PIL import Image
from trellis2.pipelines import Trellis2ImageTo3DPipeline

local_model = checkout / model
if (checkout / "pipeline.json").is_file():
    model_id = str(checkout)
elif local_model.is_dir() and (local_model / "pipeline.json").is_file():
    model_id = str(local_model)
elif Path(model).is_dir() and (Path(model) / "pipeline.json").is_file():
    model_id = str(Path(model))
else:
    model_id = model

pipeline = Trellis2ImageTo3DPipeline.from_pretrained(model_id)
if device == "cuda" and hasattr(pipeline, "cuda"):
    pipeline.cuda()
elif hasattr(pipeline, "to"):
    pipeline.to(device)

image = Image.open(image_path)
outputs = pipeline.run(image, seed=seed)
mesh = outputs[0] if isinstance(outputs, (list, tuple)) else outputs
if hasattr(mesh, "simplify"):
    mesh.simplify(16777216)

exported = False
export = getattr(mesh, "export", None)
if callable(export):
    try:
        export(str(output_path))
        exported = output_path.is_file()
    except Exception:
        exported = False

if not exported:
    import o_voxel

    def _cpu(value):
        detach = getattr(value, "detach", None)
        if callable(detach):
            value = detach()
        cpu = getattr(value, "cpu", None)
        if callable(cpu):
            value = cpu()
        numpy = getattr(value, "numpy", None)
        if callable(numpy):
            return numpy()
        return value

    glb = o_voxel.postprocess.to_glb(
        vertices=_cpu(mesh.vertices),
        faces=_cpu(mesh.faces),
        attr_volume=_cpu(mesh.attrs),
        coords=_cpu(mesh.coords),
        attr_layout=mesh.layout,
        voxel_size=mesh.voxel_size,
        aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
        decimation_target=1000000,
        texture_size=4096,
        remesh=True,
        remesh_band=1,
        remesh_project=0,
        verbose=True,
    )
    glb.export(str(output_path))

if not output_path.is_file():
    raise SystemExit("TRELLIS.2 did not write " + str(output_path))
print(str(output_path), flush=True)
"""


def _run_real(settings: dict, image: Path, output: Path, seed: int) -> None:
    python = Path(settings["python"])
    checkout = Path(settings["trellis2_dir"])
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(checkout) + (os.pathsep + existing if existing else "")
    command = [
        str(python),
        "-c",
        _GENERATE_LAUNCHER,
        str(checkout),
        str(image),
        str(output),
        str(seed),
        str(settings.get("model") or DEFAULT_MODEL),
        str(settings.get("device") or DEFAULT_DEVICE),
    ]
    _write_progress(0.1, "generate")
    completed = subprocess.run(
        command,
        cwd=os.getcwd(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        tail = " ".join((completed.stdout + "\n" + completed.stderr).split())
        if len(tail) > 2000:
            tail = tail[-2000:]
        detail = f"TRELLIS.2 Python exited with status {completed.returncode}"
        if tail:
            detail = f"{detail}: {tail}"
        fail(detail)
    if not output.is_file():
        fail(f"TRELLIS.2 did not write {output.name}")
    _write_progress(0.96, "export")


def _publish_output(resolved: dict, artifact: Path, work: Path) -> list[str]:
    """Copy to output_path when asked. Do not record the job cwd.

    The host renames the job directory into the provider cache after the
    adapter exits. Status then attaches absolute_path from the artifact's
    relative path. An absolute path written here would point at the deleted
    temporary directory.
    """
    destination = resolved.get("output_path")
    if destination is None:
        return []
    dest = Path(destination)
    try:
        dest.resolve().relative_to(work.resolve())
    except ValueError:
        outside = True
    else:
        outside = False
    if not outside:
        fail("output_path must be outside the provider job directory")
    if dest.exists() or dest.is_symlink():
        fail(f"output_path already exists: {dest}")
    if dest.suffix.lower() != ".glb":
        fail("output_path must end with .glb")
    if not dest.parent.is_dir():
        fail("output_path parent directory does not exist")
    dest.write_bytes(artifact.read_bytes())
    return [str(dest.resolve())]


def run_job(settings: dict) -> None:
    request = _read_request()
    resolved = _resolve_parameters(request["parameters"] or {})
    image = _one_image(request.get("inputs") or [])
    work = Path.cwd()
    output = work / "output.glb"
    _write_progress(0.02, "starting")
    if settings.get("stub"):
        write_stub_glb(output)
        _write_progress(0.96, "export")
    else:
        _run_real(settings, image, output, resolved["seed"])
    artifacts = [{"type": "mesh", "path": output.name}]
    output_paths = _publish_output(resolved, output, work)
    metadata = {
        "adapter": "trellis2",
        "seed": resolved["seed"],
        "import_mesh": resolved["import_mesh"],
        "stub": bool(settings.get("stub")),
    }
    if output_paths:
        metadata["output_paths"] = output_paths
    result = {
        "version": 1,
        "artifacts": artifacts,
        "metadata": metadata,
    }
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    _write_progress(1.0, "done")


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    configured = settings_from(config_path)
    problem = install_error(configured)
    if problem:
        fail(problem)
    run_job(configured)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")

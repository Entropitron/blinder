#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""SkinTokens / UniRig auto-rig provider. Blinder Provider Protocol v1.

The host runs this executable in a fresh working directory that already
contains request.json. SkinTokens, UniRig, PyTorch, and their weights stay
outside Blinder. Paths come from ``--config`` or the environment, never from
the request. Stub mode writes ``rig.json`` from Blinder's built-in templates
and does not import a model. CI uses stub mode.

A missing backend without stub writes error.json and exits nonzero. This
adapter never downloads VAST-AI/SkinTokens or UniRig.
"""

from __future__ import annotations

import base64
import json
import math
import os
import shlex
import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

TASKS = ("autorig", "rig")
OUTPUTS = ("rig",)
MESH_EXTS = {".glb", ".gltf", ".obj", ".ply", ".usd", ".usda", ".usdc", ".usdz"}
BACKENDS = ("skintokens", "unirig")
TEMPLATE_HINTS = ("auto", "biped", "quadruped", "bird", "custom")
QUAD_TOKENS = ("dog", "cat", "horse", "wolf", "quad")
DEFAULT_CONFIG = Path("/etc/blinder/skintokens.json")
HTTP_TIMEOUT_S = 3600
MIN_INFLUENCES = 1
MAX_INFLUENCES = 8
DEFAULT_INFLUENCES = 4

PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "backend": {
            "type": "string",
            "enum": list(BACKENDS),
            "default": "skintokens",
            "description": "External rigger. skintokens runs demo.py. unirig runs the skeleton, skin, and merge scripts.",
        },
        "name": {
            "type": "string",
            "minLength": 1,
            "description": "Optional armature or object name recorded for a later import.",
        },
        "template_hint": {
            "type": "string",
            "enum": list(TEMPLATE_HINTS),
            "default": "auto",
            "description": "Stub skeleton family. auto uses the mesh filename. A real backend may ignore this hint.",
        },
        "max_influences": {
            "type": "integer",
            "minimum": MIN_INFLUENCES,
            "maximum": MAX_INFLUENCES,
            "default": DEFAULT_INFLUENCES,
            "description": "Maximum bones per vertex when the importer writes predicted weights.",
        },
        "import_rig": {
            "type": "boolean",
            "default": True,
            "description": "When true, a later coordinator step imports the prediction on the first completed job status.",
        },
        "mesh": {
            "type": "string",
            "description": "Optional mesh object name. The mesh file usually comes from inputs.",
        },
    },
}

_CONFIG_KEYS = {
    "url": "BLINDER_SKINTOKENS_URL",
    "command": "BLINDER_SKINTOKENS_CMD",
    "directory": "BLINDER_SKINTOKENS_DIR",
    "python": "BLINDER_SKINTOKENS_PYTHON",
    "stub": "BLINDER_SKINTOKENS_STUB",
}


def fail(message: str) -> None:
    text = " ".join(str(message).split()) or "SkinTokens provider failed"
    try:
        Path("error.json").write_text(json.dumps({"error": text}) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(text, file=sys.stderr, flush=True)
    raise SystemExit(2)


def progress(fraction: float, stage: str) -> None:
    Path("progress.json").write_text(
        json.dumps({"fraction": float(fraction), "stage": stage}),
        encoding="utf-8",
    )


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
            if index + 1 >= len(argv) or not argv[index + 1] or argv[index + 1].startswith("--"):
                fail("--config requires a JSON file path")
            config_path = Path(argv[index + 1])
            index += 2
            continue
        fail(f"Unknown argument {item!r}. Expected --config <path.json> or --print-registry.")
    return config_path, print_registry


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
    unknown = sorted(set(payload) - set(_CONFIG_KEYS))
    if unknown:
        fail(
            "Unknown config keys "
            + ", ".join(unknown)
            + ". Expected "
            + ", ".join(sorted(_CONFIG_KEYS))
            + "."
        )
    loaded: dict = {}
    for key in _CONFIG_KEYS:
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


def settings_from(config_path: Path | None, *, backend: str = "skintokens") -> dict:
    """Environment variables override the same fields in ``--config``."""
    if config_path is None:
        env_config = _env_value("BLINDER_SKINTOKENS_CONFIG")
        if env_config:
            config_path = Path(env_config)
        elif DEFAULT_CONFIG.is_file():
            config_path = DEFAULT_CONFIG
    file_cfg = load_config(config_path)
    resolved: dict = {"stub": False}
    for key, env_name in _CONFIG_KEYS.items():
        env_value = _env_value(env_name)
        if env_value is not None:
            resolved[key] = _truthy(env_value) if key == "stub" else env_value
        elif key in file_cfg:
            resolved[key] = file_cfg[key]
    if backend == "unirig":
        if "directory" not in resolved:
            alias = _env_value("BLINDER_UNIRIG_DIR")
            if alias:
                resolved["directory"] = alias
        if "python" not in resolved:
            alias = _env_value("BLINDER_UNIRIG_PYTHON")
            if alias:
                resolved["python"] = alias
    return resolved


def _missing_backend_message(detail: str) -> str:
    return (
        "SkinTokens is not configured for Blinder. "
        + detail
        + " Set BLINDER_SKINTOKENS_URL to an HTTP endpoint, or set "
        "BLINDER_SKINTOKENS_CMD, BLINDER_SKINTOKENS_DIR, or BLINDER_SKINTOKENS_PYTHON "
        "to a user-installed SkinTokens or UniRig tree. UniRig may also use "
        "BLINDER_UNIRIG_DIR and BLINDER_UNIRIG_PYTHON. Set BLINDER_SKINTOKENS_STUB "
        "for CI. Blinder does not download VAST-AI/SkinTokens or UniRig. See SKINTOKENS.md."
    )


def _command_argv(settings: dict) -> list[str] | None:
    raw = settings.get("command")
    if not raw:
        return None
    try:
        parts = shlex.split(str(raw))
    except ValueError as exc:
        fail(f"BLINDER_SKINTOKENS_CMD is not a valid command ({exc})")
    if not parts:
        fail("BLINDER_SKINTOKENS_CMD is empty")
    return parts


def install_error(settings: dict, backend: str) -> str | None:
    if settings.get("stub"):
        return None
    url = settings.get("url")
    if url:
        if not (str(url).startswith("http://") or str(url).startswith("https://")):
            return (
                "BLINDER_SKINTOKENS_URL must be an http or https URL. "
                f"Got {url!r}. See SKINTOKENS.md."
            )
        return None
    command = _command_argv(settings)
    directory = settings.get("directory")
    if command is None and not directory:
        return _missing_backend_message("No HTTP URL and no CLI path are set.")
    if command is not None:
        executable = Path(command[0])
        if executable.is_absolute() or len(executable.parts) > 1:
            if not executable.is_file():
                return _missing_backend_message(
                    f"BLINDER_SKINTOKENS_CMD does not exist ({command[0]})."
                )
        elif shutil.which(command[0]) is None:
            return _missing_backend_message(
                f"BLINDER_SKINTOKENS_CMD is not on PATH ({command[0]})."
            )
        return None
    root = Path(str(directory))
    if not root.is_dir():
        label = "BLINDER_UNIRIG_DIR" if backend == "unirig" else "BLINDER_SKINTOKENS_DIR"
        return _missing_backend_message(f"{label} is not a directory ({directory}).")
    if backend == "unirig":
        script = root / "launch" / "inference" / "generate_skeleton.sh"
        if not script.is_file():
            return _missing_backend_message(
                f"UniRig directory has no launch/inference/generate_skeleton.sh ({directory})."
            )
    else:
        script = root / "demo.py"
        if not script.is_file():
            return _missing_backend_message(
                f"BLINDER_SKINTOKENS_DIR has no demo.py ({directory})."
            )
    python = settings.get("python")
    if python:
        executable = Path(str(python))
        if not executable.is_file() and shutil.which(str(python)) is None:
            label = "BLINDER_UNIRIG_PYTHON" if backend == "unirig" else "BLINDER_SKINTOKENS_PYTHON"
            return _missing_backend_message(f"{label} is not a file ({python}).")
    return None


def registry_document(config_path: Path | None = None) -> dict:
    cache = os.environ.get("BLINDER_PROVIDER_CACHE", "/var/tmp/blinder-provider-cache")
    command = [sys.executable, str(Path(__file__).resolve())]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    stub = bool(settings_from(config_path).get("stub"))
    return {
        "version": 1,
        "cache_dir": cache,
        "providers": {
            "skintokens": {
                "command": command,
                "version": "1.0.0",
                "tasks": list(TASKS),
                "outputs": list(OUTPUTS),
                "deterministic": False,
                "timeout_s": 3600,
                "hardware": "cpu" if stub else "cuda",
                "parameters": PARAMETER_SCHEMA,
            }
        },
    }


def read_request() -> dict:
    path = Path("request.json")
    if not path.is_file():
        fail("request.json is missing")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"request.json is not JSON ({exc})")
    if not isinstance(request, dict) or request.get("version") != 1:
        fail("Expected provider request version 1")
    task = request.get("task")
    if task not in TASKS:
        fail(f"Unknown task {task!r}")
    parameters = request.get("parameters") or {}
    if not isinstance(parameters, dict):
        fail("parameters must be an object")
    unknown = sorted(set(parameters) - set(PARAMETER_SCHEMA["properties"]))
    if unknown:
        fail("Unknown parameters: " + ", ".join(unknown))
    inputs = request.get("inputs") or []
    if not isinstance(inputs, list):
        fail("inputs must be an array")
    paths = []
    for item in inputs:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            fail("Each input must be an object with a path")
        source = Path(item["path"])
        if not source.is_file():
            fail(f"Input is not a file: {source}")
        paths.append(source)
    request["_paths"] = paths
    request["_parameters"] = parameters
    return request


def _resolved_parameters(parameters: dict) -> dict:
    backend = parameters.get("backend", "skintokens")
    if backend not in BACKENDS:
        fail("backend must be skintokens or unirig")
    hint = parameters.get("template_hint", "auto")
    if hint not in TEMPLATE_HINTS:
        fail("template_hint must be auto, biped, quadruped, bird, or custom")
    name = parameters.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        fail("name must be a non-empty string")
    mesh = parameters.get("mesh")
    if mesh is not None and (not isinstance(mesh, str) or not mesh.strip()):
        fail("mesh must be a non-empty string")
    limit = parameters.get("max_influences", DEFAULT_INFLUENCES)
    if isinstance(limit, bool) or not isinstance(limit, int) or not MIN_INFLUENCES <= limit <= MAX_INFLUENCES:
        fail(f"max_influences must be an integer from {MIN_INFLUENCES} to {MAX_INFLUENCES}")
    import_rig = parameters.get("import_rig", True)
    if not isinstance(import_rig, bool):
        fail("import_rig must be a boolean")
    return {
        "backend": backend,
        "name": name.strip() if isinstance(name, str) else None,
        "template_hint": hint,
        "max_influences": limit,
        "import_rig": import_rig,
        "mesh": mesh.strip() if isinstance(mesh, str) else None,
    }


def _mesh_input(paths: list[Path], mesh_param: str | None) -> Path:
    meshes = [path for path in paths if path.suffix.lower() in MESH_EXTS]
    unknown = [path for path in paths if path.suffix.lower() not in MESH_EXTS]
    if unknown:
        fail(
            "Unsupported input "
            + ", ".join(path.name for path in unknown)
            + ". Pass one mesh (.glb, .gltf, .obj, .ply, or .usd*)."
        )
    if len(meshes) > 1:
        fail("Pass one mesh.")
    if meshes:
        return meshes[0]
    if mesh_param:
        candidate = Path(mesh_param)
        if candidate.is_file() and candidate.suffix.lower() in MESH_EXTS:
            return candidate
    fail("autorig needs one mesh input (.glb, .gltf, .obj, .ply, or .usd*).")
    raise AssertionError("unreachable")


def _template_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "modules" / "blinder" / "autorig" / "data"


def _load_template(name: str) -> dict:
    path = _template_dir() / f"{name}.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"Built-in template {name} could not be read ({exc})")
    if not isinstance(document, dict) or not isinstance(document.get("joints"), list):
        fail(f"Built-in template {name} is missing joints")
    return document


def _choose_template(hint: str, mesh: Path, name: str | None) -> str:
    blob = " ".join(part for part in (mesh.stem, mesh.name, name or "") if part).lower()
    named_quad = any(token in blob for token in QUAD_TOKENS)
    if hint == "quadruped" or (hint == "auto" and named_quad):
        return "quadruped"
    if hint == "bird":
        return "bird"
    if hint == "custom":
        return "custom"
    return "biped"


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _bbox_from_points(points: list[tuple[float, float, float]]) -> tuple[list[float], list[float]] | None:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    lo = [min(xs), min(ys), min(zs)]
    hi = [max(xs), max(ys), max(zs)]
    if any(hi[i] - lo[i] < 1e-8 for i in range(3)):
        for i in range(3):
            if hi[i] - lo[i] < 1e-8:
                hi[i] = lo[i] + 1.0
    return lo, hi


def _obj_points(path: Path) -> list[tuple[float, float, float]]:
    points = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw.startswith("v "):
            continue
        parts = raw.split()
        if len(parts) < 4:
            continue
        try:
            points.append((float(parts[1]), float(parts[2]), float(parts[3])))
        except ValueError:
            continue
    return points


def _ply_points(path: Path) -> list[tuple[float, float, float]]:
    blob = path.read_bytes()
    header_at = blob.find(b"end_header")
    if header_at < 0:
        return []
    header = blob[:header_at].decode("ascii", errors="replace")
    fmt = "ascii"
    count = 0
    props: list[str] = []
    in_vertex = False
    for line in header.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "format" and len(parts) >= 2:
            fmt = parts[1]
        elif parts[0] == "element" and len(parts) >= 3:
            in_vertex = parts[1] == "vertex"
            if in_vertex:
                count = int(parts[2])
                props = []
        elif parts[0] == "property" and in_vertex and len(parts) >= 3:
            props.append(parts[-1])
    if count <= 0 or "x" not in props or "y" not in props or "z" not in props:
        return []
    ix, iy, iz = props.index("x"), props.index("y"), props.index("z")
    if fmt != "ascii":
        return []
    body = blob[header_at + len(b"end_header") :].decode("ascii", errors="replace")
    points = []
    for raw in body.splitlines():
        parts = raw.split()
        if len(parts) <= max(ix, iy, iz):
            continue
        try:
            points.append((float(parts[ix]), float(parts[iy]), float(parts[iz])))
        except ValueError:
            continue
        if len(points) >= count:
            break
    return points


def _usd_points(path: Path) -> list[tuple[float, float, float]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    marker = "points"
    at = text.find(marker)
    if at < 0:
        return []
    start = text.find("[", at)
    end = text.find("]", start)
    if start < 0 or end < 0:
        return []
    chunk = text[start + 1 : end]
    points = []
    token = ""
    nums: list[float] = []
    for char in chunk + ",":
        if char in "0123456789+-.eE":
            token += char
            continue
        if token:
            try:
                nums.append(float(token))
            except ValueError:
                nums = []
            token = ""
        if len(nums) == 3:
            points.append((nums[0], nums[1], nums[2]))
            nums = []
        elif char == ")" and nums:
            nums = []
    return points


def _gltf_document(path: Path) -> tuple[dict, bytes]:
    suffix = path.suffix.lower()
    if suffix == ".gltf":
        document = json.loads(path.read_text(encoding="utf-8"))
        blob = b""
        buffers = document.get("buffers") if isinstance(document, dict) else None
        if isinstance(buffers, list) and buffers and isinstance(buffers[0], dict):
            uri = buffers[0].get("uri")
            if isinstance(uri, str) and uri.startswith("data:"):
                encoded = uri.split(",", 1)[-1]
                blob = base64.b64decode(encoded)
            elif isinstance(uri, str) and not uri.startswith("data:"):
                sibling = path.parent / uri
                if sibling.is_file():
                    blob = sibling.read_bytes()
        return document, blob
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("not a GLB")
    length = struct.unpack_from("<I", data, 12)[0]
    if data[16:20] != b"JSON" or 20 + length > len(data):
        raise ValueError("GLB JSON chunk is missing")
    document = json.loads(data[20 : 20 + length])
    blob = b""
    offset = 20 + length
    if offset + 8 <= len(data):
        bin_len = struct.unpack_from("<I", data, offset)[0]
        if data[offset + 4 : offset + 8] == b"BIN\x00" and offset + 8 + bin_len <= len(data):
            blob = data[offset + 8 : offset + 8 + bin_len]
    return document, blob


def _gltf_points(path: Path) -> list[tuple[float, float, float]]:
    document, blob = _gltf_document(path)
    if not isinstance(document, dict):
        return []
    accessors = document.get("accessors") if isinstance(document.get("accessors"), list) else []
    views = document.get("bufferViews") if isinstance(document.get("bufferViews"), list) else []
    meshes = document.get("meshes") if isinstance(document.get("meshes"), list) else []
    points: list[tuple[float, float, float]] = []
    mins: list[float] | None = None
    maxs: list[float] | None = None
    for mesh in meshes:
        if not isinstance(mesh, dict):
            continue
        primitives = mesh.get("primitives")
        if not isinstance(primitives, list):
            continue
        for prim in primitives:
            if not isinstance(prim, dict):
                continue
            attributes = prim.get("attributes")
            pos_index = attributes.get("POSITION") if isinstance(attributes, dict) else None
            if not isinstance(pos_index, int) or pos_index < 0 or pos_index >= len(accessors):
                continue
            accessor = accessors[pos_index]
            if not isinstance(accessor, dict):
                continue
            raw_min = accessor.get("min")
            raw_max = accessor.get("max")
            if (
                isinstance(raw_min, list)
                and isinstance(raw_max, list)
                and len(raw_min) >= 3
                and len(raw_max) >= 3
                and all(_finite(v) for v in raw_min[:3] + raw_max[:3])
            ):
                lo = [float(v) for v in raw_min[:3]]
                hi = [float(v) for v in raw_max[:3]]
                mins = lo if mins is None else [min(mins[i], lo[i]) for i in range(3)]
                maxs = hi if maxs is None else [max(maxs[i], hi[i]) for i in range(3)]
            view_index = accessor.get("bufferView")
            if not isinstance(view_index, int) or view_index < 0 or view_index >= len(views) or not blob:
                continue
            view = views[view_index]
            if not isinstance(view, dict):
                continue
            start = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
            count = int(accessor.get("count") or 0)
            stride = int(view.get("byteStride") or 12)
            if accessor.get("componentType") != 5126 or accessor.get("type") != "VEC3":
                continue
            for index in range(count):
                at = start + index * stride
                if at + 12 > len(blob):
                    break
                points.append(struct.unpack_from("<3f", blob, at))
    if points:
        return points
    if mins is not None and maxs is not None:
        return [
            (mins[0], mins[1], mins[2]),
            (maxs[0], mins[1], mins[2]),
            (mins[0], maxs[1], mins[2]),
            (mins[0], mins[1], maxs[2]),
            (maxs[0], maxs[1], maxs[2]),
        ]
    return []


def mesh_bbox(path: Path) -> tuple[list[float], list[float]]:
    """Read the input mesh only enough to know a bounding box. Unit box on failure."""
    if not path.is_file():
        fail(f"Input is not a file: {path}")
    suffix = path.suffix.lower()
    points: list[tuple[float, float, float]] = []
    try:
        if suffix == ".obj":
            points = _obj_points(path)
        elif suffix == ".ply":
            points = _ply_points(path)
        elif suffix in {".glb", ".gltf"}:
            points = _gltf_points(path)
        elif suffix in {".usd", ".usda", ".usdc", ".usdz"}:
            if suffix in {".usd", ".usda"}:
                points = _usd_points(path)
    except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError, struct.error):
        points = []
    box = _bbox_from_points(points)
    if box is None:
        return [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    return box


def _proportion(args: dict, lo: list[float], hi: list[float]) -> list[float]:
    size = [hi[i] - lo[i] for i in range(3)]
    return [
        lo[0] + float(args.get("x", 0.5)) * size[0],
        lo[1] + float(args.get("y", 0.5)) * size[1],
        lo[2] + float(args.get("z", 0.5)) * size[2],
    ]


def _stub_joints(template: dict, lo: list[float], hi: list[float]) -> list[dict]:
    heads: dict[str, list[float]] = {}
    parents: dict[str, str | None] = {}
    children: dict[str, list[str]] = {}
    order: list[str] = []
    for joint in template["joints"]:
        if not isinstance(joint, dict) or not isinstance(joint.get("name"), str):
            continue
        name = joint["name"]
        rest = joint.get("rest") if isinstance(joint.get("rest"), dict) else {}
        args = rest.get("args") if isinstance(rest.get("args"), dict) else {}
        heads[name] = _proportion(args, lo, hi)
        parent = joint.get("parent")
        parents[name] = parent if isinstance(parent, str) else None
        if isinstance(parent, str):
            children.setdefault(parent, []).append(name)
        order.append(name)
    successor: dict[str, str] = {}
    for chain in template.get("chains") or []:
        if not isinstance(chain, dict):
            continue
        names = chain.get("joints") or []
        if not isinstance(names, list):
            continue
        for left, right in zip(names, names[1:]):
            if isinstance(left, str) and isinstance(right, str):
                successor.setdefault(left, right)
    size = [max(hi[i] - lo[i], 1e-6) for i in range(3)]
    minimum = max(1e-3, 0.02 * max(size))
    joints = []
    for name in order:
        head = heads[name]
        if name in successor and successor[name] in heads:
            tail = list(heads[successor[name]])
        elif children.get(name):
            tail = list(heads[children[name][0]])
        else:
            parent = parents[name]
            if parent and parent in heads:
                direction = [head[i] - heads[parent][i] for i in range(3)]
                length = math.sqrt(sum(v * v for v in direction))
                if length < 1e-8:
                    direction = [0.0, 0.0, 1.0]
                    length = 1.0
                tail = [head[i] + direction[i] / length * minimum for i in range(3)]
            else:
                tail = [head[0], head[1], head[2] + minimum]
        if math.sqrt(sum((tail[i] - head[i]) ** 2 for i in range(3))) < 1e-4:
            tail = [head[0], head[1], head[2] + minimum]
        joints.append({
            "name": name,
            "parent": parents[name],
            "head": [float(v) for v in head],
            "tail": [float(v) for v in tail],
        })
    return joints


def _write_rig(document: dict, work: Path) -> Path:
    path = work / "rig.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def run_stub(mesh: Path, params: dict, work: Path) -> dict:
    progress(0.1, "stub")
    lo, hi = mesh_bbox(mesh)
    family = _choose_template(params["template_hint"], mesh, params.get("name"))
    template = _load_template(family)
    document = {
        "version": 1,
        "up": "z",
        "template_hint": family,
        "joints": _stub_joints(template, lo, hi),
    }
    _write_rig(document, work)
    progress(0.9, "write")
    return document


def _y_up_to_z_up(point: list[float]) -> list[float]:
    return [float(point[0]), float(-point[2]), float(point[1])]


def _node_local_matrix(node: dict) -> list[float]:
    raw = node.get("matrix")
    if isinstance(raw, list) and len(raw) == 16 and all(_finite(v) for v in raw):
        return [float(v) for v in raw]
    tx = ty = tz = 0.0
    translation = node.get("translation")
    if isinstance(translation, list) and len(translation) >= 3:
        tx, ty, tz = float(translation[0]), float(translation[1]), float(translation[2])
    qx = qy = qz = 0.0
    qw = 1.0
    rotation = node.get("rotation")
    if isinstance(rotation, list) and len(rotation) >= 4:
        qx, qy, qz, qw = (float(rotation[0]), float(rotation[1]), float(rotation[2]), float(rotation[3]))
    sx = sy = sz = 1.0
    scale = node.get("scale")
    if isinstance(scale, list) and len(scale) >= 3:
        sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    r00 = 1.0 - 2.0 * (yy + zz)
    r01 = 2.0 * (xy - wz)
    r02 = 2.0 * (xz + wy)
    r10 = 2.0 * (xy + wz)
    r11 = 1.0 - 2.0 * (xx + zz)
    r12 = 2.0 * (yz - wx)
    r20 = 2.0 * (xz - wy)
    r21 = 2.0 * (yz + wx)
    r22 = 1.0 - 2.0 * (xx + yy)
    return [
        r00 * sx, r10 * sx, r20 * sx, 0.0,
        r01 * sy, r11 * sy, r21 * sy, 0.0,
        r02 * sz, r12 * sz, r22 * sz, 0.0,
        tx, ty, tz, 1.0,
    ]


def _matmul(a: list[float], b: list[float]) -> list[float]:
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = (
                a[0 * 4 + row] * b[col * 4 + 0]
                + a[1 * 4 + row] * b[col * 4 + 1]
                + a[2 * 4 + row] * b[col * 4 + 2]
                + a[3 * 4 + row] * b[col * 4 + 3]
            )
    return out


def _invert_rigid(m: list[float]) -> list[float] | None:
    r00, r10, r20 = m[0], m[1], m[2]
    r01, r11, r21 = m[4], m[5], m[6]
    r02, r12, r22 = m[8], m[9], m[10]
    tx, ty, tz = m[12], m[13], m[14]
    det = (
        r00 * (r11 * r22 - r12 * r21)
        - r01 * (r10 * r22 - r12 * r20)
        + r02 * (r10 * r21 - r11 * r20)
    )
    if abs(det) < 1e-12:
        return None
    inv_det = 1.0 / det
    i00 = (r11 * r22 - r12 * r21) * inv_det
    i01 = (r02 * r21 - r01 * r22) * inv_det
    i02 = (r01 * r12 - r02 * r11) * inv_det
    i10 = (r12 * r20 - r10 * r22) * inv_det
    i11 = (r00 * r22 - r02 * r20) * inv_det
    i12 = (r02 * r10 - r00 * r12) * inv_det
    i20 = (r10 * r21 - r11 * r20) * inv_det
    i21 = (r01 * r20 - r00 * r21) * inv_det
    i22 = (r00 * r11 - r01 * r10) * inv_det
    itx = -(i00 * tx + i01 * ty + i02 * tz)
    ity = -(i10 * tx + i11 * ty + i12 * tz)
    itz = -(i20 * tx + i21 * ty + i22 * tz)
    return [
        i00, i10, i20, 0.0,
        i01, i11, i21, 0.0,
        i02, i12, i22, 0.0,
        itx, ity, itz, 1.0,
    ]


def _read_accessor(document: dict, blob: bytes, index: int) -> list:
    accessors = document.get("accessors") or []
    views = document.get("bufferViews") or []
    if not isinstance(index, int) or index < 0 or index >= len(accessors):
        raise ValueError("accessor index is out of range")
    accessor = accessors[index]
    view_index = accessor.get("bufferView")
    if not isinstance(view_index, int) or view_index < 0 or view_index >= len(views):
        raise ValueError("accessor has no bufferView")
    view = views[view_index]
    component = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
    kind = accessor.get("componentType")
    shape = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}.get(accessor.get("type"))
    if kind not in component or shape is None:
        raise ValueError("unsupported accessor")
    fmt, width = component[kind]
    count = int(accessor.get("count") or 0)
    start = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
    stride = int(view.get("byteStride") or (width * shape))
    values = []
    for item in range(count):
        at = start + item * stride
        row = []
        for slot in range(shape):
            offset = at + slot * width
            if offset + width > len(blob):
                raise ValueError("accessor overruns the buffer")
            row.append(struct.unpack_from("<" + fmt, blob, offset)[0])
        values.append(row[0] if shape == 1 else row)
    return values


def prediction_from_glb(path: Path, template_hint: str) -> dict | None:
    """Build a Z-up rig.json document from a skinned glTF. None if the file has no skin."""
    try:
        document, blob = _gltf_document(path)
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError, struct.error):
        return None
    if not isinstance(document, dict):
        return None
    nodes = document.get("nodes") if isinstance(document.get("nodes"), list) else []
    skins = document.get("skins") if isinstance(document.get("skins"), list) else []
    if not nodes or not skins or not isinstance(skins[0], dict):
        return None
    skin = skins[0]
    joint_ids = skin.get("joints")
    if not isinstance(joint_ids, list) or not joint_ids:
        return None
    parent_of = {index: None for index in range(len(nodes))}
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        for child in node.get("children") or []:
            if isinstance(child, int) and 0 <= child < len(nodes):
                parent_of[child] = index
    world = [None] * len(nodes)

    def world_matrix(index: int) -> list[float]:
        cached = world[index]
        if cached is not None:
            return cached
        node = nodes[index] if isinstance(nodes[index], dict) else {}
        local = _node_local_matrix(node)
        parent = parent_of[index]
        matrix = local if parent is None else _matmul(world_matrix(parent), local)
        world[index] = matrix
        return matrix

    ibm_heads: dict[int, list[float]] = {}
    ibm_index = skin.get("inverseBindMatrices")
    if isinstance(ibm_index, int) and blob:
        try:
            matrices = _read_accessor(document, blob, ibm_index)
        except (ValueError, struct.error, TypeError):
            matrices = []
        for slot, node_index in enumerate(joint_ids):
            if slot >= len(matrices) or not isinstance(node_index, int):
                continue
            raw = matrices[slot]
            if not isinstance(raw, list) or len(raw) != 16:
                continue
            inverse = _invert_rigid([float(v) for v in raw])
            if inverse is None:
                continue
            ibm_heads[node_index] = [inverse[12], inverse[13], inverse[14]]

    names: dict[int, str] = {}
    used: set[str] = set()
    for slot, node_index in enumerate(joint_ids):
        if not isinstance(node_index, int) or node_index < 0 or node_index >= len(nodes):
            return None
        node = nodes[node_index] if isinstance(nodes[node_index], dict) else {}
        base = node.get("name") if isinstance(node.get("name"), str) and node.get("name").strip() else f"joint_{slot}"
        name = base
        suffix = 1
        while name in used:
            suffix += 1
            name = f"{base}_{suffix}"
        used.add(name)
        names[node_index] = name

    joint_set = set(names)
    heads_y: dict[int, list[float]] = {}
    for node_index in joint_ids:
        if node_index in ibm_heads:
            heads_y[node_index] = ibm_heads[node_index]
        else:
            matrix = world_matrix(node_index)
            heads_y[node_index] = [matrix[12], matrix[13], matrix[14]]

    children: dict[int, list[int]] = {node_index: [] for node_index in joint_ids}
    parents: dict[int, int | None] = {}
    for node_index in joint_ids:
        parent = parent_of[node_index]
        while parent is not None and parent not in joint_set:
            parent = parent_of[parent]
        parents[node_index] = parent
        if parent is not None:
            children[parent].append(node_index)

    joints = []
    heads_z = {node_index: _y_up_to_z_up(heads_y[node_index]) for node_index in joint_ids}
    for node_index in joint_ids:
        head = heads_z[node_index]
        kids = children[node_index]
        if kids:
            tail = list(heads_z[kids[0]])
        else:
            parent = parents[node_index]
            if parent is not None:
                direction = [head[i] - heads_z[parent][i] for i in range(3)]
                length = math.sqrt(sum(v * v for v in direction))
                if length < 1e-8:
                    direction = [0.0, 0.0, 1.0]
                    length = 1.0
                tail = [head[i] + direction[i] / length * 0.05 for i in range(3)]
            else:
                tail = [head[0], head[1], head[2] + 0.05]
        if math.sqrt(sum((tail[i] - head[i]) ** 2 for i in range(3))) < 1e-4:
            tail = [head[0], head[1], head[2] + 0.05]
        joints.append({
            "name": names[node_index],
            "parent": None if parents[node_index] is None else names[parents[node_index]],
            "head": head,
            "tail": tail,
        })

    weights = _weights_from_glb(document, blob, names, joint_ids)
    payload = {
        "version": 1,
        "up": "z",
        "template_hint": template_hint,
        "joints": joints,
    }
    if weights is not None:
        payload["weights"] = weights
    return payload


def _weights_from_glb(document: dict, blob: bytes, names: dict[int, str], joint_ids: list) -> dict | None:
    if not blob:
        return None
    meshes = document.get("meshes") if isinstance(document.get("meshes"), list) else []
    influences: list[list[dict]] = []
    slot_of = {node_index: slot for slot, node_index in enumerate(joint_ids) if isinstance(node_index, int)}
    for mesh in meshes:
        if not isinstance(mesh, dict):
            continue
        primitives = mesh.get("primitives")
        if not isinstance(primitives, list):
            continue
        for prim in primitives:
            if not isinstance(prim, dict):
                continue
            attributes = prim.get("attributes")
            if not isinstance(attributes, dict):
                continue
            joints_index = attributes.get("JOINTS_0")
            weights_index = attributes.get("WEIGHTS_0")
            if not isinstance(joints_index, int) or not isinstance(weights_index, int):
                continue
            try:
                joint_rows = _read_accessor(document, blob, joints_index)
                weight_rows = _read_accessor(document, blob, weights_index)
            except (ValueError, struct.error, TypeError):
                return None
            if len(joint_rows) != len(weight_rows):
                return None
            for joints_row, weights_row in zip(joint_rows, weight_rows):
                if not isinstance(joints_row, list) or not isinstance(weights_row, list):
                    return None
                row = []
                for joint_slot, weight in zip(joints_row, weights_row):
                    if not _finite(weight) or float(weight) <= 1e-8:
                        continue
                    node_index = joint_ids[int(joint_slot)] if 0 <= int(joint_slot) < len(joint_ids) else None
                    if node_index not in names:
                        continue
                    row.append({"bone": names[node_index], "weight": float(weight)})
                influences.append(row)
            break
        if influences:
            break
    del slot_of
    if not influences:
        return None
    return {"vertex_count": len(influences), "influences": influences}


def _collect_backend_outputs(output: Path, work: Path, template_hint: str) -> tuple[dict, Path | None]:
    rig_json = None
    for candidate in (output / "rig.json", work / "rig.json"):
        if candidate.is_file():
            rig_json = candidate
            break
    glb = None
    search_roots = [output, work]
    for root in search_roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".glb", ".gltf"} and path.name != "request.json":
                glb = path
                if path.name == "rigged.glb":
                    break
        if glb is not None and glb.name == "rigged.glb":
            break
    document = None
    if rig_json is not None:
        try:
            loaded = json.loads(rig_json.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            fail(f"Backend rig.json is not JSON ({exc})")
        if not isinstance(loaded, dict):
            fail("Backend rig.json must be a JSON object")
        document = loaded
    elif glb is not None:
        document = prediction_from_glb(glb, template_hint)
        if document is None:
            fail("Backend wrote a mesh with no skeleton. Expected rig.json or a skinned glTF.")
    else:
        fail("Backend wrote neither rig.json nor a rigged mesh.")
    if glb is not None:
        target = work / "rigged.glb"
        if glb.resolve() != target.resolve():
            if glb.suffix.lower() == ".glb":
                shutil.copy2(glb, target)
            else:
                target = work / ("rigged" + glb.suffix.lower())
                shutil.copy2(glb, target)
        glb = target if target.is_file() else glb
    return document, glb if glb is not None and glb.is_file() else None


def _cli_argv(settings: dict, mesh: Path, output: Path, params: dict) -> list[str]:
    command = _command_argv(settings)
    python = str(settings.get("python") or sys.executable)
    if command is None:
        fail("No CLI command is configured")
    if command[0].endswith(".py"):
        argv = [python, *command]
    else:
        argv = list(command)
    argv.extend([
        "--input", str(mesh),
        "--output", str(output),
        "--backend", params["backend"],
        "--template-hint", params["template_hint"],
        "--max-influences", str(params["max_influences"]),
    ])
    return argv


def _run_cli(settings: dict, mesh: Path, output: Path, params: dict) -> None:
    output.mkdir(parents=True, exist_ok=True)
    argv = _cli_argv(settings, mesh, output, params)
    progress(0.2, "cli")
    try:
        completed = subprocess.run(
            argv,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        fail(f"SkinTokens CLI could not start ({exc}). See SKINTOKENS.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"SkinTokens CLI failed: {detail}")


def _run_skintokens_dir(settings: dict, mesh: Path, output: Path) -> None:
    root = Path(str(settings["directory"]))
    python = str(settings.get("python") or sys.executable)
    output.mkdir(parents=True, exist_ok=True)
    target = output / "rigged.glb"
    argv = [python, str(root / "demo.py"), "--input", str(mesh), "--output", str(target), "--use_transfer"]
    progress(0.2, "skintokens")
    try:
        completed = subprocess.run(
            argv,
            check=False,
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        fail(f"SkinTokens demo.py could not start ({exc}). See SKINTOKENS.md.")
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {completed.returncode}"
        fail(f"SkinTokens demo.py failed: {detail}")


def _run_unirig_dir(settings: dict, mesh: Path, output: Path) -> None:
    root = Path(str(settings["directory"]))
    output.mkdir(parents=True, exist_ok=True)
    skeleton = output / "skeleton.fbx"
    skin = output / "skin.fbx"
    rigged = output / "rigged.glb"
    env = os.environ.copy()
    python = settings.get("python")
    if python:
        env["PATH"] = str(Path(str(python)).resolve().parent) + os.pathsep + env.get("PATH", "")
    steps = [
        (["bash", str(root / "launch" / "inference" / "generate_skeleton.sh"), "--input", str(mesh), "--output", str(skeleton)], "skeleton"),
        (["bash", str(root / "launch" / "inference" / "generate_skin.sh"), "--input", str(skeleton), "--output", str(skin)], "skin"),
        (["bash", str(root / "launch" / "inference" / "merge.sh"), "--source", str(skin), "--target", str(mesh), "--output", str(rigged)], "merge"),
    ]
    for argv, stage in steps:
        progress(0.2 if stage == "skeleton" else 0.5 if stage == "skin" else 0.75, stage)
        try:
            completed = subprocess.run(
                argv,
                check=False,
                cwd=str(root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
        except OSError as exc:
            fail(f"UniRig {stage} could not start ({exc}). See SKINTOKENS.md.")
        if completed.returncode != 0:
            if stage == "skin":
                merge_skel = [
                    "bash",
                    str(root / "launch" / "inference" / "merge.sh"),
                    "--source", str(skeleton),
                    "--target", str(mesh),
                    "--output", str(rigged),
                ]
                retry = subprocess.run(
                    merge_skel,
                    check=False,
                    cwd=str(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )
                if retry.returncode == 0:
                    return
            tail = (completed.stderr or completed.stdout or "").strip().splitlines()
            detail = tail[-1] if tail else f"exit {completed.returncode}"
            fail(f"UniRig {stage} failed: {detail}")


def _endpoint(url: str) -> str:
    trimmed = url.rstrip("/")
    if trimmed.endswith("/v1/rig"):
        return trimmed
    return trimmed + "/v1/rig"


def _multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "blinder-skintokens"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    for name, path in files:
        header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        chunks.append(header + path.read_bytes() + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _write_http_artifacts(payload: bytes, content_type: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind == "application/json" or payload[:1] in (b"{", b"["):
        try:
            document = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            fail(f"SkinTokens HTTP response is not JSON ({exc})")
        if not isinstance(document, dict):
            fail("SkinTokens HTTP response must be a JSON object")
        if isinstance(document.get("error"), str) and document["error"].strip():
            fail("SkinTokens HTTP error: " + document["error"].strip())
        if isinstance(document.get("joints"), list):
            (output / "rig.json").write_text(json.dumps(document) + "\n", encoding="utf-8")
            return
        items = document.get("artifacts")
        if items is None and isinstance(document.get("data_base64"), str):
            items = [document]
        if not isinstance(items, list) or not items:
            fail("SkinTokens HTTP response has no artifacts")
        for item in items:
            if not isinstance(item, dict):
                fail("SkinTokens HTTP artifact must be an object")
            filename = item.get("filename")
            encoded = item.get("data_base64")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                fail("SkinTokens HTTP artifact filename must be a bare file name")
            if not isinstance(encoded, str) or not encoded:
                fail(f"SkinTokens HTTP artifact {filename} has no data_base64")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                fail(f"SkinTokens HTTP artifact {filename} is not base64 ({exc})")
            (output / filename).write_bytes(data)
        return
    if payload.startswith(b"glTF"):
        (output / "rigged.glb").write_bytes(payload)
        return
    fail("SkinTokens HTTP response was not a rig document or a mesh")


def _run_http(settings: dict, mesh: Path, params: dict, output: Path) -> str:
    url = _endpoint(str(settings["url"]))
    body_params = {
        "backend": params["backend"],
        "template_hint": params["template_hint"],
        "max_influences": params["max_influences"],
    }
    payload, content_type = _multipart(
        {"parameters": json.dumps(body_params, sort_keys=True)},
        [("input", mesh)],
    )
    request = urllib.request.Request(url, data=payload, method="POST")
    request.add_header("Content-Type", content_type)
    progress(0.2, "http")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            raw = response.read()
            response_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        fail(
            f"SkinTokens HTTP endpoint returned {exc.code} for {url}. "
            + (detail or "Check BLINDER_SKINTOKENS_URL.")
        )
    except urllib.error.URLError as exc:
        fail(
            f"SkinTokens HTTP endpoint is unreachable at {url} ({exc.reason}). "
            "Check BLINDER_SKINTOKENS_URL. See SKINTOKENS.md."
        )
    except TimeoutError:
        fail(f"SkinTokens HTTP endpoint timed out at {url}. Check BLINDER_SKINTOKENS_URL.")
    _write_http_artifacts(raw, response_type, output)
    return url


def _normalize_document(document: dict, template_hint: str) -> dict:
    joints = document.get("joints")
    if not isinstance(joints, list) or not joints:
        fail("Prediction has no joints")
    cleaned = []
    for index, joint in enumerate(joints):
        if not isinstance(joint, dict):
            fail(f"joints[{index}] must be an object")
        name = joint.get("name")
        if not isinstance(name, str) or not name.strip():
            fail(f"joints[{index}].name must be a non-empty string")
        parent = joint.get("parent")
        if parent is not None and (not isinstance(parent, str) or not parent.strip()):
            fail(f"joints[{index}].parent must be a bone name or null")
        head = joint.get("head")
        tail = joint.get("tail")
        if not isinstance(head, list) or len(head) != 3 or not all(_finite(v) for v in head):
            fail(f"joints[{index}].head must be a finite 3-vector")
        if not isinstance(tail, list) or len(tail) != 3 or not all(_finite(v) for v in tail):
            fail(f"joints[{index}].tail must be a finite 3-vector")
        cleaned.append({
            "name": name.strip(),
            "parent": None if parent is None else parent.strip(),
            "head": [float(v) for v in head],
            "tail": [float(v) for v in tail],
        })
    payload = {
        "version": 1,
        "up": "z",
        "template_hint": document.get("template_hint") if document.get("template_hint") in TEMPLATE_HINTS[1:] else template_hint,
        "joints": cleaned,
    }
    weights = document.get("weights")
    if isinstance(weights, dict):
        payload["weights"] = weights
    return payload


def run_job(config_path: Path | None) -> None:
    request = read_request()
    params = _resolved_parameters(request["_parameters"])
    settings = settings_from(config_path, backend=params["backend"])
    problem = install_error(settings, params["backend"])
    if problem:
        fail(problem)
    mesh = _mesh_input(request["_paths"], params.get("mesh"))
    work = Path.cwd()
    progress(0.05, "starting")
    family = _choose_template(params["template_hint"], mesh, params.get("name"))
    metadata = {
        "adapter": "skintokens",
        "stub": bool(settings.get("stub")),
        "import_rig": params["import_rig"],
        "backend": params["backend"],
        "template_hint": params["template_hint"] if params["template_hint"] != "auto" else family,
        "max_influences": params["max_influences"],
    }
    if params.get("name"):
        metadata["name"] = params["name"]
    if params.get("mesh"):
        metadata["mesh"] = params["mesh"]
    artifacts = [{"type": "rig", "path": "rig.json"}]
    if settings.get("stub"):
        document = run_stub(mesh, params, work)
        metadata["template_hint"] = document["template_hint"]
    else:
        output = work / "backend_out"
        if settings.get("url"):
            metadata["transport"] = "http"
            metadata["endpoint"] = _run_http(settings, mesh, params, output)
        elif settings.get("command"):
            metadata["transport"] = "cli"
            _run_cli(settings, mesh, output, params)
        elif params["backend"] == "unirig":
            metadata["transport"] = "unirig"
            _run_unirig_dir(settings, mesh, output)
        else:
            metadata["transport"] = "skintokens"
            _run_skintokens_dir(settings, mesh, output)
        progress(0.9, "collect")
        document, glb = _collect_backend_outputs(output, work, family)
        document = _normalize_document(document, family)
        _write_rig(document, work)
        if glb is not None and glb.is_file():
            artifacts.append({"type": "rig", "path": glb.name})
        metadata["template_hint"] = document.get("template_hint") or family
    result = {"version": 1, "artifacts": artifacts, "metadata": metadata}
    Path("result.json").write_text(json.dumps(result), encoding="utf-8")
    progress(1.0, "done")


def main(argv: list[str] | None = None) -> None:
    config_path, print_registry = parse_cli(list(sys.argv[1:] if argv is None else argv))
    if print_registry:
        json.dump(registry_document(config_path), sys.stdout)
        sys.stdout.write("\n")
        return
    run_job(config_path)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")

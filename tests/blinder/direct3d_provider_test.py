#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Direct3D-V3 provider adapter, host error text, and triangle-cap import.

The stub ``infer.py`` never loads DreamTechAI weights. It records the argv it
was given and writes a small glTF mesh.

Usage:
    python3 tests/blinder/direct3d_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
import zlib

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/direct3d_v3.py"
MODEL = "wushuang98/Direct3D-V3-1.1"
VECSHAPE = "wushuang98/VecShape"
ENV_KEYS = (
    "BLINDER_DIRECT3D_DIR",
    "BLINDER_DIRECT3D_PYTHON",
    "BLINDER_DIRECT3D_MODEL",
    "BLINDER_DIRECT3D_VECSHAPE_MODEL",
    "BLINDER_DIRECT3D_DEVICE",
    "BLINDER_PROVIDER_CACHE",
)

STUB = textwrap.dedent(
    r'''
    #!/usr/bin/env python3
    """Stand-in for DreamTechAI/Direct3D-V3 infer.py. No model weights."""
    import json
    import math
    import os
    import struct
    import sys
    import time
    from pathlib import Path

    ROOT = Path(__file__).resolve().parent


    def values_after(flag):
        if flag not in sys.argv:
            return []
        index = sys.argv.index(flag) + 1
        found = []
        while index < len(sys.argv) and not sys.argv[index].startswith("--"):
            found.append(sys.argv[index])
            index += 1
        return found


    def fail(message):
        print(message, file=sys.stderr, flush=True)
        raise SystemExit(2)


    Path("received_argv.json").write_text(json.dumps({"argv": sys.argv}), encoding="utf-8")
    image_values = values_after("--image")
    output_values = values_after("--output")
    if len(image_values) != 1 or len(output_values) != 1:
        fail("stub infer.py expected --image and --output")
    image = Path(image_values[0])
    output = Path(output_values[0])
    count_path = ROOT / "stub_triangles.txt"
    triangles = int(count_path.read_text(encoding="utf-8").strip()) if count_path.is_file() else 12
    if triangles < 2 or triangles % 2:
        fail(f"stub triangle count must be a positive even integer, got {triangles}")

    parent = os.getppid()

    def orphaned():
        return os.getppid() != parent

    if (ROOT / "slow").is_file():
        print("Generating coarse mesh with VecShape: slow", flush=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if orphaned():
                raise SystemExit(0)
            time.sleep(0.05)

    pace = (ROOT / "pace").is_file()

    def say(line, pause):
        print(line, flush=True)
        if pace:
            time.sleep(pause)

    say("Generating coarse mesh with VecShape: input", 0.35)
    say("Generating surface normal map with Qwen-Image-2.1-Turbo: input", 0.12)
    say("stage resolution 512", 0.08)
    say("stage resolution 1024", 0.08)
    say("stage resolution 1536", 0.08)


    def grid(triangle_count):
        quads = triangle_count // 2
        cols = int(quads ** 0.5) or 1
        while cols > 1 and quads % cols:
            cols -= 1
        rows = quads // cols
        verts = []
        for j in range(rows + 1):
            for i in range(cols + 1):
                verts.append((
                    i / cols,
                    j / rows,
                    0.05 * math.sin(i * 0.7) * math.cos(j * 0.5),
                ))
        indices = []
        span = cols + 1
        for j in range(rows):
            for i in range(cols):
                a = j * span + i
                b = a + 1
                c = a + span + 1
                d = a + span
                indices.extend((a, b, c, a, c, d))
        if len(indices) != triangle_count * 3:
            fail(f"grid built {len(indices) // 3} triangles, wanted {triangle_count}")
        return verts, indices


    def write_glb(path, triangle_count):
        verts, indices = grid(triangle_count)
        pos = b"".join(struct.pack("<3f", *vert) for vert in verts)
        idx = b"".join(struct.pack("<I", item) for item in indices)
        blob = pos + idx
        xs = [vert[0] for vert in verts]
        ys = [vert[1] for vert in verts]
        zs = [vert[2] for vert in verts]
        document = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
            "buffers": [{"byteLength": len(blob)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
                {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx), "target": 34963},
            ],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": len(verts),
                    "type": "VEC3",
                    "min": [min(xs), min(ys), min(zs)],
                    "max": [max(xs), max(ys), max(zs)],
                },
                {"bufferView": 1, "componentType": 5125, "count": len(indices), "type": "SCALAR"},
            ],
        }
        payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
        payload += b" " * ((4 - len(payload) % 4) % 4)
        padding = b"\x00" * ((4 - len(blob) % 4) % 4)
        json_chunk = struct.pack("<I", len(payload)) + b"JSON" + payload
        bin_chunk = struct.pack("<I", len(blob) + len(padding)) + b"BIN\x00" + blob + padding
        header = b"glTF" + struct.pack("<II", 2, 12 + len(json_chunk) + len(bin_chunk))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(header + json_chunk + bin_chunk)


    def write_obj(path, triangle_count):
        verts, indices = grid(triangle_count)
        lines = [f"v {x} {y} {z}" for x, y, z in verts]
        for offset in range(0, len(indices), 3):
            face = indices[offset:offset + 3]
            lines.append("f " + " ".join(str(item + 1) for item in face))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


    def write_mesh(path, triangle_count):
        suffix = path.suffix.lower()
        if suffix == ".glb":
            write_glb(path, triangle_count)
        elif suffix == ".obj":
            write_obj(path, triangle_count)
        elif suffix == ".ply":
            verts, indices = grid(triangle_count)
            body = ["ply", "format ascii 1.0", f"element vertex {len(verts)}",
                    "property float x", "property float y", "property float z",
                    f"element face {triangle_count}", "property list uchar int vertex_indices", "end_header"]
            body.extend(" ".join(str(value) for value in vert) for vert in verts)
            for offset in range(0, len(indices), 3):
                face = indices[offset:offset + 3]
                body.append("3 " + " ".join(str(item) for item in face))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(body) + "\n", encoding="utf-8")
        else:
            fail(f"unsupported output {path}")
        print(f"{path} ({triangle_count:,} triangles)", flush=True)


    if image.is_dir():
        output.mkdir(parents=True, exist_ok=True)
        images = sorted(
            path for path in image.iterdir()
            if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        )
        if not images:
            fail(f"no images in {image}")
        for source in images:
            write_mesh(output / f"{source.stem}.glb", triangles)
    else:
        write_mesh(output, triangles)
    '''
).lstrip("\n")


def write_png(path: Path) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = zlib.compress(b"\x00\xff\x00\x00")
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def flag_values(argv: list[str], flag: str) -> list[str]:
    if flag not in argv:
        raise AssertionError(f"{flag} missing from {argv}")
    index = argv.index(flag) + 1
    found = []
    while index < len(argv) and not argv[index].startswith("--"):
        found.append(argv[index])
        index += 1
    return found


def dropped_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("BLINDER_DIRECT3D") or key == "BLINDER_PROVIDER_CACHE":
            del env[key]
    return env


def run_adapter(args: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ADAPTER), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def write_request(directory: Path, *, parameters: dict, inputs: list[Path], task: str = "generate_mesh") -> None:
    payload = {
        "version": 1,
        "provider": "direct3d_v3",
        "provider_version": "1.0.0",
        "task": task,
        "parameters": parameters,
        "inputs": [{"path": str(path.resolve()), "sha256": "abc"} for path in inputs],
    }
    (directory / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_adapter_cli(repo: Path, image: Path, second: Path) -> None:
    env = dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        printed = run_adapter(["--print-registry"], cwd=tmp, env=env)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        provider = document["providers"]["direct3d_v3"]
        assert provider["tasks"] == ["generate_mesh", "direct3d"]
        assert provider["outputs"] == ["mesh"]
        assert provider["deterministic"] is False
        assert provider["parameters"]["additionalProperties"] is False
        assert provider["parameters"]["properties"]["resolution"]["enum"] == [512, 1024, 1536]
        assert provider["parameters"]["properties"]["target_faces"]["maximum"] == 4_000_000
        assert provider["command"][0] == sys.executable
        assert provider["command"][1] == str(ADAPTER.resolve())

        config = {
            "direct3d_dir": str(repo),
            "python": sys.executable,
            "model": MODEL,
            "vecshape_model": VECSHAPE,
            "device": "cuda",
        }
        config_path = tmp / "direct3d.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        job = tmp / "job"
        job.mkdir()
        write_request(job, parameters={"output_format": "obj", "steps": 7, "cfg": 1.25, "resolution": 512}, inputs=[image])
        ran = run_adapter(["--config", str(config_path)], cwd=job, env=env)
        assert ran.returncode == 0, ran.stderr
        result = json.loads((job / "result.json").read_text(encoding="utf-8"))
        assert result["artifacts"] == [{"type": "mesh", "path": "output.obj"}]
        assert (job / "output.obj").read_text(encoding="utf-8").startswith("v ")
        argv = json.loads((job / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert flag_values(argv, "--resolution") == ["512"]
        assert flag_values(argv, "--steps") == ["7"]
        assert flag_values(argv, "--cfg") == ["1.25"]
        assert flag_values(argv, "--model") == [MODEL]
        assert flag_values(argv, "--vecshape-model") == [VECSHAPE]
        assert flag_values(argv, "--seed") == ["2026"]
        assert "--no-enhance" not in argv
        assert Path(flag_values(argv, "--output")[0]).name == "output.obj"

        missing = tmp / "missing-job"
        missing.mkdir()
        write_request(missing, parameters={}, inputs=[image])
        failed = run_adapter([], cwd=missing, env=env)
        assert failed.returncode != 0
        error = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "BLINDER_DIRECT3D_DIR" in error and "BLINDER_DIRECT3D_PYTHON" in error
        assert error in failed.stderr

        multi = tmp / "multi-job"
        multi.mkdir()
        write_request(multi, parameters={}, inputs=[image, second])
        rejected = run_adapter(["--config", str(config_path)], cwd=multi, env=env)
        assert rejected.returncode != 0
        multi_error = json.loads((multi / "error.json").read_text(encoding="utf-8"))["error"]
        assert "single reference image" in multi_error and "does not fuse" in multi_error

        batch = tmp / "batch-job"
        batch.mkdir()
        write_request(batch, parameters={"batch": True, "simplify": False}, inputs=[image, second])
        batched = run_adapter(["--config", str(config_path)], cwd=batch, env=env)
        assert batched.returncode == 0, batched.stderr
        batch_result = json.loads((batch / "result.json").read_text(encoding="utf-8"))
        paths = [item["path"] for item in batch_result["artifacts"]]
        assert paths == [f"meshes/{image.stem}.glb", f"meshes/{second.stem}.glb"]
        assert all((batch / path).read_bytes().startswith(b"glTF") for path in paths)
        batch_argv = json.loads((batch / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert "--no-simplify" in batch_argv and "--target-faces" not in batch_argv
        assert Path(flag_values(batch_argv, "--image")[0]).name == "images"


def provider_spec(command: list[str], *, timeout_s: int = 60) -> dict:
    printed = json.loads(subprocess.check_output([sys.executable, str(ADAPTER), "--print-registry"], text=True))
    spec = printed["providers"]["direct3d_v3"]
    spec["command"] = command
    spec["timeout_s"] = timeout_s
    return spec


def test_mcp(binary: str, repo: Path, image: Path, second: Path, coarse: Path) -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_direct3d_provider_"))
    registry_path = root / "providers.json"
    cache = root / "cache"
    command = [sys.executable, str(ADAPTER)]
    config_path = root / "bad-direct3d.json"
    config_path.write_text(json.dumps({
        "direct3d_dir": str(root / "missing-clone"),
        "python": sys.executable,
    }), encoding="utf-8")
    spec = provider_spec(command, timeout_s=60)
    registry = {
        "version": 1,
        "cache_dir": str(cache),
        "providers": {
            "direct3d_v3": spec,
            "direct3d_timeout": provider_spec(command, timeout_s=1),
            "stderr_tail": {
                "version": "1.0",
                "tasks": ["generate_mesh"],
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 30,
                "command": [sys.executable, "-c", (
                    "import sys; sys.stderr.write('HEAD' + ('B' * 6000) + 'TAIL_MARKER\\n'); raise SystemExit(9)"
                )],
                "parameters": {"type": "object", "additionalProperties": False},
            },
            "error_json": {
                "version": "1.0",
                "tasks": ["generate_mesh"],
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 30,
                "command": [sys.executable, "-c", (
                    "import json,sys; from pathlib import Path; "
                    "Path('error.json').write_text(json.dumps({'error': 'configured path missing infer.py'})); "
                    "sys.stderr.write('IGNORE_THIS_TRACEBACK\\n'); raise SystemExit(5)"
                )],
                "parameters": {"type": "object", "additionalProperties": False},
            },
            "status_only": {
                "version": "1.0",
                "tasks": ["generate_mesh"],
                "outputs": ["mesh"],
                "deterministic": False,
                "timeout_s": 30,
                "command": [sys.executable, "-c", "raise SystemExit(2)"],
                "parameters": {"type": "object", "additionalProperties": False},
            },
        },
    }
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    os.environ["BLINDER_PROVIDERS"] = str(registry_path)
    for key, value in {
        "BLINDER_DIRECT3D_DIR": str(repo),
        "BLINDER_DIRECT3D_PYTHON": sys.executable,
        "BLINDER_DIRECT3D_MODEL": MODEL,
        "BLINDER_DIRECT3D_VECSHAPE_MODEL": VECSHAPE,
        "BLINDER_DIRECT3D_DEVICE": "cuda",
    }.items():
        os.environ[key] = value

    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, arguments=None):
            return client.tool("blinder_" + name, arguments or {})[0]

        def finish(job_id, timeout=20):
            deadline = time.monotonic() + timeout
            last = None
            while time.monotonic() < deadline:
                last = tool("job_status", {"job_id": job_id})
                if last["state"] not in ("running", "queued"):
                    return last
                time.sleep(0.02)
            raise AssertionError(f"job {job_id} did not finish: {last}")

        tools = client.call("tools/list")["result"]["tools"]
        import_schema = next(item for item in tools if item["name"] == "blinder_import_asset")
        assert import_schema["inputSchema"]["properties"]["max_triangles"]["type"] == "integer"
        assert import_schema["inputSchema"]["properties"]["generator"]["enum"] == ["direct3d"]
        catalog = tool("providers")["providers"]
        assert "direct3d_v3" in catalog and "command" not in catalog["direct3d_v3"]
        assert catalog["direct3d_v3"]["tasks"] == ["generate_mesh", "direct3d"]
        assert catalog["direct3d_v3"]["parameters"]["properties"]["resolution"]["enum"] == [512, 1024, 1536]

        rejected = client.call("tools/call", {"name": "blinder_submit_job", "arguments": {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"resolution": 2048},
            "inputs": [str(image)],
        }})["result"]
        assert rejected["isError"] and "2048" in rejected["content"][0]["text"]

        (repo / "pace").write_text("1\n", encoding="utf-8")
        (repo / "stub_triangles.txt").write_text("12\n", encoding="utf-8")
        started = tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"resolution": 1536, "target_faces": 4000000, "no_enhance": True},
            "inputs": [str(image)],
        })
        seen = []
        deadline = time.monotonic() + 20
        report = None
        while time.monotonic() < deadline:
            report = tool("job_status", {"job_id": started["job_id"]})
            if "fraction" in report:
                seen.append(report["fraction"])
            if report["state"] not in ("running", "queued"):
                break
            time.sleep(0.02)
        (repo / "pace").unlink()
        assert report is not None and report["state"] == "completed", report
        assert any(value >= 0.15 for value in seen), seen
        argv = json.loads((Path(report["directory"]) / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert flag_values(argv, "--resolution") == ["1536"]
        assert flag_values(argv, "--target-faces") == ["4000000"]
        assert "--no-enhance" in argv
        assert flag_values(argv, "--model") == [MODEL]
        assert flag_values(argv, "--vecshape-model") == [VECSHAPE]
        assert flag_values(argv, "--seed") == ["2026"]
        assert flag_values(argv, "--device") == ["cuda"]
        assert "--no-simplify" not in argv and "--clean" not in argv
        assert Path(flag_values(argv, "--image")[0]).resolve() == image.resolve()
        assert Path(flag_values(argv, "--output")[0]).name == "output.glb"
        assert report["result"]["metadata"]["resolution"] == 1536
        assert report["result"]["metadata"]["target_faces"] == 4000000
        assert report["result"]["metadata"]["command_flags"] == argv[1:]
        mesh_path = Path(report["directory"]) / report["result"]["artifacts"][0]["path"]
        assert mesh_path.read_bytes().startswith(b"glTF")

        tool("scene_reset")
        imported = tool("import_asset", {
            "filepath": str(mesh_path),
            "generator": "direct3d",
            "max_triangles": 4000000,
        })
        assert imported["generator"] == "direct3d-v3", imported
        assert imported["imported_count"] == 1
        triangles = imported["triangles"]
        assert triangles["max_triangles"] == 4000000
        assert triangles["raw_triangles"] == 12 and triangles["final_triangles"] == 12
        assert triangles["decimated"] is False
        inspected = tool("run_python", {"code": textwrap.dedent(
            f"""
            obj = blinder.data.objects[{imported['imported_objects'][0]['name']!r}]
            mesh = obj.data
            mesh.calc_loop_triangles()
            result = {{
                "material": mesh.materials[0].name if mesh.materials else "",
                "smooth": all(poly.use_smooth for poly in mesh.polygons),
                "generator": obj.get("blinder_generator"),
                "triangles": len(mesh.loop_triangles),
                "raw": int(obj.get("blinder_raw_triangles")),
                "final": int(obj.get("blinder_final_triangles")),
                "decimated": bool(obj.get("blinder_decimated")),
            }}
            """
        )})
        assert inspected["ok"] is True, inspected
        live = inspected["result"]
        assert live["material"] == "Direct3DClay", live
        assert live["smooth"] is True, live
        assert live["generator"] == "direct3d-v3", live
        assert live["triangles"] == 12 and live["decimated"] is False

        steps = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "direct3d",
            "parameters": {"resolution": 1536, "steps": [4, 8, 12], "cfg": [1.5, 2, 2.5], "max_tokens": 180000},
            "inputs": [str(image)],
        })["job_id"])
        assert steps["state"] == "completed", steps
        steps_argv = json.loads((Path(steps["directory"]) / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert flag_values(steps_argv, "--steps") == ["4", "8", "12"]
        assert flag_values(steps_argv, "--cfg") == ["1.5", "2", "2.5"]
        assert flag_values(steps_argv, "--max-tokens") == ["180000"]

        plain = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"simplify": False, "resolution": 1024},
            "inputs": [str(image)],
        })["job_id"])
        assert plain["state"] == "completed", plain
        plain_argv = json.loads((Path(plain["directory"]) / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert "--no-simplify" in plain_argv and "--target-faces" not in plain_argv
        assert plain["result"]["metadata"]["target_faces"] is None

        conflict = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"simplify": False, "target_faces": 20000},
            "inputs": [str(image)],
        })["job_id"])
        assert conflict["state"] == "failed" and "mutually exclusive" in conflict["error"]

        guided = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"resolution": 1024, "mc_threshold": 0.5},
            "inputs": [str(image), str(coarse)],
        })["job_id"])
        assert guided["state"] == "completed", guided
        guided_argv = json.loads((Path(guided["directory"]) / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert Path(flag_values(guided_argv, "--coarse-mesh")[0]).resolve() == coarse.resolve()
        assert flag_values(guided_argv, "--mc-threshold") == ["0.5"]

        (repo / "stub_triangles.txt").write_text("2000\n", encoding="utf-8")
        dense = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"resolution": 1024, "target_faces": 20000, "no_enhance": True},
            "inputs": [str(image)],
        })["job_id"])
        assert dense["state"] == "completed", dense
        dense_path = Path(dense["directory"]) / dense["result"]["artifacts"][0]["path"]
        tool("scene_reset")
        capped = tool("import_asset", {
            "filepath": str(dense_path),
            "generator": "direct3d",
            "max_triangles": 500,
        })
        cap = capped["triangles"]
        assert cap["raw_triangles"] == 2000, capped
        assert cap["decimated"] is True, capped
        assert 0 < cap["final_triangles"] <= 500, capped
        assert cap["objects"][0]["raw_triangles"] == 2000
        assert cap["objects"][0]["final_triangles"] == cap["final_triangles"]
        capped_live = tool("run_python", {"code": textwrap.dedent(
            f"""
            obj = blinder.data.objects[{capped['imported_objects'][0]['name']!r}]
            mesh = obj.data
            mesh.calc_loop_triangles()
            result = {{
                "material": mesh.materials[0].name if mesh.materials else "",
                "smooth": all(poly.use_smooth for poly in mesh.polygons),
                "generator": obj.get("blinder_generator"),
                "triangles": len(mesh.loop_triangles),
            }}
            """
        )})
        assert capped_live["ok"] is True, capped_live
        assert capped_live["result"]["triangles"] == cap["final_triangles"]
        assert capped_live["result"]["material"] == "Direct3DClay"
        assert capped_live["result"]["smooth"] is True
        assert capped_live["result"]["generator"] == "direct3d-v3"
        (repo / "stub_triangles.txt").write_text("12\n", encoding="utf-8")

        fused = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "inputs": [str(image), str(second)],
        })["job_id"])
        assert fused["state"] == "failed", fused
        assert "single reference image" in fused["error"] and "does not fuse" in fused["error"]

        batched = finish(tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "parameters": {"batch": True},
            "inputs": [str(image), str(second)],
        })["job_id"])
        assert batched["state"] == "completed", batched
        names = sorted(item["path"] for item in batched["result"]["artifacts"])
        assert names == sorted([f"meshes/{image.stem}.glb", f"meshes/{second.stem}.glb"])
        assert flag_values(
            json.loads((Path(batched["directory"]) / "received_argv.json").read_text(encoding="utf-8"))["argv"],
            "--resolution",
        ) == ["1024"]
        for item in batched["result"]["artifacts"]:
            assert (Path(batched["directory"]) / item["path"]).read_bytes().startswith(b"glTF")

        status_only = finish(tool("submit_job", {
            "provider": "status_only",
            "task": "generate_mesh",
        })["job_id"])
        assert status_only["state"] == "failed"
        assert status_only["error"] == "Provider exited with status 2"

        preferred = finish(tool("submit_job", {
            "provider": "error_json",
            "task": "generate_mesh",
        })["job_id"])
        assert preferred["state"] == "failed"
        assert "configured path missing infer.py" in preferred["error"]
        assert "IGNORE_THIS_TRACEBACK" not in preferred["error"]

        tailed = finish(tool("submit_job", {
            "provider": "stderr_tail",
            "task": "generate_mesh",
        })["job_id"])
        assert tailed["state"] == "failed", tailed
        assert "TAIL_MARKER" in tailed["error"] and "HEAD" not in tailed["error"]
        assert len(tailed["error"]) < 4500

        (repo / "slow").write_text("1\n", encoding="utf-8")
        try:
            slow = tool("submit_job", {
                "provider": "direct3d_v3",
                "task": "generate_mesh",
                "inputs": [str(image)],
            })
            running = None
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                running = tool("job_status", {"job_id": slow["job_id"]})
                if running["state"] == "running" and running.get("fraction", 0) >= 0.15:
                    break
                time.sleep(0.02)
            assert running is not None and running["state"] == "running", running
            tool("cancel_job", {"job_id": slow["job_id"]})
            assert finish(slow["job_id"])["state"] == "cancelled"

            timed = finish(tool("submit_job", {
                "provider": "direct3d_timeout",
                "task": "generate_mesh",
                "inputs": [str(image)],
            })["job_id"], timeout=15)
            assert timed["state"] == "failed", timed
            assert "timed out" in timed["error"]
        finally:
            slow_flag = repo / "slow"
            if slow_flag.exists():
                slow_flag.unlink()
    finally:
        client.close()
        for name in ("pace", "slow"):
            marker = repo / name
            if marker.exists():
                marker.unlink()

    saved = {key: os.environ.pop(key) for key in ENV_KEYS if key in os.environ}
    os.environ["BLINDER_PROVIDERS"] = str(registry_path)
    bare = McpClient(binary)
    try:
        bare.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def bare_tool(name, arguments=None):
            return bare.tool("blinder_" + name, arguments or {})[0]

        unset = None
        deadline = time.monotonic() + 20
        job_id = bare_tool("submit_job", {
            "provider": "direct3d_v3",
            "task": "generate_mesh",
            "inputs": [str(image)],
        })["job_id"]
        while time.monotonic() < deadline:
            unset = bare_tool("job_status", {"job_id": job_id})
            if unset["state"] not in ("running", "queued"):
                break
            time.sleep(0.02)
        assert unset is not None and unset["state"] == "failed", unset
        assert "BLINDER_DIRECT3D_DIR" in unset["error"] and "BLINDER_DIRECT3D_PYTHON" in unset["error"]
        assert "not set" in unset["error"]

        # This provider's command carries --config, and the server has no
        # BLINDER_DIRECT3D_* environment, so the bad directory is what it sees.
        registry["providers"]["direct3d_bad_config"] = provider_spec(
            [sys.executable, str(ADAPTER), "--config", str(config_path)],
            timeout_s=30,
        )
        registry_path.write_text(json.dumps(registry), encoding="utf-8")
        bare.close()
        bare = McpClient(binary)
        bare.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        invalid = None
        job_id = bare.tool("blinder_submit_job", {
            "provider": "direct3d_bad_config",
            "task": "generate_mesh",
            "inputs": [str(image)],
        })[0]["job_id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            invalid = bare.tool("blinder_job_status", {"job_id": job_id})[0]
            if invalid["state"] not in ("running", "queued"):
                break
            time.sleep(0.02)
        assert invalid is not None and invalid["state"] == "failed", invalid
        assert "BLINDER_DIRECT3D_DIR" in invalid["error"]
        assert "missing-clone" in invalid["error"]
        assert "BLINDER_DIRECT3D_PYTHON" in invalid["error"]
    finally:
        bare.close()
        os.environ.update(saved)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Direct3D-V3 provider adapter test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_direct3d_repo_") as tmp_name:
        repo = Path(tmp_name)
        (repo / "infer.py").write_text(STUB, encoding="utf-8")
        image = repo / "front.png"
        second = repo / "side.png"
        coarse = repo / "coarse.obj"
        write_png(image)
        write_png(second)
        coarse.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        test_adapter_cli(repo, image, second)
        test_mcp(args.blinder_bin, repo, image, second, coarse)
    print("[PASS] direct3d_provider_test")


if __name__ == "__main__":
    main()

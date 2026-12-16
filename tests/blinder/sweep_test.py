#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP proof for blinder_sweep.

The fake provider is a local Python script. It writes an output file and a
timestamp log, sleeps on the gpu variant, and exits 0. No network.

A grid larger than 128 is windowed. jobs.jsonl is append-only. Each queued
line has ordinal (1-based submit count for that call) and in_flight (jobs
submitted and not yet finished). The sweep submits the next job only after an
earlier one has finished once 128 are in flight, so the line with ordinal 129
is after a finished line, and in_flight never exceeds 128.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient

WORKER = r"""
import json
import os
import pathlib
import time

request = json.loads(pathlib.Path("request.json").read_text(encoding="utf-8"))
params = request["parameters"]
root = pathlib.Path(os.environ["SWEEP_STAMP_DIR"])
root.mkdir(parents=True, exist_ok=True)
parts = [str(params.get("token", "job"))]
for key in ("steps", "scale", "n", "score"):
    if key in params:
        parts.append("%s=%s" % (key, params[key]))
log = root / ("--".join(parts) + ".log")
with log.open("a", encoding="utf-8") as handle:
    handle.write("start %.6f\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
time.sleep(float(params.get("sleep_s", 0)))
with log.open("a", encoding="utf-8") as handle:
    handle.write("end %.6f\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
if params.get("format") == "json":
    pathlib.Path("out.json").write_text(
        json.dumps({"score": params.get("score", 0)}),
        encoding="utf-8",
    )
    artifact = "out.json"
else:
    scale = float(params.get("scale", 1))
    pathlib.Path("mesh.obj").write_text(
        "v 0 0 0\nv %s 0 0\nv 0 %s 0\nf 1 2 3\n" % (scale, scale),
        encoding="utf-8",
    )
    artifact = "mesh.obj"
pathlib.Path("result.json").write_text(
    json.dumps({"version": 1, "artifacts": [{"type": "mesh", "path": artifact}]}),
    encoding="utf-8",
)
"""

PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "steps": {"type": "integer"},
        "scale": {"type": "number"},
        "sleep_s": {"type": "number"},
        "n": {"type": "integer"},
        "score": {"type": "number"},
        "token": {"type": "string"},
        "format": {"type": "string"},
    },
}


def sweep_job_id(provider, version, params, input_hashes, seed):
    encoded = json.dumps(
        [provider, version, params, input_hashes, seed],
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()[:12]


def nvidia_vram_mib():
    """Same None result as direct3d_v3._nvidia_vram_mib."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    values = []
    for line in proc.stdout.splitlines():
        token = line.strip().split(" ", 1)[0] if line.strip() else ""
        if token.isdigit():
            values.append(int(token))
    if not values:
        return None
    return max(values)


def log_path(stamp, params):
    parts = [str(params.get("token", "job"))]
    for key in ("steps", "scale", "n", "score"):
        if key in params:
            parts.append("%s=%s" % (key, params[key]))
    return stamp / ("--".join(parts) + ".log")


def start_count(path):
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("start "))


def interval(path):
    starts = []
    ends = []
    for line in path.read_text(encoding="utf-8").splitlines():
        kind, stamp = line.split()
        if kind == "start":
            starts.append(float(stamp))
        elif kind == "end":
            ends.append(float(stamp))
    assert starts and ends, path
    return starts[0], ends[0]


def jsonl(path):
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def run(binary):
    root = Path(tempfile.mkdtemp(prefix="blinder_sweep_"))
    stamp = root / "stamps"
    stamp.mkdir()
    script = root / "fake_provider.py"
    script.write_text(WORKER, encoding="utf-8")
    cache = root / "cache"

    def provider(hardware):
        return {
            "version": "1.0",
            "tasks": ["mesh"],
            "command": [sys.executable, str(script)],
            "outputs": ["mesh"],
            "deterministic": False,
            "timeout_s": 60,
            "hardware": hardware,
            "parameters": PARAMETERS,
        }

    registry = root / "providers.json"
    registry.write_text(json.dumps({
        "version": 1,
        "cache_dir": str(cache),
        "providers": {
            "fake_gpu": provider("gpu"),
            "fake_cpu": provider("cpu"),
        },
    }))
    os.environ["BLINDER_PROVIDERS"] = str(registry)
    os.environ["SWEEP_STAMP_DIR"] = str(stamp)
    client = McpClient(binary, "--default-timeout", "180")

    def tool(name, arguments):
        return client.tool(name, arguments)[0]

    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        listed = client.call("tools/list")["result"]["tools"]
        sweep_tool = next(item for item in listed if item["name"] == "blinder_sweep")
        description = sweep_tool["description"]
        for phrase in ("VRAM_UNKNOWN", "128", "contact sheet", "metres", "grid"):
            assert phrase in description, phrase
        assert sweep_tool["inputSchema"]["additionalProperties"] is False
        assert "action" in sweep_tool["inputSchema"]["properties"]

        unknown_action = tool("blinder_sweep", {"action": {"explode": {}}})
        assert unknown_action["ok"] is False and unknown_action["error"]["code"] == "INVALID_PARAM", unknown_action
        assert "plan" in unknown_action["error"]["details"]["valid_keys"]
        assert "start" in unknown_action["error"]["details"]["valid_keys"]

        grid_dir = root / "grid"
        grid_spec = {
            "name": "grid6",
            "provider": "fake_gpu",
            "output_dir": str(grid_dir),
            "params": {
                "steps": {"values": [1, 2, 3]},
                "scale": {"values": [0.25, 0.5]},
                "sleep_s": 0.2,
                "token": "grid",
            },
        }
        unknown_key = tool("blinder_sweep", {"action": {"plan": {**grid_spec, "nope": 1}}})
        assert unknown_key["ok"] is False and unknown_key["error"]["code"] == "INVALID_PARAM", unknown_key
        assert "provider" in unknown_key["error"]["details"]["valid_keys"]
        assert "nope" in unknown_key["error"]["message"]
        for design in ("random", "lhs", "sobol"):
            rejected = tool("blinder_sweep", {"action": {"plan": {**grid_spec, "design": design}}})
            assert rejected["ok"] is False and rejected["error"]["code"] == "INVALID_PARAM", rejected
            assert rejected["error"]["details"]["valid_keys"] == ["grid"], rejected

        tool("blinder_run_python", {
            "timeout_s": 60,
            "code": (
                "import blinder\n"
                "blinder.clear_scene()\n"
                "blinder.create_uv_sphere('SweepCube', segments=8, rings=4, radius=0.5, calc_uvs=False)\n"
                "result = 'ok'\n"
            ),
        })

        def mesh_hash():
            report = tool("blinder_run_python", {
                "timeout_s": 60,
                "code": (
                    "import hashlib\n"
                    "import numpy as np\n"
                    "import blinder\n"
                    "obj = blinder.data.objects['SweepCube']\n"
                    "count = len(obj.data.vertices)\n"
                    "coords = np.empty((count, 3), dtype=np.float32)\n"
                    "obj.data.vertices.foreach_get('co', coords.ravel())\n"
                    "result = hashlib.sha256(np.ascontiguousarray(coords).tobytes()).hexdigest()\n"
                ),
            })
            assert report["ok"] is True, report
            return report["result"]

        before = mesh_hash()
        planned = tool("blinder_sweep", {"action": {"plan": grid_spec}, "timeout_s": 60})
        assert planned["ok"] is True and planned["state"] == "planned", planned
        assert planned["created"] is False and planned["committed"] is False
        assert not grid_dir.exists()
        assert list(stamp.iterdir()) == []
        assert mesh_hash() == before
        expected = [(1, 0.25), (1, 0.5), (2, 0.25), (2, 0.5), (3, 0.25), (3, 0.5)]
        jobs = planned["plan"]["jobs"]
        assert [(job["point"]["steps"], job["point"]["scale"]) for job in jobs] == expected
        assert len({job["job_id"] for job in jobs}) == 6
        for job in jobs:
            assert job["job_id"] == sweep_job_id(
                planned["provider"],
                planned["provider_version"],
                job["params"],
                job["input_hashes"],
                job["seed"],
            )
            assert len(job["job_id"]) == 12 and all(char in "0123456789abcdef" for char in job["job_id"])
        again = tool("blinder_sweep", {"action": {"plan": grid_spec}, "timeout_s": 60})
        assert [job["job_id"] for job in again["plan"]["jobs"]] == [job["job_id"] for job in jobs]
        if nvidia_vram_mib() is None:
            assert any(item["code"] == "VRAM_UNKNOWN" for item in planned["warnings"]), planned
        else:
            assert all(item.get("code") != "VRAM_UNKNOWN" for item in planned["warnings"])

        started = tool("blinder_sweep", {"action": {"start": grid_spec}, "timeout_s": 180})
        assert started["ok"] is True and started["state"] == "finished", started
        assert started["counts"]["finished"] == 6 and started["counts"]["failed"] == 0, started
        assert started["contact_sheet"] is False
        assert mesh_hash() == before
        if nvidia_vram_mib() is None:
            assert any(item["code"] == "VRAM_UNKNOWN" for item in started["warnings"]), started
        points = [(row["point"]["steps"], row["point"]["scale"]) for row in started["results"]]
        assert points == expected, points
        assert [row["job_id"] for row in started["results"]] == [job["job_id"] for job in jobs]
        result_rows = sorted(jsonl(grid_dir / "results.jsonl"), key=lambda row: row["index"])
        assert [(row["point"]["steps"], row["point"]["scale"]) for row in result_rows] == expected
        assert [row["index"] for row in started["results"]] == list(range(6))
        assert (grid_dir / "sweep.json").is_file()
        assert (grid_dir / "jobs.jsonl").is_file()
        stored = json.loads((grid_dir / "sweep.json").read_text(encoding="utf-8"))
        assert isinstance(stored["spec_hash"], str) and len(stored["spec_hash"]) == 64
        assert stored["lengths"] == "metres"
        assert list(grid_dir.glob("sheet_*.png")) == []

        intervals = [interval(log_path(stamp, {"token": "grid", "steps": steps, "scale": scale})) for steps, scale in expected]
        intervals.sort()
        for earlier, later in zip(intervals, intervals[1:]):
            assert later[0] >= earlier[1] - 0.02, (earlier, later)

        ranked = tool("blinder_sweep", {"action": {"rank": {"sweep": str(grid_dir)}}, "timeout_s": 60})
        assert ranked["ok"] is True and ranked["contact_sheet"] is False and ranked["sheet"] is None, ranked
        assert [row["point"]["scale"] for row in ranked["rows"][:3]] == [0.5, 0.5, 0.5]
        assert [row["point"]["scale"] for row in ranked["rows"][3:]] == [0.25, 0.25, 0.25]
        top_ids = [row["job"] for row in ranked["rows"][:3]]
        assert top_ids == sorted(top_ids)
        large = 0.5 * (2.0 + math.sqrt(2.0)) / 3.0
        small = 0.25 * (2.0 + math.sqrt(2.0)) / 3.0
        assert abs(ranked["rows"][0]["metrics"]["scale_m"] - large) < 1e-9
        assert abs(ranked["rows"][3]["metrics"]["scale_m"] - small) < 1e-9
        assert ranked["rows"][0]["flags"] == ["mesh"]

        mismatch = tool("blinder_sweep", {"action": {"start": {
            **grid_spec,
            "params": {
                "steps": {"values": [1, 2]},
                "scale": {"values": [0.25, 0.5]},
                "sleep_s": 0.2,
                "token": "grid",
            },
            "resume_from": str(grid_dir),
        }}, "timeout_s": 60})
        assert mismatch["ok"] is False and mismatch["error"]["code"] == "SPEC_MISMATCH", mismatch
        for steps, scale in expected:
            assert start_count(log_path(stamp, {"token": "grid", "steps": steps, "scale": scale})) == 1

        by_index = {row["index"]: row for row in result_rows}
        kept = [by_index[index] for index in range(2, 6)]
        dropped = [by_index[index] for index in (0, 1)]
        mtimes = {}
        for row in kept:
            path = Path(row["paths"]["output"])
            mtimes[row["job_id"]] = path.stat().st_mtime_ns
        for row in dropped:
            Path(row["paths"]["output"]).unlink()
        resumed = tool("blinder_sweep", {
            "action": {"start": {**grid_spec, "resume_from": str(grid_dir)}},
            "timeout_s": 180,
        })
        assert resumed["ok"] is True and resumed["state"] == "finished", resumed
        events = jsonl(grid_dir / "jobs.jsonl")
        skipped = [event for event in events if event["event"] == "skipped"]
        requeued = [event for event in events if event["event"] == "requeued"]
        assert len(skipped) == 4 and len(requeued) == 2, (len(skipped), len(requeued))
        for row in kept:
            path = Path(row["paths"]["output"])
            assert path.is_file() and path.stat().st_mtime_ns == mtimes[row["job_id"]]
            assert start_count(log_path(stamp, row["point"])) == 1
        for row in dropped:
            assert Path(row["paths"]["output"]).is_file()
            assert start_count(log_path(stamp, row["point"])) == 2
        second = tool("blinder_sweep", {"action": {"resume": {"sweep": str(grid_dir)}}, "timeout_s": 60})
        assert second["ok"] is True and second["state"] == "finished", second
        for steps, scale in expected:
            assert start_count(log_path(stamp, {"token": "grid", "steps": steps, "scale": scale})) == (
                2 if (steps, scale) in {(1, 0.25), (1, 0.5)} else 1
            )

        cpu_dir = root / "cpu"
        cpu = tool("blinder_sweep", {"action": {"start": {
            "name": "cpu2",
            "provider": "fake_cpu",
            "output_dir": str(cpu_dir),
            "params": {
                "n": {"values": [1, 2]},
                "sleep_s": 0.5,
                "token": "cpu",
            },
        }}, "timeout_s": 60})
        assert cpu["ok"] is True and cpu["state"] == "finished", cpu
        cpu_intervals = [interval(log_path(stamp, {"token": "cpu", "n": n})) for n in (1, 2)]
        overlap = min(cpu_intervals[0][1], cpu_intervals[1][1]) - max(cpu_intervals[0][0], cpu_intervals[1][0])
        assert overlap > 0.05, cpu_intervals

        score_dir = root / "scores"
        scored = tool("blinder_sweep", {"action": {"start": {
            "name": "scores",
            "provider": "fake_cpu",
            "output_dir": str(score_dir),
            "params": {
                "format": "json",
                "score": {"values": [1.5, 4.0, 2.0]},
                "sleep_s": 0,
                "token": "score",
            },
        }}, "timeout_s": 60})
        assert scored["ok"] is True, scored
        score_rank = tool("blinder_sweep", {"action": {"rank": {"sweep": str(score_dir)}}, "timeout_s": 30})
        assert [row["score"] for row in score_rank["rows"]] == [4.0, 2.0, 1.5], score_rank
        assert score_rank["rows"][0]["flags"] == ["field"]

        too_big = root / "too-big"
        refused = tool("blinder_sweep", {"action": {"plan": {
            "name": "too-big",
            "provider": "fake_cpu",
            "output_dir": str(too_big),
            "params": {"n": {"values": list(range(100))}, "sleep_s": 0, "token": "big"},
        }}, "timeout_s": 30})
        assert refused["ok"] is False and refused["error"]["code"] == "PLAN_TOO_LARGE", refused
        assert not too_big.exists()

        wide_dir = root / "wide"
        wide = tool("blinder_sweep", {"action": {"start": {
            "name": "wide129",
            "provider": "fake_cpu",
            "output_dir": str(wide_dir),
            "limit": {"max_jobs": 200},
            "params": {
                "n": {"values": list(range(129))},
                "sleep_s": 0,
                "token": "wide",
                "format": "json",
            },
        }}, "timeout_s": 180})
        assert wide["ok"] is True and wide["state"] == "finished", wide
        assert wide["counts"]["total"] == 129 and wide["counts"]["finished"] == 129, wide
        wide_events = jsonl(wide_dir / "jobs.jsonl")
        submits = [event for event in wide_events if event["event"] in ("queued", "requeued")]
        assert [event["ordinal"] for event in submits] == list(range(1, 130))
        assert all(event["in_flight"] <= 128 for event in submits), max(event["in_flight"] for event in submits)
        index_129 = next(index for index, event in enumerate(wide_events) if event.get("ordinal") == 129)
        assert any(event.get("event") == "finished" for event in wide_events[:index_129])
        print(
            "sweep jobs %d gpu_gap %.3f cpu_overlap %.3f vram %s window %d"
            % (
                len(started["results"]),
                intervals[1][0] - intervals[0][1],
                overlap,
                "unknown" if nvidia_vram_mib() is None else "read",
                max(event["in_flight"] for event in submits),
            )
        )
    finally:
        client.close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: sweep_test.py <blinder>")
    run(sys.argv[1])

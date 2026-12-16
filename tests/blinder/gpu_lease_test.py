#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPU lease: one gpu/cuda/mps job at a time, CPU jobs still use the pool."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from agent_e2e_test import McpClient

WORKER = """
import json
import os
import pathlib
import time

request = json.loads(pathlib.Path("request.json").read_text(encoding="utf-8"))
params = request["parameters"]
token = params["token"]
root = pathlib.Path(os.environ["LEASE_DIR"])
root.mkdir(parents=True, exist_ok=True)
log = root / (token + ".log")
with log.open("a", encoding="utf-8") as handle:
    handle.write("start %.6f\\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
time.sleep(float(params.get("sleep_s", 0)))
with log.open("a", encoding="utf-8") as handle:
    handle.write("end %.6f\\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
pathlib.Path("out.bin").write_bytes(b"ok")
pathlib.Path("result.json").write_text(
    json.dumps({"version": 1, "artifacts": [{"type": "mesh", "path": "out.bin"}]}),
    encoding="utf-8",
)
"""


def run(binary, root):
    stamp = root / "stamps"
    stamp.mkdir()
    worker = root / "lease_worker.py"
    worker.write_text(WORKER, encoding="utf-8")
    parameters = {
        "type": "object",
        "additionalProperties": False,
        "required": ["token"],
        "properties": {
            "token": {"type": "string"},
            "sleep_s": {"type": "number", "minimum": 0, "maximum": 60},
        },
    }

    def provider(hardware, *, timeout_s=120, deterministic=False):
        spec = {
            "version": "1.0",
            "tasks": ["mesh"],
            "command": [sys.executable, str(worker)],
            "outputs": ["mesh"],
            "deterministic": deterministic,
            "timeout_s": timeout_s,
            "parameters": parameters,
        }
        if hardware is not None:
            spec["hardware"] = hardware
        return spec

    cache_dir = root / "cache"
    registry = root / "providers.json"
    registry.write_text(json.dumps({
        "version": 1,
        "cache_dir": str(cache_dir),
        "providers": {
            "gpu": provider("gpu"),
            "cpu": provider("cpu"),
            "cuda": provider("cuda"),
            "cache": provider("gpu", deterministic=True),
            "brief": provider("gpu", timeout_s=0.35),
        },
    }))
    os.environ["BLINDER_PROVIDERS"] = str(registry)
    os.environ["LEASE_DIR"] = str(stamp)
    client = McpClient(binary, "--no-python")

    def marks(token):
        path = stamp / f"{token}.log"
        if not path.is_file():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) != 2:
                continue
            try:
                rows.append((parts[0], float(parts[1])))
            except ValueError:
                continue
        return rows

    def moment(token, kind):
        found = [when for name, when in marks(token) if name == kind]
        assert found, (token, kind, marks(token))
        return found[-1]

    def wait_mark(token, kind, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(name == kind for name, _ in marks(token)):
                return
            time.sleep(0.02)
        raise AssertionError((token, kind, marks(token)))

    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, arguments):
            return client.tool("blinder_" + name, arguments)[0]

        def raw(name, arguments):
            return client.call("tools/call", {"name": "blinder_" + name, "arguments": arguments})["result"]

        def submit(provider_name, token, sleep_s):
            return tool("submit_job", {
                "provider": provider_name,
                "task": "mesh",
                "parameters": {"token": token, "sleep_s": sleep_s},
            })

        def status(job_id):
            return tool("job_status", {"job_id": job_id})

        def finish(job_id, timeout=15):
            deadline = time.monotonic() + timeout
            last = None
            while time.monotonic() < deadline:
                last = status(job_id)
                if last["state"] not in ("running", "queued"):
                    return last
                time.sleep(0.02)
            raise AssertionError(last)

        def observe_queued(waiter_id, holder_id):
            deadline = time.monotonic() + 8
            last = None
            while time.monotonic() < deadline:
                waiter = status(waiter_id)
                holder = status(holder_id)
                last = (waiter, holder)
                if (waiter["state"] == "queued" and waiter["lease"] is None
                        and holder["state"] == "running" and holder["lease"] == "gpu"
                        and isinstance(waiter["queued_ms"], int)):
                    return waiter, holder
                if waiter["state"] not in ("queued", "running") or holder["state"] not in ("queued", "running"):
                    break
                time.sleep(0.02)
            raise AssertionError(f"waiter was not queued behind the holder: {last}")

        catalog = tool("providers", {})["providers"]
        assert catalog["gpu"]["hardware"] == "gpu"
        assert catalog["cuda"]["hardware"] == "cuda"
        assert catalog["cpu"]["hardware"] == "cpu"
        assert catalog["cache"]["deterministic"] is True

        first = submit("gpu", "serial-a", 0.6)
        second = submit("gpu", "serial-b", 0.05)
        queued, holder = observe_queued(second["job_id"], first["job_id"])
        assert queued["lease"] is None and holder["lease"] == "gpu"
        done_a = finish(first["job_id"])
        done_b = finish(second["job_id"])
        assert done_a["state"] == "completed" and done_b["state"] == "completed", (done_a, done_b)
        assert done_a["lease"] is None and done_b["lease"] is None
        assert isinstance(done_b["queued_ms"], int) and done_b["queued_ms"] >= 200
        serial_gap = moment("serial-b", "start") - moment("serial-a", "end")
        assert serial_gap >= -0.02, serial_gap

        gpu_job = submit("gpu", "overlap-gpu", 0.8)
        wait_mark("overlap-gpu", "start")
        cpu_job = submit("cpu", "overlap-cpu", 0.05)
        wait_mark("overlap-cpu", "start")
        overlap = status(gpu_job["job_id"])
        assert overlap["state"] == "running" and overlap["lease"] == "gpu", overlap
        cpu_live = status(cpu_job["job_id"])
        assert cpu_live["lease"] is None, cpu_live
        finish(cpu_job["job_id"])
        finish(gpu_job["job_id"])
        assert moment("overlap-cpu", "start") > moment("overlap-gpu", "start")
        assert moment("overlap-cpu", "end") < moment("overlap-gpu", "end")

        cuda_holder = submit("gpu", "cuda-holder", 0.6)
        wait_mark("cuda-holder", "start")
        cuda_waiter = submit("cuda", "cuda-waiter", 0.05)
        observe_queued(cuda_waiter["job_id"], cuda_holder["job_id"])
        finish(cuda_holder["job_id"])
        finish(cuda_waiter["job_id"])
        cuda_gap = moment("cuda-waiter", "start") - moment("cuda-holder", "end")
        assert cuda_gap >= -0.02, cuda_gap

        holder_job = submit("gpu", "drop-holder", 0.7)
        waiter_job = submit("gpu", "drop-waiter", 5)
        observe_queued(waiter_job["job_id"], holder_job["job_id"])
        cancelled = tool("cancel_job", {"job_id": waiter_job["job_id"]})
        assert cancelled["state"] == "cancelled" and cancelled["lease"] is None, cancelled
        follow = submit("gpu", "drop-follow", 0.05)
        finish(holder_job["job_id"])
        followed = finish(follow["job_id"])
        assert followed["state"] == "completed", followed
        assert marks("drop-waiter") == []
        assert not (cache_dir / waiter_job["job_id"]).exists()
        follow_gap = moment("drop-follow", "start") - moment("drop-holder", "end")
        assert -0.02 <= follow_gap < 3.0, follow_gap

        blockers = [submit("cpu", "block-a", 2.0), submit("cpu", "block-b", 2.0)]
        wait_mark("block-a", "start")
        wait_mark("block-b", "start")
        parked = submit("gpu", "parked-holder", 5)
        released = submit("gpu", "parked-next", 0.05)
        moved = tool("cancel_job", {"job_id": parked["job_id"]})
        assert moved["state"] == "cancelled", moved
        assert not (stamp / "parked-holder.log").exists()
        released_status = status(released["job_id"])
        assert released_status["lease"] == "gpu", released_status
        finish(released["job_id"])
        for job in blockers:
            assert finish(job["job_id"])["state"] == "completed", job
        assert marks("parked-holder") == []
        cpu_end = min(moment("block-a", "end"), moment("block-b", "end"))
        assert moment("parked-next", "start") < cpu_end + 2.0

        blocker = submit("gpu", "timeout-hold", 0.8)
        wait_mark("timeout-hold", "start")
        quick = submit("brief", "timeout-quick", 0.05)
        quick_done = finish(quick["job_id"])
        finish(blocker["job_id"])
        assert quick_done["state"] == "completed", quick_done
        assert quick_done["queued_ms"] >= 500, quick_done
        assert moment("timeout-quick", "start") >= moment("timeout-hold", "end") - 0.02

        cached_first = finish(submit("cache", "cache-hit", 0.05)["job_id"])
        assert cached_first["state"] == "completed" and cached_first["cached"] is False, cached_first
        assert sum(name == "start" for name, _ in marks("cache-hit")) == 1
        long_job = submit("gpu", "cache-blocker", 3.0)
        wait_mark("cache-blocker", "start")
        started = time.monotonic()
        cached_second = finish(submit("cache", "cache-hit", 0.05)["job_id"], timeout=1.5)
        assert time.monotonic() - started < 1.5
        assert cached_second["cached"] is True, cached_second
        assert cached_second["job_id"] == cached_first["job_id"]
        assert cached_second["lease"] is None
        assert sum(name == "start" for name, _ in marks("cache-hit")) == 1
        still = status(long_job["job_id"])
        assert still["state"] == "running" and still["lease"] == "gpu", still
        tool("cancel_job", {"job_id": long_job["job_id"]})
        assert finish(long_job["job_id"])["state"] == "cancelled"

        cap = submit("gpu", "cap", 60)
        wait_mark("cap", "start")
        assert status(cap["job_id"])["state"] == "running"
        ids = [cap["job_id"]]
        for _ in range(127):
            ids.append(submit("gpu", "cap", 60)["job_id"])
        assert len(set(ids)) == 128
        assert status(cap["job_id"])["state"] == "running"
        assert sum(name == "start" for name, _ in marks("cap")) == 1
        rejected = raw("submit_job", {
            "provider": "gpu",
            "task": "mesh",
            "parameters": {"token": "cap", "sleep_s": 60},
        })
        assert rejected["isError"] and "Provider queue is full" in rejected["content"][0]["text"]
        queued_id = ids[-1]
        assert status(queued_id)["state"] == "queued"
        assert not (cache_dir / queued_id).exists()
        for job_id in ids[1:]:
            dropped = tool("cancel_job", {"job_id": job_id})
            assert dropped["state"] == "cancelled", dropped
        tool("cancel_job", {"job_id": cap["job_id"]})
        assert finish(cap["job_id"])["state"] == "cancelled"
        time.sleep(0.3)
        assert sum(name == "start" for name, _ in marks("cap")) == 1

        print(
            f"gpu_lease serial_gap_s {serial_gap:.3f}"
            f" cuda_gap_s {cuda_gap:.3f}"
            f" follow_gap_s {follow_gap:.3f}"
            f" quick_queued_ms {quick_done['queued_ms']}"
        )
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(args.binary, Path(tmp))

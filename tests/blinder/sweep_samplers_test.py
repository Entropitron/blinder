#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Determinism, bounds, and stratification for blinder_sweep samplers."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SWEEP_SAMPLERS_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math
    import os
    import sys

    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())

    def plan(design, params, *, seed=7, samples=8, name="samp"):
        body = {
            "name": name,
            "provider": "fake_cpu",
            "design": design,
            "seed": seed,
            "params": params,
            "limit": {"max_jobs": 64},
        }
        if design != "grid":
            body["samples"] = samples
        report = worker.dispatch("sweep.run", {"action": {"plan": body}})
        if not report.get("ok"):
            raise SystemExit(report)
        return [job["params"] for job in report["plan"]["jobs"]]

    axes = {
        "scale": {"range": {"min": 0.25, "max": 1.25}},
        "gain": {"range": {"from": 1.0, "to": 100.0, "scale": "log"}},
        "steps": {"range": {"from": 2, "to": 8}},
        "mode": {"values": ["draft", "beauty", "final"]},
        "token": "sampler",
    }

    grid = plan("grid", {
        "steps": {"values": [1, 2, 3]},
        "scale": {"values": [0.25, 0.5]},
        "token": "grid",
    }, name="grid")
    if len(grid) != 6:
        raise SystemExit(grid)
    if [row["steps"] for row in grid] != [1, 1, 2, 2, 3, 3]:
        raise SystemExit(grid)
    if [row["scale"] for row in grid] != [0.25, 0.5, 0.25, 0.5, 0.25, 0.5]:
        raise SystemExit(grid)

    results = {}
    for design in ("random", "lhs", "sobol"):
        first = plan(design, axes, seed=11, samples=8, name=design + "a")
        second = plan(design, axes, seed=11, samples=8, name=design + "b")
        other = plan(design, axes, seed=12, samples=8, name=design + "c")
        if first != second:
            raise SystemExit({design: "seed was not deterministic", "first": first, "second": second})
        if first == other:
            raise SystemExit({design: "different seeds produced the same points", "points": first})
        if len(first) != 8:
            raise SystemExit({design: first})
        for point in first:
            if point["token"] != "sampler":
                raise SystemExit(point)
            if not (0.25 <= float(point["scale"]) <= 1.25):
                raise SystemExit(point)
            if not (1.0 <= float(point["gain"]) <= 100.0):
                raise SystemExit(point)
            if point["steps"] not in {2, 3, 4, 5, 6, 7, 8} or not isinstance(point["steps"], int):
                raise SystemExit(point)
            if point["mode"] not in {"draft", "beauty", "final"}:
                raise SystemExit(point)
        results[design] = first

    lhs_points = results["lhs"]
    scale_bins = []
    gain_bins = []
    for point in lhs_points:
        scale_u = (float(point["scale"]) - 0.25) / (1.25 - 0.25)
        gain_u = (math.log(float(point["gain"])) - math.log(1.0)) / (math.log(100.0) - math.log(1.0))
        scale_bins.append(min(int(scale_u * 8), 7))
        gain_bins.append(min(int(gain_u * 8), 7))
    if sorted(scale_bins) != list(range(8)) or sorted(gain_bins) != list(range(8)):
        raise SystemExit({"lhs_scale_bins": scale_bins, "lhs_gain_bins": gain_bins, "points": lhs_points})

    sobol_points = results["sobol"]
    sobol_keys = {(round(float(p["scale"]), 12), round(float(p["gain"]), 12), p["steps"], p["mode"]) for p in sobol_points}
    if len(sobol_keys) != len(sobol_points):
        raise SystemExit({"sobol_duplicates": sobol_points})
    scale_span = max(float(p["scale"]) for p in sobol_points) - min(float(p["scale"]) for p in sobol_points)
    gain_span = max(float(p["gain"]) for p in sobol_points) - min(float(p["gain"]) for p in sobol_points)
    if scale_span < 0.4 or gain_span < 20.0:
        raise SystemExit({"sobol_scale_span": scale_span, "sobol_gain_span": gain_span, "points": sobol_points})

    missing = worker.dispatch("sweep.run", {"action": {"plan": {
        "name": "nosamples",
        "provider": "fake_cpu",
        "design": "lhs",
        "params": {"scale": {"range": {"min": 0.0, "max": 1.0}}},
    }}})
    if missing.get("ok") is not False or missing.get("error", {}).get("code") != "INVALID_PARAM":
        raise SystemExit(missing)

    print("BLINDER_SWEEP_SAMPLERS_JSON:" + json.dumps({
        "grid": len(grid),
        "random": len(results["random"]),
        "lhs": len(results["lhs"]),
        "sobol": len(results["sobol"]),
        "lhs_scale_bins": scale_bins,
        "sobol_scale_span": scale_span,
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_sweep_samplers_") as tmp:
        script_path = os.path.join(tmp, "fake_provider.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write("raise SystemExit('plan does not run the provider')\n")
        registry = os.path.join(tmp, "providers.json")
        with open(registry, "w", encoding="utf-8") as handle:
            json.dump({
                "version": 1,
                "cache_dir": os.path.join(tmp, "cache"),
                "providers": {
                    "fake_cpu": {
                        "version": "1.0",
                        "tasks": ["mesh"],
                        "command": [sys.executable, script_path],
                        "outputs": ["mesh"],
                        "deterministic": True,
                        "timeout_s": 30,
                        "hardware": "cpu",
                        "parameters": {
                            "type": "object",
                            "additionalProperties": True,
                            "properties": {},
                        },
                    }
                },
            }, handle)
        inner = os.path.join(tmp, "sweep_samplers.py")
        with open(inner, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        env = os.environ.copy()
        env["BLINDER_PROVIDERS"] = registry
        proc = subprocess.run(
            [args.blinder, "--python", inner],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"sweep samplers test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] sweep_samplers grid={payload['grid']} random={payload['random']} "
        f"lhs={payload['lhs']} sobol={payload['sobol']} "
        f"lhs_bins={payload['lhs_scale_bins']} sobol_span={payload['sobol_scale_span']:.3f}"
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""detail_smooth's umbrella matches a scatter average, including the threaded path.

Runs inside Blinder so numpy is the build's numpy. System python is not required
to have it.

Usage:
    python3 tests/blinder/umbrella_speed_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
import textwrap


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    script = textwrap.dedent(
        """
        import os

        import numpy as np

        from blinder.sculpt.mesh import _umbrella_threads, lowpass, lowpass_many, umbrella_once


        def reference(positions, offsets, neighbors):
            counts = np.diff(offsets)
            summed = np.zeros_like(positions)
            if len(neighbors):
                src = np.repeat(np.arange(positions.shape[0], dtype=np.int32), counts)
                np.add.at(summed, src, positions[neighbors])
            out = positions.copy()
            mask = counts > 0
            out[mask] = summed[mask] / counts[mask, None]
            return out


        def graph(vertex_count, seed):
            rng = np.random.default_rng(seed)
            counts = rng.integers(0, 7, size=vertex_count).astype(np.int32)
            offsets = np.zeros(vertex_count + 1, dtype=np.int32)
            offsets[1:] = np.cumsum(counts)
            neighbors = rng.integers(0, vertex_count, size=int(offsets[-1]), dtype=np.int32)
            positions = rng.normal(size=(vertex_count, 3))
            return positions, offsets, neighbors


        def check(positions, offsets, neighbors, steps):
            once = umbrella_once(positions, offsets, neighbors)
            ref = reference(positions, offsets, neighbors)
            assert once.shape == ref.shape
            assert np.array_equal(once, ref), float(np.max(np.abs(once - ref)))
            current = positions
            for _ in range(steps):
                current = reference(current, offsets, neighbors)
            assert np.array_equal(lowpass(positions, offsets, neighbors, steps), current)


        assert _umbrella_threads(100) == 1
        assert _umbrella_threads(9000) == min(4, os.cpu_count() or 1)

        positions, offsets, neighbors = graph(40, 1)
        check(positions, offsets, neighbors, 5)
        many = lowpass_many(positions, offsets, neighbors, {0, 2, 5})
        assert np.array_equal(many[0], positions)
        assert np.array_equal(many[2], lowpass(positions, offsets, neighbors, 2))
        assert np.array_equal(many[5], lowpass(positions, offsets, neighbors, 5))

        empty = np.zeros((3, 3))
        offsets0 = np.zeros(4, dtype=np.int32)
        neighbors0 = np.zeros((0,), dtype=np.int32)
        assert np.array_equal(umbrella_once(empty, offsets0, neighbors0), empty)
        assert np.array_equal(lowpass(empty, offsets0, neighbors0, 0), empty)

        big, big_offsets, big_neighbors = graph(9000, 2)
        check(big, big_offsets, big_neighbors, 2)
        print("umbrella_speed_test: ok")
        """
    ).lstrip("\n")
    with tempfile.TemporaryDirectory(prefix="umbrella-speed-") as tmp:
        path = os.path.join(tmp, "script.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(script)
        proc = subprocess.run(
            [args.blinder_bin, "--background", "--python-exit-code", "1", "--python", path],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0 or "umbrella_speed_test: ok" not in proc.stdout:
        raise SystemExit(
            f"umbrella_speed_test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    print("umbrella_speed_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

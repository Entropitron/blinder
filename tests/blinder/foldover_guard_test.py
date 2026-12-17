#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Slivers do not veto a sculpt step, and a far displacement sample does not set scale_m.

Runs inside Blinder so numpy is the build's numpy. System python is not required
to have it.

Usage:
    python3 tests/blinder/foldover_guard_test.py /path/to/blinder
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
        import numpy as np

        from mathutils.bvhtree import BVHTree

        from blinder.sculpt.bake import _displacement_peak, _signed_distance
        from blinder.sculpt.guards import clamp_foldovers, new_foldovers

        def triangle(origin, flip=False):
            z = -1.0 if flip else 1.0
            return np.array(
                [origin, origin + np.array([1.0, 0.0, 0.0]), origin + np.array([0.0, z, 0.0])],
                dtype=np.float64,
            )

        big_a = triangle(np.array([0.0, 0.0, 0.0]))
        big_b = triangle(np.array([3.0, 0.0, 0.0]))
        sliver = np.array([[6.0, 0.0, 0.0], [6.001, 0.0, 0.0], [6.0005, 1e-8, 0.0]], dtype=np.float64)
        start = np.vstack([big_a, big_b, sliver])
        flipped_sliver = sliver.copy()
        flipped_sliver[2, 1] = -1e-8
        proposed = np.vstack([big_a, big_b, flipped_sliver])
        triangles = np.arange(9, dtype=np.int64).reshape(3, 3)
        assert new_foldovers(start, proposed, triangles) == 0
        clamped, scale = clamp_foldovers(start, start, proposed, triangles)
        assert scale == 1.0, scale
        assert np.allclose(clamped, proposed)

        flipped_big = big_a.copy()
        flipped_big[2, 1] = -1.0
        proposed_big = np.vstack([flipped_big, big_b, sliver])
        assert new_foldovers(start, proposed_big, triangles) == 1
        _clamped_big, big_scale = clamp_foldovers(start, start, proposed_big, triangles)
        assert big_scale < 1.0, big_scale
        assert new_foldovers(start, _clamped_big, triangles) == 0

        # A 7 mm move of a clean face, and a thin fin that is still above the
        # sliver cutoff. The fin's height is about 0.004 of its own step, so a
        # global scale would shrink the 7 mm move to a few hundredths of a
        # millimetre. The clean face keeps 7 mm. The fin is held back.
        body = triangle(np.array([0.0, 0.0, 0.0]))
        copies = [triangle(np.array([float(i) * 2.0, 4.0, 0.0])) for i in range(8)]
        fin = np.array(
            [[20.0, 0.0, 0.0], [21.0, 0.0, 0.0], [20.5, 2.0e-4, 0.0]],
            dtype=np.float64,
        )
        posed = np.vstack([body, *copies, fin])
        faces = np.arange(posed.shape[0], dtype=np.int64).reshape(-1, 3)
        moved = posed.copy()
        moved[:3, 2] += 0.007
        moved[-1, 1] = -0.05
        assert new_foldovers(posed, moved, faces) == 1, new_foldovers(posed, moved, faces)
        kept, fin_scale = clamp_foldovers(posed, posed, moved, faces)
        assert fin_scale < 0.02, fin_scale
        assert np.allclose(kept[:3], moved[:3], atol=1e-9), kept[:3]
        assert new_foldovers(posed, kept, faces) == 0

        trusted = np.array([0.001, 0.0018, 0.002], dtype=np.float64)
        peak, rejected = _displacement_peak(trusted, np.array([True, True, True]))
        assert abs(peak - 0.002) < 1e-12, peak
        assert rejected == 0
        mixed = np.array([0.001, 0.002, 0.68], dtype=np.float64)
        peak, rejected = _displacement_peak(mixed, np.array([True, True, False]))
        assert abs(peak - 0.002) < 1e-12, peak
        assert rejected == 1
        bulk = np.concatenate([np.full(1000, 0.0018), [0.68]])
        peak, rejected = _displacement_peak(bulk, np.ones(bulk.shape[0], dtype=bool))
        assert peak < 0.01, peak
        assert rejected == 0

        # A sample on the +Z face of a 1 m cube, normal pointing outward.
        # The outward ray misses. The inward ray starts just inside and hits
        # the opposite face about 1 m away. Trusting that hit makes scale_m
        # about 2. The nearest face is the one the sample sits on.
        half = 0.5
        corners = [
            (-half, -half, -half), (half, -half, -half), (half, half, -half), (-half, half, -half),
            (-half, -half, half), (half, -half, half), (half, half, half), (-half, half, half),
        ]
        faces = [
            (0, 2, 1), (0, 3, 2),
            (4, 5, 6), (4, 6, 7),
            (0, 1, 5), (0, 5, 4),
            (1, 2, 6), (1, 6, 5),
            (2, 3, 7), (2, 7, 6),
            (3, 0, 4), (3, 4, 7),
        ]
        cube = BVHTree.FromPolygons(corners, faces, all_triangles=True)
        on_face = np.array([0.0, 0.0, half], dtype=np.float64)
        outward = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        signed, ok = _signed_distance(on_face, outward, cube)
        assert ok, signed
        assert abs(signed) < 0.05, signed
        outside = np.array([0.0, 0.0, 0.53], dtype=np.float64)
        toward = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        short, short_ok = _signed_distance(outside, toward, cube)
        assert short_ok
        assert abs(abs(short) - 0.03) < 0.01, short
        print("foldover_guard_test: ok")
        """
    ).lstrip("\n")
    with tempfile.TemporaryDirectory(prefix="foldover-guard-") as tmp:
        path = os.path.join(tmp, "script.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(script)
        proc = subprocess.run(
            [args.blinder_bin, "--background", "--python-exit-code", "1", "--python", path],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0 or "foldover_guard_test: ok" not in proc.stdout:
        raise SystemExit(
            f"foldover_guard_test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    print("foldover_guard_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

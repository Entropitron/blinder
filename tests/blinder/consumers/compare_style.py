# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure the displayed sRGB palette, ink pass and relighting, without an external PNG dependency."""

import json
from pathlib import Path
import sys

import numpy as np
from blinder.render import _load_rgba


def pulse_rate(before, current, after):
    """One-frame sRGB reversals on stable portable bands, not a motion-vector metric."""
    a, b, c = before[0], current[0], after[0]
    covered = (a[..., 3] > 0) & (b[..., 3] > 0) & (c[..., 3] > 0)
    # Exclude the moving silhouette and require a stable base band at the center.
    mask = np.lib.stride_tricks.sliding_window_view(covered, (7, 7)).all(axis=(-2, -1))
    mask &= ((a == b).all(axis=2) & (b == c).all(axis=2))[3:-3, 3:-3]
    assert mask.sum() > 1000
    x, y, z = [frame[1][3:-3, 3:-3, :3][mask] for frame in (before, current, after)]
    # Ignore sustained lighting changes. A moving highlight or a band that
    # genuinely changes back can still score here; bound the fraction, not zero.
    steady = abs(x - z).max(axis=1) <= 12
    assert steady.sum() > 500
    return (abs(x[steady] - y[steady]).max(axis=1) > 32).mean()


def compare(root):
    styles = json.loads((root / "styled/delivery.json").read_text())["style_bakes"]
    palette = np.array([color for material in styles.values() for color in material["bands_u8"]])
    ink = np.rint(np.array(styles["Wool"]["outline"]["color"]) * 255)
    errors, strokes, pulses = [], [], []
    for clip in ("Walk", "Wave"):
        def pair(index):
            return [np.rint(255 * _load_rgba(str(root / mode / f"{clip}{index}.png"))).astype(np.int16)
                    for mode in ("portable", "dynamic")]

        start = pair(0)
        recent = []
        for i in range(25):
            a, b = pair(i)
            recent = [*recent[-2:], (a, b)]
            if i >= 2:
                pulses.append(pulse_rate(*recent))
            if i == 13:
                bad = recent[1][1].copy()
                bad[..., :3] = [255, 0, 255]
                assert pulse_rate(recent[0], (recent[1][0], bad), recent[2]) > .5
            body, outlined = a[..., 3] > 0, b[..., 3] > 0
            extra = outlined & ~body
            assert body.sum() > 25000 and not np.any(body & ~outlined)
            strokes.append(extra.sum())
            assert 1000 < strokes[-1] < 2300 and np.max(abs(b[extra, :3] - ink)) <= 5
            colors = np.unique(a[body, :3], axis=0)
            assert 23 <= len(colors) <= len(palette)
            errors.append(abs(colors[:, None] - palette).max(axis=2).min(axis=1).max())
        for sample in (pair(24), pair(26)):
            assert all(np.count_nonzero(x - y) <= 16 for x, y in zip(start, sample))
        flat, lit = pair(25)
        assert np.array_equal(start[0], flat)
        mask = lit[..., 3] > 0
        response = abs(lit[mask, :3] - start[1][mask, :3]).mean()
        print(clip, "fixed-pose dynamic light response (mean byte change):", response)
        assert response > 15
    print("Nearest portable band max byte error:", max(errors), "outer ink pixels:", min(strokes), max(strokes))
    print("Peak stable-interior pulse fraction:", max(pulses))
    assert max(pulses) < .09
    assert max(errors) <= 5


compare(Path(sys.argv[-1]))

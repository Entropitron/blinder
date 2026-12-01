#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Entropitron
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Procedural SVG/PNG logo generator for Blinder (perspective rounded cube + Geist Mono wordmark)."""

from __future__ import annotations

import argparse
import math
import os

import cairosvg
import numpy as np
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

DEFAULT_FONT_PATH = "/usr/share/fonts/truetype/sand-box/google/Geist Mono/GeistMono-VariableFont_wght.ttf"


def _load_font(font_path: str):
    font = TTFont(font_path)
    if "fvar" in font:
        font = instantiateVariableFont(font, {"wght": 560})
    return font, font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm


def hull(P):
    P = sorted(map(tuple, P))

    def cr(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo = []
    up = []
    for p in P:
        while len(lo) >= 2 and cr(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(P):
        while len(up) >= 2 and cr(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def build(
    name: str,
    yaw: float,
    pitch: float,
    roll: float,
    dist: float,
    stroke: float,
    radius: float,
    *,
    W: int = 1600,
    H: int = 900,
    fg: str = "#FFFFFF",
    bg: str = "#000000",
    font_path: str = DEFAULT_FONT_PATH,
) -> None:
    _font, gs, cmap, upm = _load_font(font_path)

    V = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)
    cam = dist * np.array(
        [math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)]
    )
    fwd = -cam / np.linalg.norm(cam)
    right = np.cross(fwd, [0, 1, 0])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    R = np.stack([right, up, fwd])
    c, s = math.cos(roll), math.sin(roll)

    def pr(p):
        q = R @ (np.asarray(p, float) - cam)
        x, y = q[0] / q[2], q[1] / q[2]
        return np.array([x * c - y * s, x * s + y * c])

    P2 = np.array([pr(v) for v in V])
    mn, mx = P2.min(0), P2.max(0)
    sc = H * 0.60 / max(mx - mn)
    x0 = W * 0.07

    def S(p):
        q = pr(p)
        return np.array([(q[0] - mn[0]) * sc + x0, H / 2 - (q[1] - (mn[1] + mx[1]) / 2) * sc])

    SV = [S(v) for v in V]
    near = int(np.argmin([np.linalg.norm(v - cam) for v in V]))
    nb = [i for i in range(8) if np.sum(np.abs(V[i] - V[near])) == 2]
    H2 = hull([tuple(p) for p in SV])

    # Rounded silhouette.
    d = ""
    mids = {}
    n = len(H2)
    for i in range(n):
        p0 = np.array(H2[i - 1])
        v = np.array(H2[i])
        p1 = np.array(H2[(i + 1) % n])
        a = v + (p0 - v) / np.linalg.norm(p0 - v) * radius
        b = v + (p1 - v) / np.linalg.norm(p1 - v) * radius
        d += ("M" if i == 0 else "L") + f"{a[0]:.2f},{a[1]:.2f} Q{v[0]:.2f},{v[1]:.2f} {b[0]:.2f},{b[1]:.2f} "
        mids[H2[i]] = 0.25 * a + 0.5 * v + 0.25 * b
    d += "Z"

    ctr = SV[near]
    ylines = ""
    for j in nb:
        key = min(mids, key=lambda k: np.linalg.norm(np.array(k) - SV[j]))
        m = mids[key]
        ylines += f'<path d="M{ctr[0]:.2f},{ctr[1]:.2f} L{m[0]:.2f},{m[1]:.2f}"/>'

    # Side faces through near vertex.
    vn = V[near]
    best = None
    for ax in (0, 2):
        nrm = np.zeros(3)
        nrm[ax] = vn[ax]
        cen = S(nrm)
        if best is None or cen[0] > best[1][0]:
            best = (ax, cen, nrm)
    ax, cen, nrm = best
    ua = 2 if ax == 0 else 0
    e = np.zeros(3)
    e[ua] = 1
    if S(nrm + 0.5 * e)[0] < S(nrm)[0]:
        e = -e
    yv = np.array([0, 1.0, 0])
    sz = 0.42
    ch = [S(nrm + e * (-sz * 0.8) + yv * sz), S(nrm + e * (sz * 0.7)), S(nrm + e * (-sz * 0.8) - yv * sz)]
    chev = "M" + " L".join(f"{p[0]:.2f},{p[1]:.2f}" for p in ch)

    cr = max(p[0] for p in SV)
    size = H * 0.20
    k = size / upm
    tx = cr + H * 0.10
    ty = H / 2 + size * 0.36
    pen = SVGPathPen(gs)
    x = 0
    for t in "blinder":
        g = cmap[ord(t)]
        gs[g].draw(TransformPen(pen, (k, 0, 0, -k, tx + x * k, ty)))
        x += gs[g].width
    adv = gs[cmap[ord("n")]].width * k
    cur = (tx + x * k + adv * 0.12, ty - size * 0.74, adv * 0.62, size * 0.92)
    body = (
        f'<g fill="none" stroke="{fg}" stroke-width="{stroke}" stroke-linejoin="round" stroke-linecap="round">'
        f'<path d="{d}"/>{ylines}<path d="{chev}"/></g>\n'
        f'<path d="{pen.getCommands()}" fill="{fg}"/>'
        f'<rect x="{cur[0]:.2f}" y="{cur[1]:.2f}" width="{cur[2]:.2f}" height="{cur[3]:.2f}" fill="{fg}"/>'
    )
    head = f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
    os.makedirs(os.path.dirname(os.path.abspath(name)), exist_ok=True)
    with open(f"{name}-transparent.svg", "w", encoding="utf-8") as fh:
        fh.write(head + body + "</svg>")
    svg = head + f'<rect width="100%" height="100%" fill="{bg}"/>' + body + "</svg>"
    with open(f"{name}.svg", "w", encoding="utf-8") as fh:
        fh.write(svg)
    cairosvg.svg2png(bytestring=svg.encode(), write_to=f"{name}.png")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Blinder perspective cube + Geist Mono logo variants.")
    parser.add_argument(
        "--out-dir",
        default=os.path.dirname(os.path.abspath(__file__)),
        help="Output directory for generated SVG/PNG files.",
    )
    parser.add_argument(
        "--font",
        default=DEFAULT_FONT_PATH,
        help="Path to GeistMono variable TTF font.",
    )
    args = parser.parse_args()

    r = math.radians
    prefix = os.path.join(args.out_dir, "blinder-cube-v4-")
    build(prefix + "A", r(35), r(28), r(-13), 5.0, 20, 34, font_path=args.font)
    build(prefix + "B", r(28), r(34), r(14), 4.2, 20, 40, font_path=args.font)
    build(prefix + "C", r(40), r(22), r(-20), 4.6, 24, 46, font_path=args.font)
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

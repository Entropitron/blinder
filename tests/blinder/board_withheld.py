#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional offline check: python3 tests/blinder/board_withheld.py <binary> <photo_dir>

Leave each named sample photograph out of the lens fit. Solve that pose with
OpenCV and blinder_pose_board from the same 34 corners, then score both
against the eight excluded corners. This optional script needs cv2 and
numpy. No images are fetched. Square size is one grid step, not a
measured length.
"""

import argparse
from pathlib import Path

import cv2
import numpy as np

from agent_e2e_test import McpClient
from board_photos import HINTS, HOLDOUT, stats, withheld_views


# OpenCV uses integer pixel centers; Blinder uses half-integers.
HALF = 0.5


def corners(path):
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None or image.shape[1] != 640 or image.shape[0] != 480:
        raise SystemExit(f"{path.name}: expected a 640x480 photograph")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    flags = cv2.CALIB_CB_ADAPTIVE_THRESH + cv2.CALIB_CB_NORMALIZE_IMAGE
    found, detected = cv2.findChessboardCorners(gray, (7, 6), flags)
    if not found or detected is None or len(detected) != 42:
        raise SystemExit(f"{path.name}: OpenCV did not find 42 inner corners")
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
    refined = cv2.cornerSubPix(gray, detected, (11, 11), (-1, -1), criteria)
    return [[float(x) + HALF, float(y) + HALF] for x, y in refined.reshape(-1, 2)]


def camera(intrinsics, distortion):
    matrix = np.array([
        [intrinsics["fx"], intrinsics.get("skew", 0.0), intrinsics["cx"]],
        [0.0, intrinsics["fy"], intrinsics["cy"]],
        [0.0, 0.0, 1.0],
    ], dtype=float)
    coeff = np.array([distortion[key] for key in ("k1", "k2", "p1", "p2", "k3")], dtype=float)
    return matrix, coeff


def project(obj, rvec, tvec, matrix, coeff):
    predicted, _ = cv2.projectPoints(np.asarray(obj, float), np.asarray(rvec, float),
                                     np.asarray(tvec, float), matrix, coeff)
    return predicted.reshape(-1, 2)


def check(client, photos):
    observations = {name: dict(enumerate(corners(photos / f"{name}.jpg"))) for name in HINTS}
    agreement = []
    errors = {False: [], True: []}
    held_obj = np.array([[i % 7, i // 7, 0] for i in HOLDOUT], float)
    for free, view, model, pose in withheld_views(client, observations):
        name = view["name"]
        matrix, coeff = camera(model["intrinsics"], model["distortion"])
        obj = np.array([[x, y, 0] for x, y in view["board_xy"]], float)
        ok, rvec, tvec = cv2.solvePnP(obj, np.asarray(view["pixels"]), matrix, coeff)
        assert ok, name
        reference = project(held_obj, rvec, tvec, matrix, coeff)
        rotation, _ = cv2.Rodrigues(np.asarray(pose["rotation"]))
        predicted = project(held_obj, rotation, pose["translation"], matrix, coeff)
        target = np.array([observations[name][i] for i in HOLDOUT])
        agreement.extend(np.linalg.norm(reference - predicted, axis=1).tolist())
        errors[free].extend(np.linalg.norm(predicted - target, axis=1).tolist())
    for free, values in errors.items():
        assert len(values) == len(HINTS) * len(HOLDOUT)
        assert stats("Estimated center" if free else "Fixed center", values) < .35
        assert max(values) < 1.
    stats(f"Pose agreement with OpenCV {cv2.__version__}", agreement)
    print(f"Peak difference: {max(agreement):.3g} px")
    assert max(agreement) < .001


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("photo_dir", type=Path)
    args = parser.parse_args()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        check(client, args.photo_dir.resolve())
    finally:
        client.close()


if __name__ == "__main__":
    main()

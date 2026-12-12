#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reference alignment: scale/translation, masks, edges, overlays, cameras.

Usage:
    python3 tests/blinder/reference_fit_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import textwrap


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def test_reference_fit(blinder_bin: str) -> None:
    module_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder"))
    if not os.path.isfile(os.path.join(module_dir, "reference_fit.py")):
        raise AssertionError(f"missing reference_fit.py under {module_dir}")
    tmp = tempfile.mkdtemp(prefix="blinder_reference_fit_")
    script_path = os.path.join(tmp, "script.py")
    try:
        prelude = (
            "import blinder\n"
            f"blinder.__path__.insert(0, {module_dir!r})\n"
            "from blinder.reference_fit import compare_images, fit_calibrated_cameras\n"
            f"TMP = {tmp!r}\n"
        )
        body = textwrap.dedent(
            """
            import json
            import math
            import os

            import numpy as np

            def save_rgba(path, rgba):
                image = blinder.data.images.new("ref_fit_src", width=rgba.shape[1], height=rgba.shape[0], alpha=True)
                image.colorspace_settings.name = "Non-Color"
                stored = np.ascontiguousarray(np.clip(rgba[::-1], 0.0, 1.0), dtype=np.float32)
                image.pixels.foreach_set(stored.ravel())
                image.filepath_raw = path
                image.file_format = "PNG"
                image.save()
                blinder.data.images.remove(image)

            def load_rgba(path):
                image = blinder.data.images.load(path, check_existing=False)
                width, height = int(image.size[0]), int(image.size[1])
                buffer = np.empty(width * height * 4, dtype=np.float32)
                image.pixels.foreach_get(buffer)
                blinder.data.images.remove(image)
                return buffer.reshape((height, width, 4))[::-1]

            def solid(shape, rect, color):
                image = np.zeros(shape + (4,), dtype=np.float64)
                image[..., 3] = 1.0
                y0, y1, x0, x1 = rect
                image[y0:y1, x0:x1, :3] = color
                return image

            def chroma_count(path):
                rgb = load_rgba(path)[..., :3]
                spread = np.max(np.abs(rgb - np.mean(rgb, axis=2, keepdims=True)), axis=2)
                return int(np.count_nonzero(spread > 0.15))

            def expect_error(fn, text):
                try:
                    fn()
                except ValueError as exc:
                    assert text in str(exc).lower(), str(exc)
                    return
                raise AssertionError(f"expected ValueError containing {text!r}")

            ref = solid((48, 48), (8, 28, 10, 30), 1.0)
            shifted = solid((48, 48), (12, 32, 16, 36), 1.0)
            ref_path = os.path.join(TMP, "ref.png")
            shifted_path = os.path.join(TMP, "shifted.png")
            save_rgba(ref_path, ref)
            save_rgba(shifted_path, shifted)
            aligned_dir = os.path.join(TMP, "aligned")
            fitted = compare_images(ref_path, shifted_path, overlay_dir=aligned_dir)
            assert json.loads(json.dumps(fitted)) == fitted
            assert fitted["fit"]["source"] == "mask_moments", fitted["fit"]
            assert abs(fitted["fit"]["scale"] - 1.0) < 1e-9, fitted["fit"]
            assert abs(fitted["fit"]["translation"][0] + 6.0) < 1e-9, fitted["fit"]
            assert abs(fitted["fit"]["translation"][1] + 4.0) < 1e-9, fitted["fit"]
            assert fitted["metrics"]["silhouette_iou"] > 0.99, fitted["metrics"]
            assert fitted["metrics"]["mean_abs_residual"] < 1e-6, fitted["metrics"]
            assert fitted["metrics"]["edges"]["chamfer_px"] < 1e-6, fitted["metrics"]
            assert fitted["metrics"]["edges"]["f1"] > 0.99, fitted["metrics"]
            assert fitted["metrics"]["landmarks"]["source"] == "mask_extrema"
            assert fitted["metrics"]["landmarks"]["rmse_px"] < 1e-6, fitted["metrics"]["landmarks"]
            ref_mask = np.zeros((48, 48), dtype=np.float64)
            cand_mask = np.zeros((48, 48), dtype=np.float64)
            ref_mask[8:28, 10:30] = 1.0
            cand_mask[12:32, 16:36] = 1.0
            masked = compare_images(ref_path, shifted_path, reference_mask=ref_mask, candidate_mask=cand_mask)
            assert masked["masks"]["reference"]["source"] == "explicit"
            assert masked["masks"]["candidate"]["source"] == "explicit"
            assert masked["metrics"]["silhouette_iou"] > 0.99
            names = [region["name"] for region in fitted["regions"]]
            assert names == ["top_left", "top_right", "bottom_left", "bottom_right"], names
            assert all(region["mean_abs_residual"] < 1e-6 for region in fitted["regions"])
            for key in ("reference", "candidate"):
                path = fitted["overlays"][key]
                assert path and open(path, "rb").read(8) == b"\\x89PNG\\r\\n\\x1a\\n"
            aligned_chroma = chroma_count(fitted["overlays"]["reference"])
            assert aligned_chroma > 40, aligned_chroma

            unfitted = compare_images(ref_path, shifted_path, fit=False)
            assert unfitted["fit"]["source"] == "identity"
            assert unfitted["fit"]["translation"] == [0.0, 0.0]
            assert 2.0 < unfitted["metrics"]["edges"]["chamfer_px"] < 10.0, unfitted["metrics"]["edges"]
            assert unfitted["metrics"]["silhouette_iou"] < fitted["metrics"]["silhouette_iou"] - 0.2

            yy, xx = np.mgrid[0:48, 0:48]
            circle = np.zeros((48, 48, 4), dtype=np.float64)
            circle[..., 3] = 1.0
            circle[((xx - 20.0) ** 2 + (yy - 18.0) ** 2) <= 81.0, :3] = 1.0
            circle_path = os.path.join(TMP, "circle.png")
            save_rgba(circle_path, circle)
            mismatch_dir = os.path.join(TMP, "mismatch")
            mismatch = compare_images(ref_path, circle_path, overlay_dir=mismatch_dir)
            assert mismatch["metrics"]["silhouette_iou"] < 0.9, mismatch["metrics"]
            mismatch_chroma = chroma_count(mismatch["overlays"]["reference"])
            assert mismatch_chroma > aligned_chroma + 40, (mismatch_chroma, aligned_chroma)
            assert chroma_count(mismatch["overlays"]["candidate"]) > 40

            big = solid((64, 64), (16, 48, 16, 48), 1.0)
            small = solid((36, 36), (4, 20, 8, 24), 1.0)
            big_path = os.path.join(TMP, "big.png")
            small_path = os.path.join(TMP, "small.png")
            save_rgba(big_path, big)
            save_rgba(small_path, small)
            scaled = compare_images(
                big_path,
                small_path,
                landmarks=[
                    {"name": "a", "reference": [16, 16], "candidate": [8, 4]},
                    {"name": "b", "reference": [46, 46], "candidate": [23, 19]},
                    {"name": "c", "reference": [16, 46], "candidate": [8, 19]},
                ],
            )
            assert scaled["fit"]["source"] == "landmarks"
            assert abs(scaled["fit"]["scale"] - 2.0) < 1e-8, scaled["fit"]
            assert abs(scaled["fit"]["translation"][0]) < 1e-8, scaled["fit"]
            assert abs(scaled["fit"]["translation"][1] - 8.0) < 1e-8, scaled["fit"]
            assert scaled["metrics"]["landmarks"]["rmse_px"] < 1e-8
            assert scaled["metrics"]["silhouette_iou"] > 0.90, scaled["metrics"]
            assert scaled["metrics"]["edges"]["chamfer_px"] < 1.0, scaled["metrics"]["edges"]
            expect_error(lambda: compare_images(big_path, small_path, fit=False), "size")

            blank = np.zeros((48, 48), dtype=bool)
            expect_error(lambda: compare_images(ref_path, shifted_path, reference_mask=blank), "empty")
            soft = np.full((48, 48), 0.5)
            expect_error(lambda: compare_images(ref_path, shifted_path, candidate_mask=soft), "ambiguous")
            soft_path = os.path.join(TMP, "soft.png")
            soft_image = np.full((48, 48, 4), 0.5, dtype=np.float64)
            soft_image[..., 3] = 1.0
            save_rgba(soft_path, soft_image)
            expect_error(lambda: compare_images(ref_path, shifted_path, mask=soft_path), "ambiguous")
            shared = np.zeros((64, 64), dtype=bool)
            shared[16:48, 16:48] = True
            expect_error(lambda: compare_images(big_path, small_path, mask=shared), "mask")
            black = np.zeros((16, 16, 4), dtype=np.float64)
            black[..., 3] = 1.0
            black_path = os.path.join(TMP, "black.png")
            save_rgba(black_path, black)
            expect_error(lambda: compare_images(black_path, black_path), "empty")

            corners = np.array([[x, y, z] for x in (-1.0, 1.0) for y in (-1.0, 1.0) for z in (-1.0, 1.0)])
            intrinsics = {"fx": 100.0, "fy": 110.0, "cx": 40.0, "cy": 30.0}

            def project(rotation, translation):
                k = np.array([[100.0, 0.0, 40.0], [0.0, 110.0, 30.0], [0.0, 0.0, 1.0]])
                camera = corners @ rotation.T + translation
                pixels = np.stack(
                    (
                        k[0, 0] * camera[:, 0] / camera[:, 2] + k[0, 2],
                        k[1, 1] * camera[:, 1] / camera[:, 2] + k[1, 2],
                    ),
                    axis=1,
                )
                return pixels

            theta = 0.2
            rotation_y = np.array(
                [
                    [math.cos(theta), 0.0, math.sin(theta)],
                    [0.0, 1.0, 0.0],
                    [-math.sin(theta), 0.0, math.cos(theta)],
                ]
            )
            poses = {
                "front": (np.eye(3), np.array([0.0, 0.0, 6.0])),
                "side": (rotation_y, np.array([0.4, -0.3, 7.0])),
            }
            views = []
            for name, (rotation, translation) in poses.items():
                views.append(
                    {
                        "name": name,
                        "points_2d": project(rotation, translation).tolist(),
                        "points_3d": corners.tolist(),
                    }
                )
            cameras = fit_calibrated_cameras(views, intrinsics=intrinsics)
            assert json.loads(json.dumps(cameras))["convention"] == "opencv"
            assert cameras["reprojection_rmse_px"] < 1e-5, cameras["reprojection_rmse_px"]
            by_name = {view["name"]: view for view in cameras["views"]}
            for name, (rotation, translation) in poses.items():
                found = by_name[name]
                assert found["points_in_front"] == 8, found
                delta_r = np.linalg.norm(np.array(found["rotation"]) - rotation)
                delta_t = np.linalg.norm(np.array(found["translation"]) - translation)
                assert delta_r < 1e-5 and delta_t < 1e-5, (name, delta_r, delta_t, found["translation"])
            planar = [[x, y, 0.0] for x in (-1.0, 0.0, 1.0) for y in (-1.0, 1.0)]
            planar_px = [[10.0 + 20.0 * x, 12.0 + 15.0 * y] for x, y, _z in planar]
            expect_error(
                lambda: fit_calibrated_cameras(
                    [{"name": "plane", "points_2d": planar_px, "points_3d": planar, "intrinsics": intrinsics}]
                ),
                "coplanar",
            )
            print(
                "aligned iou={:.4f} scale={:.4f} camera_rmse={:.3e}".format(
                    fitted["metrics"]["silhouette_iou"],
                    scaled["fit"]["scale"],
                    cameras["reprojection_rmse_px"],
                )
            )
            """
        ).lstrip("\n")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(prelude + body)
        proc = run_blinder(
            blinder_bin,
            ["--background", "--python-exit-code", "1", "--python", script_path],
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        if "aligned iou=" not in proc.stdout:
            raise AssertionError(f"missing summary\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the reference fit test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_reference_fit(args.blinder_bin)
    print("[PASS] reference_fit_test")


if __name__ == "__main__":
    main()

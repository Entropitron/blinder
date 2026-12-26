#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Color management, bloom, OpenEXR, and AOV passes on render_view.

Usage:
    python3 tests/blinder/lookdev_aov_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
from typing import Any


MARKER = "BLINDER_LOOKDEV_AOV_JSON:"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def test_lookdev_aovs(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_lookdev_")
    try:
        script_path = os.path.join(tmp, "script.py")
        source = textwrap.dedent(
            f"""
            import json
            import os

            import blinder
            import numpy as np

            out = {tmp!r}
            blinder.clear_scene()

            def snapshot():
                vs = blinder.context.scene.view_settings
                layer = blinder.context.view_layer
                return {{
                    "view_transform": vs.view_transform,
                    "look": vs.look,
                    "exposure": float(vs.exposure),
                    "gamma": float(vs.gamma),
                    "use_pass_z": bool(layer.use_pass_z),
                    "use_pass_normal": bool(layer.use_pass_normal),
                    "use_pass_object_index": bool(layer.use_pass_object_index),
                    "use_pass_ambient_occlusion": bool(layer.use_pass_ambient_occlusion),
                    "use_pass_diffuse_color": bool(layer.use_pass_diffuse_color),
                }}

            def emission(name, color, strength):
                mat = blinder.data.materials.new(name)
                nodes = mat.node_tree.nodes
                nodes.clear()
                emit = nodes.new("ShaderNodeEmission")
                emit.inputs["Color"].default_value = (*color, 1.0)
                emit.inputs["Strength"].default_value = float(strength)
                output = nodes.new("ShaderNodeOutputMaterial")
                mat.node_tree.links.new(emit.outputs[0], output.inputs["Surface"])
                return mat

            def assign(obj, mat):
                obj.data.materials.clear()
                obj.data.materials.append(mat)

            def load_png(path):
                image = blinder.data.images.load(path, check_existing=False)
                try:
                    width, height = int(image.size[0]), int(image.size[1])
                    pixels = np.empty(width * height * 4, dtype=np.float32)
                    image.pixels.foreach_get(pixels)
                    return pixels.reshape(height, width, 4)
                finally:
                    blinder.data.images.remove(image)

            def mean_abs(a, b):
                return float(np.mean(np.abs(a[..., :3] - b[..., :3])))

            def load_exr(path):
                img = blinder.data.images.load(path, check_existing=False)
                try:
                    width, height = int(img.size[0]), int(img.size[1])
                    pixels = np.asarray(img.pixels[:], dtype=np.float32)
                    if width < 1 or height < 1 or pixels.size != width * height * 4:
                        raise AssertionError(f"EXR did not load as float RGBA: {{path}}")
                    return pixels.reshape(height, width, 4)
                finally:
                    blinder.data.images.remove(img)

            def exr_max(path):
                return float(np.max(load_exr(path)))

            def exr_plane(path):
                return load_exr(path)[..., 0]

            before = snapshot()
            cube = blinder.create_cube("LookCube", size=1.2, location=(0.0, 0.0, 0.0))
            assign(cube, emission("LookEmit", (0.8, 0.45, 0.2), 2.5))

            common = dict(
                targets="LookCube",
                view="front",
                resolution=(48, 48),
                samples=4,
                use_denoising=False,
                auto_light=True,
                device="CPU",
            )

            paths = {{}}
            for name, cm in (
                ("agx", {{"view_transform": "AgX", "exposure": 0.0, "gamma": 1.0}}),
                ("khronos", {{"view_transform": "Khronos PBR Neutral", "exposure": 0.0, "gamma": 1.0}}),
                ("standard", {{"view_transform": "Standard", "exposure": 0.0, "gamma": 1.0}}),
                ("bright", {{"view_transform": "AgX", "exposure": 2.0, "gamma": 1.0}}),
                ("dark", {{"view_transform": "AgX", "exposure": -2.0, "gamma": 1.0}}),
            ):
                path = os.path.join(out, name + ".png")
                blinder.render_view(path, color_management=cm, **common)
                paths[name] = load_png(path)
                after = snapshot()
                if after != before:
                    raise AssertionError(f"color management was not restored after {{name}}: {{after}} vs {{before}}")

            diffs = {{
                "agx_khronos": mean_abs(paths["agx"], paths["khronos"]),
                "agx_standard": mean_abs(paths["agx"], paths["standard"]),
                "khronos_standard": mean_abs(paths["khronos"], paths["standard"]),
                "bright_dark": mean_abs(paths["bright"], paths["dark"]),
                "bright_agx": mean_abs(paths["bright"], paths["agx"]),
                "dark_agx": mean_abs(paths["dark"], paths["agx"]),
            }}
            for key, value in diffs.items():
                if value < 0.01:
                    raise AssertionError(f"{{key}} images are not distinct: {{value}}")

            # Bloom around a small bright emitter on a dark field.
            blinder.clear_scene()
            before_bloom = snapshot()
            emitter = blinder.create_cube("Emitter", size=0.35, location=(0.0, 0.0, 0.0))
            assign(emitter, emission("Hot", (1.0, 1.0, 1.0), 12.0))
            bloom_common = dict(
                targets="Emitter",
                view="front",
                resolution=(64, 64),
                samples=4,
                use_denoising=False,
                auto_light=False,
                background_color=(0.0, 0.0, 0.0, 1.0),
                device="CPU",
                color_management={{"view_transform": "Standard", "exposure": 0.0, "gamma": 1.0}},
            )
            off_path = os.path.join(out, "bloom_off.png")
            on_path = os.path.join(out, "bloom_on.png")
            blinder.render_view(off_path, bloom={{"enabled": False}}, **bloom_common)
            blinder.render_view(
                on_path,
                bloom={{"enabled": True, "threshold": 1.0, "intensity": 0.8, "radius": 6.0}},
                **bloom_common,
            )
            if snapshot() != before_bloom:
                raise AssertionError("bloom render did not restore color management")
            off = load_png(off_path)
            on = load_png(on_path)
            luma_off = off[..., 0] * 0.2126 + off[..., 1] * 0.7152 + off[..., 2] * 0.0722
            core = luma_off > 0.5
            if int(np.count_nonzero(core)) < 4:
                raise AssertionError("emissive core was not visible")
            # Dilate the core and keep the ring outside it.
            ring = np.zeros_like(core)
            radius = 5
            ys, xs = np.nonzero(core)
            for y, x in zip(ys, xs):
                ring[max(0, y - radius): y + radius + 1, max(0, x - radius): x + radius + 1] = True
            ring &= ~core
            halo_off = float(luma_off[ring].mean()) if np.any(ring) else 0.0
            luma_on = on[..., 0] * 0.2126 + on[..., 1] * 0.7152 + on[..., 2] * 0.0722
            halo_on = float(luma_on[ring].mean()) if np.any(ring) else 0.0
            if not (halo_on > halo_off + 0.01):
                raise AssertionError(f"bloom halo did not increase: off={{halo_off}} on={{halo_on}}")

            video_path = os.path.join(out, "bloom.mp4")
            video = blinder.render_video(
                video_path,
                targets="Emitter",
                move="turntable",
                frames=2,
                resolution=(32, 32),
                samples=2,
                device="CPU",
                use_denoising=False,
                auto_light=False,
                background_color=(0.0, 0.0, 0.0, 1.0),
                color_management={{"view_transform": "Standard"}},
                bloom={{"enabled": True, "threshold": 1.0, "intensity": 0.5, "radius": 4.0}},
            )
            if not os.path.isfile(video_path) or os.path.getsize(video_path) < 32:
                raise AssertionError("bloom video was not written")
            if snapshot() != before_bloom:
                raise AssertionError("video bloom did not restore color management")

            hdr_path = os.path.join(out, "hdr.exr")
            blinder.render_view(
                hdr_path,
                format="exr",
                targets="Emitter",
                view="front",
                resolution=(32, 32),
                samples=4,
                use_denoising=False,
                auto_light=False,
                background_color=(0.0, 0.0, 0.0, 1.0),
                device="CPU",
            )
            hdr_peak = exr_max(hdr_path)
            if hdr_peak <= 1.0:
                raise AssertionError(f"EXR did not keep HDR values above 1: {{hdr_peak}}")

            blinder.clear_scene()
            before_aov = snapshot()
            left = blinder.create_cube("Left", size=0.8, location=(-0.7, 0.0, 0.0))
            right = blinder.create_cube("Right", size=0.8, location=(0.7, 0.0, 0.0))
            assign(left, emission("LeftEmit", (0.7, 0.2, 0.2), 1.0))
            assign(right, emission("RightEmit", (0.2, 0.2, 0.7), 1.0))
            left.pass_index = 0
            right.pass_index = 0
            beauty = os.path.join(out, "aov.png")
            aov = blinder.render_view(
                beauty,
                targets=["Left", "Right"],
                view="front",
                resolution=(48, 48),
                samples=4,
                use_denoising=False,
                auto_light=True,
                device="CPU",
                aovs=["depth", "normal", "object_id"],
                aov_format="exr",
                multilayer_exr=True,
            )
            if snapshot() != before_aov:
                raise AssertionError(f"AOV render did not restore state: {{snapshot()}} vs {{before_aov}}")
            if int(left.pass_index) != 0 or int(right.pass_index) != 0:
                raise AssertionError("object pass indices were not restored")
            files = (aov.get("aovs") or {{}}).get("files") or {{}}
            for name in ("depth", "normal", "object_id"):
                path = files.get(name)
                if not path or not os.path.isfile(path) or os.path.getsize(path) < 16:
                    raise AssertionError(f"missing AOV {{name}}: {{files}}")
            depth = exr_plane(files["depth"])
            finite = depth[np.isfinite(depth) & (depth < 1.0e9)]
            background = depth[depth >= 1.0e9]
            if finite.size < 4 or background.size < 4:
                raise AssertionError("depth pass did not separate foreground and background")
            if float(finite.mean()) >= float(np.min(background)):
                raise AssertionError("depth foreground is not nearer than the background")
            ids = exr_plane(files["object_id"])
            unique = sorted({{int(round(v)) for v in ids.reshape(-1) if v >= 0.5}})
            if len(unique) < 2:
                raise AssertionError(f"object_id did not distinguish objects: {{unique}}")
            if int(np.count_nonzero(ids < 0.5)) < 4:
                raise AssertionError("object_id has no background")
            normal = load_exr(files["normal"])
            normal_peak = float(np.max(np.abs(normal[..., :3])))
            if normal_peak < 0.1:
                raise AssertionError("normal pass is empty")
            multi = (aov.get("aovs") or {{}}).get("multilayer_exr")
            if not multi or not os.path.isfile(multi):
                raise AssertionError("multilayer EXR was not written")

            extra = blinder.render_view(
                os.path.join(out, "aov_extra.png"),
                targets=["Left", "Right"],
                view="front",
                resolution=(48, 48),
                samples=4,
                use_denoising=False,
                auto_light=True,
                device="CPU",
                aovs=["cryptomatte", "cryptomatte_material", "motion", "emission"],
                aov_format="exr",
            )
            extra_files = (extra.get("aovs") or {{}}).get("files") or {{}}
            extra_ok = {{}}
            for name in ("cryptomatte", "cryptomatte_material", "motion", "emission"):
                path = extra_files.get(name)
                extra_ok[name] = bool(path and os.path.isfile(path) and os.path.getsize(path) >= 16)
            missing = [name for name, ok in extra_ok.items() if not ok]
            if missing:
                raise AssertionError("extended AOV files were not written: " + ", ".join(missing))
            emit = load_exr(extra_files["emission"])
            if float(np.max(emit[..., :3])) <= 0.01:
                raise AssertionError("emission pass is empty")
            crypto = load_exr(extra_files["cryptomatte"])
            if float(np.max(np.abs(crypto[..., :3]))) <= 0.0:
                raise AssertionError("cryptomatte pass is empty")
            motion = load_exr(extra_files["motion"])
            if motion.size < 16 or not np.isfinite(motion).all():
                raise AssertionError("motion pass is invalid")
            post_path = os.path.join(out, "post.png")
            posted = blinder.render_view(
                post_path,
                targets=["Left", "Right"],
                view="front",
                resolution=(32, 32),
                samples=2,
                use_denoising=False,
                auto_light=True,
                device="CPU",
                format="png",
                post=[
                    {{"op": "tonemap", "method": "reinhard", "exposure": 0.0}},
                    {{"op": "glare", "threshold": 0.6, "intensity": 0.2, "radius": 3.0}},
                    {{"op": "color_balance", "gain": [1.05, 1.0, 0.95]}},
                    {{"op": "vignette", "amount": 0.35, "softness": 0.7}},
                ],
            )
            if not os.path.isfile(post_path) or os.path.getsize(post_path) < 16:
                raise AssertionError("post chain did not write a PNG")
            if not posted.get("post"):
                raise AssertionError("post chain was not reported")

            errors = {{}}
            cases = {{
                "view_transform": {{"color_management": {{"view_transform": "NotATransform"}}}},
                "look": {{"color_management": {{"view_transform": "Standard", "look": "NotALook"}}}},
                "format": {{"format": "tiff"}},
                "aov": {{"aovs": ["beauty"]}},
            }}
            for key, kwargs in cases.items():
                try:
                    blinder.render_view(os.path.join(out, "bad.png"), resolution=(16, 16), samples=1, device="CPU", **kwargs)
                except ValueError as exc:
                    errors[key] = str(exc)
                else:
                    raise AssertionError(f"{{key}} was accepted")
            if snapshot()["view_transform"] != before_aov["view_transform"]:
                raise AssertionError("failed validation mutated color management")

            print({MARKER!r} + json.dumps({{
                "diffs": diffs,
                "halo_off": halo_off,
                "halo_on": halo_on,
                "hdr_peak": hdr_peak,
                "object_ids": unique,
                "extra_aovs": extra_ok,
                "errors": errors,
                "video_bytes": os.path.getsize(video_path),
                "video_frames": video.get("frames"),
            }}))
            """
        )
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(source.lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path])
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        data = extract_json_marker(proc.stdout)
        assert data["halo_on"] > data["halo_off"], data
        assert data["hdr_peak"] > 1.0, data
        assert len(data["object_ids"]) >= 2, data
        extra = data.get("extra_aovs") or {}
        for name in ("cryptomatte", "cryptomatte_material", "motion", "emission"):
            if not extra.get(name):
                raise AssertionError(f"extended AOV {name} was not written: {extra}")
        for key in ("view_transform", "look", "format", "aov"):
            assert key in data["errors"], data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the lookdev AOV test.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()
    test_lookdev_aovs(args.blinder_bin)
    print("[PASS] lookdev_aov_test")


if __name__ == "__main__":
    main()

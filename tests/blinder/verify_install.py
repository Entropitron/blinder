#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise a relocatable release archive and its installed kit without a development environment."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

_WORLD_HDRIS = (
    "city",
    "courtyard",
    "forest",
    "interior",
    "night",
    "studio",
    "sunrise",
    "sunset",
)
_STUDIO_LIGHTS = ("basic", "outdoor", "paint", "rim", "studio")
_OPENEXR_MAGIC = b"\x76\x2f\x31\x01"


def assert_relocated_studiolights(bundle: Path) -> None:
    """Require the packaged lookdev HDRIs, matcaps, and studio lights."""
    lights = bundle / "resources" / "datafiles" / "studiolights"
    if not lights.is_dir():
        raise ValueError(f"Missing relocated studiolights: {lights}")
    required = [
        lights / "world" / "license.txt",
        lights / "matcap" / "license.txt",
        *(lights / "world" / f"{name}.exr" for name in _WORLD_HDRIS),
        *(lights / "studio" / f"{name}.sl" for name in _STUDIO_LIGHTS),
    ]
    missing = [path for path in required if not path.is_file()]
    matcap_dir = lights / "matcap"
    matcaps = sorted(matcap_dir.glob("*.exr")) if matcap_dir.is_dir() else []
    if not matcaps:
        missing.append(matcap_dir / "*.exr")
    if missing:
        raise ValueError(
            "Missing relocated studiolights: " + ", ".join(str(path) for path in missing)
        )
    for path in sorted(lights.rglob("*.exr")):
        header = path.read_bytes()[:4]
        if header != _OPENEXR_MAGIC:
            raise ValueError(f"Relocated studiolight EXR is not OpenEXR: {path}")


def verify(archive):
    archive = archive.resolve(strict=True)
    expected = archive.with_name(archive.name + ".sha256").read_text().split()
    with archive.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected != [actual, archive.name]:
        raise ValueError(f"Checksum or archive name mismatch: {archive.name}")
    print(f"Testing {archive.name} sha256={actual}", flush=True)
    suite = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        install = root / "relocated build"
        home = root / "fresh home"
        home.mkdir()
        with tarfile.open(archive) as package:
            package.extractall(install, filter="data")
        binary = install / archive.name.removesuffix(".tar.gz") / "blinder"
        if not binary.is_file() or not (binary.parent / "agent-kit").is_dir():
            raise ValueError("Missing installed executable or agent kit")
        assert_relocated_studiolights(binary.parent)
        checks = (
            "usd_stack_test.py:--require-full", "stage_validation_test.py:--require-registry",
            "providers_test.py:--installed", "ssl_cert_provider_test.py",
            "handoff_test.py", "drafting_lamp_test.py:--installed",
            "courier_test.py:--installed", "sable_mobile_test.py:--installed",
            "quadruped_test.py:--installed", "sonde_test.py:--installed",
            "gltf_core_test.py", "gltf_animation_test.py", "gltf_cubic_import_test.py",
            "gltf_vertex_skin_test.py", "gltf_bone_scale_test.py", "gltf_quantization_test.py",
            "meshopt_test.py", "gltf_basisu_test.py", "uv_layers_test.py",
            "draco_test.py", "draco_budget_test.py", "fit_occlusion_test.py",
            "pose_lod_test.py:--installed", "gait_test.py:--installed", "reference_project_test.py",
            "world_playback_test.py", "street_test.py:--installed", "usd_author_test.py",
            "usd_domain_schemas_test.py", "surfaces_test.py",
            "impostor_godot_test.py:--installed", "detect_board_test.py", "board_fit_test.py",
            "surface_scan_test.py", "gloss_scan_test.py", "scan_delivery_test.py",
            "usd_curves_test.py", "usd_reference_test.py", "usd_geom_lux_shade_test.py",
            "courier_style_test.py:--installed", "courier_coat_test.py:--installed",
            "morph_clips_test.py", "bookshop_test.py:--installed",
            "leather_test.py:--require-native", "usd_subset_test.py", "gltf_texture_transform_test.py",
            "gltf_extensions_test.py",
            "gltf_khronos_remaining_test.py",
            "gltf_vendor_archived_test.py",
            "traffic_test.py:--installed", "usd_clips_test.py:--installed", "usd_deform_test.py",
            "usd_morph_test.py", "usd_morph_topology_test.py", "gale_test.py",
            "pixel_probe_test.py", "surface_anchor_test.py", "anchor_lock_test.py", "anchor_transfer_test.py",
            "solid_kernel_test.py", "solid_step_io_test.py", "solid_drawings_test.py",
            "weft_native_test.py",
            "ffmpeg_encode_test.py", "edit_video_test.py", "movie_audio_test.py",
            "mcp_test.py", "mcp_profiles_test.py", "mcp_http_test.py", "pipeline_test.py",
            "delivery_profiles_test.py", "realitykit_usdz_profile_test.py",
            "scene_ir_v1_1_test.py", "scene_diff_visual_qa_test.py",
            "cloth_xpbd_test.py", "lookdev_aov_test.py", "material_ball_test.py",
            "clean_host_gnm_neural_test.py",
        )
        clean_env = {"PATH": "/usr/bin:/bin", "HOME": str(home)}
        if os.environ.get("BLINDER_DISABLE_GPU"):
            clean_env["BLINDER_DISABLE_GPU"] = os.environ["BLINDER_DISABLE_GPU"]
        subprocess.run(
            [sys.executable, str(suite / "run_suite.py"), "--jobs", "2", "--blinder", str(binary),
             *(str(suite / test) for test in checks)],
            cwd=home, env=clean_env, check=True,
        )
    return actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Relocatable .tar.gz next to its .sha256 file")
    verify(parser.parse_args().archive)

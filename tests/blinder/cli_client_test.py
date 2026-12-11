#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder one-shot CLI commands and the external Python client.

Usage:
    python3 tests/blinder/cli_client_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from blinder_client import BlinderClient, BlinderClientError  # noqa: E402


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
STARTER_SCENE = os.path.join(
    REPO_ROOT, "scripts", "blinder_agent_kit", "templates", "studio_prop.blinder.json"
)
ERR_METHOD_NOT_FOUND = -32601
CLIENT_TIMEOUT_S = 240.0

CUBE_SPEC: dict[str, Any] = {
    "schema_version": "1.0",
    "name": "ClientCube",
    "units": "meters",
    "qa_preset": "web_gltf",
    "materials": {
        "Mat": {"pbr": {"base_color": [0.2, 0.45, 0.85, 1.0], "roughness": 0.35, "metallic": 0.0}},
    },
    "objects": [
        {
            "name": "Box",
            "kind": "cube",
            "params": {"size": 1.0},
            "location": [0.0, 0.0, 0.5],
            "uv_project": "smart",
            "material": "Mat",
        }
    ],
}


def _run(blinder_bin: str, args: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _extract_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{") or not stripped.endswith("}"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "command" in payload:
            return payload
    raise AssertionError(f"No CLI JSON object on stdout.\nSTDOUT:\n{stdout}")


def _assert_png(path: str, width: int | None = None, height: int | None = None) -> tuple[int, int]:
    assert os.path.isfile(path), f"Missing PNG: {path}"
    with open(path, "rb") as handle:
        raw = handle.read(32)
    assert raw.startswith(PNG_SIGNATURE), f"Not a PNG: {path} head={raw[:16]!r}"
    parsed_w, parsed_h = struct.unpack(">II", raw[16:24])
    assert parsed_w > 0 and parsed_h > 0, (path, parsed_w, parsed_h)
    if width is not None:
        assert parsed_w == width, (path, parsed_w, width)
    if height is not None:
        assert parsed_h == height, (path, parsed_h, height)
    assert os.path.getsize(path) > 32, path
    return parsed_w, parsed_h


def _object_names(summary: dict[str, Any]) -> set[str]:
    return {str(item.get("name")) for item in summary.get("objects", []) if isinstance(item, dict)}


def _client(blinder_bin: str, transport: str = "stdio") -> BlinderClient:
    return BlinderClient(
        blinder_bin,
        transport=transport,
        timeout=CLIENT_TIMEOUT_S,
        default_timeout=0.0,
        max_objects=5000,
    )


def _exercise_scene_ops(client: BlinderClient, tmp: str, *, render: bool, compose_usd: bool) -> None:
    ping = client.ping()
    assert ping.get("pong") is True, ping
    info = client.info()
    assert info.get("protocol_version") == "1.0", info
    assert info.get("blinder_version"), info

    compiled = client.compile_scene(CUBE_SPEC)
    assert compiled.get("name") == "ClientCube", compiled
    assert "Box" in compiled.get("objects_created", []), compiled

    created = client.checkpoint_create("base")
    assert created.get("name") == "base", created

    patched = client.patch_scene(
        {
            "upsert_objects": [
                {
                    "name": "Box2",
                    "kind": "cube",
                    "params": {"size": 0.25},
                    "location": [1.5, 0.0, 0.125],
                    "uv_project": "smart",
                    "material": "Mat",
                }
            ]
        }
    )
    assert patched.get("compiled"), patched
    names = _object_names(client.scene_summary())
    assert "Box" in names and "Box2" in names, names

    restored = client.checkpoint_restore("base")
    assert restored["restored"]["name"] == "base", restored
    names = _object_names(client.scene_summary())
    assert "Box" in names and "Box2" not in names, names

    # Recompile so later checks are not coupled to undo-stack edge cases.
    client.compile_scene(CUBE_SPEC)
    grounding = client.spatial_grounding()
    assert grounding.get("all_grounded_or_supported") is True, grounding
    qa = client.qa_validate(preset="web_gltf")
    assert qa.get("passed") is True, qa.get("findings")

    profiles = client.export_profiles()
    assert "gltf_glb" in profiles.get("profiles", {}), profiles
    exported = client.export_asset(
        os.path.join(tmp, "client_box.glb"),
        profile="gltf_glb",
        qa_preset="web_gltf",
        qa_strict=True,
    )
    assert os.path.isfile(exported["filepath"]) and exported["size_bytes"] > 0, exported

    if render:
        turntable = client.render_turntable(
            os.path.join(tmp, "turntable"),
            frames=2,
            resolution=[32, 32],
            samples=1,
            contact_sheet=True,
            timeout_s=CLIENT_TIMEOUT_S,
        )
        assert turntable.get("frame_count") == 2, turntable
        for frame in turntable["frames"]:
            _assert_png(frame["filepath"], 32, 32)
        assert isinstance(turntable.get("contact_sheet"), str)
        _assert_png(turntable["contact_sheet"])

    if compose_usd:
        base_layer = os.path.join(tmp, "base.usda")
        with open(base_layer, "w", encoding="utf-8") as handle:
            handle.write('#usda 1.0\n\ndef Xform "World"\n{\n}\n')
        composed = client.usd_compose(
            os.path.join(tmp, "composed.usda"),
            [base_layer],
            default_prim="World",
            up_axis="Y",
        )
        assert os.path.isfile(composed["filepath"]), composed
        with open(composed["filepath"], "r", encoding="utf-8") as handle:
            text = handle.read()
        assert text.startswith("#usda 1.0"), text
        assert "World" in text

    try:
        client.call("not.a.real.method")
    except BlinderClientError as exc:
        assert exc.code == ERR_METHOD_NOT_FOUND, exc
        assert exc.message
        assert isinstance(exc.data, dict)
        assert isinstance(exc.reports, list)
    else:
        raise AssertionError("invalid RPC did not raise BlinderClientError")


def test_cli_help(blinder_bin: str) -> None:
    start = time.monotonic()
    expected = {
        "build": ("--output", "--profile", "--run-exports", "--qa-preset", "--no-qa-strict", "--save-ir", "--json"),
        "validate": ("--preset", "--check-spatial", "--ground-z", "--strict", "--json"),
        "render": ("--output", "--view", "--views", "--turntable", "--frames", "--mode", "--resolution", "--json"),
        "inspect": ("--mesh", "--spatial", "--usd-stage", "--json"),
        "report": ("--output", "--title", "--qa-preset", "--resolution", "--samples", "--turntable-frames", "--no-turntable", "--no-diagnostics", "--lighting", "--strict", "--json"),
    }
    for command, flags in expected.items():
        proc = _run(blinder_bin, ["-c", command, "--help"], timeout=120)
        assert proc.returncode == 0, f"{command} --help failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        assert f"blinder -c {command}" in proc.stdout, proc.stdout
        for flag in flags:
            assert flag in proc.stdout, f"{command} --help missing {flag}:\n{proc.stdout}"
    print(f"[PASS] test_cli_help ({time.monotonic() - start:.3f}s): build/validate/render/inspect/report --help exit 0")


def test_cli_build_validate_render_inspect(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_cli_")
    try:
        glb = os.path.join(tmp, "studio.glb")
        saved = os.path.join(tmp, "saved.blinder.json")
        build = _run(
            blinder_bin,
            [
                "-c",
                "build",
                STARTER_SCENE,
                "-o",
                glb,
                "--profile",
                "gltf_glb",
                "--run-exports",
                "--save-ir",
                saved,
                "--json",
            ],
        )
        assert build.returncode == 0, f"build failed ({build.returncode})\nSTDOUT:\n{build.stdout}\nSTDERR:\n{build.stderr}"
        built = _extract_json(build.stdout)
        assert built["command"] == "build" and built["ok"] is True, built
        assert built["qa_passed"] is True, built.get("qa", {}).get("findings")
        assert built["compiled"]["name"] == "StudioProp"
        assert built["compiled"]["object_count"] >= 1
        assert os.path.isfile(glb) and os.path.getsize(glb) > 100
        with open(glb, "rb") as handle:
            assert handle.read(4) == b"glTF"
        assert os.path.isfile(saved)
        assert json.loads(build.stdout.strip())["command"] == "build"

        clean = _run(
            blinder_bin,
            ["-c", "validate", glb, "--preset", "web_gltf", "--strict", "--json"],
        )
        assert clean.returncode == 0, f"validate clean failed ({clean.returncode})\n{clean.stdout}\n{clean.stderr}"
        assert json.loads(clean.stdout.strip())["passed"] is True
        clean_payload = _extract_json(clean.stdout)
        assert clean_payload["passed"] is True and clean_payload["kind"] == "asset", clean_payload

        bad_scene = os.path.join(tmp, "defective.blinder.json")
        with open(bad_scene, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "schema_version": "1.0",
                    "name": "Defective",
                    "units": "meters",
                    "auto_uv": False,
                    "objects": [{"name": "Defective", "kind": "cube", "params": {"size": 1.0, "calc_uvs": False}}],
                },
                handle,
            )
        bad = _run(
            blinder_bin,
            ["-c", "validate", bad_scene, "--preset", "web_gltf", "--strict", "--json"],
        )
        assert bad.returncode == 1, f"expected strict QA failure, got {bad.returncode}\n{bad.stdout}\n{bad.stderr}"
        bad_payload = _extract_json(bad.stdout)
        assert bad_payload["passed"] is False and bad_payload["ok"] is False, bad_payload
        codes = {item["code"] for item in bad_payload["qa"]["findings"] if item["severity"] == "error"}
        assert "missing_uvs" in codes and "missing_material" in codes, codes

        still = os.path.join(tmp, "iso.png")
        rendered = _run(
            blinder_bin,
            [
                "-c",
                "render",
                glb,
                "-o",
                still,
                "--view",
                "iso",
                "--mode",
                "beauty",
                "--resolution",
                "32x32",
                "--samples",
                "1",
                "--json",
            ],
        )
        assert rendered.returncode == 0, f"render view failed\n{rendered.stdout}\n{rendered.stderr}"
        still_payload = _extract_json(rendered.stdout)
        assert still_payload["render_kind"] == "view", still_payload
        _assert_png(still_payload["outputs"][0], 32, 32)

        view_dir = os.path.join(tmp, "views")
        multi = _run(
            blinder_bin,
            [
                "-c",
                "render",
                glb,
                "-o",
                view_dir,
                "--views",
                "front,iso",
                "--resolution",
                "32x32",
                "--samples",
                "1",
                "--contact-sheet",
                "--json",
            ],
        )
        assert multi.returncode == 0, f"render multiview failed\n{multi.stdout}\n{multi.stderr}"
        multi_payload = _extract_json(multi.stdout)
        assert multi_payload["render_kind"] == "multiview" and len(multi_payload["outputs"]) == 2, multi_payload
        for path in multi_payload["outputs"]:
            _assert_png(path, 32, 32)
        assert multi_payload["contact_sheet"]
        _assert_png(multi_payload["contact_sheet"])

        turn_dir = os.path.join(tmp, "turntable")
        turn = _run(
            blinder_bin,
            [
                "-c",
                "render",
                glb,
                "--turntable",
                "--frames",
                "4",
                "-o",
                turn_dir,
                "--resolution",
                "32x32",
                "--samples",
                "1",
                "--json",
            ],
        )
        assert turn.returncode == 0, f"render turntable failed\n{turn.stdout}\n{turn.stderr}"
        turn_payload = _extract_json(turn.stdout)
        assert turn_payload["render_kind"] == "turntable" and len(turn_payload["outputs"]) == 4, turn_payload
        for path in turn_payload["outputs"]:
            _assert_png(path, 32, 32)
        assert turn_payload["contact_sheet"]
        _assert_png(turn_payload["contact_sheet"])

        inspected_scene = _run(
            blinder_bin,
            ["-c", "inspect", STARTER_SCENE, "--mesh", "WoodPedestal", "--spatial", "--json"],
        )
        assert inspected_scene.returncode == 0, f"inspect scene failed\n{inspected_scene.stdout}\n{inspected_scene.stderr}"
        scene_payload = _extract_json(inspected_scene.stdout)
        assert scene_payload["kind"] == "scene_ir", scene_payload
        assert scene_payload["mesh"]["name"] == "WoodPedestal"
        assert scene_payload["mesh"]["counts"]["vertices"] > 0
        assert "intersections" in scene_payload["spatial"] and "grounding" in scene_payload["spatial"]

        inspected_glb = _run(
            blinder_bin,
            ["-c", "inspect", glb, "--spatial", "--json"],
        )
        assert inspected_glb.returncode == 0, f"inspect glb failed\n{inspected_glb.stdout}\n{inspected_glb.stderr}"
        glb_payload = _extract_json(inspected_glb.stdout)
        assert glb_payload["kind"] == "asset", glb_payload
        assert glb_payload["scene_report"]["object_count"] >= 1
        assert glb_payload["spatial"]["intersections"]["checked_objects"]
        assert "summary" in glb_payload["spatial"]["grounding"]
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print(f"[PASS] test_cli_build_validate_render_inspect ({time.monotonic() - start:.3f}s)")


def test_client_stdio(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_client_stdio_")
    try:
        with _client(blinder_bin, "stdio") as client:
            _exercise_scene_ops(client, tmp, render=True, compose_usd=True)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print(f"[PASS] test_client_stdio ({time.monotonic() - start:.3f}s)")


def test_client_unix_and_connect_socket(blinder_bin: str) -> None:
    start = time.monotonic()
    tmp = tempfile.mkdtemp(prefix="blinder_client_unix_")
    try:
        with _client(blinder_bin, "unix") as client:
            _exercise_scene_ops(client, tmp, render=False, compose_usd=False)

        sock_dir = tempfile.mkdtemp(prefix="blinder-sock-")
        socket_path = os.path.join(sock_dir, "w.sock")
        ready_file = os.path.join(sock_dir, "ready.json")
        proc = subprocess.Popen(
            [
                blinder_bin,
                "-c",
                "serve",
                "--socket",
                socket_path,
                "--ready-file",
                ready_file,
                "--default-timeout",
                "0",
                "--max-objects",
                "5000",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + CLIENT_TIMEOUT_S
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read() if proc.stderr is not None else ""
                    raise AssertionError(f"socket worker exited early ({proc.returncode}): {err}")
                if os.path.isfile(ready_file):
                    payload = json.loads(open(ready_file, "r", encoding="utf-8").read())
                    if payload.get("ready") is True:
                        ready = True
                        socket_path = payload.get("socket_path") or socket_path
                        break
                time.sleep(0.05)
            assert ready, "unix worker did not write a ready file"
            with BlinderClient.connect_socket(socket_path, timeout=CLIENT_TIMEOUT_S) as client:
                ping = client.ping()
                assert ping.get("pong") is True, ping
                info = client.info()
                assert info.get("transport") == "unix", info
                try:
                    client.call("nope.missing")
                except BlinderClientError as exc:
                    assert exc.code == ERR_METHOD_NOT_FOUND, exc
                else:
                    raise AssertionError("connect_socket invalid RPC did not fail")
                shutdown = client.shutdown()
                assert shutdown.get("shutting_down") is True, shutdown
            proc.wait(timeout=30)
            assert proc.returncode == 0, proc.returncode
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, 15)
                    proc.wait(timeout=10)
                except Exception:
                    os.killpg(proc.pid, 9)
                    proc.wait(timeout=10)
            import shutil

            shutil.rmtree(sock_dir, ignore_errors=True)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print(f"[PASS] test_client_unix_and_connect_socket ({time.monotonic() - start:.3f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder CLI and blinder_client tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2
    if not os.path.isfile(STARTER_SCENE):
        print(f"ERROR: starter scene not found: {STARTER_SCENE}", file=sys.stderr)
        return 2

    tests = [
        test_cli_help,
        test_cli_build_validate_render_inspect,
        test_client_stdio,
        test_client_unix_and_connect_socket,
    ]
    for fn in tests:
        fn(args.blinder_bin)
    print("All Blinder CLI and client SDK tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

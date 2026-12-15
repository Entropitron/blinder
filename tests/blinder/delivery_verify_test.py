#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only delivery checks through ``blinder -c mcp --no-python``.

Retain publication receipts separately from the packages before moving them.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from agent_e2e_test import McpClient


BUDGETS = {"max_draws": 4, "max_visible_triangles": 12000, "max_resident_bytes": 16777216}
CLIPS = [{"name": "Lower", "frame_start": 1, "frame_end": 13}, {"name": "Dip", "frame_start": 13, "frame_end": 25}]
SUFFIX = {
    "gltf_glb": ".glb", "gltf_separate": ".gltf", "gltf_game": ".glb",
    "usd_standard": ".usdc", "usd_ascii": ".usda", "usd_arkit": ".usdz",
}


def digest(directory):
    return hashlib.sha256((directory / "delivery.json").read_bytes()).hexdigest()


def fingerprint(directory):
    rows = []
    for path in sorted(directory.rglob("*")):
        st = path.lstat()
        rows.append((path.relative_to(directory).as_posix(), st.st_mode, st.st_size, st.st_mtime_ns))
    return rows


def verify(client, directory, **extra):
    response = client.call("tools/call", {
        "name": "blinder_verify_delivery", "arguments": {"output_dir": str(directory), **extra},
    })["result"]
    assert response["isError"] is False, response["content"][0]["text"]
    payload = json.loads(response["content"][0]["text"])
    if "structuredContent" in response:
        assert response["structuredContent"] == payload
    assert isinstance(payload.pop("reports", []), list)
    return payload


def rewrite(directory, mutate):
    path = directory / "delivery.json"
    document = json.loads(path.read_text())
    mutate(document)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return digest(directory)


def assert_clean(report, directory, profile, *, clips=None, budgets=None):
    saved = json.loads((directory / "delivery.json").read_text())
    assert "manifest_sha256" not in saved
    assert report["ok"], report["errors"]
    assert report["errors"] == []
    assert report["manifest_sha256"] == digest(directory)
    assert report["profile"] == profile and report["file"].endswith(SUFFIX[profile])
    assert report["files"] == {
        "checked": len(saved["sha256"]), "missing": [], "extra": [], "mismatched": [],
    }
    tracked = ("animation", "cameras", "lights", "morphs")
    written = {key: saved["features_written"][key] for key in tracked}
    assert report["features"]["recorded"] == report["features"]["actual"] == written
    if profile.startswith("usd"):
        for key in ("curves", "animated_curves", "curves_with_widths"):
            assert isinstance(saved["features_written"][key], int), saved["features_written"]
    assert report["features"]["actual"]["animation"] > 0
    assert report["runtime"]["ok"] and report["runtime"]["scene_id"] == "lamp"
    assert report["runtime"]["sidecar"] == report["file"] + ".runtime.json"
    if clips is None:
        assert report["clips"]["recorded"] is None
        assert report["clips"]["actual"] is None if profile.startswith("usd") else isinstance(report["clips"]["actual"], list)
    else:
        assert report["clips"]["recorded"] == report["clips"]["actual"] == [clip["name"] for clip in clips]
    if budgets is None:
        assert report["budgets"] is None
    else:
        assert report["budgets"]["ok"] and report["budgets"]["requested"] == budgets and report["budgets"]["violations"] == []
    blob = json.dumps(report)
    assert str(directory) not in blob
    if profile == "gltf_separate":
        assert report["external_resources"]
        for name in report["external_resources"]:
            assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == saved["sha256"][name]
        assert any(name.endswith(".bin") for name in report["external_resources"])
    else:
        assert report["external_resources"] == []


def security(client, root):
    secret = root / "secret.bin"
    secret.write_bytes(b"delivery-proof-canary")
    secret_hash = hashlib.sha256(secret.read_bytes()).hexdigest()
    before = secret.lstat()
    package = root / "escape"
    package.mkdir()
    (package / "keep.txt").write_bytes(b"keep")
    (package / "note.txt").write_bytes(b"extra")
    (package / "asset.gltf").write_text(json.dumps({
        "asset": {"version": "2.0"},
        "buffers": [{"uri": "../secret.bin"}, {"uri": "keep.txt"}],
    }))
    os.symlink(secret, package / "linked.bin")
    os.symlink(root, package / "alias")

    def file_hash(name):
        return hashlib.sha256((package / name).read_bytes()).hexdigest()

    manifest = {
        "profile": "gltf_separate", "file": "asset.gltf", "clips": None, "runtime_scene_id": None,
        "features_written": {"animation": 0, "cameras": 0, "lights": 0, "morphs": 0},
        "sha256": {
            "asset.gltf": file_hash("asset.gltf"), "keep.txt": file_hash("keep.txt"),
            "linked.bin": "0" * 64, "../secret.bin": "1" * 64, str(secret): "2" * 64, ".": "3" * 64,
        },
    }
    (package / "delivery.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    pinned = digest(package)
    early = verify(client, package, expected_manifest_sha256="0" * 64)
    assert early["manifest_sha256"] == pinned and early["files"]["checked"] == 0
    assert early["file"] is None and early["features"] is None and not early["ok"]
    opened = verify(client, package, expected_manifest_sha256=pinned)
    blob = json.dumps(opened)
    assert not opened["ok"] and opened["features"] is None
    assert "linked.bin" in opened["files"]["missing"] and "note.txt" in opened["files"]["extra"]
    assert "alias" in opened["files"]["extra"]
    assert secret_hash not in blob and "delivery-proof-canary" not in blob and str(secret) not in blob
    assert secret.lstat().st_mtime_ns == before.st_mtime_ns and secret.lstat().st_size == before.st_size
    link = root / "linked-root"
    link.symlink_to(package, target_is_directory=True)
    followed = verify(client, link, expected_manifest_sha256=pinned)
    assert followed["manifest_sha256"] is None and followed["files"]["checked"] == 0 and not followed["ok"]

    uri_root = root / "uri"
    uri_root.mkdir()
    (uri_root / "keep.txt").write_bytes(b"keep")
    (uri_root / "asset.gltf").write_text(json.dumps({
        "asset": {"version": "2.0"}, "buffers": [{"uri": "../secret.bin"}, {"uri": "keep.txt"}, {"uri": "//["}],
    }))
    uri_manifest = {
        "profile": "gltf_separate", "file": "asset.gltf", "clips": None, "runtime_scene_id": None,
        "features_written": {"animation": 0, "cameras": 0, "lights": 0, "morphs": 0},
        "sha256": {
            "asset.gltf": hashlib.sha256((uri_root / "asset.gltf").read_bytes()).hexdigest(),
            "keep.txt": hashlib.sha256((uri_root / "keep.txt").read_bytes()).hexdigest(),
        },
    }
    (uri_root / "delivery.json").write_text(json.dumps(uri_manifest, indent=2) + "\n", encoding="utf-8")
    uri = verify(client, uri_root, expected_manifest_sha256=digest(uri_root), budgets=BUDGETS)
    assert "malformed glTF URI" in uri["errors"] and uri["budgets"]["violations"] == ["not rechecked"]
    uri_blob = json.dumps(uri)
    assert not uri["ok"] and uri["external_resources"] == ["keep.txt"]
    assert uri["features"]["recorded"] == uri["features"]["actual"]
    assert secret_hash not in uri_blob and str(secret) not in uri_blob
    assert secret.lstat().st_mtime_ns == before.st_mtime_ns


def published(client, root):
    spec = json.loads((Path(__file__).parent / "fixtures/task_lamp.blinder.json").read_text())
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    made = {}
    receipts = {}
    for profile in SUFFIX:
        directory = root / "out" / profile
        args = {"profile": profile, "output_dir": str(directory), "required": ["animation"]}
        if profile.startswith("usd"):
            args["options"] = {"export_animation": True}
        elif profile == "gltf_game":
            args["budgets"] = BUDGETS
            args["clips"] = CLIPS
        report, _ = client.tool("blinder_publish_asset", args)
        assert report["file"].endswith(SUFFIX[profile]), report
        receipts[profile] = report["manifest_sha256"]
        assert receipts[profile] == digest(directory)
        made[profile] = directory
    moved_root = root / "moved"
    moved_root.mkdir()
    for profile, directory in made.items():
        shutil.move(directory, moved_root / profile)
    moved = {profile: moved_root / profile for profile in SUFFIX}
    before = {profile: fingerprint(path) for profile, path in moved.items()}
    for profile, directory in moved.items():
        budgets = BUDGETS if profile == "gltf_game" else None
        report = verify(client, directory, expected_manifest_sha256=receipts[profile], **(
            {"budgets": budgets} if budgets else {}
        ))
        assert_clean(report, directory, profile, clips=CLIPS if profile == "gltf_game" else None, budgets=budgets)
        print(f"[PASS] {profile}", flush=True)

    game = moved["gltf_game"]
    separate = moved["gltf_separate"]
    early = verify(client, separate, expected_manifest_sha256="0" * 64)
    assert early["manifest_sha256"] == digest(separate) and early["files"]["checked"] == 0
    assert early["features"] is None and early["file"] is None and not early["ok"]
    looser = verify(client, game, budgets={"max_draws": BUDGETS["max_draws"] + 1})
    tighter = verify(client, game, budgets={"max_draws": 0})
    usd = verify(client, moved["usd_ascii"], budgets={"max_draws": 1})
    assert not looser["ok"] and not looser["budgets"]["ok"]
    assert not tighter["ok"] and not tighter["budgets"]["ok"] and tighter["features"] is not None
    assert not usd["ok"] and not usd["budgets"]["ok"]
    assert {profile: fingerprint(path) for profile, path in moved.items()} == before

    def cloned(name, source):
        dest = root / "tamper" / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copytree(source, dest)
        return dest

    feature = cloned("feature", separate)
    pin = rewrite(feature, lambda doc: doc["features_written"].__setitem__("animation", doc["features_written"]["animation"] + 1000))
    changed = verify(client, feature, expected_manifest_sha256=pin)
    assert not changed["ok"] and changed["features"]["recorded"] != changed["features"]["actual"]

    clip = cloned("clip", game)
    pin = rewrite(clip, lambda doc: doc["clips"][0].__setitem__("name", "NoSuch"))
    changed = verify(client, clip, expected_manifest_sha256=pin)
    assert not changed["ok"] and changed["clips"]["recorded"] != changed["clips"]["actual"]

    bound = cloned("bindings", game)
    pin = rewrite(bound, lambda doc: doc["runtime"]["bindings"].pop(next(iter(doc["runtime"]["bindings"]))))
    changed = verify(client, bound, expected_manifest_sha256=pin)
    assert not changed["ok"] and changed["runtime"]["ok"] is False and changed["features"]["recorded"] == changed["features"]["actual"]

    no_side = cloned("unlisted", game)
    side = json.loads((no_side / "delivery.json").read_text())["runtime"]["sidecar"]
    (no_side / side).unlink()
    pin = rewrite(no_side, lambda doc: doc["sha256"].pop(side))
    changed = verify(client, no_side, expected_manifest_sha256=pin)
    assert not changed["ok"] and not changed["runtime"]["ok"]
    assert "unlisted" in changed["errors"][0]

    profile = cloned("profile", moved["gltf_glb"])
    pin = rewrite(profile, lambda doc: doc.__setitem__("profile", "usd_ascii"))
    changed = verify(client, profile, expected_manifest_sha256=pin)
    assert not changed["ok"] and changed["features"] is None and changed["files"]["checked"] > 0

    missing = cloned("missing", separate)
    saved = json.loads((missing / "delivery.json").read_text())
    rel = next(name for name in saved["sha256"] if name.endswith(".bin"))
    (missing / rel).unlink()
    changed = verify(client, missing, expected_manifest_sha256=digest(missing))
    assert not changed["ok"] and rel in changed["files"]["missing"] and changed["features"] is None

    mutated = cloned("mutated", separate)
    target = mutated / rel
    blob = bytearray(target.read_bytes())
    blob[-1] ^= 0x5A
    target.write_bytes(blob)
    changed = verify(client, mutated, expected_manifest_sha256=digest(mutated))
    assert not changed["ok"] and rel in changed["files"]["mismatched"] and changed["features"] is None

    swapped = cloned("swapped", separate)
    names = sorted(json.loads((swapped / "delivery.json").read_text())["sha256"])
    first, second = swapped / names[0], swapped / names[1]
    first_bytes, second_bytes = first.read_bytes(), second.read_bytes()
    first.write_bytes(second_bytes)
    second.write_bytes(first_bytes)
    changed = verify(client, swapped, expected_manifest_sha256=digest(swapped))
    assert not changed["ok"] and set(changed["files"]["mismatched"]) == {names[0], names[1]}
    assert changed["features"] is None
    assert fingerprint(separate) == before["gltf_separate"]


def main():
    import sys

    binary = sys.argv[1]
    with tempfile.TemporaryDirectory(prefix="delivery-proof-") as tmp:
        root = Path(tmp)
        client = McpClient(binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            tools = client.call("tools/list")["result"]["tools"]
            tool = next(item for item in tools if item["name"] == "blinder_verify_delivery")
            assert tool["annotations"]["readOnlyHint"] is True
            assert tool["inputSchema"]["required"] == ["output_dir"]
            absent = verify(client, root / "missing-delivery")
            assert not absent["ok"] and absent["manifest_sha256"] is None and absent["files"]["checked"] == 0
            security(client, root)
            published(client, root)
        finally:
            client.close()
    print("delivery_verify ok", flush=True)


if __name__ == "__main__":
    main()

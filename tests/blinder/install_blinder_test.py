#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Installer, checksum, and missing-artifact checks. Does not download a release.

The suite builds a tiny fake relocatable tarball and points
``BLINDER_RELEASE_BASE`` at a local ``file://`` tree. Extra arguments from
``run_suite.py`` (the Blinder binary) are ignored.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "scripts" / "install_blinder.sh"
FORMULA = ROOT / "Formula" / "blinder.rb"


def _write_fake_bundle(root: Path, version: str, platform: str) -> Path:
    bundle = root / f"blinder-{version}-{platform}"
    bundle.mkdir(parents=True)
    binary = bundle / "blinder"
    binary.write_text("#!/bin/sh\necho Blinder " + version + "\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (bundle / "INSTALL.md").write_text("fake\n", encoding="utf-8")
    return bundle


def _pack(bundle: Path, archive: Path) -> str:
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(bundle, arcname=bundle.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(archive.suffix + ".sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="utf-8"
    )
    return digest


def _run(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        ["bash", str(INSTALLER), *args],
        capture_output=True,
        text=True,
        env=merged,
    )


def main() -> int:
    assert INSTALLER.is_file(), INSTALLER
    formula = FORMULA.read_text(encoding="utf-8")
    assert "linux-arm64" in formula
    assert "linux-x64" in formula
    assert "macos-arm64" in formula
    assert "BLINDER_RELEASE_BASE" in formula
    assert "0000000000000000000000000000000000000000000000000000000000000003" in formula

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        version = "9.9.9"
        platform = "linux-x64"
        bundle = _write_fake_bundle(root / "src", version, platform)
        archive = root / f"blinder-{version}-{platform}.tar.gz"
        digest = _pack(bundle, archive)

        prefix = root / "prefix-local"
        proc = _run(["--from", str(archive), "--prefix", str(prefix), "--platform", platform])
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (prefix / "blinder").is_file()
        assert "SHA-256 ok" in proc.stdout

        bad = root / "bad.sha256"
        bad.write_text("0" * 64 + f"  {archive.name}\n", encoding="utf-8")
        proc = _run(
            [
                "--from",
                str(archive),
                "--prefix",
                str(root / "prefix-bad"),
                "--checksum",
                str(bad),
                "--platform",
                platform,
            ]
        )
        assert proc.returncode != 0
        assert "SHA-256 mismatch" in proc.stderr

        release_root = root / "releases"
        artifact_dir = release_root / f"v{version}"
        artifact_dir.mkdir(parents=True)
        published = artifact_dir / archive.name
        published.write_bytes(archive.read_bytes())
        (artifact_dir / f"{archive.name}.sha256").write_text(
            f"{digest}  {archive.name}\n", encoding="utf-8"
        )
        prefix_dl = root / "prefix-dl"
        proc = _run(
            ["--prefix", str(prefix_dl), "--platform", platform, "--version", version],
            env={"BLINDER_RELEASE_BASE": release_root.as_uri()},
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (prefix_dl / "blinder").is_file()

        proc = _run(
            ["--prefix", str(root / "missing"), "--platform", "linux-arm64", "--version", version],
            env={"BLINDER_RELEASE_BASE": release_root.as_uri()},
        )
        assert proc.returncode != 0
        combined = proc.stdout + proc.stderr
        assert "missing" in combined.lower() or "not found" in combined.lower()
        assert "linux-arm64" in combined

        proc = _run(["--platform", "windows-x64", "--from", str(archive), "--prefix", str(root / "nope")])
        assert proc.returncode != 0
        assert "unsupported platform" in (proc.stdout + proc.stderr)

    print("[PASS] install_blinder.sh checksum, local file:// release, missing linux-arm64 artifact")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

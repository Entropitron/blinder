# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Locate a local GNM ``.npz``. Weights are never downloaded."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

VARIANT_FILES = {
    "head": "gnm_head.npz",
    "openxr_head": "gnm_openxr_head.npz",
    "body": "gnm_body.npz",
}

# Published sha256 values. ``gnm_head.npz`` is accepted from both the
# google/gnm-v3 archive and the google/gnm-v4 archive; the two files share
# topology and the v4 digest is distinct. ``gnm_openxr_head.npz`` is the v3
# OpenXR head. ``gnm_body.npz`` is the google/gnm-v4 body archive. A file with
# one of these names must match a published digest. Synthetic fixtures use
# other names and are not blocked.
KNOWN_SHA256 = {
    "gnm_head.npz": (
        "2c2a86cfcc511bc636af4f1b5467b36c78fc0af36f9d65f72e28bb69ae62159d",
        "89bfb586614cf9baf7afbbe552877d6e96ea9d1877117fb8d01ebca0b0a2fc44",
    ),
    "gnm_openxr_head.npz": "3c48cc404448da815d8df0efe518777d6a6678ef15354e17a1f49b2ec8d63800",
    "gnm_body.npz": "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353",
}

# Hash -> published GNM major version. Used when a known archive is loaded so
# reported version is 3.0 or 4.0 even if the npz omits a version field.
SHA256_VERSION = {
    "2c2a86cfcc511bc636af4f1b5467b36c78fc0af36f9d65f72e28bb69ae62159d": "3.0",
    "3c48cc404448da815d8df0efe518777d6a6678ef15354e17a1f49b2ec8d63800": "3.0",
    "89bfb586614cf9baf7afbbe552877d6e96ea9d1877117fb8d01ebca0b0a2fc44": "4.0",
    "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353": "4.0",
}

VERSION_SUBDIRS = ("v4_0", "v3_0")

IDENTITY_DECODER = "identity_decoder_model.npz"
EXPRESSION_DECODER = "expression_decoder_model.npz"


class MissingWeights(FileNotFoundError):
    """A local weight file is not configured."""


def dependency_report(message: str) -> dict[str, str]:
    return {"ok": False, "code": "DEPENDENCY_MISSING", "message": message}


def _config_dir() -> Path | None:
    path = Path("/etc/blinder/gnm.json")
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not JSON") from exc
    directory = payload.get("dir")
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError(f"{path} must contain a string 'dir'")
    return Path(directory).expanduser()


def search_roots() -> list[Path]:
    """Directories that may hold the archives, most specific first."""
    roots: list[Path] = []
    env = os.environ.get("BLINDER_GNM_DIR", "").strip()
    if env:
        roots.append(Path(env).expanduser())
    configured = _config_dir()
    if configured is not None:
        roots.append(configured)
    roots.append(Path.home() / ".cache" / "blinder" / "gnm")
    return roots


def known_hashes(filename: str) -> tuple[str, ...]:
    """Published sha256 values for a known archive name, or empty if unknown."""
    expected = KNOWN_SHA256.get(filename)
    if expected is None:
        return ()
    if isinstance(expected, str):
        return (expected,)
    return tuple(expected)


def version_for_digest(filename: str, digest: str) -> str | None:
    """Return ``3.0`` or ``4.0`` when ``digest`` is a published hash for ``filename``."""
    if digest not in known_hashes(filename):
        return None
    return SHA256_VERSION.get(digest)


def _version_subdir(version: str | None) -> str | None:
    if version is None:
        return None
    text = str(version).strip()
    if text.startswith("3"):
        return "v3_0"
    if text.startswith("4"):
        return "v4_0"
    return None


def archive_dirs(root: Path, version: str | None = None) -> list[Path]:
    """Directories under ``root`` that may hold an archive, most preferred first.

    Default order is the direct root, then ``v4_0/``, then ``v3_0/``. When a
    version is requested, that version's subdirectory is tried first.
    """
    preferred = _version_subdir(version)
    ordered: list[Path] = []
    if preferred is not None:
        ordered.append(root / preferred)
    ordered.append(root)
    for name in VERSION_SUBDIRS:
        candidate = root / name
        if candidate not in ordered:
            ordered.append(candidate)
    return ordered


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(path: Path) -> str:
    """Return the sha256. Known filenames and a sidecar hash are enforced."""
    digest = sha256_file(path)
    expected = known_hashes(path.name)
    sidecar = path.parent / f"{path.name}.sha256"
    if sidecar.is_file():
        text = sidecar.read_text(encoding="utf-8").strip().split()
        if not text or text[0].lower() != digest:
            raise ValueError(f"{path.name} sha256 {digest} does not match {sidecar.name}")
    if expected and digest not in expected:
        raise ValueError(f"{path.name} sha256 {digest} does not match the published archive")
    return digest


def _existing_file(path: Path) -> Path | None:
    return path if path.is_file() else None


def _find_in_root(root: Path, filename: str, version: str | None, tried: list[str]) -> Path | None:
    for directory in archive_dirs(root, version):
        path = directory / filename
        tried.append(str(path))
        found = _existing_file(path)
        if found is not None:
            return found
    return None


def resolve_model(model: str | None, variant: str | None, version: str | None = None) -> Path:
    """Find the shape archive. ``model`` may be a file or a directory."""
    chosen = variant or "openxr_head"
    if chosen not in VARIANT_FILES:
        raise ValueError(f"variant must be one of {sorted(VARIANT_FILES)}, got {chosen!r}")
    filename = VARIANT_FILES[chosen]
    if model:
        candidate = Path(model).expanduser()
        if candidate.is_dir():
            tried: list[str] = []
            found = _find_in_root(candidate, filename, version, tried)
            if found is None:
                raise MissingWeights(f"No {filename} in {candidate}")
            return found
        if candidate.is_file():
            return candidate
        raise MissingWeights(f"GNM archive not found: {candidate}")
    env_file = os.environ.get("BLINDER_GNM_MODEL", "").strip()
    if env_file:
        candidate = Path(env_file).expanduser()
        if not candidate.is_file():
            raise MissingWeights(f"BLINDER_GNM_MODEL is not a file: {candidate}")
        return candidate
    tried = []
    for root in search_roots():
        found = _find_in_root(root, filename, version, tried)
        if found is not None:
            return found
    raise MissingWeights(
        "GNM weights are not installed. Set BLINDER_GNM_DIR or BLINDER_GNM_MODEL "
        f"to a local {filename}. Looked for: {', '.join(tried)}. "
        "Blinder does not download weights."
    )


def resolve_decoder(model_path: Path, filename: str) -> Path:
    candidate = model_path.parent / filename
    if candidate.is_file():
        return candidate
    raise MissingWeights(
        f"Missing {filename} next to {model_path.name}. Semantic sampling needs the local decoder archive."
    )

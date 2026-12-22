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

# Published sha256 values. Head names stay pinned to the Hugging Face
# google/gnm-v3 archives this package already verifies. ``gnm_body.npz`` is the
# google/gnm-v4 body archive published in that repo's model card and
# ``v4_0/checksums.sha256``. A file with one of these names must match.
# Synthetic fixtures use other names and are not blocked.
KNOWN_SHA256 = {
    "gnm_head.npz": "2c2a86cfcc511bc636af4f1b5467b36c78fc0af36f9d65f72e28bb69ae62159d",
    "gnm_openxr_head.npz": "3c48cc404448da815d8df0efe518777d6a6678ef15354e17a1f49b2ec8d63800",
    "gnm_body.npz": "262c7a3ff1a3b28926b3b251324a58c465eace7a8d1950c9da28f41db3556353",
}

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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(path: Path) -> str:
    """Return the sha256. Known filenames and a sidecar hash are enforced."""
    digest = sha256_file(path)
    expected = KNOWN_SHA256.get(path.name)
    sidecar = path.parent / f"{path.name}.sha256"
    if sidecar.is_file():
        text = sidecar.read_text(encoding="utf-8").strip().split()
        if not text or text[0].lower() != digest:
            raise ValueError(f"{path.name} sha256 {digest} does not match {sidecar.name}")
    if expected is not None and digest != expected:
        raise ValueError(f"{path.name} sha256 {digest} does not match the published archive")
    return digest


def _existing_file(path: Path) -> Path | None:
    return path if path.is_file() else None


def resolve_model(model: str | None, variant: str | None) -> Path:
    """Find the shape archive. ``model`` may be a file or a directory."""
    chosen = variant or "openxr_head"
    if chosen not in VARIANT_FILES:
        raise ValueError(f"variant must be one of {sorted(VARIANT_FILES)}, got {chosen!r}")
    filename = VARIANT_FILES[chosen]
    if model:
        candidate = Path(model).expanduser()
        if candidate.is_dir():
            found = _existing_file(candidate / filename)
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
    tried: list[str] = []
    for root in search_roots():
        tried.append(str(root / filename))
        found = _existing_file(root / filename)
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

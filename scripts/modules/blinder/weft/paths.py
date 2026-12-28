# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Resolve Weft model, native libraries, and LCQRemesh drivers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

MODEL_NAME = "v6_2_best_model_nodino.onnx"
MODEL_SPEC_NAME = "MODEL_SPEC.json"
MODEL_SHA256 = "30ca5728bb514eaeeda070d9c00bc2c8a49bb1ebc57c80d0bc320aa1be90183f"


def _resource_local() -> Path | None:
    try:
        import blinder.utils
    except ImportError:
        return None
    local = blinder.utils.resource_path("LOCAL")
    if not local:
        return None
    return Path(local)


def _candidates_model() -> list[Path]:
    paths: list[Path] = []
    env = os.environ.get("BLINDER_WEFT_MODEL")
    if env:
        paths.append(Path(env))
    local = _resource_local()
    if local is not None:
        paths.append(local / "datafiles" / "weft" / MODEL_NAME)
    here = Path(__file__).resolve()
    # Source checkout: scripts/modules/blinder/weft -> repo root.
    if len(here.parents) >= 5:
        paths.append(here.parents[4] / "release" / "datafiles" / "weft" / MODEL_NAME)
    paths.append(Path.cwd() / "release" / "datafiles" / "weft" / MODEL_NAME)
    return paths


def model_path() -> Path:
    for path in _candidates_model():
        if path.is_file():
            return path
    searched = ", ".join(str(path) for path in _candidates_model())
    raise FileNotFoundError(f"Weft ONNX model {MODEL_NAME} not found. Searched: {searched}")


def _candidates_model_spec() -> list[Path]:
    paths: list[Path] = []
    try:
        paths.append(model_path().with_name(MODEL_SPEC_NAME))
    except FileNotFoundError:
        pass
    local = _resource_local()
    if local is not None:
        paths.append(local / "datafiles" / "weft" / MODEL_SPEC_NAME)
    here = Path(__file__).resolve()
    if len(here.parents) >= 5:
        paths.append(here.parents[4] / "release" / "datafiles" / "weft" / MODEL_SPEC_NAME)
    paths.append(Path.cwd() / "release" / "datafiles" / "weft" / MODEL_SPEC_NAME)
    return paths


def model_spec_path() -> Path:
    for path in _candidates_model_spec():
        if path.is_file():
            return path
    searched = ", ".join(str(path) for path in _candidates_model_spec())
    raise FileNotFoundError(f"Weft MODEL_SPEC.json not found. Searched: {searched}")


def _native_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("BLINDER_WEFT_LIB")
    if env:
        dirs.append(Path(env))
    here = Path(__file__).resolve().parent
    dirs.extend([here, here / "native"])
    local = _resource_local()
    if local is not None:
        dirs.extend([local.parent / "lib", local / "lib", local / "lib" / "weft"])
    # Development builds drop the shared library next to the Blinder binary's lib dir.
    exe = Path(sys.executable).resolve()
    dirs.extend([exe.parent / "lib", exe.parent])
    return dirs


def find_native(names: tuple[str, ...]) -> Path:
    for directory in _native_dirs():
        for name in names:
            path = directory / name
            if path.is_file():
                return path
    searched = ", ".join(str(directory) for directory in _native_dirs())
    raise FileNotFoundError(f"Weft native file {names[0]} not found. Searched: {searched}")


def fast_raster_path() -> Path:
    if sys.platform == "darwin":
        names = ("libfast_raster.dylib", "fast_raster.dylib")
    else:
        names = ("libfast_raster.so", "fast_raster.so")
    return find_native(names)


def driver_path(name: str) -> Path:
    env = os.environ.get("LCQREMESH_BUILD")
    if env:
        candidate = Path(env) / name
        if candidate.is_file():
            return candidate
    return find_native((name,))

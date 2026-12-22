# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish a composed USD stage as a standalone USDZ, without flattening its layers."""

from collections import Counter
import hashlib
import os
from pathlib import Path
import tempfile
import zipfile

from . import runtime_metadata, stage_edits, stage_validation


def _dependencies(path):
    from pxr import UsdUtils

    layers, assets, missing = UsdUtils.ComputeAllDependencies(str(path))
    if missing:
        raise ValueError(f"Unresolved USD dependency: {missing[0]}")
    if not layers:
        raise ValueError(f"No readable USD layers in {path}")
    return {layer.realPath for layer in layers}, set(assets)


def _inputs(source, project):
    from pxr import Ar

    layers, assets = _dependencies(source)
    files = set()
    for name in layers | assets:
        # A package dependency and its inner layers represent one file on disk.
        outer = Ar.SplitPackageRelativePathOuter(name)[0] if Ar.IsPackageRelativePath(name) else name
        path = Path(outer).resolve(strict=True)
        if not path.is_file() or not path.is_relative_to(project):
            raise ValueError(f"USD dependency outside project_root or not a file: {name}")
        files.add(path)
    digests = {path: runtime_metadata._sha256(path) for path in files}
    # USD layers may have their references rewritten by localization. Textures,
    # audio and whole nested packages must retain their exact bytes.
    opaque = Counter(digest for path, digest in digests.items()
                     if path.suffix.lower() not in {".usd", ".usda", ".usdc"})
    return digests, opaque


def _check_package(package, expected_count, opaque):
    from pxr import Ar, Sdf

    layers, assets = _dependencies(package)
    members = set()
    for identifier in (layers | assets) - {str(package)}:
        if not Ar.IsPackageRelativePath(identifier):
            raise ValueError(f"USDZ retained external dependency: {identifier}")
        outer, member = Ar.SplitPackageRelativePathOuter(identifier)
        if outer != str(package):
            raise ValueError(f"USDZ references another package: {identifier}")
        if Ar.IsPackageRelativePath(member):
            member = Ar.SplitPackageRelativePathOuter(member)[0]
        members.add(member)

    native = Sdf.ZipFile.Open(str(package))
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        if (len(names) != expected_count or len(set(names)) != len(names)
                or set(names[1:]) != members or Path(names[0]).suffix.lower() not in {".usd", ".usda", ".usdc"}):
            raise ValueError("USDZ member list does not match the source dependency graph")
        found = Counter()
        for name in names:
            info = native.GetFileInfo(name)
            if info.dataOffset % 64 or info.compressionMethod or info.encrypted:
                raise ValueError(f"Invalid USDZ member layout: {name}")
            if Path(name).suffix.lower() not in {".usd", ".usda", ".usdc"}:
                with archive.open(name) as stream:
                    found[hashlib.file_digest(stream, "sha256").hexdigest()] += 1
        if found != opaque:
            raise ValueError("USDZ changed the contents of a non-layer dependency")
    checks = stage_validation.validate_stage(str(package))
    if not checks["ok"]:
        raise ValueError(f"USDZ validation failed: {checks.get('unavailable') or checks['issues'][:3]}")
    return checks


def package_usdz(filepath, output_dir, project_root=None, profile=None, limits=None, strict=True):
    """Localize a trusted on-disk stage; project_root limits inclusion, not USD resolution.

    ``profile`` is optional. ``realitykit`` (and aliases apple, quicklook, visionos,
    usd_arkit) runs Apple USDZ delivery checks after packaging. Omitting profile
    keeps the generic package path unchanged.
    """
    from pxr import Sdf, UsdUtils
    from .realitykit_profile import resolve_profile, validate_realitykit_usdz

    canonical = resolve_profile(profile)
    if canonical is None and limits is not None:
        raise ValueError("limits require a RealityKit delivery profile")
    if not isinstance(strict, bool):
        raise ValueError("strict must be a boolean")

    source = Path(stage_edits._existing_stage_path(filepath)).resolve()
    if source.suffix.lower() == ".usdz":
        raise ValueError("Expected an unpackaged USD, USDA or USDC root layer")
    project = Path(project_root).resolve(strict=True) if project_root else source.parent
    if not project.is_dir() or not source.is_relative_to(project):
        raise ValueError("Source must be inside project_root")
    destination = Path(output_dir).resolve()
    if os.path.lexists(Path(output_dir)):
        raise FileExistsError(f"Output already exists: {output_dir}")
    hashes, opaque = _inputs(source, project)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".usdz-", dir=destination.parent) as tmp:
        folder = Path(tmp) / "publish"
        folder.mkdir()
        package = folder / "asset.usdz"
        if not UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath(str(source)), str(package)):
            raise RuntimeError("OpenUSD could not localize the stage into a USDZ")
        checks = _check_package(package, len(hashes), opaque)
        sidecar = runtime_metadata.transfer_usd_sidecar(source, package)
        if any(runtime_metadata._sha256(path) != digest for path, digest in hashes.items()):
            raise ValueError("USD inputs changed during packaging")
        report = {
            "filepath": str(destination / package.name), "output_dir": str(destination),
            "sha256": runtime_metadata._sha256(package), "bytes": package.stat().st_size,
            "members": len(hashes), "runtime_sidecar": sidecar, "flattened": False,
            "validators": checks["validators"], "counts": checks["counts"],
        }
        if canonical is not None:
            realitykit = validate_realitykit_usdz(str(package), limits)
            report["profile"] = canonical
            report["realitykit"] = realitykit
            if strict and not realitykit["ok"]:
                first = realitykit["errors"][0]
                raise ValueError(
                    f"RealityKit profile failed: {first['id']}: {first['message']}. {first['hint']}"
                )
        folder.rename(destination)
    return report

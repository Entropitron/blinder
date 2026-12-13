# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Split a self-contained USD animation into native, independently readable value clips."""

from bisect import bisect_left, bisect_right
import math
import os
from pathlib import Path
import shutil
import tempfile

from .runtime_metadata import transfer_usd_sidecar
from .stage_edits import _existing_stage_path


def _channels(layer, Sdf):
    if len(layer.rootPrims) != 1 or layer.rootPrims[0].name != layer.defaultPrim:
        raise ValueError("Expected one root prim named by defaultPrim")
    if layer.subLayerPaths or layer.pseudoRoot.HasInfo("layerRelocates"):
        raise ValueError("Expected a self-contained USD layer without sublayers or relocates")

    channels = []

    def visit(path):
        if path.IsPrimPath():
            prim = layer.GetPrimAtPath(path)
            if any(prim.HasInfo(key) for key in (
                    "references", "payload", "inheritPaths", "specializes", "variantSetNames",
                    "clips", "clipSets", "relocates")) or prim.variantSets:
                raise ValueError(f"Unsupported composition at {path}; supply a single animation layer")
        elif path.IsPropertyPath():
            attr = layer.GetAttributeAtPath(path)
            if attr and attr.GetNumTimeSamples() > 1:
                if attr.variability != Sdf.VariabilityVarying:
                    raise ValueError(f"Cannot clip uniform property {path}")
                times = attr.ListTimeSamples()
                if not all(map(math.isfinite, times)):
                    raise ValueError(f"Nonfinite sample time at {path}")
                channels.append((attr, times))

    layer.Traverse("/", visit)
    if not channels:
        raise ValueError("Expected at least one attribute with multiple time samples")
    return channels


def _segment(layer, channels, start, end, Sdf):
    # Copy actual bracketing keys, not an evaluated value at the cut. Each
    # property has its own clock; this also works for held data and rotations.
    for attr, times in channels:
        first = max(0, bisect_right(times, start) - 1)
        stop = bisect_left(times, end) + 1
        dest = layer.GetAttributeAtPath(attr.path)
        for time in times[first:stop]:
            value = attr.QueryTimeSample(time)
            if isinstance(value, Sdf.ValueBlock):
                raise ValueError(f"Cannot split blocked time sample at {attr.path} ({time})")
            dest.SetTimeSample(time, value)


def _export(layer, path):
    if not layer.Export(str(path)):
        raise RuntimeError(f"Could not export {path.name}")


def _write(source, folder, stride):
    from pxr import Sdf, Usd, UsdUtils

    # No edits to a shared layer in the process-wide Sdf registry. Reopening a
    # revised source at the same path must also pick up the latest bytes.
    layer = Sdf.Layer.OpenAsAnonymous(source)
    if not layer:
        raise ValueError("Cannot open USD animation layer")
    channels = _channels(layer, Sdf)
    if any(UsdUtils.ExtractExternalReferences(layer.identifier)):
        raise ValueError("Expected a self-contained layer without external asset paths")
    times = sorted({t for _, keys in channels for t in keys})
    starts = range(0, len(times) - 1, stride)
    if len(starts) > 4096:
        raise ValueError("More than 4096 clips; increase samples_per_clip")
    manifest = Sdf.Layer.CreateAnonymous(".usda")
    for attr, _ in channels:
        owner = Sdf.CreatePrimInLayer(manifest, attr.path.GetPrimPath())
        Sdf.AttributeSpec(owner, attr.name, attr.typeName, attr.variability, attr.custom)
    _export(manifest, folder / "manifest.usda")
    paths, active = [], []
    for i, index in enumerate(starts):
        segment = Sdf.Layer.CreateAnonymous(".usdc")
        segment.TransferContent(manifest)
        end = times[min(index + stride, len(times) - 1)]
        with Sdf.ChangeBlock():
            _segment(segment, channels, times[index], end, Sdf)
        name = f"clip-{i:04}.usdc"
        _export(segment, folder / name)
        paths.append(Sdf.AssetPath("./" + name))
        active.append((times[index], i))
        del segment

    # A default on the same layer stack would mask the clips. Keep all the
    # source defaults and single keys in a weaker reference, not a sublayer.
    with Sdf.ChangeBlock():
        for attr, _ in channels:
            attr.ClearInfo("timeSamples")
    _export(layer, folder / "topology.usdc")
    root = Sdf.Layer.CreateNew(str(folder / "stage.usda"))
    for key in layer.pseudoRoot.ListInfoKeys():
        root.pseudoRoot.SetInfo(key, layer.pseudoRoot.GetInfo(key))
    stage = Usd.Stage.Open(root)
    prim = stage.OverridePrim(layer.rootPrims[0].path)
    prim.GetReferences().AddReference("./topology.usdc")
    api = Usd.ClipsAPI(prim)
    api.SetClipPrimPath(str(prim.GetPath()))
    api.SetClipManifestAssetPath(Sdf.AssetPath("./manifest.usda"))
    api.SetClipAssetPaths(paths)
    api.SetClipActive(active)
    if not root.Save() or stage.GetCompositionErrors():
        raise RuntimeError("Cannot compose USD clip stage")
    for attr, keys in channels:
        composed = stage.GetAttributeAtPath(attr.path)
        if not composed or composed.GetResolveInfo(keys[0]).GetSource() != Usd.ResolveInfoSourceValueClips:
            raise ValueError(f"Value clips do not resolve on {attr.path}")
    return {
        "prim_path": str(prim.GetPath()), "clip_count": len(paths), "channel_count": len(channels),
        "sample_times": len(times), "first_sample": times[0], "last_sample": times[-1],
        "time_codes_per_second": stage.GetTimeCodesPerSecond(), "flattened": False,
    }


def build(filepath, output_dir, samples_per_clip=24):
    source = _existing_stage_path(filepath)
    if type(samples_per_clip) is not int or samples_per_clip < 1:
        raise ValueError("samples_per_clip must be a positive integer")
    output = Path(output_dir).absolute()
    if os.path.lexists(output):
        raise FileExistsError(f"Output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=".clips-", dir=output.parent))
    try:
        report = _write(source, folder, samples_per_clip)
        report["runtime_sidecar"] = transfer_usd_sidecar(source, folder / "stage.usda")
        folder.rename(output)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {**report, "filepath": str(output / "stage.usda"), "output_dir": str(output)}

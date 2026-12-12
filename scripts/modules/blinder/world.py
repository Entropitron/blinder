# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a payload-based USD stage and matching runtime cells from paired assets."""

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import shutil
import tempfile

from . import export, gltf_document


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _stage(path, name):
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/" + name).GetPrim())
    return stage


def _assets(root, prototypes):
    from pxr import Usd, UsdGeom

    assets = {}
    for name, pair in prototypes.items():
        asset = {}
        for ext in ("glb", "usdz"):
            path = Path(pair[ext])
            if path.suffix.lower() != "." + ext:
                raise ValueError(f"Expected a .{ext} file for {name}")
            digest = export._sha256_file(path)
            dest = root / f"{digest}.{ext}"
            if not dest.exists():
                shutil.copyfile(path, dest)
                if export._sha256_file(dest) != digest:
                    raise ValueError(f"Asset changed while copying: {name}")
            asset[ext] = dest.name
        doc = gltf_document._read(root / asset["glb"])
        for key in ("images", "buffers"):
            if any("uri" in entry and not entry["uri"].startswith("data:") for entry in doc.get(key, [])):
                raise ValueError(f"{name}: external {key} are not portable in a world package")
        stage = Usd.Stage.Open(str(root / asset["usdz"]))
        if (not stage.GetDefaultPrim() or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y
                or UsdGeom.GetStageMetersPerUnit(stage) != 1):
            raise ValueError(f"{name}: USDZ needs a default prim and Y-up metre coordinates")
        assets[name] = asset
    return assets


def _write_cell(path, entries, assets):
    from pxr import Gf, UsdGeom

    stage = _stage(path, "Cell")
    for item in entries:
        # Instance ID stays independent of array order and USD identifier restrictions.
        name = "i_" + item["id"].encode().hex()
        placement = UsdGeom.Xform.Define(stage, "/Cell/" + name)
        placement.GetPrim().SetCustomDataByKey("blinder:id", item["id"])
        placement.AddTranslateOp().Set(Gf.Vec3d(*item["position"]))
        placement.AddRotateYOp().Set(item.get("yaw_degrees", 0))
        placement.AddScaleOp().Set(Gf.Vec3f(item.get("scale", 1)))
        child = stage.OverridePrim(placement.GetPath().AppendChild("Asset"))
        child.GetReferences().AddReference("./" + assets[item["prototype"]]["usdz"])
        child.SetInstanceable(True)
        if not child.IsInstance():
            raise ValueError(f"Could not instantiate {item['id']}")
    stage.GetRootLayer().Save()


def _reuse(previous, path, key):
    if previous is None:
        return False
    entry = previous["index"].get(key)
    if not entry:
        return False
    source = previous["root"] / path.name
    if not source.is_file() or export._sha256_file(source) != entry["usd_sha256"]:
        return False
    shutil.copyfile(source, path)
    return True


def compile_world(output_dir, prototypes, instances, *, cell_size=32, previous_dir=None):
    """Use Y-up metre coordinates throughout. Partition by X/Z origin, not object extent."""
    from pxr import Usd

    destination = Path(output_dir).absolute()
    if destination.exists():
        raise ValueError("Choose a new output directory")
    if not math.isfinite(cell_size) or cell_size <= 0:
        raise ValueError("Expected positive cell_size in metres")
    previous = None
    if previous_dir:
        old = Path(previous_dir)
        prior = json.loads((old / "world.json").read_text(encoding="utf-8"))
        if prior["version"] != 1:
            raise ValueError("Incompatible world version")
        previous = {"root": old, "index": {entry["key"]: entry for entry in prior["cells"]}}
    groups = defaultdict(list)
    seen = set()
    for item in instances:
        if not item["id"] or item["id"] in seen:
            raise ValueError(f"Missing or duplicate instance ID: {item['id']}")
        seen.add(item["id"])
        if item["prototype"] not in prototypes or item.get("scale", 1) <= 0:
            raise ValueError(f"Unknown prototype or invalid scale on {item['id']}")
        x, _, z = item["position"]
        groups[math.floor(x / cell_size), math.floor(z / cell_size)].append(item)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".world-") as tmp:
        root = Path(tmp)
        assets = _assets(root, prototypes)
        stage = _stage(root / "world.usda", "World")
        manifest = {"version": 1, "up": "Y", "units": "meters", "cell_size": cell_size, "cells": []}
        reused = 0
        for coord, entries in sorted(groups.items()):
            entries.sort(key=lambda item: item["id"])
            cell_assets = {item["prototype"]: assets[item["prototype"]] for item in entries}
            data = _canonical({"version": 1, "instances": entries, "prototypes": cell_assets})
            key = hashlib.sha256(data).hexdigest()
            path = root / (key + ".usda")
            path.with_suffix(".json").write_bytes(data)
            if _reuse(previous, path, key):
                reused += 1
            else:
                _write_cell(path, entries, cell_assets)
            name = ("c_%d_%d" % coord).replace("-", "n")
            prim = stage.OverridePrim("/World/" + name)
            prim.GetPayloads().AddPayload("./" + path.name)
            manifest["cells"].append({
                "coord": coord, "key": key, "count": len(entries), "prim": str(prim.GetPath()),
                "runtime": path.with_suffix(".json").name, "usd": path.name,
                "usd_sha256": export._sha256_file(path),
            })
        stage.GetRootLayer().Save()
        check = Usd.Stage.Open(str(root / "world.usda"))
        actual = [prim.GetCustomDataByKey("blinder:id") for prim in check.Traverse() if prim.GetName().startswith("i_")]
        if sorted(actual) != sorted(seen):
            raise ValueError("Composed USD instance IDs differ from the runtime index")
        (root / "world.json").write_bytes(_canonical(manifest))
        root.rename(destination)
    return {"output_dir": str(destination), "cells": len(groups), "reused": reused,
            "instances": len(seen), "prototypes": len(assets)}

# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Thin Unreal Interchange helper for a delivered GLB or USDZ.

Usage, from the Unreal Editor Python console:

    import unreal_import
    unreal_import.import_delivery("/abs/path/asset.glb", "/Game/Blinder")

The helper asks Interchange to import the file, then reads
``extras.blinder_runtime`` from a GLB or the sibling ``.runtime.json``.
It does not rewrite the asset.
"""

from __future__ import annotations

import json
from pathlib import Path


def read_runtime(filepath: str) -> dict:
    path = Path(filepath)
    sidecar = Path(str(path) + ".runtime.json")
    if sidecar.is_file():
        return json.loads(sidecar.read_text(encoding="utf-8"))
    if path.suffix.lower() not in {".glb", ".gltf"}:
        return {}
    data = path.read_bytes()
    if path.suffix.lower() == ".gltf":
        document = json.loads(data.decode("utf-8"))
    else:
        if data[:4] != b"glTF" or len(data) < 20:
            return {}
        length = int.from_bytes(data[12:16], "little")
        document = json.loads(data[20:20 + length].decode("utf-8"))
    scenes = document.get("scenes") or []
    scene = scenes[document.get("scene", 0)] if scenes else {}
    runtime = {"scene": (scene.get("extras") or {}).get("blinder_runtime"), "nodes": []}
    for node in document.get("nodes") or []:
        block = (node.get("extras") or {}).get("blinder_runtime")
        if block:
            runtime["nodes"].append({"name": node.get("name"), **block})
    return runtime


def import_delivery(filepath: str, destination: str = "/Game/Blinder") -> dict:
    runtime = read_runtime(filepath)
    try:
        import unreal
    except ImportError as exc:
        raise RuntimeError("Run this helper inside Unreal Editor Python") from exc
    task = unreal.AssetImportTask()
    task.filename = str(filepath)
    task.destination_path = destination
    task.automated = True
    task.save = True
    task.replace_existing = True
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    return {"imported": list(task.imported_object_paths), "runtime": runtime}


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        raise SystemExit("usage: unreal_import.py asset.glb")
    print(json.dumps(read_runtime(sys.argv[1]), indent=2))

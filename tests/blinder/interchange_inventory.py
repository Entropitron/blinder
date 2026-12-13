# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regenerate the offline inventory from a KhronosGroup/glTF Git tree and isolated usd-core installs."""

import argparse
import json
from pathlib import Path
import re
import subprocess


def gltf_inventory(tree):
    if tree["truncated"] is not False or not re.fullmatch("[0-9a-f]{40}", tree["sha"]):
        raise ValueError("Expected an untruncated recursive Git tree at a pinned revision")
    core = []
    extensions = {}
    for entry in tree["tree"]:
        parts = entry["path"].split("/")
        if (entry["type"] == "blob" and len(parts) == 4 and parts[:3] == ["specification", "2.0", "schema"]
                and parts[3].endswith(".schema.json")):
            core.append(parts[3].removesuffix(".schema.json"))
        if entry["type"] == "tree" and len(parts) == 4 and parts[:2] == ["extensions", "2.0"]:
            extensions.setdefault(parts[2], []).append(parts[3])
    if "glTF" not in core or not {"Khronos", "Vendor", "Archived"} <= extensions.keys():
        raise ValueError("Incomplete glTF 2.0 core schema or extension tree")
    return {"revision": tree["sha"], "core": sorted(core),
            "extensions": {group: sorted(ids) for group, ids in extensions.items()}}


def usd_inventory():
    from pxr import Plug, Tf, Usd

    registry = Usd.SchemaRegistry()
    plugins = Plug.Registry()
    schemas = {}
    for cls in Tf.Type.Find(Usd.SchemaBase).GetAllDerivedTypes():
        # Keep the registered identifier, including version suffixes such as Cylinder_1.
        name = registry.GetSchemaTypeName(cls)
        if not name:
            raise ValueError(f"No schema identifier for {cls.typeName}")
        schemas.setdefault(plugins.GetPluginForType(cls).name, []).append(name)
    version = ".".join(map(str, Usd.GetVersion()))
    return version, {plugin: sorted(ids) for plugin, ids in schemas.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gltf-tree", type=Path, required=True)
    parser.add_argument("--usd-python", action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = {"gltf": gltf_inventory(json.loads(args.gltf_tree.read_text())), "usd": {}}
    for python in args.usd_python:
        # Separate interpreters: different libusd builds must not share a process.
        probe = "import runpy,json,sys; print(json.dumps(runpy.run_path(sys.argv[1])['usd_inventory']()))"
        version, schemas = json.loads(subprocess.check_output([python, "-I", "-c", probe, __file__]))
        if version in data["usd"] or not {"usdGeom", "usdLux", "usdSkel", "usdShade"} <= schemas.keys():
            raise ValueError(f"Duplicate or incomplete OpenUSD inventory: {version}")
        data["usd"][version] = schemas
    args.out.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")

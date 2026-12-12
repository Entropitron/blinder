#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Runtime metadata tests. The Blinder binary is the only positional argument.

    python3 tests/blinder/runtime_metadata_test.py /path/to/blinder

Pure Python covers validation, GLB/glTF extras, and sidecar stale/missing.
USD/USDA/USDC writes and USDZ reads run inside that binary via pxr.
"""

from __future__ import annotations

import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

MARKER = "BLINDER_RUNTIME_METADATA:"
MODULE_DIR = Path(__file__).resolve().parents[2] / "scripts" / "modules" / "blinder"
_JSON = 0x4E4F534A
_BIN = 0x004E4942


def load_module():
    path = MODULE_DIR / "runtime_metadata.py"
    spec = importlib.util.spec_from_file_location("runtime_metadata_under_test", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def metadata() -> dict:
    return {
        "scene": {
            "id": "scene_main",
            "components": {"engine:event": {"name": "start", "payload": None}},
        },
        "nodes": [{
            "name": "Socket",
            "id": "node_socket",
            "components": {
                "engine:socket": {"kind": "power", "voltage": 12, "enabled": True, "tags": ["a", "b"]},
            },
        }],
    }


def _expect_validation(rm, value: dict) -> None:
    try:
        rm.annotate("unused.glb", value)
    except rm.MetadataValidationError:
        return
    raise AssertionError(f"expected MetadataValidationError for {value!r}")


def test_validation(rm) -> None:
    _expect_validation(rm, {})
    _expect_validation(rm, {"scene": {"id": "scene_main", "components": {}}, "nodes": [], "extra": 1})
    _expect_validation(rm, {"scene": {"id": "scene_main", "components": {"socket": {}}}, "nodes": []})
    _expect_validation(rm, {
        "scene": {"id": "scene_main", "components": {}},
        "nodes": [{"name": "Socket", "id": "scene_main", "components": {}}],
    })
    _expect_validation(rm, {
        "scene": {"id": "scene_main", "components": {"engine:event": {"x": float("nan")}}},
        "nodes": [],
    })
    notes: list = []
    typed = rm._to_usd_typed({"engine:event": {"name": "start", "payload": None}}, "scene.components", notes)
    assert notes[0]["feature"] == "usd_null"
    assert "payload" not in typed["engine:event"]
    notes.clear()
    assert rm._to_usd_typed([], "scene.components.empty", notes) is rm._OMIT
    assert notes[0]["feature"] == "usd_empty_array"
    print("[PASS] test_validation")


def _pack_glb(doc: dict, blob: bytes) -> bytes:
    payload = json.dumps(doc).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    blob += b"\x00" * ((4 - len(blob) % 4) % 4)
    body = struct.pack("<II", len(payload), _JSON) + payload
    body += struct.pack("<II", len(blob), _BIN) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _glb_chunks(data: bytes) -> tuple[dict, bytes]:
    offset = 12
    chunks = []
    while offset < len(data):
        length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunks.append((chunk_type, data[offset:offset + length]))
        offset += length
    document = json.loads(chunks[0][1])
    blob = next(chunk for chunk_type, chunk in chunks if chunk_type == _BIN)
    return document, blob


def _scene_doc() -> dict:
    return {
        "asset": {"version": "2.0", "generator": "test"},
        "scene": 0,
        "scenes": [{"name": "Main", "nodes": [0], "extras": {"keep": 1}}],
        "nodes": [
            {"name": "Lamp", "mesh": 0},
            {"name": "Socket", "mesh": 0, "extras": {"keep": True}},
        ],
    }


def test_gltf_and_sidecar(rm) -> None:
    blob = b"BINDATA!"
    with tempfile.TemporaryDirectory() as tmp:
        glb_path = os.path.join(tmp, "lamp.glb")
        with open(glb_path, "wb") as handle:
            handle.write(_pack_glb(_scene_doc(), blob))
        annotated = rm.annotate(glb_path, metadata())
        assert annotated["kind"] == "glb"
        assert annotated["embedded"] == "gltf_extras"
        assert annotated["unsupported"] == []
        assert annotated["node_ids"] == {"Socket": "node_socket"}
        raw = Path(glb_path).read_bytes()
        document, found_blob = _glb_chunks(raw)
        assert found_blob.startswith(blob)
        assert document["scenes"][0]["extras"]["keep"] == 1
        block = document["nodes"][1]["extras"]
        assert block["keep"] is True
        assert block["blinder_runtime"]["id"] == "node_socket"
        assert block["blinder_runtime"]["components"]["engine:socket"]["voltage"] == 12
        side_text = Path(annotated["sidecar_path"]).read_text(encoding="utf-8")
        assert tmp not in side_text
        sidecar = json.loads(side_text)
        assert sidecar["format"] == "blinder.runtime"
        assert sidecar["version"] == 1
        assert set(sidecar["asset"]) == {"sha256", "kind"}
        assert sidecar["asset"]["sha256"] == annotated["sha256"]
        verified = rm.verify(glb_path)
        assert verified["ok"] is True and verified["status"] == "ok" and verified["kind"] == "glb"
        assert verified["metadata"]["scene"]["components"]["engine:event"]["payload"] is None
        again = rm.annotate(glb_path, metadata())
        assert again["sha256"] == annotated["sha256"]
        assert Path(glb_path).read_bytes() == raw

        os.remove(annotated["sidecar_path"])
        missing = rm.verify(glb_path)
        assert missing["status"] == "missing" and missing["kind"] == "glb"

        rm.annotate(glb_path, metadata())
        with open(glb_path, "ab") as handle:
            handle.write(b"\n")
        stale = rm.verify(glb_path)
        assert stale["status"] == "stale"
        assert stale["sha256"] != stale["expected_sha256"]

        fresh = os.path.join(tmp, "fresh.glb")
        with open(fresh, "wb") as handle:
            handle.write(_pack_glb(_scene_doc(), blob))
        custom = os.path.join(tmp, "custom.runtime.json")
        rm.annotate(fresh, metadata(), sidecar_path=custom)
        assert not os.path.exists(fresh + ".runtime.json")
        assert rm.verify(fresh)["status"] == "missing"
        assert rm.verify(fresh, custom)["ok"] is True
        edited = json.loads(Path(custom).read_text(encoding="utf-8"))
        edited["scene"]["id"] = "other_scene"
        Path(custom).write_text(json.dumps(edited), encoding="utf-8")
        mismatch = rm.verify(fresh, custom)
        assert mismatch["status"] == "mismatch"
        assert any("scene id" in error for error in mismatch["errors"])

        gltf_path = os.path.join(tmp, "lamp.gltf")
        bin_path = os.path.join(tmp, "data.bin")
        Path(bin_path).write_bytes(b"mesh")
        doc = _scene_doc()
        doc["buffers"] = [{"uri": "data.bin", "byteLength": 4}]
        Path(gltf_path).write_text(json.dumps(doc), encoding="utf-8")
        rm.annotate(gltf_path, metadata())
        assert Path(bin_path).read_bytes() == b"mesh"
        rewritten = json.loads(Path(gltf_path).read_text(encoding="utf-8"))
        assert rewritten["asset"]["generator"] == "test"
        assert rewritten["buffers"][0]["uri"] == "data.bin"
        assert rm.verify(gltf_path)["kind"] == "gltf"

        dup = os.path.join(tmp, "dup.glb")
        dup_doc = _scene_doc()
        dup_doc["nodes"].append({"name": "Socket", "mesh": 0})
        with open(dup, "wb") as handle:
            handle.write(_pack_glb(dup_doc, blob))
        try:
            rm.annotate(dup, metadata())
            raise AssertionError("ambiguous node name was accepted")
        except rm.RuntimeMetadataError as exc:
            assert "ambiguous" in str(exc)

        old = os.path.join(tmp, "v1.gltf")
        Path(old).write_text(json.dumps({"asset": {"version": "1.0"}, "scenes": [{}], "nodes": []}), encoding="utf-8")
        try:
            rm.annotate(old, {"scene": {"id": "scene_main", "components": {}}, "nodes": []})
            raise AssertionError("glTF 1.0 was accepted")
        except rm.UnsupportedFeature as exc:
            assert exc.feature == "gltf_version"

        package = os.path.join(tmp, "lamp.usdz")
        Path(package).write_bytes(b"PK\x03\x04")
        try:
            rm.annotate(package, metadata())
            raise AssertionError("annotate accepted .usdz")
        except rm.UnsupportedFeature as exc:
            assert exc.feature == "usdz"
        assert not os.path.exists(package + ".runtime.json")
        package_report = rm.verify(package)
        assert package_report["kind"] == "usdz"
        assert package_report["status"] == "missing"

        other = os.path.join(tmp, "lamp.fbx")
        Path(other).write_bytes(b"Kaydara")
        assert rm.verify(other)["status"] == "unsupported"
        assert rm.verify(os.path.join(tmp, "missing.glb"))["status"] == "missing"
    print("[PASS] test_gltf_and_sidecar")


def test_usd_in_blinder(binary: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        script_path = os.path.join(tmp, "run.py")
        Path(script_path).write_text(
            "import hashlib, json, os, zipfile\n"
            "import blinder\n"
            f"blinder.__path__.insert(0, {str(MODULE_DIR)!r})\n"
            "import blinder.runtime_metadata as rm\n"
            "from pxr import Sdf, Usd, UsdGeom\n"
            f"metadata = json.loads({json.dumps(json.dumps(metadata()))})\n"
            f"outdir = {tmp!r}\n"
            "def make(path):\n"
            "    stage = Usd.Stage.CreateNew(path)\n"
            "    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)\n"
            "    world = stage.DefinePrim('/World', 'Xform')\n"
            "    stage.SetDefaultPrim(world)\n"
            "    stage.DefinePrim('/World/Socket', 'Xform')\n"
            "    stage.GetRootLayer().Save()\n"
            "def socket(path):\n"
            "    stage = Usd.Stage.Open(path)\n"
            "    stage.GetRootLayer().Reload(True)\n"
            "    prim = next(item for item in stage.Traverse() if item.GetName() == 'Socket')\n"
            "    attr = prim.GetAttribute('blinder:runtime:component:engine:socket:voltage')\n"
            "    return stage, prim, attr\n"
            "result = {'module': rm.__file__}\n"
            "for ext in ('usda', 'usdc', 'usd'):\n"
            "    path = os.path.join(outdir, 'lamp.' + ext)\n"
            "    make(path)\n"
            "    ann = rm.annotate(path, metadata)\n"
            "    ver = rm.verify(path)\n"
            "    stage, _prim, attr = socket(path)\n"
            "    result[ext] = {\n"
            "        'ok': ver['ok'], 'kind': ver['kind'], 'ann_kind': ann['kind'],\n"
            "        'embedded': ann['embedded'], 'voltage': attr.Get(), 'vtype': str(attr.GetTypeName()),\n"
            "        'scene_id': stage.GetRootLayer().customLayerData.get('blinder:runtime:scene:id'),\n"
            "        'payload': ver['metadata']['scene']['components']['engine:event']['payload'],\n"
            "        'features': [item['feature'] for item in ann['unsupported']],\n"
            "    }\n"
            "usda = os.path.join(outdir, 'lamp.usda')\n"
            "result['usda_text'] = 'blinder:runtime:scene:id' in open(usda, encoding='utf-8').read()\n"
            "result['usdc_magic'] = open(os.path.join(outdir, 'lamp.usdc'), 'rb').read(8) == b'PXR-USDC'\n"
            "usdz = os.path.join(outdir, 'lamp.usdz')\n"
            "with zipfile.ZipFile(usdz, 'w') as packed:\n"
            "    info = zipfile.ZipInfo('lamp.usda')\n"
            "    info.compress_type = zipfile.ZIP_STORED\n"
            "    packed.writestr(info, open(usda, 'rb').read())\n"
            "digest = hashlib.sha256(open(usdz, 'rb').read()).hexdigest()\n"
            "side = json.loads(open(usda + '.runtime.json', encoding='utf-8').read())\n"
            "side['asset']['sha256'] = digest\n"
            "side['asset']['kind'] = 'usdz'\n"
            "with open(usdz + '.runtime.json', 'w', encoding='utf-8') as handle:\n"
            "    json.dump(side, handle)\n"
            "usdz_ver = rm.verify(usdz)\n"
            "try:\n"
            "    rm.annotate(usdz, metadata)\n"
            "    usdz_feature = None\n"
            "except rm.UnsupportedFeature as exc:\n"
            "    usdz_feature = exc.feature\n"
            "result['usdz'] = {'ok': usdz_ver['ok'], 'kind': usdz_ver['kind'], 'status': usdz_ver['status'],\n"
            "    'annotate': usdz_feature, 'voltage': usdz_ver['metadata']['nodes'][0]['components']['engine:socket']['voltage']}\n"
            "updated = json.loads(json.dumps(metadata))\n"
            "updated['nodes'][0]['components']['engine:socket'] = {'voltage': 5, 'enabled': False}\n"
            "usd = os.path.join(outdir, 'lamp.usd')\n"
            "rm.annotate(usd, updated)\n"
            "_stage, prim, attr = socket(usd)\n"
            "result['retag'] = {'voltage': attr.Get(), 'tags': prim.HasAttribute('blinder:runtime:component:engine:socket:tags'), 'ok': rm.verify(usd)['ok']}\n"
            "with open(usda, 'ab') as handle:\n"
            "    handle.write(b'\\n')\n"
            "result['stale'] = rm.verify(usda)['status']\n"
            "os.remove(os.path.join(outdir, 'lamp.usdc.runtime.json'))\n"
            "result['missing'] = rm.verify(os.path.join(outdir, 'lamp.usdc'))['status']\n"
            "amb = os.path.join(outdir, 'amb.usda')\n"
            "stage = Usd.Stage.CreateNew(amb)\n"
            "world = stage.DefinePrim('/World', 'Xform')\n"
            "stage.SetDefaultPrim(world)\n"
            "stage.DefinePrim('/World/A/Socket', 'Xform')\n"
            "stage.DefinePrim('/World/B/Socket', 'Xform')\n"
            "stage.GetRootLayer().Save()\n"
            "try:\n"
            "    rm.annotate(amb, metadata)\n"
            "    result['ambiguous'] = False\n"
            "except rm.RuntimeMetadataError as exc:\n"
            "    result['ambiguous'] = 'ambiguous' in str(exc)\n"
            f"print({MARKER!r} + json.dumps(result))\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [binary, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise AssertionError(f"Blinder exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
        line = next(item for item in proc.stdout.splitlines() if item.startswith(MARKER))
        data = json.loads(line[len(MARKER):])
    module_path = Path(data["module"]).resolve()
    assert module_path == (MODULE_DIR / "runtime_metadata.py").resolve(), module_path
    for ext in ("usda", "usdc", "usd"):
        item = data[ext]
        assert item["ok"] is True, item
        assert item["kind"] == ext and item["ann_kind"] == ext
        assert item["embedded"] == "usd_custom_data"
        assert item["voltage"] == 12 and item["vtype"] == "int"
        assert item["scene_id"] == "scene_main"
        assert item["payload"] is None
        assert "usd_null" in item["features"]
    assert data["usda_text"] is True
    assert data["usdc_magic"] is True
    assert data["usdz"] == {"ok": True, "kind": "usdz", "status": "ok", "annotate": "usdz", "voltage": 12}
    assert data["retag"] == {"voltage": 5, "tags": False, "ok": True}
    assert data["stale"] == "stale"
    assert data["missing"] == "missing"
    assert data["ambiguous"] is True
    print("[PASS] test_usd_in_blinder")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: runtime_metadata_test.py BLINDER", file=sys.stderr)
        return 2
    binary = argv[0]
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        print(f"blinder binary is not executable: {binary}", file=sys.stderr)
        return 2
    rm = load_module()
    test_validation(rm)
    test_gltf_and_sidecar(rm)
    test_usd_in_blinder(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        raise

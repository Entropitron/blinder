# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import a mesh written by Direct3D-V3 and record an optional MP4 sidecar.

Direct3D-V3 (`infer.py` in DreamTechAI/Direct3D-V3) saves ``output.glb`` by
default. ``--output`` must be an ``.obj``, ``.glb``, or ``.ply`` file. A batch
directory writes ``{stem}.glb``. ``--coarse-mesh`` reads an aligned OBJ, GLB,
or PLY and is an input, not an output. The official script does not write an
MP4. This module does not vendor model weights and does not run the generator.

OBJ and PLY importers were removed from the Blender IO tree. The readers here
cover the triangle meshes that exporter writes: positions and polygon faces.
glTF/GLB still goes through the existing glTF importer, which converts glTF's
Y-up coordinates. OBJ and PLY keep the coordinates stored in the file.

An ``.mp4`` beside the mesh (same stem) is recorded on the imported objects.
A missing sidecar does not fail the import. The file is not decoded: Blender's
FFmpeg stack stays off.
"""

from __future__ import annotations

import os
import struct
from typing import Any

from . import api

GENERATOR_ID = "direct3d-v3"
TRELLIS2_ID = "trellis2"
_MESH_EXTENSIONS = {".glb": "GLTF", ".gltf": "GLTF", ".obj": "OBJ", ".ply": "PLY"}
_PLY_SCALARS = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}


def normalize_generator(value: str) -> str:
    """Return the canonical generator id, or raise ``ValueError``."""
    name = str(value).strip().lower().replace("_", "-")
    if name in {"direct3d", "direct3d-v3"}:
        return GENERATOR_ID
    if name in {"trellis2", "trellis-2"}:
        return TRELLIS2_ID
    raise ValueError(
        f"Unknown generator {value!r}. Supported generators: 'direct3d' "
        "(Direct3D-V3 OBJ, GLB, or PLY, plus an optional sibling MP4) and "
        "'trellis2' (TRELLIS.2 GLB with PBR textures and opacity)."
    )


def mesh_format(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    fmt = _MESH_EXTENSIONS.get(ext)
    if fmt is None:
        raise ValueError(
            f"Direct3D-V3 import expects .glb, .gltf, .obj, or .ply, got {ext!r}"
        )
    return fmt


def sidecar_mp4(mesh_path: str) -> str | None:
    """Absolute path of a sibling ``.mp4``, or ``None`` when it is absent."""
    stem, _ext = os.path.splitext(os.path.abspath(mesh_path))
    for suffix in (".mp4", ".MP4"):
        candidate = stem + suffix
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


def read_obj(path: str) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    """Read vertex positions and faces from a Wavefront OBJ mesh."""
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            kind = parts[0]
            if kind == "v" and len(parts) >= 4:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif kind == "f" and len(parts) >= 4:
                corners: list[int] = []
                for token in parts[1:]:
                    index_text = token.split("/")[0]
                    if not index_text:
                        raise ValueError(f"OBJ face is missing a vertex index: {line!r}")
                    index = int(index_text)
                    if index > 0:
                        index -= 1
                    elif index < 0:
                        index = len(vertices) + index
                    else:
                        raise ValueError(f"OBJ vertex index 0 is invalid: {line!r}")
                    if index < 0 or index >= len(vertices):
                        raise ValueError(f"OBJ vertex index out of range in {line!r}")
                    corners.append(index)
                if len(corners) >= 3:
                    faces.append(tuple(corners))
    if not vertices or not faces:
        raise ValueError(f"OBJ file has no mesh faces: {path!r}")
    return vertices, faces


def read_ply(path: str) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    """Read vertex positions and faces from an ASCII or binary PLY mesh."""
    with open(path, "rb") as handle:
        blob = handle.read()
    header_at = blob.find(b"end_header")
    if header_at < 0 or not blob.startswith(b"ply"):
        raise ValueError(f"PLY file is missing a header: {path!r}")
    newline = blob.find(b"\n", header_at)
    if newline < 0:
        raise ValueError(f"PLY header is truncated: {path!r}")
    header = blob[:newline].decode("ascii", errors="replace")
    body = blob[newline + 1 :]
    lines = [line.strip() for line in header.splitlines() if line.strip() and not line.startswith("comment")]
    if not lines or lines[0] != "ply":
        raise ValueError(f"PLY file does not start with 'ply': {path!r}")
    fmt_line = next((line for line in lines if line.startswith("format ")), "")
    if "ascii" in fmt_line:
        endian = ""
    elif "binary_little_endian" in fmt_line:
        endian = "<"
    elif "binary_big_endian" in fmt_line:
        endian = ">"
    else:
        raise ValueError(f"Unsupported PLY format {fmt_line!r}")

    elements: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines[1:]:
        if line.startswith("format ") or line.startswith("obj_info "):
            continue
        if line.startswith("element "):
            _tag, name, count = line.split()
            current = {"name": name, "count": int(count), "props": []}
            elements.append(current)
            continue
        if line.startswith("property ") and current is not None:
            tokens = line.split()
            if tokens[1] == "list":
                current["props"].append(("list", tokens[2], tokens[3], tokens[4]))
            else:
                current["props"].append(("scalar", tokens[1], tokens[2]))
    if current is None:
        raise ValueError(f"PLY file has no elements: {path!r}")

    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    if endian:
        offset = 0
        for element in elements:
            for _ in range(element["count"]):
                row: list[Any] = []
                for prop in element["props"]:
                    if prop[0] == "scalar":
                        code, size = _ply_scalar(prop[1])
                        if offset + size > len(body):
                            raise ValueError(f"PLY body ended early: {path!r}")
                        value = struct.unpack_from(endian + code, body, offset)[0]
                        offset += size
                        row.append(value)
                    else:
                        count_code, count_size = _ply_scalar(prop[1])
                        item_code, item_size = _ply_scalar(prop[2])
                        if offset + count_size > len(body):
                            raise ValueError(f"PLY body ended early: {path!r}")
                        count = int(struct.unpack_from(endian + count_code, body, offset)[0])
                        offset += count_size
                        items = []
                        for _item in range(count):
                            if offset + item_size > len(body):
                                raise ValueError(f"PLY body ended early: {path!r}")
                            items.append(int(struct.unpack_from(endian + item_code, body, offset)[0]))
                            offset += item_size
                        row.append(items)
                _store_ply_row(element, row, vertices, faces)
    else:
        text_rows = body.decode("utf-8", errors="replace").split()
        cursor = 0

        def take() -> str:
            nonlocal cursor
            if cursor >= len(text_rows):
                raise ValueError(f"PLY body ended early: {path!r}")
            token = text_rows[cursor]
            cursor += 1
            return token

        for element in elements:
            for _ in range(element["count"]):
                row = []
                for prop in element["props"]:
                    if prop[0] == "scalar":
                        row.append(float(take()))
                    else:
                        count = int(float(take()))
                        row.append([int(float(take())) for _item in range(count)])
                _store_ply_row(element, row, vertices, faces)
    if not vertices or not faces:
        raise ValueError(f"PLY file has no mesh faces: {path!r}")
    return vertices, faces


def load_mesh_file(
    path: str,
    fmt: str,
    *,
    collection: str | None = None,
) -> list[Any]:
    """Create one mesh object from an OBJ or PLY file."""
    if fmt == "OBJ":
        vertices, faces = read_obj(path)
    elif fmt == "PLY":
        vertices, faces = read_ply(path)
    else:
        raise ValueError(f"Unsupported mesh reader format {fmt!r}")
    stem = os.path.splitext(os.path.basename(path))[0].strip() or "Direct3D"
    return [api.create_mesh(stem, vertices, faces, collection=collection)]


def _mesh_has_custom_normals(mesh: Any) -> bool:
    """True when the mesh carries a custom/split normal layer.

    Blender 5.x stores those as a corner-domain ``custom_normal`` attribute
    (int16 pairs in the sharp-face fan). ``Mesh.has_custom_normals`` reports
    that layer. ``shade_smooth`` only deletes ``sharp_face``, which rebuilds
    the fan and makes the stored pairs decode to different vectors.
    """
    if getattr(mesh, "has_custom_normals", False):
        return True
    attributes = getattr(mesh, "attributes", None)
    if attributes is None:
        return False
    try:
        return attributes.get("custom_normal") is not None
    except (AttributeError, TypeError, RuntimeError):
        return False


def apply_direct3d_cleanup(
    objects: list[Any],
    mesh_path: str,
    *,
    preserve_normals: bool = False,
) -> str | None:
    """Normals, smooth shading, a clay material when none exists, and the sidecar.

    ``preserve_normals`` skips ``recalc_normals``. Meshes that already have
    custom/split normals are also left unshaded, so ``shade_smooth`` cannot
    drop ``sharp_face`` and reinterpret those normals. Meshes without a custom
    normal layer are still shaded smooth.
    """
    if not isinstance(preserve_normals, bool):
        raise TypeError(f"preserve_normals must be a boolean, got {preserve_normals!r}")
    meshes = [obj for obj in objects if getattr(obj, "type", None) == "MESH"]
    if not meshes:
        raise ValueError(f"Direct3D-V3 import produced no mesh: {mesh_path!r}")
    preview = sidecar_mp4(mesh_path)
    untextured = [obj for obj in meshes if len(obj.data.materials) == 0]
    if untextured:
        import blinder

        clay = blinder.data.materials.get("Direct3DClay")
        if clay is None:
            clay = api.create_pbr_material(
                "Direct3DClay",
                base_color=(0.82, 0.82, 0.8, 1.0),
                roughness=0.55,
                metallic=0.0,
            )
        api.assign_material(untextured, clay)
    if preserve_normals:
        plain = [obj for obj in meshes if not _mesh_has_custom_normals(obj.data)]
        if plain:
            api.shade_smooth(plain)
    else:
        for obj in meshes:
            api.recalc_normals(obj)
        api.shade_smooth(meshes)
    for obj in meshes:
        obj["blinder_generator"] = GENERATOR_ID
        obj["blinder_generator_preview"] = preview or ""
    api.sync()
    return preview


def apply_trellis2_mark(objects: list[Any], mesh_path: str) -> None:
    """Keep glTF materials, textures, and opacity. Record the TRELLIS.2 generator.

    Direct3D clay cleanup is not applied. Existing materials stay on the mesh.
    """
    meshes = [obj for obj in objects if getattr(obj, "type", None) == "MESH"]
    if not meshes:
        raise ValueError(f"TRELLIS.2 import produced no mesh: {mesh_path!r}")
    for obj in meshes:
        obj["blinder_generator"] = TRELLIS2_ID
    api.sync()


def _ply_scalar(name: str) -> tuple[str, int]:
    found = _PLY_SCALARS.get(name)
    if found is None:
        raise ValueError(f"Unsupported PLY property type {name!r}")
    return found


def _store_ply_row(
    element: dict[str, Any],
    row: list[Any],
    vertices: list[tuple[float, float, float]],
    faces: list[tuple[int, ...]],
) -> None:
    names = [prop[-1] for prop in element["props"]]
    if element["name"] == "vertex":
        try:
            vertices.append((float(row[names.index("x")]), float(row[names.index("y")]), float(row[names.index("z")])))
        except ValueError as exc:
            raise ValueError("PLY vertex element is missing x, y, or z") from exc
    elif element["name"] == "face":
        indices = next((value for value in row if isinstance(value, list)), None)
        if indices is None or len(indices) < 3:
            return
        corners = [int(index) for index in indices]
        if any(index < 0 or index >= len(vertices) for index in corners):
            raise ValueError(f"PLY face index out of range: {corners}")
        faces.append(tuple(corners))

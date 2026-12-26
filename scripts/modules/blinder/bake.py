# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synchronous headless PBR texture baking (self-bake and high-to-low) via Cycles."""

from __future__ import annotations

import os
import time
from typing import Any, Iterable, Sequence

import blinder
import numpy as np

from . import api
from .bake_cage import (
    _resolve_source_list,
    _safe_slug,
    analyze_bake_coverage,
    analyze_normal_map_coverage,
    generate_bake_cage,
    resolve_material_slots,
    resolve_slot_mapping,
    run_bake_cage as cage,
    write_bake_heatmap,
)
from .render import _restore_cycles_prefs, _snapshot_cycles_prefs, probe_render_devices

# Map specifications: (mode, bake_type_or_socket, colorspace, bit_depth, pass_filter)
_MAP_SPECS: dict[str, tuple[str, str, str, str, set[str] | None]] = {
    "base_color": ("PRINCIPLED_BYPASS", "Base Color", "sRGB", "8", None),
    "albedo": ("PRINCIPLED_BYPASS", "Base Color", "sRGB", "8", None),
    "metallic": ("PRINCIPLED_BYPASS", "Metallic", "Non-Color", "8", None),
    "roughness": ("CYCLES", "ROUGHNESS", "Non-Color", "8", None),
    "normal": ("CYCLES", "NORMAL", "Non-Color", "16", None),
    "ao": ("CYCLES", "AO", "Non-Color", "8", None),
    "diffuse": ("CYCLES", "DIFFUSE", "sRGB", "8", {"COLOR"}),
    "emit": ("CYCLES", "EMIT", "sRGB", "8", None),
    "emissive": ("PRINCIPLED_BYPASS", "Emission Color", "sRGB", "8", None),
    "opacity": ("PRINCIPLED_BYPASS", "Alpha", "Non-Color", "8", None),
    "coat": ("PRINCIPLED_BYPASS", "Coat Weight", "Non-Color", "8", None),
    "sheen": ("PRINCIPLED_BYPASS", "Sheen Weight", "Non-Color", "8", None),
    "height": ("DISPLACEMENT_BYPASS", "Height", "Non-Color", "8", None),
    "combined": ("CYCLES", "COMBINED", "sRGB", "8", None),
}


def _save_image_png(img: blinder.types.Image, filepath: str, *, bit_depth: str = "8", colorspace: str = "sRGB") -> int:
    """Save an already-baked/populated image as PNG without mutating its colorspace_settings.

    NOTE: Setting `img.colorspace_settings.name` on an unsaved generated image triggers
    `IMA_SIGNAL_COLORMANAGE`, which reloads the generated buffer and wipes baked pixels to 0!
    Always set `colorspace_settings.name` BEFORE baking or writing pixels.
    """
    scene = blinder.context.scene
    if bit_depth == "16" and scene is not None:
        vs = scene.view_settings
        prev_fmt = scene.render.image_settings.file_format
        prev_mode = scene.render.image_settings.color_mode
        prev_depth = scene.render.image_settings.color_depth
        prev_vt = vs.view_transform
        prev_look = vs.look
        prev_exposure = vs.exposure
        prev_gamma = vs.gamma
        prev_curve = vs.use_curve_mapping
        prev_wb = getattr(vs, "use_white_balance", False)
        try:
            scene.render.image_settings.file_format = "PNG"
            scene.render.image_settings.color_mode = "RGB"
            scene.render.image_settings.color_depth = "16"
            if colorspace == "Non-Color":
                # Neutralize the entire display pipeline so 16-bit data maps pass through bit-for-bit.
                vs.view_transform = "Raw"
                vs.exposure = 0.0
                vs.gamma = 1.0
                vs.use_curve_mapping = False
                if hasattr(vs, "use_white_balance"):
                    vs.use_white_balance = False
            img.save_render(filepath=filepath, scene=scene)
        finally:
            scene.render.image_settings.file_format = prev_fmt
            scene.render.image_settings.color_mode = prev_mode
            scene.render.image_settings.color_depth = prev_depth
            # Restore view_transform BEFORE look so view-specific looks (e.g. AgX) remain valid.
            vs.view_transform = prev_vt
            try:
                vs.look = prev_look
            except Exception:
                pass
            vs.exposure = prev_exposure
            vs.gamma = prev_gamma
            vs.use_curve_mapping = prev_curve
            if hasattr(vs, "use_white_balance"):
                vs.use_white_balance = prev_wb
    else:
        img.filepath_raw = filepath
        img.file_format = "PNG"
        img.save()
    return os.path.getsize(filepath)


class _PrincipledBypassGuard:
    """Temporarily routes a Principled BSDF input socket to Material Output via Emission.

    Enables accurate PBR `base_color` (including metallic surfaces where Cycles DIFFUSE is black)
    and `metallic` baking (which Cycles has no built-in bake pass for) without mutating materials.
    """

    def __init__(
        self,
        materials: Sequence[blinder.types.Material],
        socket_name: str,
        *,
        node_type: str = "BSDF_PRINCIPLED",
    ) -> None:
        import blinder
        self.materials = list(materials)
        self.socket_name = socket_name
        self.node_type = node_type
        self._restores: list[tuple[blinder.types.NodeTree, list[Any], list[tuple[Any, Any]]]] = []

    def __enter__(self) -> _PrincipledBypassGuard:
        for mat in self.materials:
            if mat is None:
                continue
            if not mat.use_nodes:
                mat.use_nodes = True
            nt = mat.node_tree
            if nt is None:
                continue

            out_node = next(
                (n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output),
                None,
            ) or next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
            if out_node is None:
                raise ValueError(
                    f"Material {mat.name!r} has no Material Output node; cannot bake {self.socket_name!r}"
                )

            surf_in = out_node.inputs["Surface"]
            # Prefer the Principled BSDF connected to the active Material Output; fall back to a single Principled.
            bsdf = None
            if self.node_type == "BSDF_PRINCIPLED" and surf_in.is_linked:
                linked_node = surf_in.links[0].from_node
                if linked_node is not None and linked_node.type == "BSDF_PRINCIPLED":
                    bsdf = linked_node
            if bsdf is None:
                typed_nodes = [n for n in nt.nodes if n.type == self.node_type]
                if len(typed_nodes) == 1:
                    bsdf = typed_nodes[0]
            if bsdf is None or self.socket_name not in bsdf.inputs:
                raise ValueError(
                    f"Material {mat.name!r} has no {self.node_type} node with socket {self.socket_name!r}; "
                    "cannot run PBR bypass bake"
                )
            orig_links = [(link.from_socket, link.to_socket) for link in list(surf_in.links)]
            added_nodes: list[Any] = []

            emit_node = nt.nodes.new("ShaderNodeEmission")
            emit_node.inputs["Strength"].default_value = 1.0
            added_nodes.append(emit_node)

            src_sock = bsdf.inputs[self.socket_name]
            if src_sock.is_linked:
                from_sock = src_sock.links[0].from_socket
                nt.links.new(from_sock, emit_node.inputs["Color"])
            else:
                val = src_sock.default_value
                if isinstance(val, (int, float)):
                    f = float(val)
                    emit_node.inputs["Color"].default_value = (f, f, f, 1.0)
                else:
                    emit_node.inputs["Color"].default_value = api._rgba(val)

            for link in list(surf_in.links):
                nt.links.remove(link)
            nt.links.new(emit_node.outputs["Emission"], surf_in)
            self._restores.append((nt, added_nodes, orig_links))
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> bool:
        for nt, added_nodes, orig_links in reversed(self._restores):
            for node in added_nodes:
                try:
                    nt.nodes.remove(node)
                except Exception:
                    pass
            for from_sock, to_sock in orig_links:
                try:
                    nt.links.new(from_sock, to_sock)
                except Exception:
                    pass
        self._restores.clear()
        return False


class _SlotBakeImageGuard:
    """Attach an active+selected ShaderNodeTexImage only to `target_slot_indices` and restore everything on exit.

    Handles meshes with zero slots, existing selected image nodes on non-target slots,
    and multiple slots sharing the same Material datablock without cross-slot overwrite.
    """

    def __init__(
        self,
        target_obj: blinder.types.Object,
        image: blinder.types.Image,
        target_slot_indices: set[int] | None = None,
    ) -> None:
        self.target_obj = target_obj
        self.image = image
        self.target_slot_indices = target_slot_indices
        self._orig_materials: list[blinder.types.Material | None] = []
        self._added_temp_mat: blinder.types.Material | None = None
        self._temp_mat_copies: list[blinder.types.Material] = []
        self._created_nodes: list[tuple[blinder.types.NodeTree, Any]] = []
        self._node_states: list[tuple[blinder.types.NodeTree, Any, list[tuple[Any, bool]]]] = []

    def __enter__(self) -> _SlotBakeImageGuard:
        mesh = self.target_obj.data
        if len(mesh.materials) == 0:
            temp_mat = api.create_pbr_material("__blinder_bake_target_mat")
            mesh.materials.append(temp_mat)
            self._added_temp_mat = temp_mat
            effective_slots = {0}
        else:
            self._orig_materials = list(mesh.materials)
            if self.target_slot_indices is None:
                if any(mat is None for mat in mesh.materials):
                    raise ValueError(
                        f"Target mesh {self.target_obj.name!r} has an empty (None) material slot; "
                        "assign a material to every slot before baking"
                    )
                effective_slots = set(range(len(mesh.materials)))
            else:
                effective_slots = set(self.target_slot_indices)
                for idx in sorted(effective_slots):
                    if idx < 0 or idx >= len(mesh.materials) or mesh.materials[idx] is None:
                        raise ValueError(
                            f"Target mesh {self.target_obj.name!r} has an empty (None) material at slot {idx}; "
                            "assign a material before baking"
                        )

        # Snapshot node selection/active state on every original material before touching any node.
        snapshotted: set[int] = set()
        for mat in mesh.materials:
            if mat is None:
                continue
            ptr = mat.as_pointer()
            if ptr in snapshotted:
                continue
            snapshotted.add(ptr)
            if not mat.use_nodes:
                mat.use_nodes = True
            nt = mat.node_tree
            if nt is not None:
                self._node_states.append(
                    (nt, nt.nodes.active, [(node, bool(node.select)) for node in list(nt.nodes)])
                )

        # Isolate shared Material datablocks when only a subset of slots is being baked.
        non_target_ptrs = {
            mesh.materials[i].as_pointer()
            for i in range(len(mesh.materials))
            if i not in effective_slots and mesh.materials[i] is not None
        }
        shared_copy_map: dict[int, blinder.types.Material] = {}
        for idx in sorted(effective_slots):
            mat = mesh.materials[idx]
            if mat is None:
                continue
            ptr = mat.as_pointer()
            if ptr in non_target_ptrs:
                mat_copy = shared_copy_map.get(ptr)
                if mat_copy is None:
                    mat_copy = mat.copy()
                    mat_copy.name = f"__blinder_bake_slot_mat_{idx}"
                    shared_copy_map[ptr] = mat_copy
                    self._temp_mat_copies.append(mat_copy)
                mesh.materials[idx] = mat_copy

        # Deselect all nodes on non-target slot materials so Cycles skips their faces cleanly.
        deselected_ptrs: set[int] = set()
        for idx in range(len(mesh.materials)):
            if idx in effective_slots:
                continue
            mat = mesh.materials[idx]
            if mat is None:
                continue
            ptr = mat.as_pointer()
            if ptr in deselected_ptrs:
                continue
            deselected_ptrs.add(ptr)
            nt = mat.node_tree
            if nt is not None:
                for node in nt.nodes:
                    node.select = False
                nt.nodes.active = None

        # Attach active+selected ShaderNodeTexImage only to target slot materials.
        attached_ptrs: set[int] = set()
        for idx in sorted(effective_slots):
            mat = mesh.materials[idx]
            if mat is None:
                continue
            ptr = mat.as_pointer()
            if ptr in attached_ptrs:
                continue
            attached_ptrs.add(ptr)
            if not mat.use_nodes:
                mat.use_nodes = True
            nt = mat.node_tree
            tex_node = nt.nodes.new("ShaderNodeTexImage")
            tex_node.image = self.image
            for node in nt.nodes:
                node.select = False
            tex_node.select = True
            nt.nodes.active = tex_node
            self._created_nodes.append((nt, tex_node))

        return self

    def __exit__(self, _exc_type, _exc, _tb) -> bool:
        for nt, tex_node in reversed(self._created_nodes):
            try:
                nt.nodes.remove(tex_node)
            except Exception:
                pass
        self._created_nodes.clear()

        mesh = self.target_obj.data
        if self._added_temp_mat is not None:
            try:
                mesh.materials.clear()
            except Exception:
                pass
            if self._added_temp_mat.users == 0:
                try:
                    blinder.data.materials.remove(self._added_temp_mat)
                except Exception:
                    pass
            self._added_temp_mat = None
        elif self._orig_materials:
            for idx, mat in enumerate(self._orig_materials):
                if idx < len(mesh.materials):
                    mesh.materials[idx] = mat

        for nt, prev_active, sel_pairs in reversed(self._node_states):
            try:
                for node, was_sel in sel_pairs:
                    try:
                        node.select = was_sel
                    except Exception:
                        pass
                nt.nodes.active = prev_active
            except Exception:
                pass
        self._node_states.clear()

        for tmp_mat in reversed(self._temp_mat_copies):
            try:
                if tmp_mat.users == 0:
                    blinder.data.materials.remove(tmp_mat)
            except Exception:
                pass
        self._temp_mat_copies.clear()
        return False


def _collect_shader_materials(
    target_obj: blinder.types.Object,
    slot_sources: Sequence[blinder.types.Object],
    target_slot_indices: set[int] | None,
) -> list[blinder.types.Material]:
    materials: list[blinder.types.Material] = []
    seen_ptrs: set[int] = set()
    if slot_sources:
        for src_obj in slot_sources:
            for mat in getattr(src_obj.data, "materials", ()):
                if mat is not None and mat.as_pointer() not in seen_ptrs:
                    seen_ptrs.add(mat.as_pointer())
                    materials.append(mat)
    else:
        mesh_mats = list(getattr(target_obj.data, "materials", ()))
        if target_slot_indices is None:
            iter_mats = mesh_mats
        else:
            iter_mats = [mesh_mats[i] for i in sorted(target_slot_indices) if 0 <= i < len(mesh_mats)]
        for mat in iter_mats:
            if mat is not None and mat.as_pointer() not in seen_ptrs:
                seen_ptrs.add(mat.as_pointer())
                materials.append(mat)
    return materials


def _attach_target_image_nodes(
    target_obj: blinder.types.Object,
    image: blinder.types.Image,
) -> tuple[list[tuple[blinder.types.NodeTree, Any, Any]], blinder.types.Material | None]:
    """Ensure every material on `target_obj` has an active ShaderNodeTexImage pointing at `image`."""
    import blinder
    mesh = target_obj.data
    temp_mat: blinder.types.Material | None = None
    if len(mesh.materials) == 0:
        temp_mat = api.create_pbr_material("__blinder_bake_target_mat")
        mesh.materials.append(temp_mat)
    elif any(mat is None for mat in mesh.materials):
        raise ValueError(
            f"Target mesh {target_obj.name!r} has an empty (None) material slot; "
            "assign a material to every slot before baking"
        )

    created: list[tuple[blinder.types.NodeTree, Any, Any]] = []
    seen_mats: set[int] = set()
    for mat in mesh.materials:
        if mat is None:
            continue
        ptr = mat.as_pointer()
        if ptr in seen_mats:
            continue
        seen_mats.add(ptr)
        if not mat.use_nodes:
            mat.use_nodes = True
        nt = mat.node_tree
        prev_active = nt.nodes.active
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.image = image
        for n in nt.nodes:
            n.select = False
        tex_node.select = True
        nt.nodes.active = tex_node
        created.append((nt, tex_node, prev_active))
    return created, temp_mat


def _cleanup_target_image_nodes(
    target_obj: blinder.types.Object,
    created: list[tuple[blinder.types.NodeTree, Any, Any]],
    temp_mat: blinder.types.Material | None,
) -> None:
    for nt, tex_node, prev_active in reversed(created):
        try:
            nt.nodes.remove(tex_node)
            if prev_active is not None:
                nt.nodes.active = prev_active
        except Exception:
            pass
    if temp_mat is not None:
        try:
            target_obj.data.materials.clear()
        except Exception:
            pass
        if temp_mat.users == 0:
            blinder.data.materials.remove(temp_mat)


_PACK_PRESETS = ("orm", "mrao", "unity_mask")


def _channel(arr: np.ndarray | None, default: float, *, invert: bool = False) -> np.ndarray | float:
    if arr is None:
        return 1.0 - default if invert else default
    values = arr[:, :, 0]
    return 1.0 - values if invert else values


def _pack_texture(
    *,
    preset: str,
    buffers: dict[str, np.ndarray],
    width: int,
    height: int,
    output_path: str,
) -> dict[str, Any]:
    """Pack a channel preset.

    ``orm`` is glTF: R=AO, G=roughness, B=metallic.
    ``mrao`` is R=metallic, G=roughness, B=AO.
    ``unity_mask`` is R=metallic, G=AO, B=detail (constant 0), A=smoothness (1-roughness).
    """
    if preset not in _PACK_PRESETS:
        raise ValueError(f"pack must be one of {list(_PACK_PRESETS)}, got {preset!r}")
    ao = buffers.get("ao")
    roughness = buffers.get("roughness")
    metallic = buffers.get("metallic")
    packed = np.empty((height, width, 4), dtype=np.float32)
    if preset == "orm":
        channels = {"R": "ao", "G": "roughness", "B": "metallic", "A": "one"}
        packed[:, :, 0] = _channel(ao, 1.0)
        packed[:, :, 1] = _channel(roughness, 1.0)
        packed[:, :, 2] = _channel(metallic, 0.0)
        packed[:, :, 3] = 1.0
        sources = (("ao", ao), ("roughness", roughness), ("metallic", metallic))
        use_alpha = False
    elif preset == "mrao":
        channels = {"R": "metallic", "G": "roughness", "B": "ao", "A": "one"}
        packed[:, :, 0] = _channel(metallic, 0.0)
        packed[:, :, 1] = _channel(roughness, 1.0)
        packed[:, :, 2] = _channel(ao, 1.0)
        packed[:, :, 3] = 1.0
        sources = (("metallic", metallic), ("roughness", roughness), ("ao", ao))
        use_alpha = False
    else:
        channels = {"R": "metallic", "G": "ao", "B": "detail", "A": "smoothness"}
        packed[:, :, 0] = _channel(metallic, 0.0)
        packed[:, :, 1] = _channel(ao, 1.0)
        packed[:, :, 2] = 0.0
        packed[:, :, 3] = _channel(roughness, 0.0, invert=True)
        sources = (("metallic", metallic), ("ao", ao), ("smoothness", roughness))
        use_alpha = True

    img = blinder.data.images.new(
        "__blinder_pack_tmp", width=width, height=height, alpha=use_alpha, float_buffer=False
    )
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(packed.ravel())
        size_bytes = _save_image_png(img, output_path, bit_depth="8", colorspace="Non-Color")
    finally:
        blinder.data.images.remove(img)

    return {
        "filepath": output_path,
        "preset": preset,
        "colorspace": "Non-Color",
        "channels": channels,
        "channels_baked": [name for name, arr in sources if arr is not None],
        "channels_defaulted": [name for name, arr in sources if arr is None],
        "width": width,
        "height": height,
        "bytes": size_bytes,
    }


def _bake_map_set(
    *,
    target_obj: blinder.types.Object,
    output_dir: str,
    file_prefix: str,
    requested_maps: list[str],
    width: int,
    height: int,
    margin: int,
    active_uv_name: str,
    slot_sources: list[blinder.types.Object],
    cage_obj: blinder.types.Object | None,
    cage_extrusion: float,
    max_ray_distance: float,
    normal_g: str,
    pack_name: str | None,
    target_slot_indices: set[int] | None,
    check_coverage: bool,
    name_tag: str = "",
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    import blinder

    scene = blinder.context.scene
    use_selected_to_active = len(slot_sources) > 0
    scene.render.bake.use_selected_to_active = use_selected_to_active
    scene.render.bake.cage_extrusion = float(cage_extrusion)
    scene.render.bake.max_ray_distance = float(max_ray_distance)
    scene.render.bake.use_cage = cage_obj is not None
    scene.render.bake.cage_object = cage_obj
    scene.render.bake.margin = int(margin)
    scene.render.bake.normal_g = normal_g

    selection_objs = [*slot_sources, target_obj] if use_selected_to_active else [target_obj]
    baked_results: dict[str, dict[str, Any]] = {}
    orm_buffers: dict[str, np.ndarray] = {}
    normal_texel_diag: dict[str, Any] | None = None

    with api._scoped_selection(selection_objs, active=target_obj, mode="OBJECT"):
        for map_name in requested_maps:
            mode, spec_arg, colorspace, bit_depth, pass_filter = _MAP_SPECS[map_name]
            float_buf = bit_depth == "16"
            track_normal_alpha = bool(check_coverage and spec_arg == "NORMAL")
            img = blinder.data.images.new(
                f"__blinder_bake_{map_name}",
                width=width,
                height=height,
                alpha=track_normal_alpha,
                float_buffer=float_buf,
            )
            img.colorspace_settings.name = colorspace
            if track_normal_alpha:
                sentinel = np.empty((height, width, 4), dtype=np.float32)
                sentinel[:, :, 0] = 0.5
                sentinel[:, :, 1] = 0.5
                sentinel[:, :, 2] = 1.0
                sentinel[:, :, 3] = 0.0
                img.pixels.foreach_set(sentinel.ravel())

            try:
                with _SlotBakeImageGuard(target_obj, img, target_slot_indices=target_slot_indices):
                    bake_kwargs: dict[str, Any] = {
                        "width": width,
                        "height": height,
                        "margin": int(margin),
                        "use_selected_to_active": use_selected_to_active,
                        "cage_extrusion": float(cage_extrusion),
                        "max_ray_distance": float(max_ray_distance),
                        "use_cage": cage_obj is not None,
                        "cage_object": cage_obj.name if cage_obj is not None else "",
                        "use_clear": not track_normal_alpha,
                        "uv_layer": active_uv_name,
                    }

                    if mode in ("PRINCIPLED_BYPASS", "DISPLACEMENT_BYPASS"):
                        node_type = "DISPLACEMENT" if mode == "DISPLACEMENT_BYPASS" else "BSDF_PRINCIPLED"
                        shader_materials = _collect_shader_materials(
                            target_obj, slot_sources, target_slot_indices
                        )
                        with _PrincipledBypassGuard(shader_materials, spec_arg, node_type=node_type):
                            res = blinder.ops.object.bake(type="EMIT", **bake_kwargs)
                    else:
                        if pass_filter is not None:
                            bake_kwargs["pass_filter"] = set(pass_filter)
                        if spec_arg == "NORMAL":
                            bake_kwargs["normal_space"] = "TANGENT"
                            bake_kwargs["normal_r"] = "POS_X"
                            bake_kwargs["normal_g"] = normal_g
                            bake_kwargs["normal_b"] = "POS_Z"
                        res = blinder.ops.object.bake(type=spec_arg, **bake_kwargs)

                    if "FINISHED" not in res:
                        raise RuntimeError(f"Bake map {map_name!r} failed: {sorted(res)}")

                    if pack_name and map_name in ("ao", "roughness", "metallic"):
                        buf = np.empty(width * height * 4, dtype=np.float32)
                        img.pixels.foreach_get(buf)
                        orm_buffers[map_name] = buf.reshape((height, width, 4))

                    if track_normal_alpha:
                        nbuf = np.empty(width * height * 4, dtype=np.float32)
                        img.pixels.foreach_get(nbuf)
                        normal_texel_diag = analyze_normal_map_coverage(
                            target_obj,
                            active_uv_name,
                            nbuf.reshape((height, width, 4)),
                            slot_indices=target_slot_indices,
                        )

                    out_path = os.path.abspath(os.path.join(output_dir, f"{file_prefix}_{map_name}{name_tag}.png"))
                    size_bytes = _save_image_png(img, out_path, bit_depth=bit_depth, colorspace=colorspace)
                    baked_results[map_name] = {
                        "filepath": out_path,
                        "colorspace": colorspace,
                        "bit_depth": int(bit_depth),
                        "width": width,
                        "height": height,
                        "bytes": size_bytes,
                    }
            finally:
                blinder.data.images.remove(img)

    orm_info: dict[str, Any] | None = None
    packed_info: dict[str, Any] | None = None
    if pack_name:
        suffix = "orm" if pack_name == "orm" else pack_name
        packed_path = os.path.abspath(os.path.join(output_dir, f"{file_prefix}_{suffix}{name_tag}.png"))
        packed_info = _pack_texture(
            preset=pack_name,
            buffers=orm_buffers,
            width=width,
            height=height,
            output_path=packed_path,
        )
        if pack_name == "orm":
            orm_info = packed_info

    return baked_results, orm_info, packed_info, normal_texel_diag


def _bake_maps_maybe_udim(**kwargs):
    """Bake one map set, or one set per UDIM tile when UVs leave tile 1001."""
    target_obj = kwargs["target_obj"]
    mesh = target_obj.data
    uv_name = kwargs["active_uv_name"]
    tiles = mesh_udim_tiles(mesh, uv_name)
    udim = bool(tiles) and tiles != [1001]
    if not udim:
        return (*_bake_map_set(**kwargs), None)
    saved = _capture_uv(mesh, uv_name)
    maps_out: dict[str, dict[str, Any]] = {}
    orm_info = None
    packed_info = None
    norm_diag = None
    tile_files: dict[str, dict[str, str]] = {}
    try:
        for tile in tiles:
            _shift_uv_tile(mesh, uv_name, tile, saved)
            slot_maps, slot_orm, slot_packed, slot_norm = _bake_map_set(
                **kwargs, name_tag=f".{int(tile)}"
            )
            if not maps_out:
                maps_out = {
                    name: {
                        **info,
                        "filepath": _udim_token_path(kwargs["output_dir"], kwargs["file_prefix"], name),
                        "udim": True,
                        "tiles": {},
                    }
                    for name, info in slot_maps.items()
                }
            for name, info in slot_maps.items():
                maps_out[name]["tiles"][str(int(tile))] = info["filepath"]
                tile_files.setdefault(name, {})[str(int(tile))] = info["filepath"]
            if orm_info is None:
                orm_info = slot_orm
            if packed_info is None:
                packed_info = slot_packed
            if slot_norm is not None:
                norm_diag = slot_norm
    finally:
        _restore_uv(mesh, uv_name, saved)
    udim_report = {
        "tiles": [int(tile) for tile in tiles],
        "token": "<UDIM>",
        "files": tile_files,
    }
    return maps_out, orm_info, packed_info, norm_diag, udim_report


def bake_pbr(
    target: api.ObjectRef,
    output_dir: str,
    *,
    maps: Sequence[str] = ("base_color", "roughness", "metallic", "normal", "ao"),
    width: int = 1024,
    height: int = 1024,
    samples: int = 16,
    margin: int = 8,
    uv_layer: str | None = None,
    source_objects: Iterable[api.ObjectRef] | None = None,
    cage_extrusion: float = 0.05,
    max_ray_distance: float = 0.0,
    cage_object: api.ObjectRef | None = None,
    normal_convention: str = "OPENGL",
    pack_orm: bool = False,
    pack: str | None = None,
    device: str = "AUTO",
    prefix: str | None = None,
    material_slots: Sequence[str | int] | None = None,
    per_material: bool = False,
    auto_cage: bool = False,
    per_material_extrusion: dict[str | int, float] | None = None,
    clamp_self_intersections: bool = True,
    source_map: dict[str | int, Sequence[api.ObjectRef]] | None = None,
    check_coverage: bool = False,
) -> dict[str, Any]:
    """Synchronously bake PBR texture maps for `target` via Cycles (self-bake or high-to-low)."""
    import blinder
    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")

    for flag_name, flag_val in (
        ("per_material", per_material),
        ("auto_cage", auto_cage),
        ("clamp_self_intersections", clamp_self_intersections),
        ("check_coverage", check_coverage),
    ):
        if not isinstance(flag_val, bool):
            raise TypeError(f"{flag_name} must be a boolean")

    target_obj = api.get_object(target)
    mesh = api._require_mesh(target_obj)
    if not mesh.uv_layers:
        raise ValueError(
            f"Target mesh {target_obj.name!r} has no UV layer; unwrap UVs (e.g. blinder.uv_smart_project) before baking"
        )

    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise ValueError(f"Invalid bake dimensions: {w}x{h}")

    norm_conv = str(normal_convention).upper()
    if norm_conv not in ("OPENGL", "DIRECTX"):
        raise ValueError(f"normal_convention must be 'OPENGL' or 'DIRECTX', got {normal_convention!r}")
    normal_g = "POS_Y" if norm_conv == "OPENGL" else "NEG_Y"
    if pack is None and pack_orm:
        pack = "orm"
    pack_name = None if pack is None else str(pack).lower()
    if pack_name is not None and pack_name not in _PACK_PRESETS:
        raise ValueError(f"pack must be one of {list(_PACK_PRESETS)}, got {pack!r}")

    requested_maps: list[str] = []
    for m in maps:
        key = str(m).strip().lower()
        if key not in _MAP_SPECS:
            raise ValueError(f"Unsupported bake map {m!r}; supported: {sorted(_MAP_SPECS)}")
        if key not in requested_maps:
            requested_maps.append(key)
    if not requested_maps:
        raise ValueError("maps must contain at least one bake map name")

    if cage_object is not None and (auto_cage or per_material_extrusion is not None):
        raise ValueError("Cannot specify cage_object together with auto_cage=True or per_material_extrusion")
    use_auto_cage = bool(auto_cage or per_material_extrusion is not None)

    active_slots = resolve_material_slots(target_obj, material_slots)

    sources: list[blinder.types.Object] = []
    if source_objects is not None:
        sources = api._resolve_objects(source_objects)
        if not sources:
            raise ValueError("source_objects must not be empty when provided")
        if any(s == target_obj for s in sources):
            raise ValueError("source_objects must not include the target object itself")

    raw_source_map = resolve_slot_mapping(target_obj, source_map, param_name="source_map")
    resolved_source_map: dict[int, list[blinder.types.Object]] = {
        slot_idx: _resolve_source_list(src_val, target_obj) for slot_idx, src_val in raw_source_map.items()
    }

    all_sources_map: dict[str, blinder.types.Object] = {s.name: s for s in sources}
    for src_list in resolved_source_map.values():
        for src in src_list:
            all_sources_map[src.name] = src
    all_sources = list(all_sources_map.values())

    cage_obj = api.get_object(cage_object) if cage_object is not None else None
    temp_cage_obj: blinder.types.Object | None = None
    cage_report: dict[str, Any] | None = None

    if uv_layer is not None and uv_layer not in mesh.uv_layers:
        raise KeyError(f"UV layer {uv_layer!r} not found on {target_obj.name!r}")
    active_uv_name = uv_layer if uv_layer is not None else mesh.uv_layers.active.name

    os.makedirs(output_dir, exist_ok=True)
    file_prefix = prefix if prefix is not None else target_obj.name
    safe_prefix = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in file_prefix)

    run_per_material = bool(
        per_material
        or material_slots is not None
        or (source_map is not None and len(active_slots) > 1)
    )

    started = time.monotonic()

    prev_state = {
        "engine": scene.render.engine,
        "samples": scene.cycles.samples if hasattr(scene, "cycles") else None,
        "device": scene.cycles.device if hasattr(scene, "cycles") else None,
        "use_denoising": scene.cycles.use_denoising if hasattr(scene, "cycles") else None,
        "use_adaptive_sampling": scene.cycles.use_adaptive_sampling if hasattr(scene, "cycles") else None,
        "cycles_prefs": _snapshot_cycles_prefs(),
        "target_hide_render": bool(target_obj.hide_render),
        "bake_use_selected_to_active": scene.render.bake.use_selected_to_active,
        "bake_cage_extrusion": scene.render.bake.cage_extrusion,
        "bake_max_ray_distance": scene.render.bake.max_ray_distance,
        "bake_use_cage": scene.render.bake.use_cage,
        "bake_cage_object": scene.render.bake.cage_object,
        "bake_margin": scene.render.bake.margin,
        "bake_normal_g": scene.render.bake.normal_g,
        "bake_pass_direct": scene.render.bake.use_pass_direct,
        "bake_pass_indirect": scene.render.bake.use_pass_indirect,
        "bake_pass_color": scene.render.bake.use_pass_color,
        "prev_uv_active": mesh.uv_layers.active,
    }

    try:
        dev_mode = str(device).upper()
        if dev_mode not in ("AUTO", "GPU", "CPU"):
            raise ValueError(f"device must be 'AUTO', 'GPU', or 'CPU', got {device!r}")
        device_report = probe_render_devices(prefer_gpu=(dev_mode != "CPU"), apply=True)
        if not device_report["cycles_available"]:
            raise RuntimeError("Cycles is not compiled or enabled in this Blinder build")

        if use_auto_cage:
            extrusion_arg = None if abs(float(cage_extrusion) - 0.05) <= 1e-12 else float(cage_extrusion)
            cage_report = generate_bake_cage(
                target_obj,
                extrusion=extrusion_arg,
                material_slots=material_slots,
                per_material_extrusion=per_material_extrusion,
                smooth_normals=True,
                clamp_self_intersections=clamp_self_intersections,
                name=f"__blinder_cage_{target_obj.name}",
            )
            cage_obj = blinder.data.objects.get(cage_report["cage_object"])
            temp_cage_obj = cage_obj

        coverage_report: dict[str, Any] | None = None
        if check_coverage:
            if all_sources:
                coverage_report = analyze_bake_coverage(
                    target_obj,
                    sources if sources else None,
                    cage_object=cage_obj,
                    cage_extrusion=float(cage_extrusion),
                    max_ray_distance=float(max_ray_distance),
                    material_slots=material_slots,
                    source_map=source_map,
                )
            else:
                coverage_report = {
                    "target": target_obj.name,
                    "sources": [],
                    "cage_object": cage_obj.name if cage_obj is not None else None,
                    "cage_extrusion": float(cage_extrusion),
                    "max_ray_distance": float(max_ray_distance),
                    "by_material": {},
                }

        scene.render.engine = "CYCLES"
        scene.cycles.device = device_report["selected_device"]
        scene.cycles.samples = max(int(samples), 1)
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.use_denoising = False

        # Ensure the target mesh is enabled for rendering during bake even if hidden in scene.
        target_obj.hide_render = False
        mesh.uv_layers.active = mesh.uv_layers[active_uv_name]

        by_material_results: dict[str, dict[str, Any]] | None = None
        baked_results: dict[str, dict[str, Any]] = {}
        orm_info: dict[str, Any] | None = None
        packed_info: dict[str, Any] | None = None
        udim_report: dict[str, Any] | None = None

        if run_per_material:
            by_material_results = {}
            used_slugs: set[str] = set()
            normal_diag_acc: list[dict[str, Any]] = []

            for slot_idx, mat_key, mat in active_slots:
                mat_slug = _safe_slug(mat_key)
                if mat_slug in used_slugs:
                    mat_slug = f"{mat_slug}_s{slot_idx}"
                used_slugs.add(mat_slug)

                slot_sources = resolved_source_map.get(slot_idx, sources)
                slot_maps, slot_orm, slot_packed, slot_norm_diag, slot_udim = _bake_maps_maybe_udim(
                    target_obj=target_obj,
                    output_dir=output_dir,
                    file_prefix=f"{safe_prefix}_{mat_slug}",
                    requested_maps=requested_maps,
                    width=w,
                    height=h,
                    margin=int(margin),
                    active_uv_name=active_uv_name,
                    slot_sources=slot_sources,
                    cage_obj=cage_obj,
                    cage_extrusion=float(cage_extrusion),
                    max_ray_distance=float(max_ray_distance),
                    normal_g=normal_g,
                    pack_name=pack_name,
                    target_slot_indices={slot_idx},
                    check_coverage=check_coverage,
                )
                if slot_udim is not None:
                    udim_report = slot_udim

                slot_cov: dict[str, Any] | None = None
                if coverage_report is not None:
                    base_cov = coverage_report.get("by_material", {}).get(mat_key)
                    slot_cov = dict(base_cov) if isinstance(base_cov, dict) else {"slot_index": slot_idx}
                    if slot_norm_diag is not None:
                        slot_cov.update(slot_norm_diag)
                        normal_diag_acc.append(slot_norm_diag)
                    coverage_report.setdefault("by_material", {})[mat_key] = slot_cov

                by_material_results[mat_key] = {
                    "slot_index": slot_idx,
                    "material": mat.name if mat is not None else None,
                    "sources": [s.name for s in slot_sources],
                    "maps": slot_maps,
                    "orm": slot_orm,
                    "packed": slot_packed,
                    "coverage": slot_cov,
                }

                if not baked_results:
                    baked_results = slot_maps
                    orm_info = slot_orm
                    packed_info = slot_packed

            if coverage_report is not None and normal_diag_acc:
                total_tex = sum(d["uv_texel_count"] for d in normal_diag_acc)
                if total_tex > 0:
                    unbaked_w = sum(d["unbaked_uv_texel_ratio"] * d["uv_texel_count"] for d in normal_diag_acc)
                    valid_w = sum(d["valid_normal_ratio"] * d["uv_texel_count"] for d in normal_diag_acc)
                    coverage_report["uv_texel_count"] = int(total_tex)
                    coverage_report["unbaked_uv_texel_ratio"] = round(unbaked_w / float(total_tex), 6)
                    coverage_report["valid_normal_ratio"] = round(valid_w / float(total_tex), 6)
                else:
                    coverage_report["uv_texel_count"] = 0
                    coverage_report["unbaked_uv_texel_ratio"] = 0.0
                    coverage_report["valid_normal_ratio"] = 0.0
        else:
            single_sources = resolved_source_map.get(active_slots[0][0], sources) if active_slots else sources
            baked_results, orm_info, packed_info, norm_diag, udim_report = _bake_maps_maybe_udim(
                target_obj=target_obj,
                output_dir=output_dir,
                file_prefix=safe_prefix,
                requested_maps=requested_maps,
                width=w,
                height=h,
                margin=int(margin),
                active_uv_name=active_uv_name,
                slot_sources=single_sources,
                cage_obj=cage_obj,
                cage_extrusion=float(cage_extrusion),
                max_ray_distance=float(max_ray_distance),
                normal_g=normal_g,
                pack_name=pack_name,
                target_slot_indices=None,
                check_coverage=check_coverage,
            )
            if coverage_report is not None and norm_diag is not None:
                coverage_report.update(norm_diag)

        duration_ms = round((time.monotonic() - started) * 1000.0, 3)
        result: dict[str, Any] = {
            "target": target_obj.name,
            "sources": [s.name for s in all_sources],
            "uv_layer": active_uv_name,
            "resolution": [w, h],
            "samples": int(samples),
            "normal_convention": norm_conv,
            "device": device_report,
            "maps": baked_results,
            "orm": orm_info,
            "packed": packed_info,
            "duration_ms": duration_ms,
        }
        if by_material_results is not None:
            result["by_material"] = by_material_results
        if cage_report is not None:
            result["cage"] = cage_report
        if coverage_report is not None:
            result["coverage"] = coverage_report
            heatmap = write_bake_heatmap(
                target_obj,
                all_sources,
                output_dir,
                safe_prefix,
                uv_layer=active_uv_name,
                cage_object=cage_obj,
                cage_extrusion=float(cage_extrusion),
                max_ray_distance=float(max_ray_distance),
                width=min(w, 256),
                height=min(h, 256),
            )
            result["diagnostic"] = heatmap
            coverage_report["heatmap"] = heatmap.get("filepath")
            coverage_report["heatmap_report"] = heatmap.get("report")
            coverage_report["heatmap_miss_count"] = heatmap.get("miss_count")
            coverage_report["heatmap_backface_hit_count"] = heatmap.get("backface_hit_count")
        if udim_report is not None:
            result["udim"] = udim_report
        return result
    finally:
        target_obj.hide_render = prev_state["target_hide_render"]
        mesh.uv_layers.active = prev_state["prev_uv_active"]
        scene.render.engine = prev_state["engine"]
        if hasattr(scene, "cycles") and prev_state["samples"] is not None:
            scene.cycles.samples = prev_state["samples"]
            scene.cycles.device = prev_state["device"]
            scene.cycles.use_denoising = prev_state["use_denoising"]
            scene.cycles.use_adaptive_sampling = prev_state["use_adaptive_sampling"]
        _restore_cycles_prefs(prev_state["cycles_prefs"])
        scene.render.bake.use_selected_to_active = prev_state["bake_use_selected_to_active"]
        scene.render.bake.cage_extrusion = prev_state["bake_cage_extrusion"]
        scene.render.bake.max_ray_distance = prev_state["bake_max_ray_distance"]
        scene.render.bake.use_cage = prev_state["bake_use_cage"]
        scene.render.bake.cage_object = prev_state["bake_cage_object"]
        scene.render.bake.margin = prev_state["bake_margin"]
        scene.render.bake.normal_g = prev_state["bake_normal_g"]
        scene.render.bake.use_pass_direct = prev_state["bake_pass_direct"]
        scene.render.bake.use_pass_indirect = prev_state["bake_pass_indirect"]
        scene.render.bake.use_pass_color = prev_state["bake_pass_color"]
        if temp_cage_obj is not None:
            temp_cage_mesh = temp_cage_obj.data
            try:
                blinder.data.objects.remove(temp_cage_obj, do_unlink=True)
            except Exception:
                pass
            if temp_cage_mesh is not None and temp_cage_mesh.users == 0:
                try:
                    blinder.data.meshes.remove(temp_cage_mesh)
                except Exception:
                    pass


def mesh_udim_tiles(mesh, uv_layer_name: str) -> list[int]:
    """UDIM tiles touched by ``uv_layer_name``. Empty when the mesh has no loops."""
    layer = mesh.uv_layers.get(uv_layer_name) if uv_layer_name else mesh.uv_layers.active
    if layer is None or len(mesh.loops) == 0:
        return []
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float64)
    layer.data.foreach_get("uv", coords)
    uv = coords.reshape(-1, 2)
    tiles = set()
    for u, v in uv:
        tile_u = _udim_axis_tile(float(u))
        tile_v = _udim_axis_tile(float(v))
        if 0 <= tile_u <= 9 and 0 <= tile_v <= 9:
            tiles.add(1001 + tile_u + 10 * tile_v)
    return sorted(tiles)


def _udim_axis_tile(value: float, eps: float = 1e-6) -> int:
    """Tile index for one UV axis. The closed far edge (1, 2, ...) stays on that tile."""
    nearest = round(float(value))
    snapped = float(value)
    if nearest >= 1 and abs(float(value) - nearest) <= eps:
        snapped = nearest - eps
    return int(np.floor(snapped))


def _capture_uv(mesh, uv_layer_name: str) -> np.ndarray:
    layer = mesh.uv_layers[uv_layer_name]
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    layer.data.foreach_get("uv", coords)
    return coords


def _restore_uv(mesh, uv_layer_name: str, coords: np.ndarray) -> None:
    mesh.uv_layers[uv_layer_name].data.foreach_set("uv", np.ascontiguousarray(coords, dtype=np.float32))
    mesh.update()


def _shift_uv_tile(mesh, uv_layer_name: str, tile: int, saved: np.ndarray) -> None:
    offset = int(tile) - 1001
    du = float(offset % 10)
    dv = float(offset // 10)
    shifted = np.array(saved, dtype=np.float32, copy=True).reshape(-1, 2)
    shifted[:, 0] -= du
    shifted[:, 1] -= dv
    _restore_uv(mesh, uv_layer_name, shifted.ravel())


def _udim_token_path(output_dir: str, prefix: str, map_name: str) -> str:
    return os.path.abspath(os.path.join(output_dir, f"{prefix}_{map_name}.<UDIM>.png"))


GEOMETRY_MAPS = ("curvature", "thickness", "position")


def _vertex_map(mesh: blinder.types.Mesh, name: str) -> list[tuple[float, float, float]]:
    import math

    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    count = len(mesh.vertices)
    if name == "position":
        if count == 0:
            return []
        lows = [min(vert.co[axis] for vert in mesh.vertices) for axis in range(3)]
        highs = [max(vert.co[axis] for vert in mesh.vertices) for axis in range(3)]
        span = [max(highs[axis] - lows[axis], 1e-8) for axis in range(3)]
        return [
            tuple((vert.co[axis] - lows[axis]) / span[axis] for axis in range(3))
            for vert in mesh.vertices
        ]
    faces_of: list[list[Vector]] = [[] for _ in range(count)]
    for poly in mesh.polygons:
        for vid in poly.vertices:
            faces_of[vid].append(poly.normal)
    if name == "curvature":
        colors = []
        for vert, linked in zip(mesh.vertices, faces_of):
            if not linked:
                colors.append((0.0, 0.0, 0.0))
                continue
            angle = sum(vert.normal.angle(normal) for normal in linked) / len(linked)
            shade = max(0.0, min(1.0, angle / math.pi))
            colors.append((shade, shade, shade))
        return colors
    if name != "thickness":
        raise ValueError(f"Unsupported geometry map {name!r}; supported: {list(GEOMETRY_MAPS)}")
    bvh = BVHTree.FromPolygons(
        [vert.co for vert in mesh.vertices],
        [tuple(poly.vertices) for poly in mesh.polygons],
    )
    distances = [0.0] * count
    for index, vert in enumerate(mesh.vertices):
        direction = -vert.normal
        if direction.length <= 1e-8:
            continue
        direction.normalize()
        origin = vert.co + direction * 1e-4
        _location, _normal, _index, distance = bvh.ray_cast(origin, direction)
        if distance is not None and math.isfinite(distance):
            distances[index] = float(distance)
    peak = max(distances) if distances else 0.0
    if peak <= 1e-8:
        return [(0.0, 0.0, 0.0)] * count
    return [(value / peak, value / peak, value / peak) for value in distances]


def _store_vertex_color(mesh: blinder.types.Mesh, name: str, colors: list[tuple[float, float, float]]) -> None:
    existing = mesh.color_attributes.get(name)
    if existing is not None:
        mesh.color_attributes.remove(existing)
    layer = mesh.color_attributes.new(name, "FLOAT_COLOR", "POINT")
    for index, rgb in enumerate(colors):
        layer.data[index].color = (rgb[0], rgb[1], rgb[2], 1.0)


def _raster_png(mesh: blinder.types.Mesh, colors: list[tuple[float, float, float]], path: str, width: int, height: int) -> int:
    from .textures import _write_png

    if not mesh.uv_layers:
        raise ValueError(f"{mesh.name!r} has no UV layer for an image bake")
    uv = mesh.uv_layers.active
    pixels = np.zeros((height, width, 3), dtype=np.float64)
    for poly in mesh.polygons:
        for loop_index in poly.loop_indices:
            u, v = uv.data[loop_index].uv
            x = min(width - 1, max(0, int(float(u) * (width - 1))))
            y = min(height - 1, max(0, int(float(v) * (height - 1))))
            pixels[y, x] = colors[mesh.loops[loop_index].vertex_index]
    _write_png(path, pixels, depth=8)
    return os.path.getsize(path)


def bake_geometry(
    target: api.ObjectRef,
    *,
    maps: Sequence[str] = GEOMETRY_MAPS,
    destination: str = "vertex_color",
    output_dir: str | None = None,
    width: int = 64,
    height: int = 64,
) -> dict[str, Any]:
    """Write curvature, thickness, and object-space position.

    ``vertex_color`` stores a color attribute per map. Position uses the name
    ``displayColor`` and is set as the render color. glTF writes that attribute
    as ``COLOR_0`` when the material uses it. USD writes ``displayColor``.
    ``image`` rasterizes the
    same values through the active UV map into PNGs. These maps are derived
    from the mesh, not from a Cycles lighting pass.
    """
    if destination not in ("vertex_color", "image"):
        raise ValueError("destination must be 'vertex_color' or 'image'")
    obj = api.get_object(target)
    mesh = api._require_mesh(obj)
    if len(mesh.vertices) == 0:
        raise ValueError(f"{obj.name!r} has no vertices")
    requested: list[str] = []
    for item in maps:
        key = str(item).strip().lower()
        if key not in GEOMETRY_MAPS:
            raise ValueError(f"Unsupported geometry map {item!r}; supported: {list(GEOMETRY_MAPS)}")
        if key not in requested:
            requested.append(key)
    if not requested:
        raise ValueError("maps must contain at least one of curvature, thickness, position")
    written: dict[str, Any] = {}
    if destination == "image":
        if not isinstance(output_dir, str) or not output_dir.strip():
            raise ValueError("output_dir is required when destination is 'image'")
        os.makedirs(output_dir, exist_ok=True)
    for key in requested:
        colors = _vertex_map(mesh, key)
        attr_name = "displayColor" if key == "position" else key
        if destination == "vertex_color":
            _store_vertex_color(mesh, attr_name, colors)
            written[key] = {"attribute": attr_name, "domain": "POINT"}
        else:
            path = os.path.abspath(os.path.join(output_dir or "", f"{obj.name}_{key}.png"))
            size = _raster_png(mesh, colors, path, int(width), int(height))
            written[key] = {"filepath": path, "bytes": size, "width": int(width), "height": int(height)}
    if destination == "vertex_color" and "position" in requested:
        index = mesh.color_attributes.find("displayColor")
        if index >= 0:
            mesh.color_attributes.active_color_index = index
            mesh.color_attributes.render_color_index = index
    return {"name": obj.name, "destination": destination, "maps": written}


__all__ = [
    "analyze_bake_coverage",
    "bake_geometry",
    "bake_pbr",
    "cage",
    "generate_bake_cage",
    "mesh_udim_tiles",
    "write_bake_heatmap",
]

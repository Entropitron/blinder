# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blinder headless AI-agent runtime, stateless Python API, Scene IR, and persistent worker package."""

from __future__ import annotations

import sys
from os.path import dirname, exists, join

from .bpy_missing import install as _install_bpy_missing

_install_bpy_missing()

from _bpy import (
    app,
    context,
    data,
    msgbus,
    props,
    types,
)

# Submodules import this package while it is still initializing.
# The data-API attributes have to exist before those imports run.
from . import ops, path, utils

# Bundled add-ons can share modules from here. The directory is optional.
_addons_modules = join(dirname(dirname(dirname(__file__))), "addons_core", "modules")
if exists(_addons_modules):
    sys.path.append(_addons_modules)
sys.path.append(join(utils.user_resource("SCRIPTS"), "addons", "modules"))

sys.modules.update({
    "blinder.app": app,
    "blinder.app.handlers": app.handlers,
    "blinder.app.translations": app.translations,
    "blinder.props": props,
    "blinder.types": types,
})

# Denormals are flushed to zero on all threads, which makes numpy (before 2.4)
# warn when it computes finfo for a type.
if not app.module:
    import warnings

    warnings.filterwarnings(
        "ignore",
        message="The value of the smallest subnormal for",
        category=UserWarning,
        module=r"numpy\._core\.getlimits",
    )

from . import (
    animation,
    api,
    bake,
    bake_cage,
    boolean,
    export,
    generators,
    inspect,
    introspect,
    lighting,
    mcp,
    nodes,
    optimize,
    organic,
    qa,
    render,
    report,
    rigging,
    scene_ir,
    spatial,
    textures,
    usd_tools,
)
from .animation import (
    clear_animation,
    create_turntable,
    render_turntable,
    set_frame,
    set_keyframes,
)
from .api import (
    add_modifier,
    apply_all_modifiers,
    apply_modifier,
    apply_transform,
    assign_material,
    batch,
    bounds,
    clear_parent,
    clear_scene,
    create_camera,
    create_cone,
    create_cube,
    create_cylinder,
    create_empty,
    create_grid,
    create_icosphere,
    create_light,
    create_mesh,
    create_pbr_material,
    create_plane,
    create_uv_sphere,
    delete,
    duplicate,
    export_gltf,
    export_usd,
    get_object,
    import_asset,
    inspect_object,
    is_batch_deferred,
    join,
    list_objects,
    look_at,
    merge_by_distance,
    recalc_normals,
    set_normals,
    set_origin,
    set_parent,
    set_transform,
    shade_smooth,
    sync,
    triangulate,
    uv_lightmap,
    uv_pack_islands,
    uv_repair_overlaps,
    uv_repack_local,
    uv_metric_unwrap,
    uv_normalize_metric_density,
    uv_set_material_density,
    uv_smart_project,
    uv_unwrap,
)
from .uv_layout import export_uv_layout
from .paint import sample_paint
from .wrap import wrap_on_surface
from .bake import analyze_bake_coverage, bake_geometry, bake_pbr, generate_bake_cage
from .boolean import mesh_boolean
from .collision import make_collision_proxies
from .remesh import remesh_quadriflow
from .organic import (
    create_profile_loft,
    extract_ortho_profiles,
    merge_anatomical_parts,
)
from .groom import fur_shells, groom_guides, groom_on_surface, groom_update, hair_cards
from .fracture import fracture_mesh
from .cloth import cloth_drape
from .rigidbody import rigidbody_bake
from .edit import edit_mesh
from .textures import (
    bake_material_to_pbr,
    bake_scene_materials,
    inspect_material_textures,
    make_texture,
    process_texture,
)
from .export import (
    EXPORT_PROFILES,
    export_asset,
    get_export_profile,
    list_export_profiles,
)
from .generators import (
    GENERATOR_CATALOG,
    create_beveled_enclosure,
    create_cabinet,
    create_chair,
    create_room_shell,
    create_staircase,
    create_table,
    generate_asset,
    list_generators,
    scatter_on_surface,
)
from .inspect import inspect_mesh_geometry, inspect_scene
from .lighting import (
    LIGHTING_PRESETS,
    clear_lighting,
    list_lighting_presets,
    setup_lighting,
)
from .optimize import (
    cleanup_mesh,
    decimate_mesh,
    export_gltf_lod_asset,
    export_usd_lod_asset,
    generate_lod_chain,
    remesh_voxel,
)
from .introspect import (
    describe_operator,
    describe_rna_type,
    get_api_reference,
    list_node_types,
)
from .nodes import (
    MATERIAL_PRESETS,
    build_geometry_nodes,
    build_shader_graph,
    create_material_preset,
    inspect_node_tree,
    list_material_presets,
    patch_node_tree,
    set_geometry_node_inputs,
)
from .protocol import PROTOCOL_VERSION
from .qa import AssetValidationError, QA_PRESETS, validate_asset
from .render import (
    NAMED_VIEWS,
    RENDER_MODES,
    check_frame_obstruction,
    configure_render,
    probe_render_devices,
    render_multiview,
    render_preview_arc,
    render_video,
    render_view,
    set_color_management,
)
from .report import generate_qa_report
from .rigging import (
    bind_rigid,
    bind_skinned,
    create_armature,
    inspect_rig,
    reset_pose,
    set_pose,
)
from .scene_ir import (
    SCENE_IR_VERSION,
    compile_scene_ir,
    diff_scene_ir,
    extract_scene_ir,
    load_scene_ir,
    patch_scene_ir,
    save_scene_ir,
    validate_scene_ir,
)
from .shape_keys import edit_shape_key
from .spatial import (
    align_objects,
    check_grounding,
    check_intersections,
    place_on_top,
    raycast,
    snap_to_ground,
)
from .usd_tools import (
    compose_usd_layers,
    create_usd_material_override_layer,
    create_usd_variant_set,
    inspect_usd_stage,
    is_usd_python_available,
)

__all__ = [
    "AssetValidationError",
    "EXPORT_PROFILES",
    "GENERATOR_CATALOG",
    "LIGHTING_PRESETS",
    "MATERIAL_PRESETS",
    "NAMED_VIEWS",
    "PROTOCOL_VERSION",
    "QA_PRESETS",
    "RENDER_MODES",
    "SCENE_IR_VERSION",
    "animation",
    "api",
    "bake",
    "bake_cage",
    "boolean",
    "export",
    "generators",
    "inspect",
    "introspect",
    "lighting",
    "mcp",
    "nodes",
    "optimize",
    "organic",
    "qa",
    "render",
    "report",
    "rigging",
    "scene_ir",
    "spatial",
    "textures",
    "usd_tools",
    "add_modifier",
    "align_objects",
    "analyze_bake_coverage",
    "apply_all_modifiers",
    "apply_modifier",
    "apply_transform",
    "assign_material",
    "bake_material_to_pbr",
    "bake_geometry",
    "bake_pbr",
    "bake_scene_materials",
    "batch",
    "bind_rigid",
    "bind_skinned",
    "bounds",
    "build_geometry_nodes",
    "build_shader_graph",
    "check_frame_obstruction",
    "check_grounding",
    "check_intersections",
    "cleanup_mesh",
    "clear_animation",
    "clear_lighting",
    "clear_parent",
    "clear_scene",
    "compile_scene_ir",
    "compose_usd_layers",
    "configure_render",
    "create_armature",
    "create_beveled_enclosure",
    "create_cabinet",
    "create_camera",
    "create_chair",
    "create_cone",
    "create_cube",
    "create_cylinder",
    "create_empty",
    "create_grid",
    "create_icosphere",
    "create_light",
    "create_material_preset",
    "create_mesh",
    "create_pbr_material",
    "create_room_shell",
    "create_staircase",
    "create_table",
    "create_plane",
    "create_profile_loft",
    "create_turntable",
    "create_usd_material_override_layer",
    "create_usd_variant_set",
    "create_uv_sphere",
    "decimate_mesh",
    "delete",
    "describe_operator",
    "describe_rna_type",
    "diff_scene_ir",
    "duplicate",
    "edit_mesh",
    "edit_shape_key",
    "export_asset",
    "export_gltf_lod_asset",
    "export_usd_lod_asset",
    "export_gltf",
    "export_usd",
    "extract_ortho_profiles",
    "extract_scene_ir",
    "generate_asset",
    "generate_bake_cage",
    "generate_lod_chain",
    "generate_qa_report",
    "get_api_reference",
    "get_export_profile",
    "get_object",
    "import_asset",
    "inspect_material_textures",
    "make_texture",
    "process_texture",
    "inspect_mesh_geometry",
    "inspect_rig",
    "inspect_node_tree",
    "inspect_object",
    "inspect_scene",
    "inspect_usd_stage",
    "is_batch_deferred",
    "is_usd_python_available",
    "join",
    "list_export_profiles",
    "list_generators",
    "list_lighting_presets",
    "list_material_presets",
    "list_node_types",
    "list_objects",
    "load_scene_ir",
    "look_at",
    "merge_anatomical_parts",
    "merge_by_distance",
    "make_collision_proxies",
    "mesh_boolean",
    "patch_node_tree",
    "patch_scene_ir",
    "place_on_top",
    "probe_render_devices",
    "raycast",
    "recalc_normals",
    "render_multiview",
    "render_preview_arc",
    "render_turntable",
    "render_video",
    "remesh_quadriflow",
    "groom_on_surface",
    "groom_update",
    "groom_guides",
    "hair_cards",
    "fur_shells",
    "fracture_mesh",
    "cloth_drape",
    "rigidbody_bake",
    "remesh_voxel",
    "render_view",
    "set_color_management",
    "reset_pose",
    "save_scene_ir",
    "scatter_on_surface",
    "set_geometry_node_inputs",
    "set_pose",
    "setup_lighting",
    "set_frame",
    "set_keyframes",
    "set_normals",
    "set_origin",
    "set_parent",
    "set_transform",
    "shade_smooth",
    "snap_to_ground",
    "solid",
    "sync",
    "triangulate",
    "export_uv_layout",
    "uv_lightmap",
    "uv_pack_islands",
    "uv_repair_overlaps",
    "uv_repack_local",
    "uv_metric_unwrap",
    "uv_normalize_metric_density",
    "uv_set_material_density",
    "uv_smart_project",
    "uv_unwrap",
    "validate_asset",
    "validate_scene_ir",
    "sample_paint",
    "wrap_on_surface",
]

utils.load_scripts(extensions=False)


def __getattr__(name: str):
    if name == "solid":
        import importlib

        mod = importlib.import_module(".solid", __name__)
        globals()["solid"] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


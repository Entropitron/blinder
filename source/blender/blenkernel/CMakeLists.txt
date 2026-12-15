# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  PUBLIC .
  ../ikplugin
  ../makesrna
  ../modifiers
  ../nodes/geometry/include
  ../shader_fx
  ../simulation
  ../windowmanager
  ../../../intern/eigen
  ../../../intern/ghost
  ../../../intern/iksolver/extern
  ../../../intern/libmv
  ../../../intern/memutil
  ../../../intern/mikktspace
  ../../../intern/opensubdiv

  # BLR_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  intern/action.cc
  intern/action_bones.cc
  intern/action_mirror.cc
  intern/addon.cc
  intern/anim_data.cc
  intern/anim_data_bmain_utils.cc
  intern/anim_path.cc
  intern/anim_sys.cc
  intern/anim_visualization.cc
  intern/annotations.cc
  intern/annotations_geom.cc
  intern/anonymous_attribute_id.cc
  intern/appdir.cc
  intern/armature.cc
  intern/armature_deform.cc
  intern/armature_selection.cc
  intern/armature_update.cc
  intern/asset.cc
  intern/asset_edit.cc
  intern/asset_weak_reference.cc
  intern/attribute.cc
  intern/attribute_access.cc
  intern/attribute_legacy_convert.cc
  intern/attribute_math.cc
  intern/attribute_storage.cc
  intern/attribute_storage_access.cc
  intern/autoexec.cc
  intern/bake_data_block_map.cc
  intern/bake_geometry_nodes_modifier.cc
  intern/bake_geometry_nodes_modifier_pack.cc
  intern/bake_items_paths.cc
  intern/bake_items_serialize.cc
  intern/bake_values.cc
  intern/blender.cc
  intern/blender_cli_command.cc
  intern/blender_copybuffer.cc
  intern/blender_project.cc
  intern/blender_project_config.cc
  intern/blender_undo.cc
  intern/blender_user_menu.cc
  intern/blendfile.cc
  intern/blendfile_link_append.cc
  intern/boids.cc
  intern/bpath.cc
  intern/brush.cc
  intern/bvh.cc
  intern/bvhutils.cc
  intern/cachefile.cc
  intern/callbacks.cc
  intern/camera.cc
  intern/cloth.cc
  intern/collection.cc
  intern/collision.cc
  intern/colorband.cc
  intern/colortools.cc
  intern/compositor.cc
  intern/compute_contexts.cc
  intern/constraint.cc
  intern/context.cc
  intern/cpp_types.cc
  intern/crazyspace.cc
  intern/cryptomatte.cc
  intern/curve.cc
  intern/curve_bevel.cc
  intern/curve_bezier.cc
  intern/curve_catmull_rom.cc
  intern/curve_convert.cc
  intern/curve_decimate.cc
  intern/curve_deform.cc
  intern/curve_legacy_convert.cc
  intern/curve_nurbs.cc
  intern/curve_poly.cc
  intern/curve_to_mesh_convert.cc
  intern/curveprofile.cc
  intern/curves.cc
  intern/curves_attributes.cc
  intern/curves_geometry.cc
  intern/curves_utils.cc
  intern/customdata.cc
  intern/customdata_file.cc
  intern/data_transfer.cc
  intern/deform.cc
  intern/displist.cc
  intern/dynamicpaint.cc
  intern/editlattice.cc
  intern/editmesh.cc
  intern/editmesh_bvh.cc
  intern/editmesh_cache.cc
  intern/editmesh_tangent.cc
  intern/effect.cc
  intern/fcurve.cc
  intern/fcurve_driver.cc
  intern/file_handler.cc
  intern/fluid.cc
  intern/fmodifier.cc
  intern/freestyle.cc
  intern/geometry_compare.cc
  intern/geometry_component_curves.cc
  intern/geometry_component_edit_data.cc
  intern/geometry_component_grease_pencil.cc
  intern/geometry_component_instances.cc
  intern/geometry_component_mesh.cc
  intern/geometry_component_pointcloud.cc
  intern/geometry_component_volume.cc
  intern/geometry_fields.cc
  intern/geometry_set.cc
  intern/geometry_set_instances.cc
  intern/grease_pencil.cc
  intern/grease_pencil_attributes.cc
  intern/grease_pencil_convert_legacy.cc
  intern/grease_pencil_fills.cc
  intern/grease_pencil_modifiers.cc
  intern/grease_pencil_vertex_groups.cc
  intern/gtest_setup.cc
  intern/icons.cc
  intern/icons_rasterize.cc
  intern/id_hash.cc
  intern/idprop.cc
  intern/idprop_create.cc
  intern/idprop_serialize.cc
  intern/idprop_utils.cc
  intern/idtype.cc
  intern/image.cc
  intern/image_format.cc
  intern/image_gen.cc
  intern/image_gpu.cc
  intern/image_save.cc
  intern/instances.cc
  intern/instances_attributes.cc
  intern/kelvinlet.cc
  intern/key.cc
  intern/keyconfig.cc
  intern/lattice.cc
  intern/lattice_deform.cc
  intern/layer.cc
  intern/layer_utils.cc
  intern/lib_id.cc
  intern/lib_id_delete.cc
  intern/lib_id_eval.cc
  intern/lib_id_remapper.cc
  intern/lib_override.cc
  intern/lib_override_proxy_conversion.cc
  intern/lib_query.cc
  intern/lib_remap.cc
  intern/library.cc
  intern/light.cc
  intern/light_linking.cc
  intern/lightprobe.cc
  intern/linestyle.cc
  intern/main.cc
  intern/main_idmap.cc
  intern/main_invariants.cc
  intern/main_namemap.cc
  intern/mask.cc
  intern/mask_evaluate.cc
  intern/mask_rasterize.cc
  intern/material.cc
  intern/mball.cc
  intern/mball_tessellate.cc
  intern/mesh.cc
  intern/mesh_attributes.cc
  intern/mesh_calc_edges.cc
  intern/mesh_convert.cc
  intern/mesh_data_update.cc
  intern/mesh_debug.cc
  intern/mesh_evaluate.cc
  intern/mesh_fair.cc
  intern/mesh_flip_faces.cc
  intern/mesh_iterators.cc
  intern/mesh_legacy_convert.cc
  intern/mesh_mapping.cc
  intern/mesh_merge_customdata.cc
  intern/mesh_mirror.cc
  intern/mesh_normals.cc
  intern/mesh_remap.cc
  intern/mesh_remesh_voxel.cc
  intern/mesh_runtime.cc
  intern/mesh_sample.cc
  intern/mesh_tangent.cc
  intern/mesh_tessellate.cc
  intern/mesh_topology_state.cc
  intern/mesh_validate.cc
  intern/mesh_wrapper.cc
  intern/modifier.cc
  intern/movieclip.cc
  intern/multires.cc
  intern/multires_reshape.cc
  intern/multires_reshape_apply_base.cc
  intern/multires_reshape_ccg.cc
  intern/multires_reshape_smooth.cc
  intern/multires_reshape_subdivide.cc
  intern/multires_reshape_util.cc
  intern/multires_reshape_vertcos.cc
  intern/multires_subdiv.cc
  intern/multires_unsubdivide.cc
  intern/multires_versioning.cc
  intern/nla.cc
  intern/node.cc
  intern/node_enum_definition.cc
  intern/node_runtime.cc
  intern/node_socket_value.cc
  intern/node_socket_value_iter.cc
  intern/node_tree_dot_export.cc
  intern/node_tree_interface.cc
  intern/node_tree_reference_lifetimes.cc
  intern/node_tree_structure_type_inferencing.cc
  intern/node_tree_update.cc
  intern/node_tree_zones.cc
  intern/object.cc
  intern/object_deform.cc
  intern/object_dupli.cc
  intern/object_update.cc
  intern/ocean.cc
  intern/ocean_spectrum.cc
  intern/outliner_treehash.cc
  intern/packedFile.cc
  intern/paint.cc
  intern/paint_canvas.cc
  intern/paint_runtime.cc
  intern/particle.cc
  intern/particle_child.cc
  intern/particle_distribute.cc
  intern/particle_system.cc
  intern/path_templates.cc
  intern/pbvh.cc
  intern/pbvh_bmesh.cc
  intern/pbvh_pixels.cc
  intern/pbvh_pixels_copy.cc
  intern/pbvh_uv_islands.cc
  intern/pointcache.cc
  intern/pointcloud.cc
  intern/pointcloud_attributes.cc
  intern/pose_backup.cc
  intern/preferences.cc
  intern/preview_image.cc
  intern/recents.cc
  intern/report.cc
  intern/rigidbody.cc
  intern/scene.cc
  intern/scene_context.cc
  intern/screen.cc
  intern/shader_fx.cc
  intern/shrinkwrap.cc
  intern/softbody.cc
  intern/sound.cc
  intern/sound_reader_cache.cc
  intern/speaker.cc
  intern/studiolight.cc
  intern/subdiv.cc
  intern/subdiv_ccg.cc
  intern/subdiv_ccg_mask.cc
  intern/subdiv_converter.cc
  intern/subdiv_converter_mesh.cc
  intern/subdiv_deform.cc
  intern/subdiv_displacement.cc
  intern/subdiv_displacement_multires.cc
  intern/subdiv_eval.cc
  intern/subdiv_foreach.cc
  intern/subdiv_mesh.cc
  intern/subdiv_modifier.cc
  intern/subdiv_stats.cc
  intern/subdiv_topology.cc
  intern/text.cc
  intern/text_suggestions.cc
  intern/texture.cc
  intern/tracking.cc
  intern/tracking_auto.cc
  intern/tracking_detect.cc
  intern/tracking_plane_tracker.cc
  intern/tracking_region_tracker.cc
  intern/tracking_solver.cc
  intern/tracking_stabilize.cc
  intern/tracking_util.cc
  intern/type_conversions.cc
  intern/undo_system.cc
  intern/unit.cc
  intern/uvproject.cc
  intern/vfont.cc
  intern/vfont_curve.cc
  intern/vfontdata_freetype.cc
  intern/viewer_path.cc
  intern/volume.cc
  intern/volume_grid.cc
  intern/volume_grid_fields.cc
  intern/volume_grid_file_cache.cc
  intern/volume_grid_multi_function_eval.cc
  intern/volume_render.cc
  intern/volume_to_mesh.cc
  intern/wm_runtime.cc
  intern/workspace.cc
  intern/world.cc

  BLK_action.hh
  BLK_addon.h
  BLK_anim_data.hh
  BLK_anim_path.h
  BLK_anim_visualization.h
  BLK_animsys.hh
  BLK_annotations.h
  BLK_annotations_geom.h
  BLK_anonymous_attribute_id.hh
  BLK_anonymous_attribute_make.hh
  BLK_appdir.hh
  BLK_armature.hh
  BLK_asset.hh
  BLK_asset_edit.hh
  BLK_attribute.h
  BLK_attribute.hh
  BLK_attribute_enums.hh
  BLK_attribute_filter.hh
  BLK_attribute_filters.hh
  BLK_attribute_legacy_convert.hh
  BLK_attribute_math.hh
  BLK_attribute_storage.hh
  BLK_attribute_storage_blend_write.hh
  BLK_autoexec.hh
  BLK_bake_attribute_field.hh
  BLK_bake_data_block_id.hh
  BLK_bake_data_block_map.hh
  BLK_bake_geometry_nodes_modifier.hh
  BLK_bake_geometry_nodes_modifier_pack.hh
  BLK_bake_items_paths.hh
  BLK_bake_items_serialize.hh
  BLK_bake_values.hh
  BLK_blender.hh
  BLK_blender_cli_command.hh
  BLK_blender_copybuffer.hh
  BLK_blender_project.hh
  BLK_blender_undo.hh
  BLK_blender_user_menu.hh
  BLK_blender_version.h
  BLK_blendfile.hh
  BLK_blendfile_link_append.hh
  BLK_boids.h
  BLK_bpath.hh
  BLK_brush.hh
  BLK_bvh.hh
  BLK_bvhutils.hh
  BLK_cachefile.hh
  BLK_callbacks.hh
  BLK_camera.h
  BLK_ccg.hh
  BLK_cloth.hh
  BLK_collection.hh
  BLK_collision.h
  BLK_colorband.hh
  BLK_colortools.hh
  BLK_compositor.hh
  BLK_compute_context_cache.hh
  BLK_compute_context_cache_fwd.hh
  BLK_compute_contexts.hh
  BLK_constraint.h
  BLK_context.hh
  BLK_cpp_types.hh
  BLK_crazyspace.hh
  BLK_cryptomatte.h
  BLK_cryptomatte.hh
  BLK_curve.hh
  BLK_curve_legacy_convert.hh
  BLK_curve_to_mesh.hh
  BLK_curveprofile.h
  BLK_curves.h
  BLK_curves.hh
  BLK_curves_utils.hh
  BLK_customdata.hh
  BLK_customdata_file.h
  BLK_data_transfer.h
  BLK_deform.hh
  BLK_displist.h
  BLK_duplilist.hh
  BLK_dynamicpaint.h
  BLK_editlattice.h
  BLK_editmesh.hh
  BLK_editmesh_bvh.hh
  BLK_editmesh_cache.hh
  BLK_editmesh_tangent.hh
  BLK_effect.h
  BLK_fcurve.hh
  BLK_fcurve_driver.h
  BLK_file_handler.hh
  BLK_fluid.h
  BLK_freestyle.h
  BLK_geometry_compare.hh
  BLK_geometry_fields.hh
  BLK_geometry_nodes_gizmos_transforms.hh
  BLK_geometry_nodes_reference_set.hh
  BLK_geometry_set.hh
  BLK_geometry_set_instances.hh
  BLK_global.hh
  BLK_grease_pencil.h
  BLK_grease_pencil.hh
  BLK_grease_pencil_fills.hh
  BLK_grease_pencil_legacy_convert.hh
  BLK_grease_pencil_modifiers.h
  BLK_grease_pencil_vertex_groups.hh
  BLK_gtest_base.hh
  BLK_gtest_setup.hh
  BLK_hair_reflectance.hh
  BLK_icons.hh
  BLK_id_hash.hh
  BLK_idprop.hh
  BLK_idprop_hash.hh
  BLK_idtype.hh
  BLK_image.hh
  BLK_image_format.hh
  BLK_image_gpu.hh
  BLK_image_save.hh
  BLK_image_wrappers.hh
  BLK_instances.hh
  BLK_kelvinlet.h
  BLK_key.hh
  BLK_keyconfig.h
  BLK_lattice.hh
  BLK_layer.hh
  BLK_lib_id.hh
  BLK_lib_override.hh
  BLK_lib_query.hh
  BLK_lib_remap.hh
  BLK_library.hh
  BLK_light.h
  BLK_light_linking.h
  BLK_lightprobe.h
  BLK_linestyle.h
  BLK_main.hh
  BLK_main_idmap.hh
  BLK_main_invariants.hh
  BLK_main_namemap.hh
  BLK_mask.hh
  BLK_material.hh
  BLK_mball.hh
  BLK_mball_tessellate.hh
  BLK_mesh.h
  BLK_mesh.hh
  BLK_mesh_fair.hh
  BLK_mesh_iterators.hh
  BLK_mesh_legacy_convert.hh
  BLK_mesh_mapping.hh
  BLK_mesh_mirror.hh
  BLK_mesh_remap.hh
  BLK_mesh_remesh_voxel.hh
  BLK_mesh_runtime.hh
  BLK_mesh_sample.hh
  BLK_mesh_tangent.hh
  BLK_mesh_topology_state.hh
  BLK_mesh_types.hh
  BLK_mesh_wrapper.hh
  BLK_modifier.hh
  BLK_movieclip.hh
  BLK_multires.hh
  BLK_nla.hh
  BLK_node.hh
  BLK_node_enum.hh
  BLK_node_legacy_types.hh
  BLK_node_runtime.hh
  BLK_node_socket_value.hh
  BLK_node_socket_value_fwd.hh
  BLK_node_socket_value_iter.hh
  BLK_node_tree_dot_export.hh
  BLK_node_tree_interface.hh
  BLK_node_tree_interface_convert.hh
  BLK_node_tree_reference_lifetimes.hh
  BLK_node_tree_update.hh
  BLK_node_tree_zones.hh
  BLK_object.hh
  BLK_object_deform.h
  BLK_object_types.hh
  BLK_ocean.h
  BLK_outliner_treehash.hh
  BLK_packedFile.hh
  BLK_paint.hh
  BLK_paint_bvh.hh
  BLK_paint_bvh_pixels.hh
  BLK_paint_types.hh
  BLK_particle.h
  BLK_path_templates.hh
  BLK_pointcache.h
  BLK_pointcloud.hh
  BLK_pose.hh
  BLK_pose_backup.h
  BLK_preferences.h
  BLK_preview_image.hh
  BLK_recents.hh
  BLK_report.hh
  BLK_rigidbody.h
  BLK_scene.hh
  BLK_scene_context.hh
  BLK_scene_runtime.hh
  BLK_screen.hh
  BLK_shader_fx.hh
  BLK_shrinkwrap.hh
  BLK_softbody.h
  BLK_sound.hh
  BLK_sound_sample.hh
  BLK_sound_types.hh
  BLK_speaker.hh
  BLK_studiolight.h
  BLK_subdiv.hh
  BLK_subdiv_ccg.hh
  BLK_subdiv_deform.hh
  BLK_subdiv_eval.hh
  BLK_subdiv_foreach.hh
  BLK_subdiv_mesh.hh
  BLK_subdiv_modifier.hh
  BLK_subdiv_topology.hh
  BLK_text.h
  BLK_text_suggestions.h
  BLK_texture.h
  BLK_tracking.hh
  BLK_type_conversions.hh
  BLK_undo_system.hh
  BLK_unit.hh
  BLK_uvproject.h
  BLK_vfont.hh
  BLK_vfontdata.hh
  BLK_viewer_path.hh
  BLK_volume.hh
  BLK_volume_enums.hh
  BLK_volume_grid.hh
  BLK_volume_grid_fields.hh
  BLK_volume_grid_file_cache.hh
  BLK_volume_grid_fwd.hh
  BLK_volume_grid_multi_function_eval.hh
  BLK_volume_grid_process.hh
  BLK_volume_grid_type_traits.hh
  BLK_volume_openvdb.hh
  BLK_volume_render.hh
  BLK_volume_to_mesh.hh
  BLK_wm_runtime.hh
  BLK_workspace.hh
  BLK_world.h

  nla_private.h
  particle_private.h

  intern/attribute_storage_access.hh
  intern/data_transfer_intern.hh
  intern/image_intern.hh
  intern/lib_intern.hh
  intern/multires_inline.hh
  intern/multires_reshape.hh
  intern/multires_unsubdivide.hh
  intern/ocean_intern.h
  intern/pbvh_intern.hh
  intern/pbvh_pixels_copy.hh
  intern/pbvh_pixels_rasterize.hh
  intern/pbvh_uv_islands.hh
  intern/sound_reader_cache.hh
  intern/subdiv_converter.hh
  intern/subdiv_inline.hh
  intern/tracking_private.hh

  # Without these files listed, they aren't known to CMake.
  ../../../extern/toml11/toml.hpp
)

set(LIB
  PRIVATE bf::animrig
  PRIVATE bf::asset_system
  PRIVATE bf::blenfont
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::draw
  PRIVATE bf::extern::curve_fit_nd
  PRIVATE bf::functions
  PRIVATE bf::gpu
  bf_ikplugin
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::opencolorio
  PRIVATE bf::imbuf::movie
  PRIVATE bf::imbuf::opencolorio
  PRIVATE bf::intern::clog
  PUBLIC bf::intern::profile
  bf_intern_ghost
  PRIVATE bf::intern::guardedalloc
  PUBLIC bf::intern::optional::openvdb  # Contains intern-openvdb items in public headers
  bf_intern_libmv  # Uses stub when disabled.
  bf_intern_mikktspace
  bf_intern_opensubdiv  # Uses stub when disabled.
  bf_modifiers
  PRIVATE bf::nodes
  PRIVATE bf::render
  bf_rna
  bf_shader_fx
  bf_simulation
  PRIVATE bf::extern::toml
  PRIVATE bf::extern::xxhash
  PRIVATE bf::intern::atomic
  PRIVATE bf::dependencies::zlib
  PRIVATE bf::dependencies::zstd
  PRIVATE bf::dependencies::freetype  # For `vfontdata_freetype.c`.
  PRIVATE bf::dependencies::optional::fftw3
  PRIVATE bf::dependencies::optional::opensubdiv
  PRIVATE bf::dependencies::optional::audaspace
)

if(WITH_BINRELOC)
  list(APPEND LIB
    PRIVATE bf::extern::binreloc
  )
  add_definitions(-DWITH_BINRELOC)
endif()

if(WITH_EMBREE)
  list(APPEND LIB
    PRIVATE bf::dependencies::optional::embree
  )
  add_definitions(-DWITH_EMBREE)
endif()


if(WIN32)
  list(APPEND INC
    ../../../intern/utfconv
  )
endif()

if(WITH_BULLET)
  list(APPEND INC
    ../../../intern/rigidbody
  )
  list(APPEND LIB
    bf_intern_rigidbody
    PRIVATE bf::dependencies::optional::bullet
  )
endif()

if(WITH_IMAGE_OPENJPEG)
  add_definitions(-DWITH_IMAGE_OPENJPEG)
endif()

if(WITH_IMAGE_CINEON)
  add_definitions(-DWITH_IMAGE_CINEON)
endif()

if(WITH_IMAGE_WEBP)
  add_definitions(-DWITH_IMAGE_WEBP)
endif()

if(WITH_CODEC_FFMPEG)
  add_definitions(-DWITH_FFMPEG)
endif()

if(WITH_HEADLESS)
  add_definitions(-DWITH_HEADLESS)
endif()

if(WITH_BLINDER_AGENT)
  add_definitions(-DWITH_BLINDER_AGENT)
endif()

if(WITH_PYTHON)
  list(APPEND INC
    ../python
  )
  list(APPEND LIB
    bf_python
    bf_python_bmesh
  )
  add_definitions(-DWITH_PYTHON)

  if(WITH_PYTHON_MODULE)
    add_definitions(-DWITH_PYTHON_MODULE)
  endif()

  if(WITH_PYTHON_SAFETY)
    add_definitions(-DWITH_PYTHON_SAFETY)
  endif()

  if(WITH_PYTHON_SECURITY)
    add_definitions(-DWITH_PYTHON_SECURITY)
  endif()


  if(PYTHON_EXECUTABLE)
    cmake_path(GET PYTHON_EXECUTABLE FILENAME _python_exe_name)
    add_definitions(-DPYTHON_EXECUTABLE_NAME=${_python_exe_name})
    unset(_python_exe_name)
  endif()
endif()

if(WITH_MOD_FLUID)
  list(APPEND LIB
    bf_intern_mantaflow
  )
  add_definitions(-DWITH_FLUID)
endif()

if(WITH_MOD_OCEANSIM)
  add_definitions(-DWITH_OCEANSIM)
endif()

if(WITH_JACK)
  add_definitions(-DWITH_JACK)
endif()

if(WITH_LIBMV)
  add_definitions(-DWITH_LIBMV)
endif()

if(WITH_FREESTYLE)
  add_definitions(-DWITH_FREESTYLE)
endif()

if(WITH_ALEMBIC)
  list(APPEND INC
    ../io/alembic
  )
  add_definitions(-DWITH_ALEMBIC)
endif()

if(WITH_USD)
  list(APPEND INC
    ../io/usd
  )
  add_definitions(-DWITH_USD)
endif()

if(WITH_QUADRIFLOW)
  list(APPEND INC
    ../../../intern/quadriflow
  )
  list(APPEND LIB
    bf_intern_quadriflow
  )
  add_definitions(-DWITH_QUADRIFLOW)
endif()

if(WITH_XR_OPENXR)
  add_definitions(-DWITH_XR_OPENXR)
endif()

if(WITH_INPUT_IME)
  add_definitions(-DWITH_INPUT_IME)
endif()

# # Warnings as errors, this is too strict!
# if(MSVC)
#    string(APPEND CMAKE_C_FLAGS " /WX")
# endif()

if(WITH_SEQUENCER)
  list(APPEND LIB PRIVATE bf::sequencer)
endif()

blender_add_lib(bf_blenkernel "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::blenkernel ALIAS bf_blenkernel)

# BLR_prototypes.hh
add_dependencies(bf_blenkernel bf_rna)


if(WITH_GTESTS)
  set(TEST_SRC
    intern/anim_data_test.cc
    intern/armature_deform_test.cc
    intern/armature_test.cc
    intern/asset_metadata_test.cc
    intern/attribute_storage_test.cc
    intern/bake_items_serialize_test.cc
    intern/blender_project_test.cc
    intern/bpath_test.cc
    intern/brush_test.cc
    intern/cryptomatte_test.cc
    intern/curves_geometry_test.cc
    intern/deform_test.cc
    intern/fcurve_test.cc
    intern/file_handler_test.cc
    intern/grease_pencil_test.cc
    intern/idprop_serialize_test.cc
    intern/idprop_test.cc
    intern/image_test.cc
    intern/key_test.cc
    intern/lattice_deform_test.cc
    intern/layer_test.cc
    intern/lib_id_remapper_test.cc
    intern/lib_id_test.cc
    intern/lib_query_test.cc
    intern/lib_remap_test.cc
    intern/main_namemap_test.cc
    intern/main_test.cc
    intern/nla_test.cc
    intern/node_socket_value_iter_test.cc
    intern/node_socket_value_test.cc
    intern/path_templates_test.cc
    intern/recents_test.cc
    intern/scene_test.cc
    intern/sound_reader_cache_test.cc
    intern/subdiv_ccg_test.cc
    intern/tracking_test.cc
    intern/volume_test.cc
  )
  set(TEST_INC
    # WARNING: this is a bad-level include which is only acceptable for tests
    # and even then it would be good if the dependency could be removed.
    ../editors/include
  )
  set(TEST_LIB
    ${LIB}
    bf_rna  # BLR_prototypes.hh
  )
  blender_add_test_suite_lib(blenkernel "${TEST_SRC}" "${INC};${TEST_INC}" "${INC_SYS}" "${TEST_LIB}")
endif()

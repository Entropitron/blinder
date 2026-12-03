# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(SRC_DNA_INC
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_ID.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_ID_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_action_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_anim_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_anim_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_armature_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_asset_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_attribute_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_boid_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_brush_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_brush_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_cachefile_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_camera_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_cloth_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_collection_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_color_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_colorband_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_constraint_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_curve_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_curve_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_curveprofile_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_curves_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_customdata_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_defs.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_documentation.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_dynamicpaint_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_effect_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_fileglobal_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_fluid_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_freestyle_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_genfile.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_gpencil_legacy_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_gpu_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_grease_pencil_modifier_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_grease_pencil_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_image_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_image_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_key_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_lattice_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_layer_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_light_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_lightprobe_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_lineart_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_linestyle_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_listBase.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_mask_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_material_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_mesh_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_meshdata_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_meta_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_modifier_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_modifier_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_movieclip_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_nla_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_node_tree_interface_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_node_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_object_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_object_fluidsim_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_object_force_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_object_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_outliner_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_packedFile_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_particle_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_pointcache_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_pointcloud_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_rigidbody_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_scene_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_scene_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_screen_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_sdna_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_sequence_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_session_uid_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_shader_fx_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_sound_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_space_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_space_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_speaker_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_text_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_texture_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_theme_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_tracking_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_userdef_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_userdef_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_uuid_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_vec_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_vfont_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_view2d_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_view3d_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_view3d_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_viewer_path_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_volume_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_windowmanager_enums.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_windowmanager_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_workspace_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_world_types.h
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_xr_types.h
)

# Utility & other headers.
set(SRC_DNA_OTHER_INC
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_array_utils.hh
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_print.hh
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_sdna_pointers.hh
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_sdna_type_ids.hh
  ${CMAKE_CURRENT_SOURCE_DIR}/makesdna/BLD_vec_defaults.h
)

add_subdirectory(datatoc)
add_subdirectory(gpu/shader_tool)
add_subdirectory(editors)
add_subdirectory(windowmanager)
add_subdirectory(animrig)
add_subdirectory(asset_system)
add_subdirectory(blenkernel)
add_subdirectory(blenlib)
add_subdirectory(bmesh)
add_subdirectory(draw)
add_subdirectory(draw/intern/shaders)
if(WITH_DRAW_ENGINES)
  message(FATAL_ERROR
    "EEVEE, overlay, workbench, and grease-pencil draw were removed from Blinder. "
    "Configure with -DWITH_DRAW_ENGINES=OFF.")
endif()
add_subdirectory(render)
add_subdirectory(blenfont)
add_subdirectory(blentranslation)
add_subdirectory(blenloader)
add_subdirectory(blenloader_core)
add_subdirectory(depsgraph)
add_subdirectory(ikplugin)
add_subdirectory(simulation)
add_subdirectory(geometry)
add_subdirectory(gpu)
add_subdirectory(gpu/shaders)
add_subdirectory(gpu/shaders/nodes)
add_subdirectory(gpu/tests/shaders)
add_subdirectory(imbuf)
add_subdirectory(imbuf/intern/oiio)
add_subdirectory(imbuf/intern/openexr)
add_subdirectory(nodes)
add_subdirectory(modifiers)
if(WITH_SEQUENCER)
  message(FATAL_ERROR "The sequencer was removed from Blinder. Configure with -DWITH_SEQUENCER=OFF.")
endif()
add_subdirectory(shader_fx)
add_subdirectory(io)
add_subdirectory(functions)
add_subdirectory(makesdna)
add_subdirectory(makesrna)
if(WITH_COMPOSITOR)
  message(FATAL_ERROR "The compositor was removed from Blinder. Configure with -DWITH_COMPOSITOR=OFF.")
endif()

if(WITH_BLENDER_THUMBNAILER)
  add_subdirectory(blendthumb)
endif()

if(WITH_IMAGE_CINEON)
  message(FATAL_ERROR "Cineon and DPX image support was removed from Blinder. Configure with -DWITH_IMAGE_CINEON=OFF.")
endif()

if(WITH_PYTHON)
  add_subdirectory(python)
endif()

if(WITH_FREESTYLE)
  message(FATAL_ERROR "Freestyle was removed from Blinder. Configure with -DWITH_FREESTYLE=OFF.")
endif()

if(WITH_CPU_CHECK)
  add_subdirectory(cpucheck)
endif()

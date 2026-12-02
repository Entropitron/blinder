/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#pragma once

namespace blender {

void register_node_tree_type_sh();

void register_node_type_sh_group();

void register_node_type_sh_ambient_occlusion();
void register_node_type_sh_background();
void register_node_type_sh_bsdf_diffuse();
void register_node_type_sh_bsdf_principled();
void register_node_type_sh_bump();
void register_node_type_sh_combcolor();
void register_node_type_sh_emission();
void register_node_type_sh_geometry();
void register_node_type_sh_hue_sat();
void register_node_type_sh_mapping();
void register_node_type_sh_math();
void register_node_type_sh_mix();
void register_node_type_sh_normal_map();
void register_node_type_sh_object_info();
void register_node_type_sh_output_light();
void register_node_type_sh_output_material();
void register_node_type_sh_output_world();
void register_node_type_sh_raycast();
void register_node_type_sh_sepcolor();
void register_node_type_sh_tex_brick();
void register_node_type_sh_tex_checker();
void register_node_type_sh_tex_coord();
void register_node_type_sh_tex_environment();
void register_node_type_sh_tex_image();
void register_node_type_sh_tex_noise();
void register_node_type_sh_tex_sky();
void register_node_type_sh_tex_wave();
void register_node_type_sh_valtorgb();
void register_node_type_sh_vect_math();
void register_node_type_sh_wireframe();

}  // namespace blender

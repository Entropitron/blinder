/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#include "NOD_register.hh"

#include "node_shader_register.hh"

namespace blender {

void register_shader_nodes()
{
  register_node_tree_type_sh();

  register_node_type_sh_group();

  register_node_type_sh_ambient_occlusion();
  register_node_type_sh_background();
  register_node_type_sh_bsdf_diffuse();
  register_node_type_sh_bsdf_principled();
  register_node_type_sh_bump();
  register_node_type_sh_combcolor();
  register_node_type_sh_emission();
  register_node_type_sh_geometry();
  register_node_type_sh_hue_sat();
  register_node_type_sh_mapping();
  register_node_type_sh_math();
  register_node_type_sh_mix();
  register_node_type_sh_normal_map();
  register_node_type_sh_object_info();
  register_node_type_sh_output_light();
  register_node_type_sh_output_material();
  register_node_type_sh_output_world();
  register_node_type_sh_raycast();
  register_node_type_sh_sepcolor();
  register_node_type_sh_tex_brick();
  register_node_type_sh_tex_checker();
  register_node_type_sh_tex_coord();
  register_node_type_sh_tex_environment();
  register_node_type_sh_tex_image();
  register_node_type_sh_tex_noise();
  register_node_type_sh_tex_sky();
  register_node_type_sh_tex_wave();
  register_node_type_sh_valtorgb();
  register_node_type_sh_vect_math();
  register_node_type_sh_wireframe();
}

}  // namespace blender

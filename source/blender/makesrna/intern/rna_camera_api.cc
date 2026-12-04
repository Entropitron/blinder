/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>

#include "BLR_define.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include "BLD_scene_types.h"

#  include "BLD_math_vector_c.hh"

#  include "BLK_camera.h"
#  include "BLK_context.hh"
#  include "BLK_object.hh"

namespace blinder {

static void rna_camera_view_frame(Camera *camera,
                                  Scene *scene,
                                  float r_vec1[3],
                                  float r_vec2[3],
                                  float r_vec3[3],
                                  float r_vec4[3])
{
  float vec[4][3];

  BLK_camera_view_frame(scene, camera, vec);

  copy_v3_v3(r_vec1, vec[0]);
  copy_v3_v3(r_vec2, vec[1]);
  copy_v3_v3(r_vec3, vec[2]);
  copy_v3_v3(r_vec4, vec[3]);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_camera(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "view_frame", "rna_camera_view_frame");
  BLR_def_function_ui_description(
      func, "Return 4 points for the cameras frame (before object transformation)");

  BLR_def_pointer(func,
                  "scene",
                  "Scene",
                  "",
                  "Scene to use for aspect calculation, when omitted 1:1 aspect is used");

  /* return location and normal */
  parm = BLR_def_float_vector(
      func, "result_1", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  BLR_def_property_flag(parm, PROP_THICK_WRAP);
  BLR_def_function_output(func, parm);

  parm = BLR_def_float_vector(
      func, "result_2", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  BLR_def_property_flag(parm, PROP_THICK_WRAP);
  BLR_def_function_output(func, parm);

  parm = BLR_def_float_vector(
      func, "result_3", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  BLR_def_property_flag(parm, PROP_THICK_WRAP);
  BLR_def_function_output(func, parm);

  parm = BLR_def_float_vector(
      func, "result_4", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  BLR_def_property_flag(parm, PROP_THICK_WRAP);
  BLR_def_function_output(func, parm);
}

}  // namespace blinder

#endif

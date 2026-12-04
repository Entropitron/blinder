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

#  include "BLK_context.hh"
#  include "BLK_global.hh"
#  include "BLD_math_vector_c.hh"
#  include "BLD_scene_types.h"
#  include "IMB_imbuf.hh"
#  include "IMB_imbuf_types.hh"
#  include "RE_pipeline.h"
#  include "RE_texture.h"

namespace blinder {

static void texture_evaluate(Tex *tex, const float value[3], float r_color[4])
{
  TexResult texres = {0.0f};

  /* TODO(sergey): always use color management now. */
  multitex_ext(tex, value, &texres, 0, nullptr, true, false);

  copy_v3_v3(r_color, texres.trgba);
  r_color[3] = texres.tin;
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_texture(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "evaluate", "texture_evaluate");
  BLR_def_function_ui_description(
      func, "Evaluate the texture at the given coordinate and returns the result");

  parm = BLR_def_float_vector(
      func,
      "value",
      3,
      nullptr,
      -FLT_MAX,
      FLT_MAX,
      "The coordinates (x,y,z) of the texture, in case of a 3D texture, the z value is the slice "
      "of the texture that is evaluated. For 2D textures such as images, the z value is ignored.",
      "",
      -1e4,
      1e4);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* return location and normal */
  parm = BLR_def_float_vector(
      func,
      "result",
      4,
      nullptr,
      -FLT_MAX,
      FLT_MAX,
      "The result of the texture where (x,y,z,w) are (red, green, blue, intensity). "
      "For grayscale textures, often intensity only will be used.",
      nullptr,
      -1e4,
      1e4);
  BLR_def_parameter_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_function_output(func, parm);
}

}  // namespace blinder

#endif

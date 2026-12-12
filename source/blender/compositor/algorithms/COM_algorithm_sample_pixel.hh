/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLD_math_vector_types.hh"

#include "COM_context.hh"
#include "COM_result.hh"

namespace blinder::compositor {

/* Samples a pixel from a color result. */
Color sample_pixel(Context &context,
                   const Result &input,
                   const Interpolation &interpolation,
                   const Extension &extension_mode_x,
                   const Extension &extension_mode_y,
                   const float2 coordinates);

}  // namespace blinder::compositor

/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 * \brief General operations, lookup, etc. for blender lights.
 */

#include "BLI_compiler_attrs.hh"
#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"

namespace blinder {

struct Depsgraph;
struct Light;
struct Main;

Light *BLK_light_add(Main *bmain, const char *name) ATTR_WARN_UNUSED_RESULT;

void BLK_light_eval(Depsgraph *depsgraph, Light *la);

float BLK_light_power(const Light &light);
float3 BLK_light_color(const Light &light);
float BLK_light_area(const Light &light, const float4x4 &object_to_world);

}  // namespace blinder

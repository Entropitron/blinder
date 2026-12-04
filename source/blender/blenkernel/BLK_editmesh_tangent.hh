/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

#include <array>

#include "BLD_array.hh"
#include "BLD_math_vector_types.hh"
#include "BLD_span.hh"
#include "BLD_string_ref.hh"

namespace blinder {

struct BMesh;
struct BMLoop;

/**
 * \see #BLK_mesh_calc_loop_tangent, same logic but used arrays instead of #BMesh data.
 */
Array<Array<float4>> BLK_editmesh_uv_tangents_calc(BMesh *bm,
                                                   Span<std::array<BMLoop *, 3>> looptris,
                                                   Span<float3> face_normals,
                                                   Span<float3> corner_normals,
                                                   Span<StringRef> uv_names);

Array<float4> BLK_editmesh_orco_tangents_calc(BMesh *bm,
                                              Span<std::array<BMLoop *, 3>> looptris,
                                              Span<float3> face_normals,
                                              Span<float3> corner_normals,
                                              Span<float3> vert_orco);

}  // namespace blinder

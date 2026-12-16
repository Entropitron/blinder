/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#pragma once

#include "BLD_span.hh"

namespace blinder {

struct Mesh;
struct ModifierData;
struct Object;
struct ReportList;

Mesh *BLK_mesh_remesh_voxel_fix_poles(const Mesh *mesh);
Mesh *BLK_mesh_remesh_voxel(const Mesh *mesh,
                            float voxel_size,
                            float adaptivity,
                            float isovalue,
                            const Object *object,
                            ModifierData *modifier_data);
Mesh *BLK_mesh_remesh_voxel(
    const Mesh *mesh, float voxel_size, float adaptivity, float isovalue, ReportList *reports);
/**
 * \param density Per-vertex relative face density (1 = default). Empty keeps today's remesh.
 * Values are clamped to 0.25..4 by QuadriFlow.
 */
Mesh *BLK_mesh_remesh_quadriflow(const Mesh *mesh,
                                 int target_faces,
                                 int seed,
                                 bool preserve_sharp,
                                 bool preserve_boundary,
                                 bool adaptive_scale,
                                 void (*update_cb)(void *, float progress, int *cancel),
                                 void *update_cb_data,
                                 Span<float> density = {});

namespace bke {
void mesh_remesh_reproject_attributes(const Mesh &src, Mesh &dst);
}

}  // namespace blinder

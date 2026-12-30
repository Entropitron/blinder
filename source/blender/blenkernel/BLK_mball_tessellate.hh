/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct Depsgraph;
struct Object;
struct Scene;
struct Mesh;
struct MetaBall;

Mesh *BLK_mball_polygonize(Depsgraph *depsgraph, Scene *scene, Object *ob);

/**
 * Summed element field at a point in metaball local space.
 * Hidden elements are skipped. Negative elements subtract.
 */
float BLK_mball_field_eval(const MetaBall *mb, const float co[3]);

void BLK_mball_cubeTable_free();

}  // namespace blinder

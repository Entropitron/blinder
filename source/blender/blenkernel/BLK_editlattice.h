/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#pragma once

namespace blinder {

struct Object;

void BLK_editlattice_free(struct Object *ob);
void BLK_editlattice_make(struct Object *obedit);
void BLK_editlattice_load(struct Object *obedit);

}  // namespace blinder

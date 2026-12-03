/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct Depsgraph;
struct Main;
struct World;

struct World *BLK_world_add(struct Main *bmain, const char *name);
void BLK_world_eval(struct Depsgraph *depsgraph, struct World *world);

}  // namespace blinder

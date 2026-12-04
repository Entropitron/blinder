/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 */

#pragma once

#include "BLD_task_c.hh"

#include "bmesh_class.hh"

namespace blinder {

/**
 * \brief Parallel (threaded) iterator,
 * only available for most basic iteration-types (verts/edges/faces of mesh).
 *
 * Uses #BLD_task_parallel_mempool to iterate over all items of underlying matching mempool.
 */
ATTR_NONNULL(1)
void BM_iter_parallel(BMesh *bm,
                      const char itype,
                      TaskParallelMempoolFunc func,
                      void *userdata,
                      const TaskParallelSettings *settings);

}  // namespace blinder

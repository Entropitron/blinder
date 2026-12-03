/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

#include "BLK_undo_system.hh"

namespace blinder {

struct Main;
struct MemFileUndoData;
struct bContext;

#define BLK_UNDO_STR_MAX 64

MemFileUndoData *BLK_memfile_undo_encode(Main *bmain, MemFileUndoData *mfu_prev);
bool BLK_memfile_undo_decode(MemFileUndoData *mfu,
                             eUndoStepDir undo_direction,
                             bool use_old_bmain_data,
                             bContext *C);
void BLK_memfile_undo_free(MemFileUndoData *mfu);

}  // namespace blinder

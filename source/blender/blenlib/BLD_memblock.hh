/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_compiler_attrs.hh"
#include "BLD_sys_types.hh"

namespace blinder {

#define BLD_MEM_BLOCK_CHUNK_SIZE (1 << 15) /* 32KiB */

struct BLD_memblock;

struct BLD_memblock;
typedef void (*MemblockValFreeFP)(void *val);

BLD_memblock *BLD_memblock_create_ex(uint elem_size, uint chunk_size) ATTR_WARN_UNUSED_RESULT;
void *BLD_memblock_alloc(BLD_memblock *mblk) ATTR_WARN_UNUSED_RESULT ATTR_NONNULL(1);
/**
 * Reset elem count to 0 but keep as much memory allocated needed
 * for at least the previous elem count.
 */
void BLD_memblock_clear(BLD_memblock *mblk, MemblockValFreeFP free_callback) ATTR_NONNULL(1);
void BLD_memblock_destroy(BLD_memblock *mblk, MemblockValFreeFP free_callback) ATTR_NONNULL(1);

#define BLD_memblock_create(elem_size) BLD_memblock_create_ex(elem_size, BLD_MEM_BLOCK_CHUNK_SIZE)

struct BLD_memblock_iter {
  void **chunk_list;
  int cur_index;
  int end_index;
  int chunk_max_ofs;
  int chunk_idx;
  int elem_size;
  int elem_ofs;
};

void BLD_memblock_iternew(BLD_memblock *mblk, BLD_memblock_iter *iter) ATTR_NONNULL();
void *BLD_memblock_iterstep(BLD_memblock_iter *iter) ATTR_WARN_UNUSED_RESULT ATTR_NONNULL();

/**
 * Direct access. elem is element index inside the chosen chunk.
 * Double usage: You can set chunk to 0 and set the absolute elem index.
 * The correct chunk will be retrieve.
 */
void *BLD_memblock_elem_get(BLD_memblock *mblk, int chunk, int elem) ATTR_WARN_UNUSED_RESULT
    ATTR_NONNULL();

}  // namespace blinder

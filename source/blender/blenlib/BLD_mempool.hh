/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_compiler_attrs.hh"

#include <type_traits>

namespace blinder {

struct BLD_mempool;
struct BLD_mempool_chunk;

BLD_mempool *BLD_mempool_create(unsigned int esize,
                                unsigned int elem_num,
                                unsigned int pchunk,
                                unsigned int flag)
    ATTR_MALLOC ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL;
void *BLD_mempool_alloc(BLD_mempool *pool) ATTR_MALLOC ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL
    ATTR_NONNULL(1);
void *BLD_mempool_calloc(BLD_mempool *pool)
    ATTR_MALLOC ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL ATTR_NONNULL(1);

/**
 * C++ templates for convenience.
 */
template<typename T>
ATTR_MALLOC ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL
    ATTR_NONNULL(1) T *BLD_mempool_alloc(BLD_mempool *pool)
{
  static_assert(std::is_trivial_v<T>,
                "Only trivial types may be allocated with BLD_mempool_alloc");
  return static_cast<T *>(BLD_mempool_alloc(pool));
}
template<typename T>
ATTR_MALLOC ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL
    ATTR_NONNULL(1) T *BLD_mempool_calloc(BLD_mempool *pool)
{
  static_assert(std::is_trivial_v<T>,
                "Only trivial types may be allocated with BLD_mempool_calloc");
  return static_cast<T *>(BLD_mempool_calloc(pool));
}

/**
 * Free an element from the mempool.
 *
 * \note doesn't protect against double frees, take care!
 */
void BLD_mempool_free(BLD_mempool *pool, void *addr) ATTR_NONNULL(1, 2);
/**
 * Empty the pool, as if it were just created.
 *
 * \param pool: The pool to clear.
 * \param elem_num_reserve: Optionally reserve how many items should be kept from clearing.
 */
void BLD_mempool_clear_ex(BLD_mempool *pool, int elem_num_reserve) ATTR_NONNULL(1);
/**
 * Wrap #BLD_mempool_clear_ex with no reserve set.
 */
void BLD_mempool_clear(BLD_mempool *pool) ATTR_NONNULL(1);
/**
 * Free the mempool itself (and all elements).
 */
void BLD_mempool_destroy(BLD_mempool *pool) ATTR_NONNULL(1);
int BLD_mempool_len(const BLD_mempool *pool) ATTR_NONNULL(1);
void *BLD_mempool_findelem(BLD_mempool *pool, unsigned int index) ATTR_WARN_UNUSED_RESULT
    ATTR_NONNULL(1);

/**
 * Fill in \a data with the contents of the mempool.
 */
void BLD_mempool_as_array(BLD_mempool *pool, void *data) ATTR_NONNULL(1, 2);
/**
 * A version of #BLD_mempool_as_array that allocates and returns the data.
 */
void *BLD_mempool_as_arrayN(BLD_mempool *pool,
                            const char *allocstr) ATTR_MALLOC ATTR_WARN_UNUSED_RESULT
    ATTR_NONNULL(1, 2);

#ifndef NDEBUG
void BLD_mempool_set_memory_debug();
#endif

/**
 * Iteration stuff.
 * \note this may easy to produce bugs with.
 */

/**  \note Private structure. */
struct BLD_mempool_iter {
  BLD_mempool *pool;
  struct BLD_mempool_chunk *curchunk;
  unsigned int curindex;
};

/** #BLD_mempool.flag */
enum {
  BLD_MEMPOOL_NOP = 0,
  /**
   * Allow iterating on this mempool.
   *
   * \note this requires that the first four bytes of the elements
   * never begin with 'free' (#FREEWORD).
   * \note order of iteration is only assured to be the
   * order of allocation when no chunks have been freed.
   */
  BLD_MEMPOOL_ALLOW_ITER = (1 << 0),
};

/**
 * Initialize a new mempool iterator, #BLD_MEMPOOL_ALLOW_ITER flag must be set.
 */
void BLD_mempool_iternew(BLD_mempool *pool, BLD_mempool_iter *iter) ATTR_NONNULL();
/**
 * Step over the iterator, returning the mempool item or NULL.
 */
void *BLD_mempool_iterstep(BLD_mempool_iter *iter) ATTR_WARN_UNUSED_RESULT ATTR_NONNULL();

}  // namespace blinder

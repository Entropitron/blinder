/* SPDX-FileCopyrightText: 2020 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_compiler_attrs.hh"
#include "BLD_utildefines.hh"

namespace blinder {

/* Memory-mapped file IO that implements all the OS-specific details and error handling. */

struct BLD_mmap_file;

/* Prepares an opened file for memory-mapped IO.
 * May return NULL if the operation fails.
 * Note that this seeks to the end of the file to determine its length. */
BLD_mmap_file *BLD_mmap_open(int fd) ATTR_MALLOC ATTR_WARN_UNUSED_RESULT;

/* Reads length bytes from file at the given offset into dest.
 * Returns whether the operation was successful (may fail when reading beyond the file
 * end or when IO errors occur). */
bool BLD_mmap_read(BLD_mmap_file *file, void *dest, size_t offset, size_t length)
    ATTR_WARN_UNUSED_RESULT ATTR_NONNULL(1);

void *BLD_mmap_get_pointer(BLD_mmap_file *file) ATTR_WARN_UNUSED_RESULT;
size_t BLD_mmap_get_length(const BLD_mmap_file *file) ATTR_WARN_UNUSED_RESULT;
bool BLD_mmap_any_io_error(const BLD_mmap_file *file) ATTR_WARN_UNUSED_RESULT;

void BLD_mmap_free(BLD_mmap_file *file) ATTR_NONNULL(1);

}  // namespace blinder

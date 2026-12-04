/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_sys_types.hh"

namespace blinder {

struct BLD_HashMurmur2A {
  uint32_t hash;
  uint32_t tail;
  uint32_t count;
  uint32_t size;
};

void BLD_hash_mm2a_init(BLD_HashMurmur2A *mm2, uint32_t seed);

void BLD_hash_mm2a_add(BLD_HashMurmur2A *mm2, const unsigned char *data, size_t len);

void BLD_hash_mm2a_add_int(BLD_HashMurmur2A *mm2, int data);

uint32_t BLD_hash_mm2a_end(BLD_HashMurmur2A *mm2);

/**
 * Non-incremental version, quicker for small keys.
 */
uint32_t BLD_hash_mm2(const unsigned char *data, size_t len, uint32_t seed);

}  // namespace blinder

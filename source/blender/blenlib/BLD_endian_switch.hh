/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Use a define instead of `#pragma once` because of `BLD_endian_switch_inline.hh` */
#ifndef __BLD_ENDIAN_SWITCH_H__
#define __BLD_ENDIAN_SWITCH_H__

/** \file
 * \ingroup bli
 */

#include "BLD_compiler_attrs.hh"
#include "BLD_utildefines.hh"

/* BLD_endian_switch_inline.hh */

namespace blinder {

BLD_INLINE void BLD_endian_switch_int16(short *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_uint16(unsigned short *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_int32(int *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_uint32(unsigned int *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_float(float *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_int64(int64_t *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_uint64(uint64_t *val) ATTR_NONNULL(1);
BLD_INLINE void BLD_endian_switch_double(double *val) ATTR_NONNULL(1);

/* endian_switch.c */

void BLD_endian_switch_int16_array(short *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_uint16_array(unsigned short *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_int32_array(int *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_uint32_array(unsigned int *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_float_array(float *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_int64_array(int64_t *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_uint64_array(uint64_t *val, int size) ATTR_NONNULL(1);
void BLD_endian_switch_double_array(double *val, int size) ATTR_NONNULL(1);

}  // namespace blinder

#include "BLD_endian_switch_inline.hh"

#endif /* __BLD_ENDIAN_SWITCH_H__ */

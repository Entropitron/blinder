/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup prf
 *
 * No-op profiling macro stubs (PRF_*).
 */

#include <cstdint>

namespace blinder {
/**
 * Set of category colors, chosen with color-blindness in mind.
 */
enum class ProfileCategory : uint32_t {
  Default = 0x666666,
  Core = 0x0088FE,
  Draw = 0x00C49F,
  Editor = 0xFFBB28,
  Unused_1 = 0xFF8042,
  Unused_2 = 0x8884D8,
};

#define PRF_frame_mark
#define PRF_frame_mark_start(name)
#define PRF_frame_mark_end(name)

#define PRF_scope(category)
#define PRF_scope_with_name(ui_name, category)

#define PRF_scope_set_dynamic_name(fmt, ...)
#define PRF_scope_add_text(fmt, ...)
#define PRF_scope_add_value(value)

#define PRF_scope_var(var, category)
#define PRF_scope_var_with_name(var, ui_name, category)

#define PRF_scope_var_set_dynamic_name(var, fmt, ...)
#define PRF_scope_var_add_text(var, fmt, ...)
#define PRF_scope_var_add_value(var, value)

#define PRF_memory_alloc(ptr, size)
#define PRF_memory_free(ptr)

}  // namespace blinder

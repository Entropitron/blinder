/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#pragma once

#include <cstdint>

namespace blinder {

template<typename T, typename... Args>
constexpr uint64_t get_default_hash(const T &v, const Args &...args);

}  // namespace blinder

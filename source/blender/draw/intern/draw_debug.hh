/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw
 *
 * Minimal headless stub for draw::DebugDraw referenced by gpu_context.cc.
 */

#pragma once

#include "BLD_mutex.hh"

namespace blinder::draw {

class DebugDraw {
 public:
  static DebugDraw &get()
  {
    static DebugDraw instance;
    return instance;
  }

  void acquire() {}
  void release() {}
};

inline void drw_debug_clear() {}

}  // namespace blinder::draw

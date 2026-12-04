/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include "BLD_subprocess.hh"

namespace blinder {

#if defined(WITH_OPENGL_BACKEND) && BLD_SUBPROCESS_SUPPORT

void GPU_compilation_subprocess_run(const char *subprocess_name);

#endif

}  // namespace blinder

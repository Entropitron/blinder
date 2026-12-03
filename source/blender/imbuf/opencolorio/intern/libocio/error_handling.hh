/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_string_ref.hh"

#include "../opencolorio.hh"

namespace blinder::ocio {

void report_exception(const OCIO_NAMESPACE::Exception &exception);
void report_error(StringRefNull error);

}  // namespace blinder::ocio

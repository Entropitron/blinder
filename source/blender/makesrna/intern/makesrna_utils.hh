/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#pragma once

#include <iosfwd>

#include "BLD_string_ref.hh"
#include "BLD_vector.hh"

namespace blinder {

void rna_write_struct_forward_declarations(std::ostringstream &buffer, Vector<StringRef> structs);

}  // namespace blinder

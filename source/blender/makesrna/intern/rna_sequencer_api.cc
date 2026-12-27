/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Stub sequencer API functions (Video Sequence Editor removed from Blinder).
 */

#include "BLR_define.hh"
#include "rna_internal.hh"

#ifndef BLR_RUNTIME

namespace blinder {

void BLR_api_strip(StructRNA * /*srna*/) {}
void BLR_api_strips(StructRNA * /*srna*/, bool /*metastrip*/) {}
void BLR_api_strip_elements(BlenderRNA * /*brna*/, PropertyRNA * /*cprop*/) {}
void BLR_api_strip_retiming_keys(BlenderRNA * /*brna*/) {}

}  // namespace blinder

#endif

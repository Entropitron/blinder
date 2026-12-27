/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs for removed Mantaflow fluid simulation.
 */

#include "BLD_fluid_types.h"

#include "BLR_define.hh"
#include "rna_internal.hh"

#ifndef BLR_RUNTIME

namespace blinder {

void BLR_def_fluid(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "FluidDomainSettings", nullptr);
  BLR_def_struct_ui_text(srna, "Domain Settings", "Fluid domain settings");
  BLR_def_struct_sdna(srna, "FluidDomainSettings");

  srna = BLR_def_struct(brna, "FluidFlowSettings", nullptr);
  BLR_def_struct_ui_text(srna, "Flow Settings", "Fluid flow settings");
  BLR_def_struct_sdna(srna, "FluidFlowSettings");

  srna = BLR_def_struct(brna, "FluidEffectorSettings", nullptr);
  BLR_def_struct_ui_text(srna, "Effector Settings", "Fluid effector settings");
  BLR_def_struct_sdna(srna, "FluidEffectorSettings");
}

}  // namespace blinder

#endif

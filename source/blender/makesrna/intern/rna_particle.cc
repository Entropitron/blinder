/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs for removed legacy particle system.
 * Keeps `Object.particle_systems` accessible as an empty collection.
 */

#include "BLD_particle_types.h"

#include "BLR_define.hh"
#include "rna_internal.hh"

#ifndef BLR_RUNTIME

namespace blinder {

static void def_part_struct(BlenderRNA *brna,
                            const char *name,
                            const char *parent = nullptr,
                            const char *sdna = nullptr)
{
  StructRNA *srna = BLR_def_struct(brna, name, parent);
  if (sdna) {
    BLR_def_struct_sdna(srna, sdna);
  }
}

void BLR_def_particle(BlenderRNA *brna)
{
  def_part_struct(brna, "ParticleHairKey", nullptr, "HairKey");
  def_part_struct(brna, "ParticleKey");
  def_part_struct(brna, "ChildParticle");
  def_part_struct(brna, "Particle", nullptr, "ParticleData");
  def_part_struct(brna, "ParticleDupliWeight", nullptr, "ParticleDupliWeight");
  def_part_struct(brna, "SPHFluidSettings");
  def_part_struct(brna, "ParticleSettingsTextureSlot", "TextureSlot", "MTex");
  def_part_struct(brna, "ParticleSettings", "ID");
  def_part_struct(brna, "ParticleTarget");
  def_part_struct(brna, "ParticleSystem");
}

}  // namespace blinder

#endif

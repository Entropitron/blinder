/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup sim
 *
 * The mass-spring cloth solver is not part of the headless agent build.
 * Callers in the cloth modifier still link these symbols; they no-op.
 */

#include "SIM_mass_spring.h"

namespace blinder {

Implicit_Data *SIM_mass_spring_solver_create(int /*numverts*/, int /*numsprings*/)
{
  return nullptr;
}

void SIM_mass_spring_solver_free(Implicit_Data * /*id*/) {}

int SIM_mass_spring_solver_numvert(Implicit_Data * /*id*/)
{
  return 0;
}

int SIM_cloth_solver_init(Object * /*ob*/, ClothModifierData * /*clmd*/)
{
  return SIM_SOLVER_SUCCESS;
}

void SIM_mass_spring_set_implicit_vertex_mass(Implicit_Data * /*data*/,
                                              int /*index*/,
                                              float /*mass*/)
{
}

void SIM_cloth_solver_free(ClothModifierData * /*clmd*/) {}

int SIM_cloth_solve(Depsgraph * /*depsgraph*/,
                    Object * /*ob*/,
                    float /*frame*/,
                    ClothModifierData * /*clmd*/,
                    ListBaseT<EffectorCache> * /*effectors*/)
{
  /* A zero return makes the cloth modifier report a solver failure. */
  return SIM_SOLVER_SUCCESS;
}

void SIM_cloth_solver_set_positions(ClothModifierData * /*clmd*/) {}

void SIM_cloth_solver_set_volume(ClothModifierData * /*clmd*/) {}

}  // namespace blinder

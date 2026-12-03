/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLI_utildefines.hh"

#include "BLK_subdiv_topology.hh"

#include "BLK_subdiv.hh"

#ifdef WITH_OPENSUBDIV
#  include "opensubdiv_topology_refiner.hh"
#endif

namespace blinder::bke::subdiv {

int topology_num_fvar_layers_get(const Subdiv *subdiv)
{
#ifdef WITH_OPENSUBDIV
  const opensubdiv::TopologyRefinerImpl *topology_refiner = subdiv->topology_refiner;
  return topology_refiner->base_level().GetNumFVarChannels();
#else
  UNUSED_VARS(subdiv);
  return 0;
#endif
}

}  // namespace blinder::bke::subdiv

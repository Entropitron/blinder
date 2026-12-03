/* SPDX-FileCopyrightText: 2020 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "usd_writer_metaball.hh"
#include "usd_exporter_context.hh"

#include "BLK_lib_id.hh"
#include "BLK_mball.hh"
#include "BLK_mesh.hh"
#include "BLK_object.hh"

#include "DEG_depsgraph_query.hh"

#include "BLD_mesh_types.h"

namespace blinder::io::usd {

USDMetaballWriter::USDMetaballWriter(const USDExporterContext &ctx) : USDGenericMeshWriter(ctx) {}

bool USDMetaballWriter::is_supported(const HierarchyContext *context) const
{
  Scene *scene = DEG_get_input_scene(usd_export_context_.depsgraph);
  return is_basis_ball(scene, context->object) && USDGenericMeshWriter::is_supported(context);
}

bool USDMetaballWriter::check_is_animated(const HierarchyContext & /*context*/) const
{
  /* We assume that meta-balls are always animated, as the current object may
   * not be animated but another ball in the same group may be. */
  return true;
}

Mesh *USDMetaballWriter::get_export_mesh(Object *object_eval, bool &r_needsfree)
{
  Mesh *mesh_eval = BLK_object_get_evaluated_mesh(object_eval);
  if (mesh_eval != nullptr) {
    /* Mesh_eval only exists when generative modifiers are in use. */
    r_needsfree = false;
    return mesh_eval;
  }
  r_needsfree = true;
  return BLK_mesh_new_from_object(usd_export_context_.depsgraph, object_eval, false, false, true);
}

void USDMetaballWriter::free_export_mesh(Mesh *mesh)
{
  BLK_id_free(nullptr, mesh);
}

bool USDMetaballWriter::is_basis_ball(Scene *scene, Object *ob) const
{
  const Object *basis_ob = BLK_mball_basis_find(*usd_export_context_.bmain, scene, ob);
  return ob == basis_ob;
}

}  // namespace blinder::io::usd

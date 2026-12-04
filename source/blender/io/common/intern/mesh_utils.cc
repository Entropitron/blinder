/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLD_ID.h"
#include "BLD_object_types.h"

#include "BLK_lib_id.hh"
#include "BLK_mesh.hh"
#include "BLK_object.hh"
#include "BLK_object_types.hh"

#include "DEG_depsgraph_query.hh"

#include "IO_mesh_utils.hh"

namespace blinder::io {

const Mesh *mesh_coerce_for_export_setup(MeshCoerceForExport &coerce,
                                         Depsgraph *depsgraph,
                                         Object *obj_eval,
                                         const bool apply_modifiers)
{
  /* Curves and NURBS surfaces have no mesh in their pre-modified state,
   * convert one on demand. */
  bool is_original_mesh_type = true;
  if (const ID *data_orig = obj_eval->runtime->data_orig) {
    if (GS(data_orig->name) != ID_ME) {
      is_original_mesh_type = false;
      if (!apply_modifiers) {
        coerce.owned = BLK_mesh_new_from_object(
            depsgraph, DEG_get_original(obj_eval), true, true, true);
      }
    }
  }
  if (apply_modifiers) {
    coerce.mesh = BLK_object_get_evaluated_mesh(obj_eval);
  }
  else {
    coerce.mesh = is_original_mesh_type ? BLK_object_get_pre_modified_mesh(obj_eval) :
                                          coerce.owned;
  }

  return coerce.mesh;
}

MeshCoerceForExport::~MeshCoerceForExport()
{
  if (owned) {
    BLK_id_free(nullptr, owned);
    owned = nullptr;
  }
}

}  // namespace blinder::io

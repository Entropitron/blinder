/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLD_vector.hh"

#include "BLD_gpencil_legacy_types.h"
#include "BLD_object_types.h"

#include "BLK_grease_pencil_legacy_convert.hh"
#include "BLK_grease_pencil_modifiers.h"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_object_types.hh"

#include "BLD_listbase.hh"

namespace blinder::bke::greasepencil::convert {

void drop_legacy_main(Main &bmain)
{
  for (Object &object : bmain.objects) {
    if (object.type != OB_GPENCIL_LEGACY) {
      continue;
    }
    if (object.data != nullptr) {
      id_us_min(static_cast<ID *>(object.data));
      object.data = nullptr;
    }
    object.type = OB_EMPTY;
    while (GpencilModifierData *modifier = static_cast<GpencilModifierData *>(
               BLD_pophead(&object.greasepencil_modifiers)))
    {
      BLK_grease_pencil_modifier_free(modifier);
    }
  }

  Vector<bGPdata *> unused;
  for (bGPdata &gpd : bmain.gpencils) {
    if ((gpd.flag & GP_DATA_ANNOTATIONS) == 0 && gpd.id.us <= 0) {
      unused.append(&gpd);
    }
  }
  for (bGPdata *gpd : unused) {
    BLK_id_delete(&bmain, gpd);
  }
}

}  // namespace blinder::bke::greasepencil::convert

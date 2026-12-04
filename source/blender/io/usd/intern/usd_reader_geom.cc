/* SPDX-FileCopyrightText: 2021 Tangent Animation. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "usd_reader_geom.hh"

#include "BLK_lib_id.hh"
#include "BLK_modifier.hh"

#include "BLD_listbase.hh"
#include "BLD_string.hh"

#include "BLD_cachefile_types.h"
#include "BLD_modifier_types.h"
#include "BLD_object_types.h"

namespace blinder::io::usd {

void USDGeomReader::add_cache_modifier()
{
  if (!settings_->get_cache_file) {
    return;
  }

  ModifierData *md = BLK_modifier_new(eModifierType_MeshSequenceCache);
  BLD_addtail(&object_->modifiers, md);
  BLK_modifiers_persistent_uid_init(*object_, *md);

  MeshSeqCacheModifierData *mcmd = reinterpret_cast<MeshSeqCacheModifierData *>(md);

  mcmd->cache_file = settings_->get_cache_file();
  id_us_plus(&mcmd->cache_file->id);
  mcmd->read_flag = import_params_.mesh_read_flag;

  STRNCPY(mcmd->object_path, prim_.GetPath().GetString().c_str());
}

void USDGeomReader::add_subdiv_modifier()
{
  ModifierData *md = BLK_modifier_new(eModifierType_Subsurf);
  BLD_addtail(&object_->modifiers, md);
  BLK_modifiers_persistent_uid_init(*object_, *md);
}

}  // namespace blinder::io::usd

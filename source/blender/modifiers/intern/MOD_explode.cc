/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup modifiers
 *
 * Explode is unused without particle simulation. The modifier passes the mesh through.
 */

#include "BLDT_translation.hh"

#include "BLD_modifier_types.h"

#include "BLK_modifier.hh"

#include "BLR_prototypes.hh"

#include "BLO_read_write.hh"

#include "MOD_modifiertypes.hh"

#include "UI_resources.hh"

namespace blinder {

static void init_data(ModifierData *md)
{
  ExplodeModifierData *emd = reinterpret_cast<ExplodeModifierData *>(md);
  INIT_DEFAULT_STRUCT_AFTER(emd, modifier);
}

static void blend_read(BlendDataReader * /*reader*/, ModifierData *md)
{
  ExplodeModifierData *emd = reinterpret_cast<ExplodeModifierData *>(md);
  emd->facepa = nullptr;
}

ModifierTypeInfo modifierType_Explode = {
    /*idname*/ "Explode",
    /*name*/ N_("Explode"),
    /*struct_name*/ "ExplodeModifierData",
    /*struct_size*/ sizeof(ExplodeModifierData),
    /*srna*/ &BLR_ExplodeModifier,
    /*type*/ ModifierTypeType::Constructive,
    /*flags*/ eModifierTypeFlag_AcceptsMesh,
    /*icon*/ ICON_MOD_EXPLODE,

    /*copy_data*/ BLK_modifier_copydata_generic,

    /*deform_verts*/ nullptr,
    /*deform_matrices*/ nullptr,
    /*deform_verts_EM*/ nullptr,
    /*deform_matrices_EM*/ nullptr,
    /*modify_mesh*/ nullptr,
    /*modify_geometry_set*/ nullptr,

    /*init_data*/ init_data,
    /*required_data_mask*/ nullptr,
    /*free_data*/ nullptr,
    /*is_disabled*/ nullptr,
    /*update_depsgraph*/ nullptr,
    /*depends_on_time*/ nullptr,
    /*depends_on_normals*/ nullptr,
    /*foreach_ID_link*/ nullptr,
    /*foreach_tex_link*/ nullptr,
    /*free_runtime_data*/ nullptr,
    /*panel_register*/ nullptr,
    /*blend_write*/ nullptr,
    /*blend_read*/ blend_read,
    /*foreach_cache*/ nullptr,
    /*foreach_working_space_color*/ nullptr,
};

}  // namespace blinder

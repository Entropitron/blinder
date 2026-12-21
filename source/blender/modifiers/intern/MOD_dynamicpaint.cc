/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup modifiers
 *
 * Dynamic paint simulation is unused. The modifier stays registered so older
 * files still read canvas and brush DNA, then the mesh passes through.
 */

#include "BLDT_translation.hh"

#include "BLD_listbase.hh"
#include "BLD_dynamicpaint_types.h"
#include "BLD_modifier_types.h"
#include "BLD_object_force_types.h"

#include "BLK_dynamicpaint.h"
#include "BLK_modifier.hh"

#include "BLR_prototypes.hh"

#include "MOD_modifiertypes.hh"

#include "UI_resources.hh"

namespace blinder {

static void init_data(ModifierData *md)
{
  DynamicPaintModifierData *pmd = reinterpret_cast<DynamicPaintModifierData *>(md);
  INIT_DEFAULT_STRUCT_AFTER(pmd, modifier);
}

static void copy_data(const ModifierData *md, ModifierData *target, const int flag)
{
  const DynamicPaintModifierData *pmd = reinterpret_cast<const DynamicPaintModifierData *>(md);
  DynamicPaintModifierData *tpmd = reinterpret_cast<DynamicPaintModifierData *>(target);
  dynamicPaint_Modifier_copy(pmd, tpmd, flag);
}

static void free_runtime_data(void *runtime_data_v)
{
  if (runtime_data_v == nullptr) {
    return;
  }
  dynamicPaint_Modifier_free_runtime(static_cast<DynamicPaintRuntime *>(runtime_data_v));
}

static void free_data(ModifierData *md)
{
  DynamicPaintModifierData *pmd = reinterpret_cast<DynamicPaintModifierData *>(md);
  dynamicPaint_Modifier_free(pmd);
}

static void foreach_ID_link(ModifierData *md, Object *ob, IDWalkFunc walk, void *user_data)
{
  DynamicPaintModifierData *pmd = reinterpret_cast<DynamicPaintModifierData *>(md);

  if (pmd->canvas) {
    for (DynamicPaintSurface &surface : pmd->canvas->surfaces) {
      walk(user_data, ob, reinterpret_cast<ID **>(&surface.brush_group), IDWALK_CB_NOP);
      walk(user_data, ob, reinterpret_cast<ID **>(&surface.init_texture), IDWALK_CB_USER);
      if (surface.effector_weights) {
        walk(user_data,
             ob,
             reinterpret_cast<ID **>(&surface.effector_weights->group),
             IDWALK_CB_USER);
      }
    }
  }
}

ModifierTypeInfo modifierType_DynamicPaint = {
    /*idname*/ "Dynamic Paint",
    /*name*/ N_("Dynamic Paint"),
    /*struct_name*/ "DynamicPaintModifierData",
    /*struct_size*/ sizeof(DynamicPaintModifierData),
    /*srna*/ &BLR_DynamicPaintModifier,
    /*type*/ ModifierTypeType::Constructive,
    /*flags*/ eModifierTypeFlag_AcceptsMesh | eModifierTypeFlag_SupportsMapping |
        eModifierTypeFlag_UsesPointCache | eModifierTypeFlag_Single,
    /*icon*/ ICON_MOD_DYNAMICPAINT,

    /*copy_data*/ copy_data,

    /*deform_verts*/ nullptr,
    /*deform_matrices*/ nullptr,
    /*deform_verts_EM*/ nullptr,
    /*deform_matrices_EM*/ nullptr,
    /*modify_mesh*/ nullptr,
    /*modify_geometry_set*/ nullptr,

    /*init_data*/ init_data,
    /*required_data_mask*/ nullptr,
    /*free_data*/ free_data,
    /*is_disabled*/ nullptr,
    /*update_depsgraph*/ nullptr,
    /*depends_on_time*/ nullptr,
    /*depends_on_normals*/ nullptr,
    /*foreach_ID_link*/ foreach_ID_link,
    /*foreach_tex_link*/ nullptr,
    /*free_runtime_data*/ free_runtime_data,
    /*panel_register*/ nullptr,
    /*blend_write*/ nullptr,
    /*blend_read*/ nullptr,
    /*foreach_cache*/ nullptr,
    /*foreach_working_space_color*/ nullptr,
};

}  // namespace blinder

/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup modifiers
 *
 * Particle simulation is unused. The modifier stays registered so older files
 * can drop the stored particle system on load.
 */

#include "BLDT_translation.hh"

#include "BLD_modifier_types.h"
#include "BLD_particle_types.h"

#include "BLK_modifier.hh"

#include "BLR_prototypes.hh"

#include "BLO_read_write.hh"

#include "MOD_modifiertypes.hh"

#include "UI_resources.hh"

namespace blinder {

static void init_data(ModifierData *md)
{
  ParticleSystemModifierData *psmd = reinterpret_cast<ParticleSystemModifierData *>(md);
  INIT_DEFAULT_STRUCT_AFTER(psmd, modifier);
}

static void free_data(ModifierData *md)
{
  ParticleSystemModifierData *psmd = reinterpret_cast<ParticleSystemModifierData *>(md);
  psmd->mesh_final = nullptr;
  psmd->mesh_original = nullptr;
  psmd->psys = nullptr;
}

static void copy_data(const ModifierData *md, ModifierData *target, const int flag)
{
  BLK_modifier_copydata_generic(md, target, flag);
  ParticleSystemModifierData *tpsmd = reinterpret_cast<ParticleSystemModifierData *>(target);
  tpsmd->mesh_final = nullptr;
  tpsmd->mesh_original = nullptr;
  tpsmd->psys = nullptr;
}

static void blend_read(BlendDataReader *reader, ModifierData *md)
{
  ParticleSystemModifierData *psmd = reinterpret_cast<ParticleSystemModifierData *>(md);
  psmd->mesh_final = nullptr;
  psmd->mesh_original = nullptr;
  BLO_read_struct(reader, ParticleSystem, &psmd->psys);
}

ModifierTypeInfo modifierType_ParticleSystem = {
    /*idname*/ "ParticleSystem",
    /*name*/ N_("ParticleSystem"),
    /*struct_name*/ "ParticleSystemModifierData",
    /*struct_size*/ sizeof(ParticleSystemModifierData),
    /*srna*/ &BLR_ParticleSystemModifier,
    /*type*/ ModifierTypeType::OnlyDeform,
    /*flags*/ eModifierTypeFlag_AcceptsMesh | eModifierTypeFlag_SupportsMapping,
    /*icon*/ ICON_MOD_PARTICLES,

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

/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editors
 *
 * Physics editors (particles, dynamic paint, fluid, rigid body) are not part
 * of the headless agent build. These symbols stay so the rest of the editors
 * still link.
 */

#include "DNA_scene_types.h"

#include "ED_particle.hh"
#include "ED_physics.hh"

namespace blender {

bool ED_object_particle_edit_mode_supported(const Object * /*ob*/)
{
  return false;
}

void ED_object_particle_edit_mode_enter_ex(Depsgraph * /*depsgraph*/,
                                           Scene * /*scene*/,
                                           Object * /*ob*/)
{
}

void ED_object_particle_edit_mode_enter(bContext * /*C*/) {}

void ED_object_particle_edit_mode_exit_ex(Scene * /*scene*/, Object * /*ob*/) {}

void ED_object_particle_edit_mode_exit(bContext * /*C*/) {}

bool PE_poll(bContext * /*C*/)
{
  return false;
}

bool PE_hair_poll(bContext * /*C*/)
{
  return false;
}

bool PE_poll_view3d(bContext * /*C*/)
{
  return false;
}

bool ED_rigidbody_object_add(Main * /*bmain*/,
                             Scene * /*scene*/,
                             Object * /*ob*/,
                             eRigidBodyOb_Type /*type*/,
                             ReportList * /*reports*/)
{
  return false;
}

void ED_rigidbody_object_remove(Main * /*bmain*/, Scene * /*scene*/, Object * /*ob*/) {}

bool ED_rigidbody_constraint_add(Main * /*bmain*/,
                                 Scene * /*scene*/,
                                 Object * /*ob*/,
                                 eRigidBodyCon_Type /*type*/,
                                 ReportList * /*reports*/)
{
  return false;
}

void ED_rigidbody_constraint_remove(Main * /*bmain*/, Scene * /*scene*/, Object * /*ob*/) {}

void ED_operatortypes_physics() {}

void ED_keymap_physics(wmKeyConfig * /*keyconf*/) {}

void PE_free_ptcache_edit(PTCacheEdit * /*edit*/) {}

int PE_start_edit(PTCacheEdit * /*edit*/)
{
  return 0;
}

PTCacheEdit *PE_get_current_from_psys(ParticleSystem * /*psys*/)
{
  return nullptr;
}

PTCacheEdit *PE_get_current(Depsgraph * /*depsgraph*/, Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

PTCacheEdit *PE_create_current(Depsgraph * /*depsgraph*/, Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

void PE_current_changed(Depsgraph * /*depsgraph*/, Scene * /*scene*/, Object * /*ob*/) {}

int PE_minmax(Depsgraph * /*depsgraph*/,
              Scene * /*scene*/,
              ViewLayer * /*view_layer*/,
              float3 & /*min*/,
              float3 & /*max*/)
{
  return 0;
}

ParticleEditSettings *PE_settings(Scene *scene)
{
  return scene->toolsettings ? &scene->toolsettings->particle : nullptr;
}

void PE_hide_keys_time(Scene * /*scene*/, PTCacheEdit * /*edit*/, float /*cfra*/) {}

void PE_update_object(Depsgraph * /*depsgraph*/,
                      Scene * /*scene*/,
                      Object * /*ob*/,
                      int /*useflag*/)
{
}

bool PE_mouse_particles(bContext * /*C*/,
                        const int /*mval*/[2],
                        const SelectPick_Params & /*params*/)
{
  return false;
}

bool PE_box_select(bContext * /*C*/, const rcti * /*rect*/, int /*sel_op*/)
{
  return false;
}

bool PE_circle_select(bContext * /*C*/,
                      wmGenericUserData * /*wm_userdata*/,
                      int /*sel_op*/,
                      const int /*mval*/[2],
                      float /*rad*/)
{
  return false;
}

int PE_lasso_select(bContext * /*C*/,
                    const int /*mcoords*/[][2],
                    int /*mcoords_len*/,
                    int /*sel_op*/)
{
  return 0;
}

bool PE_deselect_all_visible_ex(PTCacheEdit * /*edit*/)
{
  return false;
}

bool PE_deselect_all_visible(bContext * /*C*/)
{
  return false;
}

void ED_particle_undosys_type(UndoType * /*ut*/) {}

}  // namespace blender

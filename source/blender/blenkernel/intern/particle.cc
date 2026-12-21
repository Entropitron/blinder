/* SPDX-FileCopyrightText: 2007 by Janne Karhu. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

/* Allow using deprecated functionality for .blend file I/O. */
#include "BLK_report.hh"
#define BLD_DEPRECATED_ALLOW

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <optional>

#include "MEM_guardedalloc.h"

#include "BLD_cloth_types.h"
#include "BLD_collection_types.h"
#include "BLD_curve_types.h"
#include "BLD_dynamicpaint_types.h"
#include "BLD_fluid_types.h"
#include "BLD_key_types.h"
#include "BLD_material_types.h"
#include "BLD_mesh_types.h"
#include "BLD_meshdata_types.h"
#include "BLD_object_force_types.h"
#include "BLD_particle_types.h"
#include "BLD_scene_types.h"
#include "BLD_texture_types.h"

#include "BLD_kdopbvh.hh"
#include "BLD_kdtree.hh"
#include "BLD_linklist.hh"
#include "BLD_listbase.hh"
#include "BLD_math_base_safe.hh"
#include "BLD_math_geom_c.hh"
#include "BLD_math_matrix_c.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_rand_c.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_task_c.hh"
#include "BLD_threads.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLK_anim_path.h"
#include "BLK_boids.h"
#include "BLK_cloth.hh"
#include "BLK_collection.hh"
#include "BLK_colortools.hh"
#include "BLK_customdata.hh"
#include "BLK_deform.hh"
#include "BLK_displist.h"
#include "BLK_effect.h"
#include "BLK_idtype.hh"
#include "BLK_key.hh"
#include "BLK_lattice.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_material.hh"
#include "BLK_mesh.hh"
#include "BLK_mesh_legacy_convert.hh"
#include "BLK_modifier.hh"
#include "BLK_object.hh"
#include "BLK_particle.h"
#include "BLK_pointcache.h"
#include "BLK_scene.hh"
#include "BLK_texture.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "RE_texture.h"

#include "BLO_read_write.hh"

#include "BLD_dynamicpaint_types.h"
#include "BLD_fluid_types.h"
#include "BLD_modifier_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"

#include <cstddef>

namespace blinder {

static void fluid_free_settings(SPHFluidSettings *fluid)
{
  MEM_SAFE_DELETE(fluid);
}

static void particle_settings_init(ID *id)
{
  ParticleSettings *particle_settings = id_cast<ParticleSettings *>(id);
  INIT_DEFAULT_STRUCT_AFTER(particle_settings, id);

  particle_settings->effector_weights = BLK_effector_add_weights(nullptr);
  particle_settings->pd = BLK_partdeflect_new(PFIELD_NULL);
  particle_settings->pd2 = BLK_partdeflect_new(PFIELD_NULL);
}

static void particle_settings_copy_data(Main * /*bmain*/,
                                        std::optional<Library *> /*owner_library*/,
                                        ID *id_dst,
                                        const ID *id_src,
                                        const int /*flag*/)
{
  ParticleSettings *particle_settings_dst = id_cast<ParticleSettings *>(id_dst);
  const ParticleSettings *partticle_settings_src = id_cast<const ParticleSettings *>(id_src);

  particle_settings_dst->pd = BLK_partdeflect_copy(partticle_settings_src->pd);
  particle_settings_dst->pd2 = BLK_partdeflect_copy(partticle_settings_src->pd2);
  particle_settings_dst->effector_weights = static_cast<EffectorWeights *>(
      MEM_dupalloc(partticle_settings_src->effector_weights));
  particle_settings_dst->fluid = static_cast<SPHFluidSettings *>(
      MEM_dupalloc(partticle_settings_src->fluid));

  if (partticle_settings_src->clumpcurve) {
    particle_settings_dst->clumpcurve = BLK_curvemapping_copy(partticle_settings_src->clumpcurve);
  }
  if (partticle_settings_src->roughcurve) {
    particle_settings_dst->roughcurve = BLK_curvemapping_copy(partticle_settings_src->roughcurve);
  }
  if (partticle_settings_src->twistcurve) {
    particle_settings_dst->twistcurve = BLK_curvemapping_copy(partticle_settings_src->twistcurve);
  }

  particle_settings_dst->boids = boid_copy_settings(partticle_settings_src->boids);

  for (int a = 0; a < MAX_MTEX; a++) {
    if (partticle_settings_src->mtex[a]) {
      particle_settings_dst->mtex[a] = static_cast<MTex *>(
          MEM_dupalloc(partticle_settings_src->mtex[a]));
    }
  }

  BLD_duplicatelist(&particle_settings_dst->instance_weights,
                    &partticle_settings_src->instance_weights);
}

static void particle_settings_free_data(ID *id)
{
  ParticleSettings *particle_settings = id_cast<ParticleSettings *>(id);

  for (int a = 0; a < MAX_MTEX; a++) {
    MEM_SAFE_DELETE(particle_settings->mtex[a]);
  }

  if (particle_settings->clumpcurve) {
    BLK_curvemapping_free(particle_settings->clumpcurve);
  }
  if (particle_settings->roughcurve) {
    BLK_curvemapping_free(particle_settings->roughcurve);
  }
  if (particle_settings->twistcurve) {
    BLK_curvemapping_free(particle_settings->twistcurve);
  }

  BLK_partdeflect_free(particle_settings->pd);
  BLK_partdeflect_free(particle_settings->pd2);

  MEM_SAFE_DELETE(particle_settings->effector_weights);

  particle_settings->instance_weights.free_no_destruct();

  boid_free_settings(particle_settings->boids);
  fluid_free_settings(particle_settings->fluid);
}

static void particle_settings_foreach_id(ID *id, LibraryForeachIDData *data)
{
  ParticleSettings *psett = reinterpret_cast<ParticleSettings *>(id);
  const int flag = BLK_lib_query_foreachid_process_flags_get(data);

  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->instance_collection, IDWALK_CB_USER);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->instance_object, IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->bb_ob, IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->collision_group, IDWALK_CB_NOP);

  for (int i = 0; i < MAX_MTEX; i++) {
    if (psett->mtex[i]) {
      BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(data,
                                              BLK_texture_mtex_foreach_id(data, psett->mtex[i]));
    }
  }

  if (psett->effector_weights) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->effector_weights->group, IDWALK_CB_USER);
  }

  if (psett->pd) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->pd->tex, IDWALK_CB_USER);
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->pd->f_source, IDWALK_CB_NOP);
  }
  if (psett->pd2) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->pd2->tex, IDWALK_CB_USER);
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->pd2->f_source, IDWALK_CB_NOP);
  }

  if (psett->boids) {
    for (BoidState &state : psett->boids->states) {
      for (BoidRule &rule : state.rules) {
        if (ELEM(rule.type, eBoidRuleType_Avoid, eBoidRuleType_Goal)) {
          BoidRuleGoalAvoid *gabr = reinterpret_cast<BoidRuleGoalAvoid *>(&rule);
          BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, gabr->ob, IDWALK_CB_NOP);
        }
        else if (rule.type == eBoidRuleType_FollowLeader) {
          BoidRuleFollowLeader *flbr = reinterpret_cast<BoidRuleFollowLeader *>(&rule);
          BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, flbr->ob, IDWALK_CB_NOP);
        }
      }
    }
  }

  for (ParticleDupliWeight &dw : psett->instance_weights) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, dw.ob, IDWALK_CB_NOP);
  }

  if (flag & IDWALK_DO_DEPRECATED_POINTERS) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, psett->force_group, IDWALK_CB_NOP);
  }
}

static void write_boid_state(BlendWriter *writer, BoidState *state)
{
  writer->write_struct(state);

  for (BoidRule &rule : state->rules) {
    switch (rule.type) {
      case eBoidRuleType_Goal:
      case eBoidRuleType_Avoid:
        writer->write_struct_cast<BoidRuleGoalAvoid>(&rule);
        break;
      case eBoidRuleType_AvoidCollision:
        writer->write_struct_cast<BoidRuleAvoidCollision>(&rule);
        break;
      case eBoidRuleType_FollowLeader:
        writer->write_struct_cast<BoidRuleFollowLeader>(&rule);
        break;
      case eBoidRuleType_AverageSpeed:
        writer->write_struct_cast<BoidRuleAverageSpeed>(&rule);
        break;
      case eBoidRuleType_Fight:
        writer->write_struct_cast<BoidRuleFight>(&rule);
        break;
      default:
        writer->write_struct(&rule);
        break;
    }
  }
#if 0
  BoidCondition *cond = state->conditions.first();
  for (; cond; cond = cond->next) {
    writer->write_struct(cond);
  }
#endif
}

static void particle_settings_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  ParticleSettings *part = id_cast<ParticleSettings *>(id);

  /* write LibData */
  writer->write_id_struct(id_address, part);
  BLK_id_blend_write(writer, &part->id);

  writer->write_struct(part->pd);
  writer->write_struct(part->pd2);
  writer->write_struct(part->effector_weights);

  if (part->clumpcurve) {
    BLK_curvemapping_blend_write(writer, part->clumpcurve);
  }
  if (part->roughcurve) {
    BLK_curvemapping_blend_write(writer, part->roughcurve);
  }
  if (part->twistcurve) {
    BLK_curvemapping_blend_write(writer, part->twistcurve);
  }

  for (ParticleDupliWeight &dw : part->instance_weights) {
    /* update indices, but only if dw->ob is set (can be nullptr after loading e.g.) */
    if (dw.ob != nullptr) {
      dw.index = 0;
      if (part->instance_collection) { /* can be nullptr if lining fails or set to None */
        FOREACH_COLLECTION_OBJECT_RECURSIVE_BEGIN (part->instance_collection, object) {
          if (object == dw.ob) {
            break;
          }
          dw.index++;
        }
        FOREACH_COLLECTION_OBJECT_RECURSIVE_END;
      }
    }
    writer->write_struct(&dw);
  }

  if (part->boids && part->phystype == PART_PHYS_BOIDS) {
    writer->write_struct(part->boids);

    for (BoidState &state : part->boids->states) {
      write_boid_state(writer, &state);
    }
  }
  if (part->fluid && part->phystype == PART_PHYS_FLUID) {
    writer->write_struct(part->fluid);
  }

  for (int a = 0; a < MAX_MTEX; a++) {
    if (part->mtex[a]) {
      writer->write_struct(part->mtex[a]);
    }
  }
}

void BLK_particle_partdeflect_blend_read_data(BlendDataReader * /*reader*/, PartDeflect * /*pd*/)
{
}

/** Struct size for the rule type, or zero for unknown types. */
static size_t boid_rule_struct_size(const eBoidRuleType type)
{
  switch (type) {
    case eBoidRuleType_None:
    case eBoidRuleType_Separate:
    case eBoidRuleType_Flock:
      return sizeof(BoidRule);
    case eBoidRuleType_Goal:
    case eBoidRuleType_Avoid:
      return sizeof(BoidRuleGoalAvoid);
    case eBoidRuleType_AvoidCollision:
      return sizeof(BoidRuleAvoidCollision);
    case eBoidRuleType_FollowLeader:
      return sizeof(BoidRuleFollowLeader);
    case eBoidRuleType_AverageSpeed:
      return sizeof(BoidRuleAverageSpeed);
    case eBoidRuleType_Fight:
      return sizeof(BoidRuleFight);
  }
  return 0;
}

static void particle_settings_blend_read_data(BlendDataReader *reader, ID *id)
{
  ParticleSettings *part = id_cast<ParticleSettings *>(id);

  BLO_read_struct(reader, PartDeflect, &part->pd);
  BLO_read_struct(reader, PartDeflect, &part->pd2);
  BLK_particle_partdeflect_blend_read_data(reader, part->pd);
  BLK_particle_partdeflect_blend_read_data(reader, part->pd2);

  BLO_read_struct(reader, CurveMapping, &part->clumpcurve);
  if (part->clumpcurve) {
    BLK_curvemapping_blend_read(reader, part->clumpcurve);
  }
  BLO_read_struct(reader, CurveMapping, &part->roughcurve);
  if (part->roughcurve) {
    BLK_curvemapping_blend_read(reader, part->roughcurve);
  }
  BLO_read_struct(reader, CurveMapping, &part->twistcurve);
  if (part->twistcurve) {
    BLK_curvemapping_blend_read(reader, part->twistcurve);
  }

  BLO_read_struct(reader, EffectorWeights, &part->effector_weights);
  if (!part->effector_weights) {
    part->effector_weights = BLK_effector_add_weights(part->force_group);
  }

  BLO_read_struct_list(reader, ParticleDupliWeight, &part->instance_weights);

  BLO_read_struct(reader, BoidSettings, &part->boids);
  BLO_read_struct(reader, SPHFluidSettings, &part->fluid);

  if (part->boids) {
    BLO_read_struct_list(reader, BoidState, &part->boids->states);

    for (BoidState &state : part->boids->states) {
      BLO_read_struct_list_with_type_size<BoidRule>(
          reader, &state.rules, [](const BoidRule &rule) {
            return std::max(boid_rule_struct_size(rule.type), sizeof(BoidRule));
          });

      /* Disable rules of unknown type, for upward compatibility. */
      for (BoidRule &rule : state.rules) {
        if (boid_rule_struct_size(rule.type) == 0) {
          rule.type = eBoidRuleType_None;
        }
      }
#if 0
      /* Not implemented yet. */
      BLO_read_struct_list(reader, BoidCondition, &state->conditions);
      BLO_read_struct_list(reader, BoidAction, &state->actions);
#endif
    }
  }
  for (int a = 0; a < MAX_MTEX; a++) {
    BLO_read_struct(reader, MTex, &part->mtex[a]);
  }

  /* Protect against integer overflow vulnerability. */
  CLAMP(part->trail_count, 1, 100000);
}

static void particle_settings_blend_read_after_liblink(BlendLibReader * /*reader*/, ID *id)
{
  ParticleSettings *part = reinterpret_cast<ParticleSettings *>(id);

  if (part->instance_weights.first() && !part->instance_collection) {
    part->instance_weights.free_no_destruct();
  }
}

IDTypeInfo IDType_ID_PA = {
    .id_code = ParticleSettings::id_type,
    .id_filter = FILTER_ID_PA,
    .dependencies_id_types = FILTER_ID_OB | FILTER_ID_GR | FILTER_ID_TE,
    .main_listbase_index = INDEX_ID_PA,
    .struct_size = sizeof(ParticleSettings),
    .name = "ParticleSettings",
    .name_plural = N_("particles"),
    .translation_context = BLDT_I18NCONTEXT_ID_PARTICLESETTINGS,
    .flags = 0,
    .asset_type_info = nullptr,

    .init_data = particle_settings_init,
    .copy_data = particle_settings_copy_data,
    .free_data = particle_settings_free_data,
    .make_local = nullptr,
    .foreach_id = particle_settings_foreach_id,
    .foreach_cache = nullptr,
    .foreach_path = nullptr,
    .foreach_working_space_color = nullptr,
    .foreach_asset_weak_reference = nullptr,
    .owner_pointer_get = nullptr,

    .blend_write = particle_settings_blend_write,
    .blend_read_data = particle_settings_blend_read_data,
    .blend_read_after_liblink = particle_settings_blend_read_after_liblink,

    .blend_read_undo_preserve = nullptr,

    .lib_override_apply_post = nullptr,
};



uint PSYS_FRAND_SEED_OFFSET[PSYS_FRAND_COUNT];
uint PSYS_FRAND_SEED_MULTIPLIER[PSYS_FRAND_COUNT];
float PSYS_FRAND_BASE[PSYS_FRAND_COUNT];

void (*BLK_particle_batch_cache_dirty_tag_cb)(ParticleSystem *psys, int mode) = nullptr;
void (*BLK_particle_batch_cache_free_cb)(ParticleSystem *psys) = nullptr;

void BLK_particle_init_rng()
{
  RNG *rng = BLD_rng_new_srandom(5831);
  for (int i = 0; i < PSYS_FRAND_COUNT; i++) {
    PSYS_FRAND_BASE[i] = BLD_rng_get_float(rng);
    PSYS_FRAND_SEED_OFFSET[i] = uint(BLD_rng_get_int(rng));
    PSYS_FRAND_SEED_MULTIPLIER[i] = uint(BLD_rng_get_int(rng));
  }
  BLD_rng_free(rng);
}

static void curve_init(CurveMapping **curve)
{
  if (*curve != nullptr) {
    return;
  }
  CurveMapping *cumap = BLK_curvemapping_add(1, 0.0f, 0.0f, 1.0f, 1.0f);
  cumap->cm[0].curve[0].x = 0.0f;
  cumap->cm[0].curve[0].y = 1.0f;
  cumap->cm[0].curve[1].x = 1.0f;
  cumap->cm[0].curve[1].y = 1.0f;
  BLK_curvemapping_init(cumap);
  *curve = cumap;
}

void BLK_particlesettings_clump_curve_init(ParticleSettings *part)
{
  curve_init(&part->clumpcurve);
}
void BLK_particlesettings_rough_curve_init(ParticleSettings *part)
{
  curve_init(&part->roughcurve);
}
void BLK_particlesettings_twist_curve_init(ParticleSettings *part)
{
  curve_init(&part->twistcurve);
}

ParticleSettings *BLK_particlesettings_add(Main *bmain, const char *name)
{
  return BLK_id_new<ParticleSettings>(bmain, name);
}

void psys_unique_name(Object *object, ParticleSystem *psys, const char *defname)
{
  BLD_uniquename(&object->particlesystem, psys, defname, '.', offsetof(ParticleSystem, name), sizeof(psys->name));
}

ParticleSystemModifierData *psys_get_modifier(Object *ob, ParticleSystem *psys)
{
  if (ob == nullptr || psys == nullptr) {
    return nullptr;
  }
  for (ModifierData &md : ob->modifiers) {
    if (md.type == eModifierType_ParticleSystem) {
      ParticleSystemModifierData *psmd = reinterpret_cast<ParticleSystemModifierData *>(&md);
      if (psmd->psys == psys) {
        return psmd;
      }
    }
  }
  return nullptr;
}

ParticleSystem *psys_get_current(Object *ob)
{
  if (ob == nullptr) {
    return nullptr;
  }
  for (ParticleSystem &psys : ob->particlesystem) {
    if (psys.flag & PSYS_CURRENT) {
      return &psys;
    }
  }
  return ob->particlesystem.first();
}

short psys_get_current_num(Object *ob)
{
  short i = 0;
  for (ParticleSystem &psys : ob->particlesystem) {
    if (psys.flag & PSYS_CURRENT) {
      return i;
    }
    i++;
  }
  return 0;
}

void psys_set_current_num(Object *ob, int index)
{
  int i = 0;
  for (ParticleSystem &psys : ob->particlesystem) {
    if (i == index) {
      psys.flag |= PSYS_CURRENT;
    }
    else {
      psys.flag &= ~PSYS_CURRENT;
    }
    i++;
  }
}

void psys_free_path_cache(ParticleSystem * /*psys*/, PTCacheEdit * /*edit*/) {}

void psys_free_pdd(ParticleSystem *psys)
{
  if (psys == nullptr || psys->pdd == nullptr) {
    return;
  }
  MEM_SAFE_DELETE(psys->pdd->cdata);
  MEM_SAFE_DELETE(psys->pdd->vdata);
  MEM_SAFE_DELETE(psys->pdd->ndata);
  MEM_SAFE_DELETE(psys->pdd->vedata);
}

void free_hair(Object * /*ob*/, ParticleSystem *psys, int /*dynamics*/)
{
  if (psys == nullptr || psys->particles == nullptr) {
    return;
  }
  for (int p = 0; p < psys->totpart; p++) {
    MEM_SAFE_DELETE(psys->particles[p].hair);
    psys->particles[p].totkey = 0;
  }
  psys->flag &= ~PSYS_HAIR_DONE;
}

void psys_free_particles(ParticleSystem *psys)
{
  if (psys == nullptr || psys->particles == nullptr) {
    return;
  }
  free_hair(nullptr, psys, 0);
  if (psys->particles->keys) {
    MEM_delete(psys->particles->keys);
  }
  if (psys->particles->boid) {
    MEM_delete(psys->particles->boid);
  }
  MEM_delete(psys->particles);
  psys->particles = nullptr;
  psys->totpart = 0;
}

void psys_free_children(ParticleSystem *psys)
{
  if (psys == nullptr) {
    return;
  }
  MEM_SAFE_DELETE(psys->child);
  psys->totchild = 0;
}

void psys_free(Object *ob, ParticleSystem *psys)
{
  if (psys == nullptr) {
    return;
  }
  free_hair(ob, psys, 0);
  if (psys->clmd != nullptr) {
    BLK_modifier_free(reinterpret_cast<ModifierData *>(psys->clmd));
    psys->clmd = nullptr;
  }
  psys_free_particles(psys);
  psys_free_children(psys);
  if (ob != nullptr) {
    ob->transflag &= ~OB_DUPLIPARTS;
  }
  psys->part = nullptr;
  if ((psys->flag & PSYS_SHARED_CACHES) == 0) {
    BLK_ptcache_free_list(&psys->ptcaches);
  }
  psys->pointcache = nullptr;
  psys->targets.free_no_destruct();
  MEM_SAFE_DELETE(psys->fluid_springs);
  if (psys->pdd) {
    psys_free_pdd(psys);
    MEM_delete(psys->pdd);
    psys->pdd = nullptr;
  }
  BLK_particle_batch_cache_free(psys);
  MEM_delete(psys);
}

static ModifierData *object_add_or_copy_particle_system(
    Main *bmain, const Scene *scene, Object *ob, const char *name, const ParticleSystem *psys_orig)
{
  if (!ob || ob->type != OB_MESH) {
    return nullptr;
  }
  if (name == nullptr) {
    name = (psys_orig != nullptr) ? psys_orig->name : "ParticleSystem";
  }
  for (ParticleSystem &psys : ob->particlesystem) {
    psys.flag &= ~PSYS_CURRENT;
  }
  ParticleSystem *psys = MEM_new<ParticleSystem>("particle_system");
  psys->pointcache = BLK_ptcache_add(&psys->ptcaches);
  BLD_addtail(&ob->particlesystem, psys);
  psys_unique_name(ob, psys, name);
  if (psys_orig != nullptr) {
    psys->part = psys_orig->part;
    id_us_plus(&psys->part->id);
  }
  else {
    psys->part = BLK_particlesettings_add(bmain, "ParticleSettings");
  }
  ModifierData *md = BLK_modifier_new(eModifierType_ParticleSystem);
  STRNCPY_UTF8(md->name, psys->name);
  BLK_modifier_unique_name(&ob->modifiers, md);
  ParticleSystemModifierData *psmd = reinterpret_cast<ParticleSystemModifierData *>(md);
  psmd->psys = psys;
  BLK_modifiers_add_at_end_if_possible(ob, md);
  BLK_object_modifier_set_active(ob, md);
  BLK_modifiers_persistent_uid_init(*ob, *md);
  psys->totpart = 0;
  psys->flag = PSYS_CURRENT;
  if (scene != nullptr) {
    psys->cfra = BLK_scene_frame_to_ctime(scene, scene->r.cfra + 1);
  }
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
  return md;
}

ModifierData *object_add_particle_system(Main *bmain, const Scene *scene, Object *ob, const char *name)
{
  return object_add_or_copy_particle_system(bmain, scene, ob, name, nullptr);
}

ModifierData *object_copy_particle_system(Main *bmain,
                                          const Scene *scene,
                                          Object *ob,
                                          const ParticleSystem *psys_orig)
{
  return object_add_or_copy_particle_system(bmain, scene, ob, nullptr, psys_orig);
}

void object_remove_particle_system(Main *bmain, Scene * /*scene*/, Object *ob, ParticleSystem *psys)
{
  if (!ob || !psys) {
    return;
  }
  if (ModifierData *md = BLK_modifiers_findby_type(ob, eModifierType_Fluid)) {
    FluidModifierData *fmd = reinterpret_cast<FluidModifierData *>(md);
    if ((fmd->type == MOD_FLUID_TYPE_FLOW) && fmd->flow && fmd->flow->psys == psys) {
      fmd->flow->psys = nullptr;
    }
  }
  if (ModifierData *md = BLK_modifiers_findby_type(ob, eModifierType_DynamicPaint)) {
    DynamicPaintModifierData *pmd = reinterpret_cast<DynamicPaintModifierData *>(md);
    if (pmd->brush && pmd->brush->psys == psys) {
      pmd->brush->psys = nullptr;
    }
  }
  ParticleSystemModifierData *psmd = psys_get_modifier(ob, psys);
  if (psmd) {
    BLK_modifier_remove_from_list(ob, reinterpret_cast<ModifierData *>(psmd));
    BLK_modifier_free(reinterpret_cast<ModifierData *>(psmd));
  }
  BLD_remlink(&ob->particlesystem, psys);
  if (psys->part) {
    id_us_min(&psys->part->id);
  }
  psys_free(ob, psys);
  if (ob->particlesystem.first()) {
    ob->particlesystem.first()->flag |= PSYS_CURRENT;
  }
  else {
    ob->mode &= ~OB_MODE_PARTICLE_EDIT;
  }
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY | ID_RECALC_SYNC_TO_EVAL);
}

void BLK_particlesystem_id_loop(ParticleSystem *psys, ParticleSystemIDFunc func, void *userdata)
{
  if (psys == nullptr || func == nullptr) {
    return;
  }
  func(psys, reinterpret_cast<ID **>(&psys->part), userdata, IDWALK_CB_USER | IDWALK_CB_NEVER_NULL);
  func(psys, reinterpret_cast<ID **>(&psys->target_ob), userdata, IDWALK_CB_NOP);
  func(psys, reinterpret_cast<ID **>(&psys->parent), userdata, IDWALK_CB_NOP);
  for (ParticleTarget &pt : psys->targets) {
    func(psys, reinterpret_cast<ID **>(&pt.ob), userdata, IDWALK_CB_NOP);
  }
}

void BLK_particle_batch_cache_dirty_tag(ParticleSystem *psys, int mode)
{
  if (psys && psys->batch_cache && BLK_particle_batch_cache_dirty_tag_cb) {
    BLK_particle_batch_cache_dirty_tag_cb(psys, mode);
  }
}
void BLK_particle_batch_cache_free(ParticleSystem *psys)
{
  if (psys && psys->batch_cache && BLK_particle_batch_cache_free_cb) {
    BLK_particle_batch_cache_free_cb(psys);
  }
}

void BLK_particle_system_blend_write(BlendWriter * /*writer*/, ListBaseT<ParticleSystem> * /*particles*/)
{
}

void BLK_particle_system_blend_read_data(BlendDataReader * /*reader*/,
                                         ListBaseT<ParticleSystem> *particles)
{
  if (particles == nullptr) {
    return;
  }
  for (ParticleSystem &psys : *particles) {
    psys.particles = nullptr;
    psys.totpart = 0;
    psys.child = nullptr;
    psys.totchild = 0;
    psys.fluid_springs = nullptr;
    psys.tot_fluidsprings = 0;
    psys.targets.clear_no_delete();
    psys.clmd = nullptr;
    psys.pointcache = nullptr;
    psys.ptcaches.clear_no_delete();
    psys.edit = nullptr;
    psys.free_edit = nullptr;
    psys.pathcache = nullptr;
    psys.childcache = nullptr;
    psys.pathcachebufs.clear_no_delete();
    psys.childcachebufs.clear_no_delete();
    psys.pdd = nullptr;
    psys.effectors = nullptr;
    psys.tree = nullptr;
    psys.bvhtree = nullptr;
    psys.orig_psys = nullptr;
    psys.batch_cache = nullptr;
    psys.hair_in_mesh = nullptr;
    psys.hair_out_mesh = nullptr;
  }
}

void BLK_particle_system_blend_read_after_liblink(BlendLibReader * /*reader*/,
                                                  Object *ob,
                                                  ID * /*id*/,
                                                  ListBaseT<ParticleSystem> *particles)
{
  if (particles == nullptr) {
    return;
  }
  while (ParticleSystem *psys = static_cast<ParticleSystem *>(BLD_pophead(particles))) {
    if (ob != nullptr) {
      ParticleSystemModifierData *psmd = psys_get_modifier(ob, psys);
      if (psmd != nullptr) {
        BLK_modifier_remove_from_list(ob, reinterpret_cast<ModifierData *>(psmd));
        BLK_modifier_free(reinterpret_cast<ModifierData *>(psmd));
      }
    }
    if (psys->part != nullptr) {
      id_us_min(&psys->part->id);
      psys->part = nullptr;
    }
    MEM_delete(psys);
  }
}


/* Simulation is unused in the headless pipeline. */

int count_particles(struct ParticleSystem * /*psys*/)
{ return 0; }

int count_particles_mod(struct ParticleSystem * /*psys*/, int /*totgr*/, int /*cur*/)
{ return 0; }

int psys_get_child_number(struct Scene * /*scene*/, struct ParticleSystem * /*psys*/, bool /*use_render_params*/)
{ return 0; }

int psys_get_tot_child(struct Scene * /*scene*/, struct ParticleSystem * /*psys*/, bool /*use_render_params*/)
{ return 0; }

void psys_sim_data_init(struct ParticleSimulationData * /*sim*/)
{}

void psys_sim_data_free(struct ParticleSimulationData * /*sim*/)
{}

struct ParticleSystem *psys_orig_get(struct ParticleSystem * /*psys*/)
{ return nullptr; }

struct ParticleSystem *psys_eval_get(struct Depsgraph * /*depsgraph*/, struct Object * /*object*/, struct ParticleSystem * /*psys*/)
{ return nullptr; }

bool psys_in_edit_mode(struct Depsgraph * /*depsgraph*/, const struct ParticleSystem * /*psys*/)
{ return false; }

bool psys_check_enabled(struct Object * /*ob*/, struct ParticleSystem * /*psys*/, bool /*use_render_params*/)
{ return false; }

bool psys_check_edited(struct ParticleSystem * /*psys*/)
{ return false; }

void psys_find_group_weights(struct ParticleSettings * /*part*/)
{}

void psys_check_group_weights(struct ParticleSettings * /*part*/)
{}

int psys_uses_gravity(struct ParticleSimulationData * /*sim*/)
{ return 0; }

void BLK_particlesettings_fluid_default_settings(struct ParticleSettings * /*part*/)
{}

void psys_copy_particles(struct ParticleSystem * /*psys_dst*/, struct ParticleSystem * /*psys_src*/)
{}

bool psys_render_simplify_params(struct ParticleSystem * /*psys*/, struct ChildParticle * /*cpa*/, float * /*params*/)
{ return false; }

void psys_interpolate_uvs(const struct MTFace * /*tface*/, int /*quad*/, const float /*w*/[4], float /*r_uv*/[2])
{}

void psys_interpolate_mcol(const struct MCol * /*mcol*/, int /*quad*/, const float /*w*/[4], struct MCol * /*mc*/)
{}

void copy_particle_key(struct ParticleKey * /*to*/, struct ParticleKey * /*from*/, int /*time*/)
{}

void psys_emitter_customdata_mask(struct ParticleSystem * /*psys*/, struct CustomData_MeshMasks * /*r_cddata_masks*/)
{}

void psys_particle_on_emitter(struct ParticleSystemModifierData * /*psmd*/, int /*from*/, int /*index*/, int /*index_dmcache*/, float /*fuv*/[4], float /*foffset*/, float /*vec*/[3], float /*nor*/[3], float /*utan*/[3], float /*vtan*/[3], float /*orco*/[3])
{}

void psys_reset(struct ParticleSystem * /*psys*/, int /*mode*/)
{}

void psys_find_parents(struct ParticleSimulationData * /*sim*/, bool /*use_render_params*/)
{}

void psys_cache_paths(struct ParticleSimulationData * /*sim*/, float /*cfra*/, bool /*use_render_params*/)
{}

void psys_cache_edit_paths(struct Depsgraph * /*depsgraph*/, struct Scene * /*scene*/, struct Object * /*ob*/, struct PTCacheEdit * /*edit*/, float /*cfra*/, bool /*use_render_params*/)
{}

void psys_cache_child_paths(struct ParticleSimulationData * /*sim*/, float /*cfra*/, bool /*editupdate*/, bool /*use_render_params*/)
{}

bool do_guides(struct Depsgraph * /*depsgraph*/, struct ParticleSettings * /*part*/, ListBaseT<EffectorCache> * /*effectors*/, ParticleKey * /*state*/, int /*index*/, float /*time*/)
{ return false; }

void precalc_guides(struct ParticleSimulationData * /*sim*/, ListBaseT<EffectorCache> * /*effectors*/)
{}

float psys_get_timestep(struct ParticleSimulationData * /*sim*/)
{ return 0.0f; }

float psys_get_child_time(struct ParticleSystem * /*psys*/, struct ChildParticle * /*cpa*/, float /*cfra*/, float * /*birthtime*/, float * /*dietime*/)
{ return 0.0f; }

float psys_get_child_size(struct ParticleSystem * /*psys*/, struct ChildParticle * /*cpa*/, float /*cfra*/, float * /*pa_time*/)
{ return 0.0f; }

void psys_get_particle_on_path(struct ParticleSimulationData * /*sim*/, int /*pa_num*/, struct ParticleKey * /*state*/, bool /*vel*/)
{}

bool psys_get_particle_state(struct ParticleSimulationData * /*sim*/, int /*p*/, struct ParticleKey * /*state*/, bool /*always*/)
{ return false; }

void psys_apply_child_modifiers(struct ParticleThreadContext * /*ctx*/, ListBaseT<ModifierData> * /*modifiers*/, struct ChildParticle * /*cpa*/, struct ParticleTexture * /*ptex*/, const float /*orco*/[3], float hairmat[4][4], struct ParticleCacheKey * /*keys*/, struct ParticleCacheKey * /*parent_keys*/, const float /*parent_orco*/[3])
{}

void psys_sph_finalize(struct SPHData * /*sphdata*/)
{}

void psys_sph_density(struct BVHTree * /*tree*/, struct SPHData * /*data*/, float /*co*/[3], float /*vars*/[2])
{}

void psys_get_dupli_texture(struct ParticleSystem * /*psys*/, struct ParticleSettings * /*part*/, struct ParticleSystemModifierData * /*psmd*/, struct ParticleData * /*pa*/, struct ChildParticle * /*cpa*/, float /*uv*/[2], float /*orco*/[3])
{}

void psys_get_dupli_path_transform(struct ParticleSimulationData * /*sim*/, struct ParticleData * /*pa*/, struct ChildParticle * /*cpa*/, struct ParticleCacheKey * /*cache*/, float mat[4][4], float * /*scale*/)
{}

void psys_thread_context_init(struct ParticleThreadContext * /*ctx*/, struct ParticleSimulationData * /*sim*/)
{}

void psys_thread_context_free(struct ParticleThreadContext * /*ctx*/)
{}

Vector<ParticleTask> psys_tasks_create(struct ParticleThreadContext * /*ctx*/, int /*startpart*/, int /*endpart*/)
{ return {}; }

void psys_tasks_free(Vector<ParticleTask> & /*tasks*/)
{}

void psys_apply_hair_lattice(struct Depsgraph * /*depsgraph*/, struct Scene * /*scene*/, struct Object * /*ob*/, struct ParticleSystem * /*psys*/)
{}

struct ParticleSystem *psys_get_target_system(struct Object * /*ob*/, struct ParticleTarget * /*pt*/)
{ return nullptr; }

void psys_count_keyed_targets(struct ParticleSimulationData * /*sim*/)
{}

void psys_update_particle_tree(struct ParticleSystem * /*psys*/, float /*cfra*/)
{}

void psys_changed_type(struct Object * /*ob*/, struct ParticleSystem * /*psys*/)
{}

void psys_make_temp_pointcache(struct Object * /*ob*/, struct ParticleSystem * /*psys*/)
{}

void psys_get_pointcache_start_end(struct Scene * /*scene*/, ParticleSystem * /*psys*/, int * /*sfra*/, int * /*efra*/)
{}

void psys_check_boid_data(struct ParticleSystem * /*psys*/)
{}

void psys_get_birth_coords(struct ParticleSimulationData * /*sim*/, struct ParticleData * /*pa*/, struct ParticleKey * /*state*/, float /*dtime*/, float /*cfra*/)
{}

void particle_system_update(struct Depsgraph * /*depsgraph*/, struct Scene * /*scene*/, struct Object * /*ob*/, struct ParticleSystem * /*psys*/, bool /*use_render_params*/)
{}

void BLK_particlesystem_reset_all(struct Object * /*object*/)
{}

void psys_disable_all(struct Object * /*ob*/)
{}

void psys_enable_all(struct Object * /*ob*/)
{}

void free_keyed_keys(struct ParticleSystem * /*psys*/)
{}

void psys_interpolate_particle(short /*type*/, struct ParticleKey /*keys*/[4], float /*dt*/, struct ParticleKey * /*result*/, bool /*velocity*/)
{}

void psys_vec_rot_to_face(struct Mesh * /*mesh*/, struct ParticleData * /*pa*/, float /*vec*/[3])
{}

void psys_mat_hair_to_object(struct Object * /*ob*/, struct Mesh * /*mesh*/, short /*from*/, struct ParticleData * /*pa*/, float hairmat[4][4])
{}

void psys_mat_hair_to_global(struct Object * /*ob*/, struct Mesh * /*mesh*/, short /*from*/, struct ParticleData * /*pa*/, float hairmat[4][4])
{}

void psys_mat_hair_to_orco(struct Object * /*ob*/, struct Mesh * /*mesh*/, short /*from*/, struct ParticleData * /*pa*/, float hairmat[4][4])
{}

float psys_get_dietime_from_cache(struct PointCache * /*cache*/, int /*index*/)
{ return 0.0f; }

float *psys_cache_vgroup(struct Mesh * /*mesh*/, struct ParticleSystem * /*psys*/, int /*vgroup*/)
{ return nullptr; }

void psys_get_texture(struct ParticleSimulationData * /*sim*/, struct ParticleData * /*pa*/, struct ParticleTexture * /*ptex*/, int /*event*/, float /*cfra*/)
{}

void psys_interpolate_face(struct Mesh * /*mesh*/, const float (*vert_positions)[3], const float (*vert_normals)[3], const struct MFace * /*mface*/, struct MTFace * /*tface*/, const float (*orcodata)[3], float /*w*/[4], float /*vec*/[3], float /*nor*/[3], float /*utan*/[3], float /*vtan*/[3], float /*orco*/[3])
{}

float psys_particle_value_from_verts(struct Mesh * /*mesh*/, short /*from*/, struct ParticleData * /*pa*/, float * /*values*/)
{ return 0.0f; }

void psys_get_from_key(struct ParticleKey * /*key*/, float /*loc*/[3], float /*vel*/[3], float /*rot*/[4], float * /*time*/)
{}

void BLK_psys_collision_neartest_cb(void * /*userdata*/, int /*index*/, const struct BVHTreeRay * /*ray*/, struct BVHTreeRayHit * /*hit*/)
{}

void psys_particle_on_dm(struct Mesh * /*mesh_final*/, int /*from*/, int /*index*/, int /*index_dmcache*/, const float /*fw*/[4], float /*foffset*/, float /*vec*/[3], float /*nor*/[3], float /*utan*/[3], float /*vtan*/[3], float /*orco*/[3])
{}

void distribute_particles(struct ParticleSimulationData * /*sim*/, int /*from*/)
{}

void init_particle(struct ParticleSimulationData * /*sim*/, struct ParticleData * /*pa*/)
{}

void psys_calc_dmcache(struct Object * /*ob*/, struct Mesh * /*mesh_final*/, struct Mesh * /*mesh_original*/, struct ParticleSystem * /*psys*/)
{}

int psys_particle_dm_face_lookup(struct Mesh * /*mesh_final*/, struct Mesh * /*mesh_original*/, int /*findex_orig*/, const float /*fw*/[4], struct LinkNode ** /*poly_nodes*/)
{ return 0; }

void reset_particle(struct ParticleSimulationData * /*sim*/, struct ParticleData * /*pa*/, float /*dtime*/, float /*cfra*/)
{}

float psys_get_current_display_percentage(struct ParticleSystem * /*psys*/, bool /*use_render_params*/)
{ return 0.0f; }

void BLK_particle_co_hair(const ParticleSystem * /*particlesystem*/, const Object * /*object*/, int /*particle_no*/, int /*step*/, float /*n_co*/[3])
{}

void BLK_particle_uv_on_emitter(ParticleSystem * /*particlesystem*/, ReportList * /*reports*/, ParticleSystemModifierData * /*modifier*/, ParticleData * /*particle*/, int /*particle_no*/, int /*uv_no*/, float /*r_uv*/[2])
{}

void BLK_particle_mcol_on_emitter(ParticleSystem * /*particlesystem*/, ReportList * /*reports*/, ParticleSystemModifierData * /*modifier*/, ParticleData * /*particle*/, int /*particle_no*/, int /*vcol_no*/, float /*r_mcol*/[3])
{}

void BLK_particle_settings_eval_reset(struct Depsgraph * /*depsgraph*/, struct ParticleSettings * /*particle_settings*/)
{}

void BLK_particle_system_eval_init(struct Depsgraph * /*depsgraph*/, struct Object * /*object*/)
{}

}  // namespace blinder

/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Soft-body simulation is unused. SoftBody DNA, point caches, and baked keys
 * still load and free so older files stay readable. Evaluation leaves the mesh unchanged.
 */

#include "MEM_guardedalloc.h"

#include "BLD_ID.h"
#include "BLD_object_force_types.h"
#include "BLD_object_types.h"

#include "BLK_effect.h"
#include "BLK_lib_id.hh"
#include "BLK_pointcache.h"
#include "BLK_softbody.h"

namespace blinder {

static void free_softbody_baked(SoftBody *sb)
{
  if (sb->keys) {
    for (int k = 0; k < sb->totkey; k++) {
      MEM_SAFE_DELETE(sb->keys[k]);
    }
    MEM_SAFE_DELETE(sb->keys);
  }
  sb->totkey = 0;
}

static void free_softbody_intern(SoftBody *sb)
{
  if (sb == nullptr) {
    return;
  }
  if (sb->bpoint) {
    for (int a = 0; a < sb->totpoint; a++) {
      MEM_SAFE_DELETE(sb->bpoint[a].springs);
    }
    MEM_delete(sb->bpoint);
  }
  if (sb->bspring) {
    MEM_delete_void(static_cast<void *>(sb->bspring));
  }
  sb->totpoint = sb->totspring = 0;
  sb->bpoint = nullptr;
  sb->bspring = nullptr;
  if (sb->scratch) {
    MEM_delete_void(static_cast<void *>(sb->scratch));
  }
  sb->scratch = nullptr;
  free_softbody_baked(sb);
}

SoftBody *sbNew()
{
  SoftBody *sb = MEM_new<SoftBody>("softbody");

  sb->mediafrict = 0.5f;
  sb->nodemass = 1.0f;
  sb->grav = 9.8f;
  sb->physics_speed = 1.0f;
  sb->rklimit = 0.1f;

  sb->goalspring = 0.5f;
  sb->goalfrict = 0.0f;
  sb->mingoal = 0.0f;
  sb->maxgoal = 1.0f;
  sb->defgoal = 0.7f;

  sb->inspring = 0.5f;
  sb->infrict = 0.5f;
  sb->inpush = 0.5f;

  sb->colball = 0.49f;
  sb->balldamp = 0.50f;
  sb->ballstiff = 1.0f;
  sb->sbc_mode = SBC_MODE_AVG;

  sb->minloops = 10;
  sb->maxloops = 300;

  sb->choke = 3;
  sb->fuzzyness = 1;
  sb->shearstiff = 1.0f;
  sb->solverflags |= SBSO_OLDERR;

  sb->shared = MEM_new<SoftBody_Shared>("SoftBody_Shared");
  sb->shared->pointcache = BLK_ptcache_add(&sb->shared->ptcaches);

  if (!sb->effector_weights) {
    sb->effector_weights = BLK_effector_add_weights(nullptr);
  }

  return sb;
}

void sbFree(Object *ob)
{
  SoftBody *sb = ob->soft;
  if (sb == nullptr) {
    return;
  }

  const bool is_orig = (ob->id.tag & ID_TAG_COPIED_ON_EVAL) == 0;

  free_softbody_intern(sb);

  if (is_orig && sb->shared) {
    BLK_ptcache_free_list(&sb->shared->ptcaches);
    sb->shared->pointcache = nullptr;
    MEM_delete(sb->shared);
  }
  if (sb->effector_weights) {
    MEM_delete(sb->effector_weights);
  }
  MEM_delete(sb);

  ob->soft = nullptr;
}

SoftBody *sbCopy(SoftBody *sb, int flag)
{
  SoftBody *sbn = MEM_dupalloc(sb);
  const bool is_orig = (flag & LIB_ID_COPY_SET_COPIED_ON_WRITE) == 0;

  sbn->totspring = sbn->totpoint = 0;
  sbn->bpoint = nullptr;
  sbn->bspring = nullptr;
  sbn->keys = nullptr;
  sbn->totkey = sbn->totpointkey = 0;
  sbn->scratch = nullptr;

  if (is_orig) {
    if (sb->shared) {
      sbn->shared = MEM_dupalloc(sb->shared);
      sbn->shared->pointcache = BLK_ptcache_copy_list(
          &sbn->shared->ptcaches, &sb->shared->ptcaches, flag);
    }
    else {
      sbn->shared = MEM_new<SoftBody_Shared>("SoftBody_Shared");
      sbn->shared->pointcache = BLK_ptcache_add(&sbn->shared->ptcaches);
    }
  }

  if (sb->effector_weights) {
    sbn->effector_weights = MEM_dupalloc(sb->effector_weights);
  }

  return sbn;
}

void sbFreeSimulation(SoftBody *sb)
{
  free_softbody_intern(sb);
}

void sbObjectToSoftbody(Object *ob)
{
  if (ob && ob->soft) {
    free_softbody_intern(ob->soft);
  }
}

void sbSetInterruptCallBack(int (* /*f*/)()) {}

void SB_estimate_transform(Object * /*ob*/, float /*lloc*/[3], float /*lrot*/[3][3], float /*lscale*/[3][3])
{
}

void sbObjectStep(Depsgraph * /*depsgraph*/,
                  Scene * /*scene*/,
                  Object * /*ob*/,
                  float /*cfra*/,
                  float (* /*vertexCos*/)[3],
                  int /*numVerts*/)
{
}

}  // namespace blinder

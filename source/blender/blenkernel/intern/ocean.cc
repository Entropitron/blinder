/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Based on original code by Drew Whitehouse / Houdini Ocean Toolkit
 * OpenMP hints by Christian Schnellhammer
 */

#include <algorithm>
#include <cmath>
#include <cstdlib>

#include <cstring>

#include "MEM_guardedalloc.h"

#include "BLD_modifier_types.h"
#include "BLD_scene_types.h"

#include "BLD_math_vector_c.hh"
#include "BLD_path_utils.hh"
#include "BLD_rand_c.hh"
#include "BLD_task_c.hh"
#include "BLD_utildefines.hh"

#include "BLK_image.hh"
#include "BLK_image_format.hh"
#include "BLK_ocean.h"

namespace blinder {

struct Ocean {
  int _unused;
};


float BLK_ocean_jminus_to_foam(float /*jminus*/, float /*coverage*/)
{
  return 0.0f;
}

void BLK_ocean_eval_uv(Ocean * /*oc*/, OceanResult * /*ocr*/, float /*u*/, float /*v*/) {}

/* use catmullrom interpolation rather than linear */
void BLK_ocean_eval_uv_catrom(Ocean * /*oc*/, OceanResult * /*ocr*/, float /*u*/, float /*v*/) {}

void BLK_ocean_eval_xz(Ocean * /*oc*/, OceanResult * /*ocr*/, float /*x*/, float /*z*/) {}

void BLK_ocean_eval_xz_catrom(Ocean * /*oc*/, OceanResult * /*ocr*/, float /*x*/, float /*z*/) {}

void BLK_ocean_eval_ij(Ocean * /*oc*/, OceanResult * /*ocr*/, int /*i*/, int /*j*/) {}

void BLK_ocean_simulate(Ocean * /*o*/, float /*t*/, float /*scale*/, float /*chop_amount*/) {}

Ocean *BLK_ocean_add()
{
  Ocean *oc = MEM_new_zeroed<Ocean>("ocean sim data");

  return oc;
}

bool BLK_ocean_init(Ocean * /*o*/,
                    int /*M*/,
                    int /*N*/,
                    float /*Lx*/,
                    float /*Lz*/,
                    float /*V*/,
                    float /*l*/,
                    float /*A*/,
                    float /*w*/,
                    float /*damp*/,
                    float /*alignment*/,
                    float /*depth*/,
                    float /*time*/,
                    int /*spectrum*/,
                    float /*fetch_jonswap*/,
                    float /*sharpen_peak_jonswap*/,
                    short /*do_height_field*/,
                    short /*do_chop*/,
                    short /*do_spray*/,
                    short /*do_normals*/,
                    short /*do_jacobian*/,
                    int /*seed*/)
{
  return false;
}

void BLK_ocean_free_data(Ocean * /*oc*/) {}

void BLK_ocean_free(Ocean *oc)
{
  if (!oc) {
    return;
  }
  MEM_delete(oc);
}

/* ********* Baking/Caching ********* */

void BLK_ocean_free_cache(OceanCache *och)
{
  if (!och) {
    return;
  }

  MEM_delete(och);
}

void BLK_ocean_cache_eval_uv(
    OceanCache * /*och*/, OceanResult * /*ocr*/, int /*f*/, float /*u*/, float /*v*/)
{
}

void BLK_ocean_cache_eval_ij(
    OceanCache * /*och*/, OceanResult * /*ocr*/, int /*f*/, int /*i*/, int /*j*/)
{
}

OceanCache *BLK_ocean_init_cache(const char * /*bakepath*/,
                                 const char * /*relbase*/,
                                 int /*start*/,
                                 int /*end*/,
                                 float /*wave_scale*/,
                                 float /*chop_amount*/,
                                 float /*foam_coverage*/,
                                 float /*foam_fade*/,
                                 int /*resolution*/)
{
  OceanCache *och = MEM_new_zeroed<OceanCache>("ocean cache data");

  return och;
}

void BLK_ocean_simulate_cache(OceanCache * /*och*/, int /*frame*/) {}

void BLK_ocean_bake(Ocean * /*o*/,
                    OceanCache * /*och*/,
                    void (*update_cb)(void *, float progress, int *cancel),
                    void * /*update_cb_data*/)
{
  /* unused */
  (void)update_cb;
}

bool BLK_ocean_init_from_modifier(Ocean * /*ocean*/,
                                  OceanModifierData const * /*omd*/,
                                  int /*resolution*/)
{
  return true;
}


void BLK_ocean_free_modifier_cache(OceanModifierData *omd)
{
  BLK_ocean_free_cache(omd->oceancache);
  omd->oceancache = nullptr;
  omd->cached = false;
}

}  // namespace blinder

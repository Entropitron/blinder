/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw
 *
 * Particle viewport caches are unused in the headless pipeline.
 */

#include "BLD_offset_indices.hh"
#include "BLD_span.hh"
#include "BLD_string_ref.hh"
#include "BLD_vector.hh"

#include "BLD_mesh_types.h"
#include "BLD_particle_types.h"

#include "GPU_batch.hh"
#include "GPU_vertex_buffer.hh"

#include "draw_cache_impl.hh"
#include "draw_curves_private.hh"
#include "draw_hair_private.hh"

namespace blinder::draw {

void DRW_particle_batch_cache_dirty_tag(ParticleSystem * /*psys*/, int /*mode*/) {}

void DRW_particle_batch_cache_free(ParticleSystem *psys)
{
  if (psys != nullptr) {
    psys->batch_cache = nullptr;
  }
}

void ParticleSpans::foreach_strand(FunctionRef<void(Span<ParticleCacheKey>)> /*callback*/) {}

ParticleSpans ParticleDrawSource::particles_get()
{
  return {};
}

OffsetIndices<int> ParticleDrawSource::points_by_curve()
{
  points_by_curve_storage_.clear();
  points_by_curve_storage_.append(0);
  return OffsetIndices<int>(points_by_curve_storage_.as_span());
}

OffsetIndices<int> ParticleDrawSource::evaluated_points_by_curve()
{
  evaluated_points_by_curve_storage_.clear();
  evaluated_points_by_curve_storage_.append(0);
  return OffsetIndices<int>(evaluated_points_by_curve_storage_.as_span());
}

void drw_particle_update_ptcache(Object * /*object_eval*/, ParticleSystem * /*psys*/) {}

ParticleDrawSource drw_particle_get_hair_source(Object *object,
                                                ParticleSystem *psys,
                                                ModifierData *md,
                                                PTCacheEdit *edit,
                                                const int additional_subdivision)
{
  static Vector<int> points;
  static Vector<int> evaluated;
  ParticleDrawSource src(points, evaluated, additional_subdivision);
  src.object = object;
  src.psys = psys;
  src.md = md;
  src.edit = edit;
  return src;
}

gpu::Batch *DRW_particles_batch_cache_get_hair(Object * /*object*/,
                                               ParticleSystem * /*psys*/,
                                               ModifierData * /*md*/)
{
  return nullptr;
}

gpu::Batch *DRW_particles_batch_cache_get_dots(Object * /*object*/, ParticleSystem * /*psys*/)
{
  return nullptr;
}

gpu::Batch *DRW_particles_batch_cache_get_edit_strands(Object * /*object*/,
                                                       ParticleSystem * /*psys*/,
                                                       PTCacheEdit * /*edit*/,
                                                       bool /*use_weight*/)
{
  return nullptr;
}

gpu::Batch *DRW_particles_batch_cache_get_edit_inner_points(Object * /*object*/,
                                                            ParticleSystem * /*psys*/,
                                                            PTCacheEdit * /*edit*/)
{
  return nullptr;
}

gpu::Batch *DRW_particles_batch_cache_get_edit_tip_points(Object * /*object*/,
                                                          ParticleSystem * /*psys*/,
                                                          PTCacheEdit * /*edit*/)
{
  return nullptr;
}

void CurvesEvalCache::ensure_attribute(CurvesModule & /*module*/,
                                       ParticleDrawSource & /*src*/,
                                       const Mesh & /*mesh*/,
                                       const StringRef /*name*/,
                                       const int /*index*/)
{
}

void CurvesEvalCache::ensure_attributes(CurvesModule & /*module*/,
                                        ParticleDrawSource & /*src*/,
                                        const GPUMaterial * /*gpu_material*/)
{
}

void CurvesEvalCache::ensure_common(ParticleDrawSource & /*src*/) {}

void CurvesEvalCache::ensure_positions(CurvesModule & /*module*/, ParticleDrawSource & /*src*/) {}

gpu::VertBufPtr &CurvesEvalCache::indirection_buf_get(CurvesModule & /*module*/,
                                                      ParticleDrawSource & /*src*/,
                                                      int /*face_per_segment*/)
{
  static gpu::VertBufPtr buf;
  return buf;
}

CurvesEvalCache &hair_particle_get_eval_cache(ParticleDrawSource & /*src*/)
{
  static CurvesEvalCache cache;
  return cache;
}

}  // namespace blinder::draw

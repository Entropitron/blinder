/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw
 *
 * Grease pencil viewport caches are unused in the headless pipeline.
 */

#include "draw_cache.hh"
#include "draw_cache_impl.hh"

namespace blinder::draw {

void DRW_grease_pencil_batch_cache_dirty_tag(GreasePencil * /*grease_pencil*/, int /*mode*/) {}

void DRW_grease_pencil_batch_cache_validate(GreasePencil * /*grease_pencil*/) {}

void DRW_grease_pencil_batch_cache_free(GreasePencil * /*grease_pencil*/) {}


gpu::Batch *DRW_cache_grease_pencil_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_edit_points_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_edit_lines_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_edit_handles_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::VertBuf *DRW_cache_grease_pencil_position_buffer_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::VertBuf *DRW_cache_grease_pencil_color_buffer_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_weight_points_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_weight_lines_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

gpu::Batch *DRW_cache_grease_pencil_face_wireframe_get(const Scene * /*scene*/, Object * /*ob*/)
{
  return nullptr;
}

}  // namespace blinder::draw

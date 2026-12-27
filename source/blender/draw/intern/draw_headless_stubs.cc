/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup draw
 *
 * Headless no-op stubs for viewport draw loops, selection buffers, PBVH draw caches,
 * and BKE batch-cache callbacks. Real GPU context lifecycle (DRW_gpu_context_* and
 * DRW_render_context_*) lives in draw_gpu_context.cc.
 */

#include "BLK_curve.hh"
#include "BLK_curves.h"
#include "BLK_grease_pencil.h"
#include "BLK_lattice.hh"
#include "BLK_mesh.h"
#include "BLK_particle.h"
#include "BLK_pointcloud.hh"
#include "BLK_subdiv_modifier.hh"
#include "BLK_volume.hh"

#include "DRW_engine.hh"
#include "DRW_pbvh.hh"
#include "DRW_select_buffer.hh"

#include "MEM_guardedalloc.h"

namespace blinder {

struct DRWData {
  int unused = 0;
};

/* -------------------------------------------------------------------- */
/** \name Engine & Module Lifecycle
 * \{ */

void DRW_engines_register() {}
void DRW_engines_free() {}

static void drw_noop_curve_dirty(Curve * /*cu*/, int /*mode*/) {}
static void drw_noop_curve_free(Curve * /*cu*/) {}
static void drw_noop_mesh_dirty(Mesh * /*mesh*/, eMeshBatchDirtyMode /*mode*/) {}
static void drw_noop_mesh_free(draw::MeshBatchCache * /*batch_cache*/) {}
static void drw_noop_lattice_dirty(Lattice * /*lt*/, int /*mode*/) {}
static void drw_noop_lattice_free(Lattice * /*lt*/) {}
static void drw_noop_particle_dirty(ParticleSystem * /*psys*/, int /*mode*/) {}
static void drw_noop_particle_free(ParticleSystem * /*psys*/) {}
static void drw_noop_curves_dirty(Curves * /*curves*/, int /*mode*/) {}
static void drw_noop_curves_free(Curves * /*curves*/) {}
static void drw_noop_pointcloud_dirty(PointCloud * /*pointcloud*/, int /*mode*/) {}
static void drw_noop_pointcloud_free(PointCloud * /*pointcloud*/) {}
static void drw_noop_gsplat_dirty(PointCloud * /*pointcloud*/, int /*mode*/) {}
static void drw_noop_gsplat_free(PointCloud * /*pointcloud*/) {}
static void drw_noop_volume_dirty(Volume * /*volume*/, int /*mode*/) {}
static void drw_noop_volume_free(Volume * /*volume*/) {}
static void drw_noop_gpencil_dirty(GreasePencil * /*grease_pencil*/, int /*mode*/) {}
static void drw_noop_gpencil_free(GreasePencil * /*grease_pencil*/) {}
static void drw_noop_subdiv_free(bke::subdiv::Subdiv * /*subdiv*/) {}

void DRW_module_init()
{
  BLK_curve_batch_cache_dirty_tag_cb = drw_noop_curve_dirty;
  BLK_curve_batch_cache_free_cb = drw_noop_curve_free;

  BLK_mesh_batch_cache_dirty_tag_cb = drw_noop_mesh_dirty;
  BLK_mesh_batch_cache_free_cb = drw_noop_mesh_free;

  BLK_lattice_batch_cache_dirty_tag_cb = drw_noop_lattice_dirty;
  BLK_lattice_batch_cache_free_cb = drw_noop_lattice_free;

  BLK_particle_batch_cache_dirty_tag_cb = drw_noop_particle_dirty;
  BLK_particle_batch_cache_free_cb = drw_noop_particle_free;

  BLK_curves_batch_cache_dirty_tag_cb = drw_noop_curves_dirty;
  BLK_curves_batch_cache_free_cb = drw_noop_curves_free;

  BLK_pointcloud_batch_cache_dirty_tag_cb = drw_noop_pointcloud_dirty;
  BLK_pointcloud_batch_cache_free_cb = drw_noop_pointcloud_free;

  BLK_gsplat_batch_cache_dirty_tag_cb = drw_noop_gsplat_dirty;
  BLK_gsplat_batch_cache_free_cb = drw_noop_gsplat_free;

  BLK_volume_batch_cache_dirty_tag_cb = drw_noop_volume_dirty;
  BLK_volume_batch_cache_free_cb = drw_noop_volume_free;

  BLK_grease_pencil_batch_cache_dirty_tag_cb = drw_noop_gpencil_dirty;
  BLK_grease_pencil_batch_cache_free_cb = drw_noop_gpencil_free;

  BLK_subsurf_modifier_free_gpu_cache_cb = drw_noop_subdiv_free;
}

void DRW_module_exit() {}

void DRW_engine_external_free(RegionView3D * /*rv3d*/) {}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Viewport Draw & Cache No-Ops
 * \{ */

void DRW_draw_view(const bContext * /*C*/) {}

void DRW_draw_region_engine_info(int /*xoffset*/, int * /*yoffset*/, int /*line_height*/) {}

void DRW_draw_render_loop_offscreen(Depsgraph * /*depsgraph*/,
                                    RenderEngineType * /*engine_type*/,
                                    ARegion * /*region*/,
                                    View3D * /*v3d*/,
                                    bContext * /*context*/,
                                    bool /*is_image_render*/,
                                    bool /*draw_background*/,
                                    bool /*do_color_management*/,
                                    GPUOffScreen * /*ofs*/,
                                    GPUViewport * /*viewport*/)
{
}

void DRW_draw_select_loop(Depsgraph * /*depsgraph*/,
                          ARegion * /*region*/,
                          View3D * /*v3d*/,
                          bool /*draw_surface*/,
                          bool /*use_nearest*/,
                          bool /*do_material_sub_selection*/,
                          const rcti * /*rect*/,
                          DRW_SelectPassFn /*select_pass_fn*/,
                          void * /*select_pass_user_data*/,
                          DRW_ObjectFilterFn /*object_filter_fn*/,
                          void * /*object_filter_user_data*/)
{
}

void DRW_draw_depth_loop(Depsgraph * /*depsgraph*/,
                         ARegion * /*region*/,
                         View3D * /*v3d*/,
                         GPUViewport * /*viewport*/,
                         const bool /*use_gpencil*/,
                         const bool /*use_only_selected*/,
                         const bool /*use_only_active_object*/)
{
}

void DRW_draw_select_id(Depsgraph * /*depsgraph*/, ARegion * /*region*/, View3D * /*v3d*/) {}

bool DRW_draw_in_progress()
{
  return false;
}

bool DRW_render_check_grease_pencil(Depsgraph * /*depsgraph*/, View3D * /*v3d*/)
{
  return false;
}

void DRW_cache_free_old_batches(Main * /*bmain*/) {}

DRWData *DRW_viewport_data_create()
{
  return MEM_new<DRWData>(__func__);
}

void DRW_viewport_data_free(DRWData *drw_data)
{
  MEM_SAFE_DELETE(drw_data);
}

namespace draw {

void DRW_cache_free_old_subdiv() {}

void DRW_cdlayer_attr_aliases_add(GPUVertFormat * /*format*/,
                                  const char * /*base_name*/,
                                  bke::AttrType /*data_type*/,
                                  StringRef /*layer_name*/,
                                  bool /*is_active_render*/,
                                  bool /*is_active_layer*/)
{
}

}  // namespace draw

/** \} */

/* -------------------------------------------------------------------- */
/** \name Select Buffer No-Ops
 * \{ */

bool SELECTID_Context::is_dirty(Depsgraph * /*depsgraph*/, RegionView3D * /*rv3d*/)
{
  return false;
}

bool DRW_select_buffer_elem_get(uint /*sel_id*/,
                                uint &r_elem,
                                uint &r_base_index,
                                char &r_elem_type)
{
  r_elem = 0;
  r_base_index = 0;
  r_elem_type = 0;
  return false;
}

uint DRW_select_buffer_context_offset_for_object_elem(Depsgraph * /*depsgraph*/,
                                                      Object * /*object*/,
                                                      char /*elem_type*/)
{
  return 0;
}

uint *DRW_select_buffer_read(Depsgraph * /*depsgraph*/,
                             ARegion * /*region*/,
                             View3D * /*v3d*/,
                             const rcti * /*rect*/,
                             uint *r_buf_len)
{
  if (r_buf_len != nullptr) {
    *r_buf_len = 0;
  }
  return nullptr;
}

uint *DRW_select_buffer_bitmap_from_rect(Depsgraph * /*depsgraph*/,
                                         ARegion * /*region*/,
                                         View3D * /*v3d*/,
                                         const rcti * /*rect*/,
                                         uint *r_bitmap_len)
{
  if (r_bitmap_len != nullptr) {
    *r_bitmap_len = 0;
  }
  return nullptr;
}

uint *DRW_select_buffer_bitmap_from_circle(Depsgraph * /*depsgraph*/,
                                           ARegion * /*region*/,
                                           View3D * /*v3d*/,
                                           const int /*center*/[2],
                                           int /*radius*/,
                                           uint *r_bitmap_len)
{
  if (r_bitmap_len != nullptr) {
    *r_bitmap_len = 0;
  }
  return nullptr;
}

uint *DRW_select_buffer_bitmap_from_poly(Depsgraph * /*depsgraph*/,
                                         ARegion * /*region*/,
                                         View3D * /*v3d*/,
                                         Span<int2> /*poly*/,
                                         const rcti * /*rect*/,
                                         uint *r_bitmap_len)
{
  if (r_bitmap_len != nullptr) {
    *r_bitmap_len = 0;
  }
  return nullptr;
}

uint DRW_select_buffer_sample_point(Depsgraph * /*depsgraph*/,
                                    ARegion * /*region*/,
                                    View3D * /*v3d*/,
                                    const int /*center*/[2])
{
  return 0;
}

uint DRW_select_buffer_find_nearest_to_point(Depsgraph * /*depsgraph*/,
                                             ARegion * /*region*/,
                                             View3D * /*v3d*/,
                                             const int /*center*/[2],
                                             uint /*id_min*/,
                                             uint /*id_max*/,
                                             uint * /*dist*/)
{
  return 0;
}

void DRW_select_buffer_context_create(Depsgraph * /*depsgraph*/,
                                      Span<Base *> /*bases*/,
                                      short /*select_mode*/)
{
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name PBVH DrawCache No-Ops
 * \{ */

namespace draw::pbvh {

uint64_t ViewportRequest::hash() const
{
  return 0;
}

class HeadlessDrawCache final : public DrawCache {
 public:
  void tag_positions_changed(const IndexMask & /*node_mask*/) override {}
  void tag_visibility_changed(const IndexMask & /*node_mask*/) override {}
  void tag_topology_changed(const IndexMask & /*node_mask*/) override {}
  void tag_face_sets_changed(const IndexMask & /*node_mask*/) override {}
  void tag_masks_changed(const IndexMask & /*node_mask*/) override {}
  void tag_attribute_changed(const IndexMask & /*node_mask*/,
                             StringRef /*attribute_name*/) override
  {
  }

  Span<gpu::Batch *> ensure_tris_batches(const Object & /*object*/,
                                         const ViewportRequest & /*request*/,
                                         const IndexMask & /*nodes_to_update*/) override
  {
    return {};
  }

  Span<gpu::Batch *> ensure_lines_batches(const Object & /*object*/,
                                          const ViewportRequest & /*request*/,
                                          const IndexMask & /*nodes_to_update*/) override
  {
    return {};
  }

  Span<int> ensure_material_indices(const Object & /*object*/) override
  {
    return {};
  }
};

DrawCache &ensure_draw_data(std::unique_ptr<bke::pbvh::DrawCache> &ptr)
{
  if (!ptr) {
    ptr = std::make_unique<HeadlessDrawCache>();
  }
  return static_cast<DrawCache &>(*ptr);
}

}  // namespace draw::pbvh

/** \} */

}  // namespace blinder

/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Dynamic paint simulation is unused. Canvas, brush, and surface DNA still
 * load and free so older files stay readable. Evaluation leaves the mesh unchanged.
 */

#include <cstring>

#include "MEM_guardedalloc.h"

#include "BLD_listbase.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLD_colorband_types.h"
#include "BLD_dynamicpaint_types.h"
#include "BLD_mesh_types.h"
#include "BLD_modifier_types.h"
#include "BLD_object_force_types.h"
#include "BLD_scene_types.h"

#include "BLK_colorband.hh"
#include "BLK_dynamicpaint.h"
#include "BLK_effect.h"
#include "BLK_lib_id.hh"
#include "BLK_modifier.hh"
#include "BLK_object.hh"
#include "BLK_pointcache.h"

namespace blinder {

/** Stored in ModifierData.runtime. */
struct DynamicPaintRuntime {
  Mesh *canvas_mesh = nullptr;
  Mesh *brush_mesh = nullptr;
};

struct Vec3f {
  float v[3];
};

struct PaintBakeData {};

struct PaintUVPoint {
  uint tri_index;
  uint pixel_index;
  uint v1, v2, v3;
  uint neighbor_pixel;
};

struct ImgSeqFormatData {
  PaintUVPoint *uv_p;
  Vec3f *barycentricWeights;
};

struct PaintAdjData {
  int *n_target;
  int *n_index;
  int *n_num;
  int *flags;
  int total_targets;
  int *border;
  int total_border;
};

void dynamicPaint_Modifier_free_runtime(DynamicPaintRuntime *runtime_data)
{
  if (runtime_data == nullptr) {
    return;
  }
  if (runtime_data->canvas_mesh) {
    BLK_id_free(nullptr, runtime_data->canvas_mesh);
  }
  if (runtime_data->brush_mesh) {
    BLK_id_free(nullptr, runtime_data->brush_mesh);
  }
  MEM_delete(runtime_data);
}

DynamicPaintSurface *get_activeSurface(DynamicPaintCanvasSettings *canvas)
{
  if (canvas == nullptr) {
    return nullptr;
  }
  return static_cast<DynamicPaintSurface *>(BLD_findlink(&canvas->surfaces, canvas->active_sur));
}

bool dynamicPaint_outputLayerExists(DynamicPaintSurface * /*surface*/, Object * /*ob*/, int /*output*/)
{
  return false;
}

static bool surface_duplicateNameExists(DynamicPaintSurface *t_surface, const char *name)
{
  for (DynamicPaintSurface &surface : t_surface->canvas->surfaces) {
    if (&surface != t_surface && STREQ(name, surface.name)) {
      return true;
    }
  }
  return false;
}

void dynamicPaintSurface_setUniqueName(DynamicPaintSurface *surface, const char *basename)
{
  char name[64];
  STRNCPY_UTF8(name, basename);
  BLD_uniquename_cb(
      [&](const StringRefNull check_name) {
        return surface_duplicateNameExists(surface, check_name.c_str());
      },
      name,
      '.',
      surface->name,
      sizeof(surface->name));
}

void dynamicPaintSurface_updateType(DynamicPaintSurface *surface)
{
  const char *name_prefix = "";
  const char *name_suffix_1 = "";
  const char *name_suffix_2 = "";

  if (surface->format == MOD_DPAINT_SURFACE_F_IMAGESEQ) {
    surface->output_name[0] = '\0';
    surface->output_name2[0] = '\0';
    surface->flags |= MOD_DPAINT_ANTIALIAS;
    surface->depth_clamp = 1.0f;
  }
  else {
    name_prefix = "dp_";
    surface->flags &= ~MOD_DPAINT_ANTIALIAS;
    surface->depth_clamp = 0.0f;
  }

  if (surface->type == MOD_DPAINT_SURFACE_T_PAINT) {
    name_suffix_1 = "paintmap";
    name_suffix_2 = "wetmap";
  }
  else if (surface->type == MOD_DPAINT_SURFACE_T_DISPLACE) {
    name_suffix_1 = name_suffix_2 = "displace";
  }
  else if (surface->type == MOD_DPAINT_SURFACE_T_WEIGHT) {
    name_suffix_1 = name_suffix_2 = "weight";
  }
  else if (surface->type == MOD_DPAINT_SURFACE_T_WAVE) {
    name_suffix_1 = name_suffix_2 = "wave";
  }

  SNPRINTF(surface->output_name, "%s%s", name_prefix, name_suffix_1);
  SNPRINTF(surface->output_name2, "%s%s", name_prefix, name_suffix_2);
}

void dynamicPaint_freeBrush(DynamicPaintModifierData *pmd)
{
  if (pmd->brush) {
    MEM_SAFE_DELETE(pmd->brush->paint_ramp);
    MEM_SAFE_DELETE(pmd->brush->vel_ramp);
    MEM_delete(pmd->brush);
    pmd->brush = nullptr;
  }
}

void dynamicPaint_freeSurfaceData(DynamicPaintSurface *surface)
{
  PaintSurfaceData *data = surface->data;
  if (data == nullptr) {
    return;
  }
  if (data->format_data) {
    if (surface->format == MOD_DPAINT_SURFACE_F_IMAGESEQ) {
      ImgSeqFormatData *format_data = data->format_data;
      MEM_SAFE_DELETE(format_data->uv_p);
      MEM_SAFE_DELETE(format_data->barycentricWeights);
    }
    MEM_delete(data->format_data);
  }
  if (data->type_data) {
    switch (surface->type) {
      case MOD_DPAINT_SURFACE_T_PAINT:
        MEM_delete(static_cast<PaintPoint *>(data->type_data));
        break;
      case MOD_DPAINT_SURFACE_T_DISPLACE:
      case MOD_DPAINT_SURFACE_T_WEIGHT:
        MEM_delete(static_cast<float *>(data->type_data));
        break;
      case MOD_DPAINT_SURFACE_T_WAVE:
        MEM_delete(static_cast<PaintWavePoint *>(data->type_data));
        break;
    }
  }
  if (data->adj_data) {
    MEM_SAFE_DELETE(data->adj_data->n_index);
    MEM_SAFE_DELETE(data->adj_data->n_num);
    MEM_SAFE_DELETE(data->adj_data->n_target);
    MEM_SAFE_DELETE(data->adj_data->flags);
    MEM_SAFE_DELETE(data->adj_data->border);
    MEM_delete(data->adj_data);
  }
  if (data->bData) {
    MEM_delete(data->bData);
  }
  MEM_delete(surface->data);
  surface->data = nullptr;
}

void dynamicPaint_freeSurface(const DynamicPaintModifierData *pmd, DynamicPaintSurface *surface)
{
  if ((pmd->modifier.flag & eModifierFlag_SharedCaches) == 0) {
    BLK_ptcache_free_list(&(surface->ptcaches));
  }
  surface->pointcache = nullptr;
  MEM_SAFE_DELETE(surface->effector_weights);
  BLD_remlink(&(surface->canvas->surfaces), surface);
  dynamicPaint_freeSurfaceData(surface);
  MEM_delete(surface);
}

void dynamicPaint_freeCanvas(DynamicPaintModifierData *pmd)
{
  if (pmd->canvas) {
    while (DynamicPaintSurface *surface = pmd->canvas->surfaces.first()) {
      dynamicPaint_freeSurface(pmd, surface);
    }
    MEM_delete(pmd->canvas);
    pmd->canvas = nullptr;
  }
}

void dynamicPaint_Modifier_free(DynamicPaintModifierData *pmd)
{
  if (pmd == nullptr) {
    return;
  }
  dynamicPaint_freeCanvas(pmd);
  dynamicPaint_freeBrush(pmd);
  dynamicPaint_Modifier_free_runtime(static_cast<DynamicPaintRuntime *>(pmd->modifier.runtime));
}

DynamicPaintSurface *dynamicPaint_createNewSurface(DynamicPaintCanvasSettings *canvas, Scene *scene)
{
  DynamicPaintSurface *surface = MEM_new<DynamicPaintSurface>(__func__);
  surface->canvas = canvas;
  surface->format = MOD_DPAINT_SURFACE_F_VERTEX;
  surface->type = MOD_DPAINT_SURFACE_T_PAINT;
  surface->pointcache = BLK_ptcache_add(&(surface->ptcaches));
  surface->pointcache->flag |= PTCACHE_DISK_CACHE;
  surface->pointcache->step = 1;
  surface->flags = MOD_DPAINT_ANTIALIAS | MOD_DPAINT_MULALPHA | MOD_DPAINT_DRY_LOG |
                   MOD_DPAINT_DISSOLVE_LOG | MOD_DPAINT_ACTIVE | MOD_DPAINT_OUT1 |
                   MOD_DPAINT_USE_DRYING;
  surface->effect = eDynamicPaint_EffectFlags{};
  surface->effect_ui = 1;
  surface->diss_speed = 250;
  surface->dry_speed = 500;
  surface->color_dry_threshold = 1.0f;
  surface->disp_factor = 1.0f;
  surface->disp_type = MOD_DPAINT_DISP_DISPLACE;
  surface->image_fileformat = MOD_DPAINT_IMGFORMAT_PNG;
  surface->influence_scale = 1.0f;
  surface->radius_scale = 1.0f;
  surface->init_color[0] = 1.0f;
  surface->init_color[1] = 1.0f;
  surface->init_color[2] = 1.0f;
  surface->init_color[3] = 1.0f;
  surface->image_resolution = 256;
  if (scene) {
    surface->start_frame = scene->r.sfra;
    surface->end_frame = scene->r.efra;
  }
  else {
    surface->start_frame = 1;
    surface->end_frame = 250;
  }
  surface->spread_speed = 1.0f;
  surface->color_spread_speed = 1.0f;
  surface->shrink_speed = 1.0f;
  surface->wave_damping = 0.04f;
  surface->wave_speed = 1.0f;
  surface->wave_timescale = 1.0f;
  surface->wave_spring = 0.20f;
  surface->wave_smoothness = 1.0f;
  BLK_modifier_path_init(
      surface->image_output_path, sizeof(surface->image_output_path), "cache_dynamicpaint");
  dynamicPaintSurface_setUniqueName(surface, CTX_DATA_(BLDT_I18NCONTEXT_ID_BRUSH, "Surface"));
  surface->effector_weights = BLK_effector_add_weights(nullptr);
  dynamicPaintSurface_updateType(surface);
  BLD_addtail(&canvas->surfaces, surface);
  return surface;
}

bool dynamicPaint_createType(DynamicPaintModifierData *pmd, int type, Scene *scene)
{
  if (pmd == nullptr) {
    return false;
  }
  if (type == MOD_DYNAMICPAINT_TYPE_CANVAS) {
    if (pmd->canvas) {
      dynamicPaint_freeCanvas(pmd);
    }
    pmd->canvas = MEM_new<DynamicPaintCanvasSettings>(__func__);
    pmd->canvas->pmd = pmd;
    return dynamicPaint_createNewSurface(pmd->canvas, scene) != nullptr;
  }
  if (type == MOD_DYNAMICPAINT_TYPE_BRUSH) {
    if (pmd->brush) {
      dynamicPaint_freeBrush(pmd);
    }
    DynamicPaintBrushSettings *brush = pmd->brush = MEM_new<DynamicPaintBrushSettings>(__func__);
    brush->pmd = pmd;
    brush->flags = MOD_DPAINT_ABS_ALPHA | MOD_DPAINT_RAMP_ALPHA;
    brush->collision = MOD_DPAINT_COL_VOLUME;
    brush->r = 0.15f;
    brush->g = 0.4f;
    brush->b = 0.8f;
    brush->alpha = 1.0f;
    brush->wetness = 1.0f;
    brush->paint_distance = 1.0f;
    brush->proximity_falloff = MOD_DPAINT_PRFALL_SMOOTH;
    brush->particle_radius = 0.2f;
    brush->particle_smooth = 0.05f;
    brush->wave_type = MOD_DPAINT_WAVEB_CHANGE;
    brush->wave_factor = 1.0f;
    brush->smudge_strength = 0.3f;
    brush->max_velocity = 1.0f;
    brush->paint_ramp = BLK_colorband_add(false);
    brush->vel_ramp = BLK_colorband_add(false);
    return brush->paint_ramp != nullptr && brush->vel_ramp != nullptr;
  }
  return false;
}

void dynamicPaint_Modifier_copy(const DynamicPaintModifierData *pmd,
                                DynamicPaintModifierData *tpmd,
                                int flag)
{
  tpmd->type = pmd->type;
  if (pmd->canvas) {
    dynamicPaint_createType(tpmd, MOD_DYNAMICPAINT_TYPE_CANVAS, nullptr);
  }
  if (pmd->brush) {
    dynamicPaint_createType(tpmd, MOD_DYNAMICPAINT_TYPE_BRUSH, nullptr);
  }

  if (tpmd->canvas) {
    tpmd->canvas->pmd = tpmd;
    if (tpmd->canvas->surfaces.first()) {
      dynamicPaint_freeSurface(tpmd, tpmd->canvas->surfaces.first());
    }
    tpmd->canvas->active_sur = pmd->canvas->active_sur;
    for (DynamicPaintSurface &surface : pmd->canvas->surfaces) {
      DynamicPaintSurface *t_surface = dynamicPaint_createNewSurface(tpmd->canvas, nullptr);
      if (flag & LIB_ID_COPY_SET_COPIED_ON_WRITE) {
        BLK_ptcache_free_list(&t_surface->ptcaches);
        tpmd->modifier.flag |= eModifierFlag_SharedCaches;
        t_surface->ptcaches = surface.ptcaches;
        t_surface->pointcache = surface.pointcache;
      }
      t_surface->brush_group = surface.brush_group;
      MEM_delete(t_surface->effector_weights);
      t_surface->effector_weights = static_cast<EffectorWeights *>(
          MEM_dupalloc(surface.effector_weights));
      STRNCPY(t_surface->name, surface.name);
      t_surface->format = surface.format;
      t_surface->type = surface.type;
      t_surface->disp_type = surface.disp_type;
      t_surface->image_fileformat = surface.image_fileformat;
      t_surface->effect_ui = surface.effect_ui;
      t_surface->init_color_type = surface.init_color_type;
      t_surface->flags = surface.flags;
      t_surface->effect = surface.effect;
      t_surface->image_resolution = surface.image_resolution;
      t_surface->substeps = surface.substeps;
      t_surface->start_frame = surface.start_frame;
      t_surface->end_frame = surface.end_frame;
      copy_v4_v4(t_surface->init_color, surface.init_color);
      t_surface->init_texture = surface.init_texture;
      STRNCPY(t_surface->init_layername, surface.init_layername);
      t_surface->dry_speed = surface.dry_speed;
      t_surface->diss_speed = surface.diss_speed;
      t_surface->color_dry_threshold = surface.color_dry_threshold;
      t_surface->depth_clamp = surface.depth_clamp;
      t_surface->disp_factor = surface.disp_factor;
      t_surface->spread_speed = surface.spread_speed;
      t_surface->color_spread_speed = surface.color_spread_speed;
      t_surface->shrink_speed = surface.shrink_speed;
      t_surface->drip_vel = surface.drip_vel;
      t_surface->drip_acc = surface.drip_acc;
      t_surface->influence_scale = surface.influence_scale;
      t_surface->radius_scale = surface.radius_scale;
      t_surface->wave_damping = surface.wave_damping;
      t_surface->wave_speed = surface.wave_speed;
      t_surface->wave_timescale = surface.wave_timescale;
      t_surface->wave_spring = surface.wave_spring;
      t_surface->wave_smoothness = surface.wave_smoothness;
      STRNCPY(t_surface->uvlayer_name, surface.uvlayer_name);
      STRNCPY(t_surface->image_output_path, surface.image_output_path);
      STRNCPY(t_surface->output_name, surface.output_name);
      STRNCPY(t_surface->output_name2, surface.output_name2);
    }
  }
  if (tpmd->brush) {
    const DynamicPaintBrushSettings *brush = pmd->brush;
    DynamicPaintBrushSettings *t_brush = tpmd->brush;
    t_brush->pmd = tpmd;
    t_brush->flags = brush->flags;
    t_brush->collision = brush->collision;
    t_brush->r = brush->r;
    t_brush->g = brush->g;
    t_brush->b = brush->b;
    t_brush->alpha = brush->alpha;
    t_brush->wetness = brush->wetness;
    t_brush->particle_radius = brush->particle_radius;
    t_brush->particle_smooth = brush->particle_smooth;
    t_brush->paint_distance = brush->paint_distance;
    t_brush->psys = brush->psys;
    if (brush->paint_ramp) {
      memcpy(t_brush->paint_ramp, brush->paint_ramp, sizeof(ColorBand));
    }
    if (brush->vel_ramp) {
      memcpy(t_brush->vel_ramp, brush->vel_ramp, sizeof(ColorBand));
    }
    t_brush->proximity_falloff = brush->proximity_falloff;
    t_brush->wave_type = brush->wave_type;
    t_brush->ray_dir = brush->ray_dir;
    t_brush->wave_factor = brush->wave_factor;
    t_brush->wave_clamp = brush->wave_clamp;
    t_brush->max_velocity = brush->max_velocity;
    t_brush->smudge_strength = brush->smudge_strength;
  }
}

void dynamicPaint_clearSurface(const Scene * /*scene*/, DynamicPaintSurface *surface)
{
  dynamicPaint_freeSurfaceData(surface);
}

bool dynamicPaint_resetSurface(const Scene * /*scene*/, DynamicPaintSurface *surface)
{
  dynamicPaint_freeSurfaceData(surface);
  return true;
}

void dynamicPaint_cacheUpdateFrames(DynamicPaintSurface *surface)
{
  if (surface->pointcache) {
    surface->pointcache->startframe = surface->start_frame;
    surface->pointcache->endframe = surface->end_frame;
  }
}

Mesh *dynamicPaint_Modifier_do(DynamicPaintModifierData * /*pmd*/,
                               Depsgraph * /*depsgraph*/,
                               Scene * /*scene*/,
                               Object * /*ob*/,
                               Mesh *mesh)
{
  return mesh;
}

int dynamicPaint_createUVSurface(Scene * /*scene*/,
                                 DynamicPaintSurface * /*surface*/,
                                 float * /*progress*/,
                                 bool * /*do_update*/)
{
  return 0;
}

int dynamicPaint_calculateFrame(DynamicPaintSurface * /*surface*/,
                                Depsgraph * /*depsgraph*/,
                                Scene * /*scene*/,
                                Object * /*cObject*/,
                                int /*frame*/)
{
  return 0;
}

void dynamicPaint_outputSurfaceImage(DynamicPaintSurface * /*surface*/,
                                     const char * /*filepath*/,
                                     short /*output_layer*/)
{
}

}  // namespace blinder

/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "MEM_guardedalloc.h"

#include "BLD_collection_types.h"
#include "BLD_freestyle_types.h"

#include "BLD_listbase.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"

#include "BLDT_translation.hh"

#include "BLK_freestyle.h"
#include "BLK_lib_id.hh"
#include "BLK_linestyle.h"

namespace blinder {

/* Function declarations. */
static FreestyleLineSet *alloc_lineset();
static void copy_lineset(FreestyleLineSet *new_lineset, FreestyleLineSet *lineset, const int flag);
static FreestyleModuleConfig *alloc_module();
static void copy_module(FreestyleModuleConfig *new_module, FreestyleModuleConfig *module);

void BLK_freestyle_config_init(FreestyleConfig *config)
{
  config->mode = FREESTYLE_CONTROL_EDITOR_MODE;

  config->modules.clear_no_delete();
  config->flags = eFreestyleConfig_Flags{};
  config->sphere_radius = 0.1f;
  config->dkr_epsilon = 0.0f;
  config->crease_angle = DEG2RADF(134.43f);

  config->linesets.clear_no_delete();
}

void BLK_freestyle_config_free(FreestyleConfig *config, const bool do_id_user)
{
  for (FreestyleLineSet &lineset : config->linesets) {
    if (lineset.group) {
      if (do_id_user) {
        id_us_min(&lineset.group->id);
      }
      lineset.group = nullptr;
    }
    if (lineset.linestyle) {
      if (do_id_user) {
        id_us_min(&lineset.linestyle->id);
      }
      lineset.linestyle = nullptr;
    }
  }
  config->linesets.free_no_destruct();
  config->modules.free_no_destruct();
}

void BLK_freestyle_config_copy(FreestyleConfig *new_config,
                               const FreestyleConfig *config,
                               const int flag)
{
  FreestyleLineSet *new_lineset;
  FreestyleModuleConfig *new_module;

  new_config->mode = config->mode;
  new_config->flags = config->flags;
  new_config->sphere_radius = config->sphere_radius;
  new_config->dkr_epsilon = config->dkr_epsilon;
  new_config->crease_angle = config->crease_angle;

  new_config->linesets.clear_no_delete();
  for (FreestyleLineSet &lineset : config->linesets) {
    new_lineset = alloc_lineset();
    copy_lineset(new_lineset, &lineset, flag);
    BLD_addtail(&new_config->linesets, static_cast<void *>(new_lineset));
  }

  new_config->modules.clear_no_delete();
  for (FreestyleModuleConfig &module : config->modules) {
    new_module = alloc_module();
    copy_module(new_module, &module);
    BLD_addtail(&new_config->modules, static_cast<void *>(new_module));
  }
}

static void copy_lineset(FreestyleLineSet *new_lineset, FreestyleLineSet *lineset, const int flag)
{
  new_lineset->linestyle = lineset->linestyle;
  new_lineset->flags = lineset->flags;
  new_lineset->selection = lineset->selection;
  new_lineset->qi = lineset->qi;
  new_lineset->qi_start = lineset->qi_start;
  new_lineset->qi_end = lineset->qi_end;
  new_lineset->edge_types = lineset->edge_types;
  new_lineset->exclude_edge_types = lineset->exclude_edge_types;
  new_lineset->group = lineset->group;
  STRNCPY_UTF8(new_lineset->name, lineset->name);

  if ((flag & LIB_ID_CREATE_NO_USER_REFCOUNT) == 0) {
    id_us_plus(id_cast<ID *>(new_lineset->linestyle));
    id_us_plus(id_cast<ID *>(new_lineset->group));
  }
}

static FreestyleModuleConfig *alloc_module()
{
  return MEM_new<FreestyleModuleConfig>("style module configuration");
}

FreestyleModuleConfig *BLK_freestyle_module_add(FreestyleConfig *config)
{
  FreestyleModuleConfig *module_conf = alloc_module();
  BLD_addtail(&config->modules, static_cast<void *>(module_conf));
  module_conf->script = nullptr;
  module_conf->is_displayed = 1;
  return module_conf;
}

static void copy_module(FreestyleModuleConfig *new_module, FreestyleModuleConfig *module)
{
  new_module->script = module->script;
  new_module->is_displayed = module->is_displayed;
}

bool BLK_freestyle_module_delete(FreestyleConfig *config, FreestyleModuleConfig *module_conf)
{
  if (BLD_findindex(&config->modules, module_conf) == -1) {
    return false;
  }
  BLD_freelinkN(&config->modules, module_conf);
  return true;
}

bool BLK_freestyle_module_move(FreestyleConfig *config,
                               FreestyleModuleConfig *module_conf,
                               int direction)
{
  return ((BLD_findindex(&config->modules, module_conf) > -1) &&
          (BLD_listbase_link_move(&config->modules, module_conf, direction) == true));
}

void BLK_freestyle_lineset_unique_name(FreestyleConfig *config, FreestyleLineSet *lineset)
{
  BLD_uniquename(&config->linesets,
                 lineset,
                 "FreestyleLineSet",
                 '.',
                 offsetof(FreestyleLineSet, name),
                 sizeof(lineset->name));
}

static FreestyleLineSet *alloc_lineset()
{
  return MEM_new<FreestyleLineSet>("Freestyle line set");
}

FreestyleLineSet *BLK_freestyle_lineset_add(Main *bmain, FreestyleConfig *config, const char *name)
{
  int lineset_index = config->linesets.count();

  FreestyleLineSet *lineset = alloc_lineset();
  BLD_addtail(&config->linesets, static_cast<void *>(lineset));
  BLK_freestyle_lineset_set_active_index(config, lineset_index);

  lineset->linestyle = BLK_linestyle_new(bmain, DATA_("LineStyle"));
  lineset->flags |= FREESTYLE_LINESET_ENABLED;
  lineset->selection = FREESTYLE_SEL_VISIBILITY | FREESTYLE_SEL_EDGE_TYPES |
                       FREESTYLE_SEL_IMAGE_BORDER;
  lineset->qi = FREESTYLE_QI_VISIBLE;
  lineset->qi_start = 0;
  lineset->qi_end = 100;
  lineset->edge_types = FREESTYLE_FE_SILHOUETTE | FREESTYLE_FE_BORDER | FREESTYLE_FE_CREASE;
  lineset->exclude_edge_types = eFreestyleLineSet_EdgeTypes{};
  lineset->group = nullptr;
  if (name) {
    STRNCPY_UTF8(lineset->name, name);
  }
  else if (lineset_index > 0) {
    SNPRINTF_UTF8(lineset->name, DATA_("LineSet %i"), lineset_index + 1);
  }
  else {
    STRNCPY_UTF8(lineset->name, DATA_("LineSet"));
  }
  BLK_freestyle_lineset_unique_name(config, lineset);

  return lineset;
}

bool BLK_freestyle_lineset_delete(FreestyleConfig *config, FreestyleLineSet *lineset)
{
  if (BLD_findindex(&config->linesets, lineset) == -1) {
    return false;
  }
  if (lineset->group) {
    id_us_min(&lineset->group->id);
  }
  if (lineset->linestyle) {
    id_us_min(&lineset->linestyle->id);
  }
  BLD_remlink(&config->linesets, lineset);
  MEM_delete(lineset);
  BLK_freestyle_lineset_set_active_index(config, 0);
  return true;
}

FreestyleLineSet *BLK_freestyle_lineset_get_active(FreestyleConfig *config)
{
  for (FreestyleLineSet &lineset : config->linesets) {
    if (lineset.flags & FREESTYLE_LINESET_CURRENT) {
      return &lineset;
    }
  }
  return nullptr;
}

short BLK_freestyle_lineset_get_active_index(FreestyleConfig *config)
{
  FreestyleLineSet *lineset;
  short i;

  for (lineset = config->linesets.first(), i = 0; lineset; lineset = lineset->next, i++) {
    if (lineset->flags & FREESTYLE_LINESET_CURRENT) {
      return i;
    }
  }
  return 0;
}

void BLK_freestyle_lineset_set_active_index(FreestyleConfig *config, short index)
{
  FreestyleLineSet *lineset;
  short i;

  for (lineset = config->linesets.first(), i = 0; lineset; lineset = lineset->next, i++) {
    if (i == index) {
      lineset->flags |= FREESTYLE_LINESET_CURRENT;
    }
    else {
      lineset->flags &= ~FREESTYLE_LINESET_CURRENT;
    }
  }
}

}  // namespace blinder

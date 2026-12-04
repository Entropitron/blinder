/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLK_appdir.hh"
#include "BLK_brush.hh"
#include "BLK_callbacks.hh"
#include "BLK_cpp_types.hh"
#include "BLK_gtest_setup.hh"
#include "BLK_icons.hh"
#include "BLK_idtype.hh"
#include "BLK_material.hh"
#include "BLK_modifier.hh"
#include "BLK_node.hh"
#include "BLK_particle.h"
#include "BLK_shader_fx.hh"
#include "BLK_sound.hh"
#include "BLK_volume.hh"

#include "BLD_fftw.hh"
#include "BLD_task_c.hh"
#include "BLD_threads.hh"

#include "CLG_log.h"

#include "DEG_depsgraph.hh"

#include "BLD_genfile.h"

#include "FN_init.hh"

#include "IMB_cache.hh"
#include "IMB_imbuf.hh"

#include "MOV_util.hh"

#include "RE_engine.h"
#include "RE_texture.h"

#include "BLR_define.hh"

#ifdef WITH_SEQUENCER
#  include "SEQ_modifier.hh"
#endif

namespace blinder::bke {

void gtest_setup()
{
  CLG_init();
  BLD_threadapi_init();
  BLK_cpp_types_init();
  fn::multi_function::register_common_functions();
  BLK_idtype_init();
  BLK_modifier_init();
#ifdef WITH_SEQUENCER
  seq::modifiers_init();
#endif
  BLK_shaderfx_init();
  BLK_volumes_init();
  DEG_register_node_types();
  BLK_callback_global_init();
  BLK_appdir_init();
  BLD_task_scheduler_init();
  fftw::initialize_float();
  IMB_init();
  MOV_init();
  BLR_init();
  RE_texture_rng_init();
  RE_engines_init();
  bke::node_system_init();
  BLK_brush_system_init();
  BLK_particle_init_rng();
  BLK_sound_init_once();
  BLK_materials_init();
  IMB_cache_init();

  /* Value should be larger than #BIFICONID_LAST_STATIC which is not available here. */
  BLK_icons_init(4096);
}

void gtest_teardown()
{
  BLK_icons_free();
  BLK_materials_exit();
  bke::node_system_exit();
  BLR_exit();
  BLD_threadapi_exit();
  RE_texture_rng_exit();
  RE_engines_exit();
  BLD_task_scheduler_exit();
  BLK_brush_system_exit();
  BLK_sound_exit_once();
  BLK_callback_global_finalize();
  BLK_appdir_exit();
  IMB_cache_destruct();
  IMB_exit();
  CLG_exit();
}

}  // namespace blinder::bke

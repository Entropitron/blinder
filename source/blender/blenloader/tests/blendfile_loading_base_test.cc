/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "blendfile_loading_base_test.h"

#include "MEM_guardedalloc.h"

#include "BLK_appdir.hh"
#include "BLK_blender.hh"
#include "BLK_callbacks.hh"
#include "BLK_context.hh"
#include "BLK_cpp_types.hh"
#include "BLK_global.hh"
#include "BLK_idtype.hh"
#include "BLK_image.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_mball_tessellate.hh"
#include "BLK_modifier.hh"
#include "BLK_node.hh"
#include "BLK_scene.hh"
#include "BLK_vfont.hh"

#include "BLDF_api.hh"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_threads.hh"

#include "BLO_readfile.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"

#include "BLD_genfile.h"
#include "BLD_windowmanager_types.h"

#include "IMB_imbuf.hh"

#include "ED_datafiles.h"

#include "BLR_define.hh"

#ifdef WITH_SEQUENCER
#  include "SEQ_modifier.hh"
#endif

#include "WM_api.hh"
#include "wm.hh"

#include "CLG_log.h"

namespace blinder {

void BlendfileLoadingBaseTest::SetUpTestCase()
{
  testing::Test::SetUpTestCase();

  /* Minimal code to make loading a blendfile and constructing a depsgraph not crash, copied from
   * main() in creator.c. */
  CLG_init();
  BLI_threadapi_init();

  BLK_blender_globals_init();

  BLK_idtype_init();
  BLK_cpp_types_init();
  BLK_appdir_init();
  IMB_init();
  BLK_modifier_init();
#ifdef WITH_SEQUENCER
  seq::modifiers_init();
#endif
  DEG_register_node_types();
  BLR_init();
  bke::node_system_init();
  BLK_callback_global_init();
  BLK_vfont_builtin_register(datatoc_bfont_pfb, datatoc_bfont_pfb_size);
  BLDF_init();

  BLK_blender_globals_main_replace(BLK_main_new());

  G.background = true;
  G.factory_startup = true;

  /* Allocate a dummy window manager. The real window manager will try and load Python scripts from
   * the release directory, which it won't be able to find. */
  ASSERT_EQ(G.main->wm.first_, nullptr);
  wmWindowManager *wm = BLK_id_new<wmWindowManager>(G.main, "WMdummy");
  wm->runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
}

void BlendfileLoadingBaseTest::TearDownTestCase()
{
  /* Copied from WM_exit_ex() in wm_init_exit.cc, and cherry-picked those lines that match the
   * allocation/initialization done in SetUpTestCase(). */
  BLK_blender_free();
  BLR_exit();

  BLDF_exit();
  DEG_free_node_types();
  BLI_threadapi_exit();

  BLK_blender_atexit();

  BLK_tempdir_session_purge();
  BLK_appdir_exit();
  CLG_exit();

  testing::Test::TearDownTestCase();
}

void BlendfileLoadingBaseTest::TearDown()
{
  BLK_mball_cubeTable_free();
  blendfile_free();
  depsgraph_free();

  testing::Test::TearDown();
}

bool BlendfileLoadingBaseTest::blendfile_load(const char *filepath)
{
  const std::string &test_assets_dir = tests::flags_test_asset_dir();
  if (test_assets_dir.empty()) {
    return false;
  }

  char abspath[FILE_MAX];
  BLI_path_join(abspath, sizeof(abspath), test_assets_dir.c_str(), filepath);

  BlendFileReadReport bf_reports = {};
  bfile = BLO_read_from_file(abspath, BLO_READ_SKIP_NONE, &bf_reports);
  if (bfile == nullptr) {
    ADD_FAILURE() << "Unable to load file '" << filepath << "' from test assets dir '"
                  << test_assets_dir << "'";
    return false;
  }

  /* Make sure that all view_layers in the file are synced. Depsgraph can make a copy of the whole
   * scene, which will fail when one view layer isn't synced. */
  for (ViewLayer &view_layer : bfile->curscene->view_layers) {
    BLK_view_layer_synced_ensure(*bfile->main, bfile->curscene, &view_layer);
  }

  return true;
}

void BlendfileLoadingBaseTest::blendfile_free()
{
  if (bfile == nullptr) {
    return;
  }

  BLO_blendfiledata_free(bfile);
  bfile = nullptr;
}

void BlendfileLoadingBaseTest::depsgraph_create(eEvaluationMode depsgraph_evaluation_mode)
{
  depsgraph = DEG_graph_new(
      bfile->main, bfile->curscene, bfile->cur_view_layer, depsgraph_evaluation_mode);
  DEG_graph_build_from_view_layer(depsgraph);
  BLK_scene_graph_update_tagged(depsgraph, bfile->main);
}

void BlendfileLoadingBaseTest::depsgraph_free()
{
  if (depsgraph == nullptr) {
    return;
  }
  DEG_graph_free(depsgraph);
  depsgraph = nullptr;
}

}  // namespace blinder

/* SPDX-FileCopyrightText: 2020 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "testing/testing.h"

#include "BLK_appdir.hh"
#include "BLK_gtest_base.hh"
#include "BLK_idtype.hh"
#include "BLK_layer.hh"
#include "BLK_main.hh"
#include "BLK_scene.hh"

#include "BLD_string.hh"

#include "RE_engine.h"

#include "IMB_imbuf.hh"

#include "CLG_log.h"

#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_prototypes.hh"

namespace blinder::bke::tests {

class ViewLayerTest : public bke::BlenderGTestBase {};

TEST_F(ViewLayerTest, aov_unique_names)
{
  Main *bmain = BLK_main_new();
  Scene *scene = BLK_scene_add(bmain, "Scene");
  ViewLayer *view_layer = scene->view_layers.first();

  RenderEngineType *engine_type = RE_engines_find(scene->r.engine);
  RenderEngine *engine = RE_engine_create(engine_type);

  EXPECT_FALSE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_EQ(view_layer->active_aov, nullptr);

  /* Add an AOV */
  ViewLayerAOV *aov1 = BLK_view_layer_add_aov(view_layer);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_EQ(view_layer->active_aov, aov1);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov1->flag & AOV_CONFLICT) != 0);

  /* Add a second AOV */
  ViewLayerAOV *aov2 = BLK_view_layer_add_aov(view_layer);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_EQ(view_layer->active_aov, aov2);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov1->flag & AOV_CONFLICT) != 0);
  EXPECT_FALSE((aov2->flag & AOV_CONFLICT) != 0);
  EXPECT_TRUE(STREQ(aov1->name, "AOV"));
  EXPECT_TRUE(STREQ(aov2->name, "AOV_001"));

  /* Revert previous resolution */
  STRNCPY(aov2->name, "AOV");
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov1->flag & AOV_CONFLICT) != 0);
  EXPECT_FALSE((aov2->flag & AOV_CONFLICT) != 0);
  EXPECT_TRUE(STREQ(aov1->name, "AOV"));
  EXPECT_TRUE(STREQ(aov2->name, "AOV_001"));

  /* Resolve by removing AOV resolution */
  BLK_view_layer_remove_aov(view_layer, aov2);
  aov2 = nullptr;
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov1->flag & AOV_CONFLICT) != 0);

  BLK_main_free(bmain);

  RE_engine_free(engine);
}

static void test_render_pass_conflict(Scene *scene,
                                      RenderEngine *engine,
                                      ViewLayer *view_layer,
                                      ViewLayerAOV *aov,
                                      const char *render_pass_name,
                                      const char *rna_prop_name)
{
  PointerRNA ptr = BLR_pointer_create_discrete(&scene->id, BLR_ViewLayer, view_layer);
  BLR_boolean_set(&ptr, rna_prop_name, false);

  /* Rename to Conflicting name */
  STRNCPY(aov->name, render_pass_name);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov->flag & AOV_CONFLICT) != 0);
  EXPECT_TRUE(STREQ(aov->name, render_pass_name));

  /* Activate render pass */
  BLR_boolean_set(&ptr, rna_prop_name, true);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_FALSE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_TRUE((aov->flag & AOV_CONFLICT) != 0);
  EXPECT_TRUE(STREQ(aov->name, render_pass_name));

  /* Deactivate render pass */
  BLR_boolean_set(&ptr, rna_prop_name, false);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov->flag & AOV_CONFLICT) != 0);
  EXPECT_TRUE(STREQ(aov->name, render_pass_name));
}

TEST_F(ViewLayerTest, aov_conflict)
{
  Main *bmain = BLK_main_new();
  Scene *scene = BLK_scene_add(bmain, "Scene");
  ViewLayer *view_layer = scene->view_layers.first();

  RenderEngineType *engine_type = RE_engines_find(scene->r.engine);
  RenderEngine *engine = RE_engine_create(engine_type);

  EXPECT_FALSE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_EQ(view_layer->active_aov, nullptr);

  /* Add an AOV */
  ViewLayerAOV *aov = BLK_view_layer_add_aov(view_layer);
  BLK_view_layer_verify_aov(engine, scene, view_layer);
  EXPECT_EQ(view_layer->active_aov, aov);
  EXPECT_TRUE(BLK_view_layer_has_valid_aov(view_layer));
  EXPECT_FALSE((aov->flag & AOV_CONFLICT) != 0);

  test_render_pass_conflict(scene, engine, view_layer, aov, "Depth", "use_pass_z");
  test_render_pass_conflict(scene, engine, view_layer, aov, "Normal", "use_pass_normal");
  test_render_pass_conflict(scene, engine, view_layer, aov, "Mist", "use_pass_mist");
  test_render_pass_conflict(scene, engine, view_layer, aov, "Shadow", "use_pass_shadow");
  test_render_pass_conflict(
      scene, engine, view_layer, aov, "Ambient Occlusion", "use_pass_ambient_occlusion");
  test_render_pass_conflict(scene, engine, view_layer, aov, "Emission", "use_pass_emit");
  test_render_pass_conflict(scene, engine, view_layer, aov, "Environment", "use_pass_environment");
  test_render_pass_conflict(
      scene, engine, view_layer, aov, "Diffuse Direct", "use_pass_diffuse_direct");
  test_render_pass_conflict(
      scene, engine, view_layer, aov, "Diffuse Color", "use_pass_diffuse_color");
  test_render_pass_conflict(
      scene, engine, view_layer, aov, "Glossy Direct", "use_pass_glossy_direct");
  test_render_pass_conflict(
      scene, engine, view_layer, aov, "Glossy Color", "use_pass_glossy_color");

  BLK_main_free(bmain);
  RE_engine_free(engine);
}

}  // namespace blinder::bke::tests

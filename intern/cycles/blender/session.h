/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "device/device.h"

#include "scene/scene.h"
#include "session/session.h"

#include "util/unique_ptr.h"
#include "util/vector.h"

namespace blinder {
struct bScreen;
struct Depsgraph;
struct Main;
struct Object;
struct RegionView3D;
struct RenderData;
struct RenderEngine;
struct Scene;
struct SpaceImage;
struct UserDef;
struct View3D;
}  // namespace blinder

CCL_NAMESPACE_BEGIN

class BlenderDisplayDriver;
class BlenderSync;
class ImageMetaData;
class Scene;
class Session;

class BlenderSession {
 public:
  BlenderSession(blinder::RenderEngine &b_engine,
                 blinder::UserDef &b_userpref,
                 blinder::Main &b_data,
                 bool preview_osl);

  BlenderSession(blinder::RenderEngine &b_engine,
                 blinder::UserDef &b_userpref,
                 blinder::Main &b_data,
                 blinder::bScreen *b_screen,
                 blinder::View3D *b_v3d,
                 blinder::RegionView3D *b_rv3d,
                 const int width,
                 int height);

  ~BlenderSession();

  /* session */
  void create_session();
  void free_session();

  void reset_session(blinder::Main &b_data, blinder::Depsgraph &b_depsgraph);

  /* offline render */
  void render(blinder::Depsgraph &b_depsgraph);

  void render_frame_finish();

  void bake(blinder::Depsgraph &b_depsgraph_,
            blinder::Object &b_object,
            const string &bake_type,
            const int bake_filter,
            const int bake_width,
            const int bake_height);

  void full_buffer_written(string_view filename);
  /* interactive updates */
  void synchronize(blinder::Depsgraph &b_depsgraph);

  /* drawing */
  void draw(blinder::bScreen &b_screen, blinder::SpaceImage &space_image);
  void view_draw(const int w, const int h);
  void view_pause(const bool pause);
  void tag_redraw();
  void tag_update();
  void get_status(string &status, string &substatus);
  void get_progress(double &progress, double &total_time, double &render_time);
  void test_cancel();
  void update_status_progress();
  void update_bake_progress();

  bool background;
  bool view_paused = false;
  unique_ptr<Session> session;
  Scene *scene;
  unique_ptr<BlenderSync> sync;
  double last_redraw_time;

  blinder::RenderEngine &b_engine;
  blinder::UserDef &b_userpref;
  blinder::Main *b_data;
  blinder::RenderData *b_render;
  blinder::Depsgraph *b_depsgraph;
  /* NOTE: Blinder's scene might become invalid after call
   * #free_blender_memory_if_possible(). */
  blinder::Scene *b_scene;
  blinder::bScreen *b_screen;
  blinder::View3D *b_v3d;
  blinder::RegionView3D *b_rv3d;
  string b_rlay_name;
  string b_rview_name;

  string last_status;
  string last_error;
  string last_shader_warning;
  double last_progress;
  double last_status_time;

  int width, height;
  float pixelsize;
  bool preview_osl;
  double start_resize_time;

  bool use_developer_ui;

  /* Global state which is common for all render sessions created from Blinder.
   * Usually denotes command line arguments.
   */
  static DeviceTypeMask device_override;

  /* Blinder is running from the command line, no windows are shown and some
   * extra render optimization is possible (possible to free draw-only data and
   * so on.
   */
  static bool headless;

  static bool print_render_stats;

 protected:
  void stamp_view_layer_metadata(Scene *scene, const string &view_layer_name);

  /* Check whether session error happened.
   * If so, it is reported to the render engine and true is returned.
   * Otherwise false is returned. */
  bool check_and_report_session_error();
  void report_shader_warning();

  void builtin_images_load();

  /* Is used after each render layer synchronization is done with the goal
   * of freeing render engine data which is held from Blinder side (for
   * example, dependency graph).
   */
  void free_blender_memory_if_possible();

  void ensure_display_driver_if_needed();

  struct {
    thread_mutex mutex;
    int last_pass_index = -1;
  } draw_state_;

  /* NOTE: The BlenderSession references the display driver. */
  BlenderDisplayDriver *display_driver_ = nullptr;

  vector<string> full_buffer_files_;

  int bake_id = 0;
};

CCL_NAMESPACE_END

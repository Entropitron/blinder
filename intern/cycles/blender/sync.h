/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "DNA_userdef_types.h"
#include "RNA_types.hh"

#include "blender/id_map.h"
#include "blender/util.h"
#include "blender/viewport.h"

#include "scene/scene.h"
#include "session/session.h"

#include "util/map.h"
#include "util/set.h"

namespace blinder {
struct DEGObjectIterData;
struct MeshSequenceCacheModifier;
}  // namespace blinder

CCL_NAMESPACE_BEGIN

class Background;
class BlenderObjectCulling;
class BlenderViewportParameters;
class Camera;
class Film;
class Hair;
class Light;
class Mesh;
class Object;
class ParticleSystem;
class Scene;
class Shader;
class ShaderGraph;
class TaskPool;

class BlenderSync {
 public:
  BlenderSync(blinder::RenderEngine &b_engine,
              blinder::Main &b_data,
              blinder::Scene &b_scene,
              Scene *scene,
              bool preview,
              bool use_developer_ui,
              Progress &progress);
  ~BlenderSync();

  void reset(blinder::Main &b_data, blinder::Scene &b_scene);

  void tag_update();

  void set_bake_target(blinder::Object &b_object);

  /* sync */
  void sync_recalc(blinder::Depsgraph &b_depsgraph,
                   blinder::bScreen *b_screen,
                   blinder::View3D *b_v3d,
                   blinder::RegionView3D *b_rv3d);
  void sync_data(blinder::RenderData &b_render,
                 blinder::Depsgraph &b_depsgraph,
                 blinder::bScreen *b_screen,
                 blinder::View3D *b_v3d,
                 blinder::RegionView3D *b_rv3d,
                 const int width,
                 const int height,
                 const DeviceInfo &denoise_device_info);
  void sync_view_layer(blinder::ViewLayer &b_view_layer);
  void sync_render_passes(blinder::RenderLayer &b_rlay, blinder::ViewLayer &b_view_layer);
  void sync_integrator(blinder::ViewLayer &b_view_layer,
                       bool background,
                       const DeviceInfo &denoise_device_info);
  void sync_scene_attributes();
  void sync_camera(const blinder::RenderData &b_render,
                   const int width,
                   const int height,
                   const char *viewname);
  void sync_view(const blinder::Depsgraph *b_depsgraph,
                 blinder::View3D *b_v3d,
                 blinder::RegionView3D *b_rv3d,
                 const int width,
                 const int height);
  int get_layer_samples()
  {
    return view_layer.samples;
  }
  int get_layer_bound_samples()
  {
    return view_layer.bound_samples;
  }

  /* Early data free. */
  void free_data_after_sync(blinder::Depsgraph &b_depsgraph);

  /* get parameters */
  static SceneParams get_scene_params(blinder::UserDef &b_preferences,
                                      blinder::Main &b_data,
                                      blinder::Scene &b_scene,
                                      const bool background,
                                      const bool use_developer_ui);
  static SessionParams get_session_params(blinder::RenderEngine &b_engine,
                                          blinder::UserDef &b_preferences,
                                          blinder::Scene &b_scene,
                                          bool background,
                                          float pixelsize);
  static BufferParams get_buffer_params(blinder::View3D *b_v3d,
                                        blinder::RegionView3D *b_rv3d,
                                        Camera *cam,
                                        const int width,
                                        const int height);

  static DenoiseParams get_denoise_params(blinder::Scene &b_scene,
                                          blinder::ViewLayer *b_view_layer,
                                          bool background,
                                          const DeviceInfo &denoise_device);

 private:
  /* sync */
  void sync_lights(blinder::Depsgraph &b_depsgraph, bool update_all, bool update_time);
  void sync_materials(blinder::Depsgraph &b_depsgraph, bool update_all, bool update_time);
  void sync_objects(blinder::Depsgraph &b_depsgraph,
                    blinder::bScreen *b_screen,
                    blinder::View3D *b_v3d,
                    const float motion_time = 0.0f);
  void sync_objects_and_motion(blinder::RenderData &b_render,
                               blinder::Depsgraph &b_depsgraph,
                               blinder::bScreen *b_screen,
                               blinder::View3D *b_v3d,
                               blinder::RegionView3D *b_rv3d,
                               const int width,
                               const int height);
  void sync_film(blinder::ViewLayer &b_view_layer,
                 blinder::bScreen *b_screen,
                 blinder::View3D *b_v3d);
  void sync_view();

  /* Shader */
  array<Node *> find_used_shaders(blinder::Object &b_ob);
  void sync_world(blinder::Depsgraph &b_depsgraph,
                  blinder::bScreen *b_screen,
                  blinder::View3D *b_v3d,
                  bool update_all,
                  bool update_time);
  void sync_shaders(blinder::Depsgraph &b_depsgraph,
                    blinder::bScreen *b_screen,
                    blinder::View3D *b_v3d,
                    bool update_all,
                    bool update_time);
  void sync_nodes(Shader *shader, blinder::bNodeTree &b_ntree);

  bool scene_attr_needs_recalc(Shader *shader, blinder::Depsgraph &b_depsgraph);
  void resolve_view_layer_attributes(Shader *shader,
                                     ShaderGraph *graph,
                                     blinder::Depsgraph &b_depsgraph);

  /* Object */
  Object *sync_object(blinder::ViewLayer &b_view_layer,
                      blinder::Object &b_ob,
                      blinder::DEGObjectIterData &b_deg_iter_data,
                      const float motion_time,
                      bool use_particle_hair,
                      bool show_lights,
                      BlenderObjectCulling &culling,
                      TaskPool *geom_task_pool);
  void sync_object_motion_init(blinder::Object &b_parent, blinder::Object &b_ob, Object *object);

  void sync_procedural(blinder::Object &b_ob,
                       blinder::MeshSequenceCacheModifier &b_mesh_cache,
                       bool has_subdivision);

  bool sync_object_attributes(blinder::Object &b_ob,
                              blinder::DEGObjectIterData &b_deg_iter_data,
                              Object *object);

  /* Volume */
  void sync_volume(BObjectInfo &b_ob_info, Volume *volume);

  /* Mesh */
  void sync_mesh(BObjectInfo &b_ob_info, Mesh *mesh);
  void sync_mesh_motion(BObjectInfo &b_ob_info, Mesh *mesh, int motion_step);

  /* Hair */
  void sync_hair(BObjectInfo &b_ob_info, Hair *hair);
  void sync_hair_motion(BObjectInfo &b_ob_info, Hair *hair, int motion_step);
  void sync_hair(Hair *hair, BObjectInfo &b_ob_info, bool motion, const int motion_step = 0);
  void sync_particle_hair(Hair *hair,
                          const blinder::Mesh &b_mesh,
                          BObjectInfo &b_ob_info,
                          bool motion,
                          const int motion_step = 0);
  bool object_has_particle_hair(blinder::Object *b_ob);

  /* Point Cloud */
  void sync_pointcloud(PointCloud *pointcloud, BObjectInfo &b_ob_info);
  void sync_pointcloud_motion(PointCloud *pointcloud,
                              BObjectInfo &b_ob_info,
                              const int motion_step = 0);

  /* Camera */
  void sync_camera_motion(const blinder::RenderData &b_render,
                          blinder::Object *b_ob,
                          const int width,
                          const int height,
                          const float motion_time);

  /* Geometry */
  Geometry *sync_geometry(BObjectInfo &b_ob_info,
                          bool object_updated,
                          bool use_particle_hair,
                          TaskPool *task_pool);

  void sync_geometry_motion(BObjectInfo &b_ob_info,
                            Object *object,
                            const float motion_time,
                            bool use_particle_hair,
                            TaskPool *task_pool);

  /* Light */
  Geometry *create_light(BObjectInfo &b_ob_info);
  void sync_light(BObjectInfo &b_ob_info, Light *light);
  void sync_background_light(blinder::bScreen *b_screen, blinder::View3D *b_v3d);

  /* Particles */
  bool sync_dupli_particle(blinder::Object &b_parent,
                           blinder::DEGObjectIterData &b_deg_iter_data,
                           blinder::Object &b_ob,
                           Object *object);

  /* Images. */
  void sync_images();

  /* util */
  void find_shader(const blinder::ID *id, array<Node *> &used_shaders, Shader *default_shader);
  bool BKE_object_is_modified(blinder::Object &b_ob);
  bool object_is_geometry(BObjectInfo &b_ob_info);
  bool object_can_have_geometry(blinder::Object &b_ob);
  bool object_is_light(blinder::Object &b_ob);
  bool object_is_camera(blinder::Object &b_ob);

  blinder::Object *get_camera_object(blinder::View3D *b_v3d, blinder::RegionView3D *b_rv3d);
  blinder::Object *get_dicing_camera_object(blinder::View3D *b_v3d, blinder::RegionView3D *b_rv3d);

  /* variables */
  blinder::RenderEngine *b_engine;
  blinder::Main *b_data;
  blinder::Scene *b_scene;
  blinder::Object *b_bake_target;

  enum ShaderFlags { SHADER_WITH_LAYER_ATTRS };

  id_map<const void *, Shader, ShaderFlags> shader_map;
  /* To keep track of the AOVs in consecutive view layers that are rendered, this is the old data
   * for comparing. */
  blinder::Vector<std::pair<std::string, int>> shader_view_layer_aovs;
  id_map<ObjectKey, Object> object_map;
  id_map<void *, Procedural> procedural_map;
  id_map<GeometryKey, Geometry> geometry_map;
  id_map<ParticleSystemKey, ParticleSystem> particle_system_map;
  set<Geometry *> geometry_synced;
  set<Geometry *> geometry_motion_synced;
  set<Geometry *> geometry_motion_attribute_synced;
  /** Remember which geometries come from which objects to be able to sync them after changes. */
  map<void *, set<blinder::ID *>> instance_geometries_by_object;
  set<float> motion_times;
  void *world_map;
  bool world_recalc;
  BlenderViewportParameters viewport_parameters;

  Scene *scene;
  bool preview;
  bool use_adaptive_subdivision = false;
  bool use_developer_ui;

  CurveShapeType curve_shape = CURVE_RIBBON;

  float dicing_rate;
  int max_subdivisions;

  struct RenderLayerInfo {
    string name;
    blinder::Material *material_override = nullptr;
    blinder::World *world_override = nullptr;
    bool use_background_shader = true;
    bool use_surfaces = true;
    bool use_hair = true;
    bool use_volumes = true;
    bool use_motion_blur = true;
    int samples = 0;
    bool bound_samples = false;
  } view_layer;

  Progress &progress;

  /* Indicates that `sync_recalc()` detected changes in the scene.
   * If this flag is false then the data is considered to be up-to-date and will not be
   * synchronized at all. */
  bool has_updates_ = true;

  float frame_last_synced = 0;
};

CCL_NAMESPACE_END

/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include <atomic>

#include "device/device.h"

#include "util/array.h"
#include "util/map.h"
#include "util/set.h"
#include "util/string.h"

#include "scene/shader.h"
#include "scene/shader_graph.h"
#include "scene/shader_nodes.h"

CCL_NAMESPACE_BEGIN

class Device;
class DeviceScene;
class ImageHandle;
class ImageManager;
class ImageSingle;
struct OSLGlobals;
class Scene;
class ShaderGraph;
class ShaderNode;
class ShaderInput;
class ShaderOutput;

class OSLManager {
 public:
  OSLManager(Device *device);
  ~OSLManager();

  static void free_memory();

  void reset(Scene *scene);

  void device_update_pre(Device *device, Scene *scene);
  void device_update_post(Device *device,
                          Scene *scene,
                          Progress &progress,
                          const bool reload_kernels);
  void device_free(Device *device, DeviceScene *dscene, Scene *scene);

  void tag_update();
  bool need_update() const;
};

/* Graph Compiler */

class OSLCompiler {
 public:
  void compile(Shader *shader);

  void add(ShaderNode *node, const char *name, bool isfilepath = false);

  void add_output_converter(const ShaderNode *node,
                            string_view converter_name,
                            string_view node_output_parameter,
                            string_view converter_input_parameter,
                            string_view converter_output_parameter,
                            string_view shader_output_parameter);

  void parameter(ShaderNode *node, const char *name);

  void parameter(const char *name, const float f);
  void parameter_color(const char *name, const float3 f);
  void parameter_vector(const char *name, const float3 f);
  void parameter_normal(const char *name, const float3 f);
  void parameter_point(const char *name, const float3 f);
  void parameter(const char *name, const int f);
  void parameter(const char *name, const char *s);
  void parameter(const char *name, ustring str);
  void parameter(const char *name, const Transform &tfm);

  void parameter_array(const char *name, const float f[], int arraylen);
  void parameter_color_array(const char *name, const array<packed_float3> &f);
  void parameter_string_array(const char *name, const array<ustring> &a);

  void parameter_attribute(const char *name, ustring s);

  void parameter_texture(const char *name, const ImageHandle &handle);
  void parameter_texture_ies(const char *name, const int svm_slot);

  ShaderType output_type()
  {
    return current_type;
  }

  bool background;
  Scene *scene;
  Progress *progress = nullptr;
  ShaderGraph *current_graph = nullptr;

 private:
  Device *device;
  ShaderType current_type;
  Shader *current_shader;

  static std::atomic<int> texture_shared_unique_id;
};

CCL_NAMESPACE_END

/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "device/device.h"

#include "scene/background.h"
#include "scene/camera.h"
#include "scene/light.h"
#include "scene/osl.h"
#include "scene/scene.h"
#include "scene/shader.h"
#include "scene/shader_graph.h"
#include "scene/shader_nodes.h"
#include "scene/stats.h"

CCL_NAMESPACE_BEGIN

OSLManager::OSLManager(Device * /*device*/) {}
OSLManager::~OSLManager() {}

void OSLManager::free_memory() {}
void OSLManager::reset(Scene * /*scene*/) {}

void OSLManager::device_update_pre(Device * /*device*/, Scene * /*scene*/) {}
void OSLManager::device_update_post(Device * /*device*/,
                                    Scene * /*scene*/,
                                    Progress & /*progress*/,
                                    const bool /*reload_kernels*/)
{
}
void OSLManager::device_free(Device * /*device*/, DeviceScene * /*dscene*/, Scene * /*scene*/) {}

void OSLManager::tag_update() {}
bool OSLManager::need_update() const
{
  return false;
}

void OSLCompiler::add(ShaderNode * /*node*/, const char * /*name*/, bool /*isfilepath*/) {}

void OSLCompiler::add_output_converter(const ShaderNode * /*node*/,
                                       string_view /*converter_name*/,
                                       string_view /*node_output_parameter*/,
                                       string_view /*converter_input_parameter*/,
                                       string_view /*converter_output_parameter*/,
                                       string_view /*shader_output_parameter*/)
{
}

void OSLCompiler::parameter(ShaderNode * /*node*/, const char * /*name*/) {}

void OSLCompiler::parameter(const char * /*name*/, float /*f*/) {}

void OSLCompiler::parameter_color(const char * /*name*/, float3 /*f*/) {}

void OSLCompiler::parameter_vector(const char * /*name*/, float3 /*f*/) {}

void OSLCompiler::parameter_point(const char * /*name*/, float3 /*f*/) {}

void OSLCompiler::parameter_normal(const char * /*name*/, float3 /*f*/) {}

void OSLCompiler::parameter(const char * /*name*/, int /*f*/) {}

void OSLCompiler::parameter(const char * /*name*/, const char * /*s*/) {}

void OSLCompiler::parameter(const char * /*name*/, ustring /*s*/) {}

void OSLCompiler::parameter(const char * /*name*/, const Transform & /*tfm*/) {}

void OSLCompiler::parameter_array(const char * /*name*/, const float /*f*/[], int /*arraylen*/) {}

void OSLCompiler::parameter_color_array(const char * /*name*/, const array<packed_float3> & /*f*/)
{
}

void OSLCompiler::parameter_string_array(const char * /*name*/, const array<ustring> & /*a*/) {}

void OSLCompiler::parameter_attribute(const char * /*name*/, ustring /*s*/) {}

void OSLCompiler::parameter_texture(const char * /*name*/, const ImageHandle & /*handle*/) {}

void OSLCompiler::parameter_texture_ies(const char * /*name*/, int /*svm_image_texture_id*/) {}

CCL_NAMESPACE_END

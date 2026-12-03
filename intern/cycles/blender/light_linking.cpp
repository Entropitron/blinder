/* SPDX-FileCopyrightText: 2011-2023 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "blender/light_linking.h"

#include "DNA_object_types.h"

#include "kernel/types.h"

CCL_NAMESPACE_BEGIN

static const blinder::LightLinking *get_light_linking(const blinder::Object &b_object)
{
  return b_object.light_linking;
}

uint64_t BlenderLightLink::get_light_set_membership(const blinder::Object * /*parent*/,
                                                    const blinder::Object &object)
{
  const blinder::LightLinking *light_linking = get_light_linking(object);
  return (light_linking) ? light_linking->runtime.light_set_membership : LIGHT_LINK_MASK_ALL;
}

uint BlenderLightLink::get_receiver_light_set(const blinder::Object *parent,
                                              const blinder::Object &object)
{
  if (parent) {
    const blinder::LightLinking *parent_light_linking = get_light_linking(*parent);
    if (parent_light_linking && parent_light_linking->runtime.receiver_light_set) {
      return parent_light_linking->runtime.receiver_light_set;
    }
  }

  const blinder::LightLinking *light_linking = get_light_linking(object);
  return (light_linking) ? light_linking->runtime.receiver_light_set : 0;
}

uint64_t BlenderLightLink::get_shadow_set_membership(const blinder::Object * /*parent*/,
                                                     const blinder::Object &object)
{
  const blinder::LightLinking *light_linking = get_light_linking(object);
  return (light_linking) ? light_linking->runtime.shadow_set_membership : LIGHT_LINK_MASK_ALL;
}

uint BlenderLightLink::get_blocker_shadow_set(const blinder::Object *parent,
                                              const blinder::Object &object)
{
  if (parent) {
    const blinder::LightLinking *parent_light_linking = get_light_linking(*parent);
    if (parent_light_linking && parent_light_linking->runtime.blocker_shadow_set) {
      return parent_light_linking->runtime.blocker_shadow_set;
    }
  }

  const blinder::LightLinking *light_linking = get_light_linking(object);
  return (light_linking) ? light_linking->runtime.blocker_shadow_set : 0;
}

CCL_NAMESPACE_END

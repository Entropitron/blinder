/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blenloader
 *
 * startup.blend is already newer than 5.0, so 5.0 versioning is a no-op.
 * System ID-property migration helpers stay because readfile still calls them
 * for files older than 5.0.
 */

#include "BLD_ID.h"

#include "BLD_armature_types.h"
#include "BLD_node_types.h"
#include "BLD_scene_types.h"

#include "BLD_listbase.hh"

#include "BLK_idprop.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_node.hh"

#include "readfile.hh"

#include "versioning_common.hh"

namespace blinder {

static void idprops_process(IDProperty *idprops, IDProperty **system_idprops)
{
  BLD_assert(*system_idprops == nullptr);
  if (idprops) {
    /* Other ID pointers have not yet been relinked, do not try to access them for refcounting. */
    *system_idprops = IDP_CopyProperty_ex(idprops, LIB_ID_CREATE_NO_USER_REFCOUNT);
  }
}

void version_system_idprops_generate(Main *bmain)
{
  ID *id_iter;
  FOREACH_MAIN_ID_BEGIN (bmain, id_iter) {
    idprops_process(id_iter->properties, &id_iter->system_properties);
  }
  FOREACH_MAIN_ID_END;

  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &view_layer : scene.view_layers) {
      idprops_process(view_layer.id_properties, &view_layer.system_properties);
    }
  }

  for (Object &object : bmain->objects) {
    if (!object.pose) {
      continue;
    }
    for (bPoseChannel &pchan : object.pose->chanbase) {
      idprops_process(pchan.prop, &pchan.system_properties);
    }
  }

  for (bArmature &armature : bmain->armatures) {
    for (BoneCollection *bcoll : armature.collections_span()) {
      idprops_process(bcoll->prop, &bcoll->system_properties);
    }
    auto process_bone_recursive = [](const auto &process_bone_recursive, Bone *bone) -> void {
      idprops_process(bone->prop, &bone->system_properties);
      for (Bone &bone_it : bone->childbase) {
        process_bone_recursive(process_bone_recursive, &bone_it);
      }
    };
    for (Bone &bone_it : armature.bonebase) {
      process_bone_recursive(process_bone_recursive, &bone_it);
    }
  }
}

void version_system_idprops_nodes_generate(Main *bmain)
{
  FOREACH_NODETREE_BEGIN (bmain, node_tree, id_owner) {
    for (bNode &node : node_tree->nodes) {
      idprops_process(node.prop, &node.system_properties);
    }
  }
  FOREACH_NODETREE_END;
}

void version_system_idprops_children_bones_generate(Main *bmain)
{
  for (bArmature &armature : bmain->armatures) {
    auto process_bone_recursive = [](const auto &process_bone_recursive, Bone *bone) -> void {
      if (bone->system_properties == nullptr) {
        idprops_process(bone->prop, &bone->system_properties);
      }
      for (Bone &bone_it : bone->childbase) {
        process_bone_recursive(process_bone_recursive, &bone_it);
      }
    };
    for (Bone &bone_it : armature.bonebase) {
      for (Bone &bone_child_it : bone_it.childbase) {
        process_bone_recursive(process_bone_recursive, &bone_child_it);
      }
    }
  }
}

void do_versions_after_linking_500(FileData * /*fd*/, Main * /*bmain*/) {}

void blo_do_versions_500(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}

}  // namespace blinder

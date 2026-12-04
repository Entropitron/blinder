/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blenloader
 *
 * Apply edits to DNA at load time to behave as if old files were written with new names.
 */

#include "BLD_genfile.h"

#include "readfile.hh"

namespace blinder {

void blo_do_versions_dna(SDNA *sdna, const int versionfile, const int subversionfile)
{
#define BLD_VERSION_ATLEAST(ver, subver) \
  (versionfile > (ver) || (versionfile == (ver) && (subversionfile >= (subver))))

  if (!BLD_VERSION_ATLEAST(280, 2)) {
    /* Version files created in the 'blender2.8' branch
     * between October 2016, and November 2017 (>=280.0 and < 280.2). */
    if (versionfile >= 280) {
      BLD_sdna_patch_struct_by_name(sdna, "SceneLayer", "ViewLayer");
      BLD_sdna_patch_struct_member_by_name(
          sdna, "FileGlobal", "cur_render_layer", "cur_view_layer");
      BLD_sdna_patch_struct_member_by_name(
          sdna, "ParticleEditSettings", "scene_layer", "view_layer");
      BLD_sdna_patch_struct_member_by_name(sdna, "Scene", "active_layer", "active_view_layer");
      BLD_sdna_patch_struct_member_by_name(sdna, "Scene", "render_layers", "view_layers");
      BLD_sdna_patch_struct_member_by_name(sdna, "WorkSpace", "render_layer", "view_layer");
    }
  }

  if (!BLD_VERSION_ATLEAST(500, 51)) {
    /* These old struct names were only used by an experimental feature. They were renamed before
     * the feature became official. This versioning just allows to read old files but does not
     * provide forward compatibility. */
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryClosureInput", "NodeClosureInput");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryClosureInputItem", "NodeClosureInputItem");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryClosureOutputItem", "NodeClosureOutputItem");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryClosureInputItems", "NodeClosureInputItems");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometryClosureOutputItems", "NodeClosureOutputItems");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryClosureOutput", "NodeClosureOutput");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometryEvaluateClosureInputItem", "NodeEvaluateClosureInputItem");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometryEvaluateClosureOutputItem", "NodeEvaluateClosureOutputItem");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometryEvaluateClosureInputItems", "NodeEvaluateClosureInputItems");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometryEvaluateClosureOutputItems", "NodeEvaluateClosureOutputItems");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryEvaluateClosure", "NodeEvaluateClosure");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryCombineBundleItem", "NodeCombineBundleItem");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometryCombineBundle", "NodeCombineBundle");
    BLD_sdna_patch_struct_by_name(
        sdna, "NodeGeometrySeparateBundleItem", "NodeSeparateBundleItem");
    BLD_sdna_patch_struct_by_name(sdna, "NodeGeometrySeparateBundle", "NodeSeparateBundle");
  }

#undef BLD_VERSION_ATLEAST
}

}  // namespace blinder

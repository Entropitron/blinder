/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_scene_types.h"

#include "BLR_define.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "BLK_idprop.hh"
#  include "BLK_main.hh"
#  include "BLK_scene.hh"
#  include "BLK_screen.hh"

#  include "WM_api.hh"

#  include "DEG_depsgraph_build.hh"

namespace blinder {

static IDProperty **rna_TimelineMarker_idprops(PointerRNA *ptr)
{
  TimeMarker *marker = static_cast<TimeMarker *>(ptr->data);
  return &marker->prop;
}

static void rna_TimelineMarker_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_SCENE | ND_MARKERS, nullptr);
  WM_main_add_notifier(NC_ANIMATION | ND_MARKERS, nullptr);
}

static void rna_TimelineMarker_camera_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  wmWindowManager *wm = bmain->wm.first();
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  BLK_scene_camera_switch_update(scene);
  WM_windows_scene_data_sync(&wm->windows, scene);
  DEG_relations_tag_update(bmain);

  WM_main_add_notifier(NC_SCENE | ND_MARKERS, nullptr);
  WM_main_add_notifier(NC_ANIMATION | ND_MARKERS, nullptr);
  WM_main_add_notifier(NC_SCENE | NA_EDITED, scene); /* so we get view3d redraws */
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_timeline_marker(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "TimelineMarker", nullptr);
  BLR_def_struct_sdna(srna, "TimeMarker");
  BLR_def_struct_ui_text(srna, "Marker", "Marker for noting points in the timeline");
  BLR_def_struct_system_idprops_func(srna, "rna_TimelineMarker_idprops");

  /* String values */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_TimelineMarker_update");

  prop = BLR_def_property(srna, "frame", PROP_INT, PROP_TIME);
  BLR_def_property_ui_text(prop, "Frame", "The frame on which the timeline marker appears");
  BLR_def_property_update(prop, 0, "rna_TimelineMarker_update");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", 1 /*SELECT*/);
  BLR_def_property_ui_text(prop, "Select", "Marker selection state");
  BLR_def_property_update(prop, 0, "rna_TimelineMarker_update");

  prop = BLR_def_property(srna, "camera", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_SELF_CHECK);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Camera", "Camera that becomes active on this frame");
  BLR_def_property_update(prop, 0, "rna_TimelineMarker_camera_update");
}

void BLR_def_timeline_marker(BlenderRNA *brna)
{
  rna_def_timeline_marker(brna);
}

}  // namespace blinder

#endif

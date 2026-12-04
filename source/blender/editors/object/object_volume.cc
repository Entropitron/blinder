/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edobj
 */

#include <cstring>

#include "BLD_listbase.hh"
#include "BLD_math_constants.hh"
#include "BLD_path_utils.hh"
#include "BLD_string.hh"

#include "BLD_object_types.h"
#include "BLD_volume_types.h"

#include "BLR_access.hh"
#include "BLR_define.hh"

#include "BLK_context.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_report.hh"
#include "BLK_volume.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_image.hh"
#include "ED_object.hh"
#include "ED_screen.hh"

#include "object_intern.hh"

namespace blinder::ed::object {

/* Volume Add */

static Object *object_volume_add(bContext *C, wmOperator *op, const char *name)
{
  ushort local_view_bits;
  float loc[3], rot[3];

  add_generic_get_opts(C, op, 'Z', loc, rot, nullptr, nullptr, &local_view_bits, nullptr);

  return add_type(C, OB_VOLUME, name, loc, rot, false, local_view_bits);
}

static wmOperatorStatus object_volume_add_exec(bContext *C, wmOperator *op)
{
  return (object_volume_add(C, op, nullptr) != nullptr) ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

void OBJECT_OT_volume_add(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Add Volume";
  ot->description = "Add a volume object to the scene";
  ot->idname = "OBJECT_OT_volume_add";

  /* API callbacks. */
  ot->exec = object_volume_add_exec;
  ot->poll = ED_operator_objectmode;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  add_generic_props(ot, false);
}

/* Volume Import */

static wmOperatorStatus volume_import_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  bool imported = false;

  const char *blendfile_path = BLK_main_blendfile_path(bmain);
  ListBaseT<ImageFrameRange> ranges = ED_image_filesel_detect_sequences(
      blendfile_path, blendfile_path, op, false);
  for (ImageFrameRange &range : ranges) {
    char filename[FILE_MAX];
    BLD_path_split_file_part(range.filepath, filename, sizeof(filename));
    BLD_path_extension_strip(filename);

    Object *object = object_volume_add(C, op, filename);
    Volume *volume = id_cast<Volume *>(object->data);

    STRNCPY(volume->filepath, range.filepath);

    if (!BLK_volume_load(volume, bmain)) {
      BLK_reportf(op->reports,
                  RPT_WARNING,
                  "Volume \"%s\" failed to load: %s",
                  filename,
                  BLK_volume_grids_error_msg(volume));
      BLK_id_delete(bmain, &object->id);
      BLK_id_delete(bmain, &volume->id);
      continue;
    }
    if (BLK_volume_is_points_only(volume)) {
      BLK_reportf(op->reports,
                  RPT_WARNING,
                  "Volume \"%s\" contains points, only voxel grids are supported",
                  filename);
      BLK_id_delete(bmain, &object->id);
      BLK_id_delete(bmain, &volume->id);
      continue;
    }

    /* Set sequence parameters after trying to load the first frame, for file validation we want
     * to use a consistent frame rather than whatever corresponds to the current scene frame. */
    volume->is_sequence = (range.length > 1);
    volume->frame_duration = (volume->is_sequence) ? range.length : 0;
    volume->frame_start = 1;
    volume->frame_offset = (volume->is_sequence) ? range.offset - 1 : 0;

    if (BLK_volume_is_y_up(volume)) {
      object->rot[0] += M_PI_2;
    }

    BLK_volume_unload(volume);

    imported = true;

    range.frames.free_no_destruct();
  }
  ranges.free_no_destruct();

  return (imported) ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

static wmOperatorStatus volume_import_invoke(bContext *C,
                                             wmOperator *op,
                                             const wmEvent * /*event*/)
{
  if (BLR_struct_property_is_set(op->ptr, "filepath")) {
    return volume_import_exec(C, op);
  }

  BLR_string_set(op->ptr, "filepath", U.textudir);
  WM_event_add_fileselect(C, op);

  return OPERATOR_RUNNING_MODAL;
}

void OBJECT_OT_volume_import(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Import OpenVDB Volume";
  ot->description = "Import OpenVDB volume file";
  ot->idname = "OBJECT_OT_volume_import";

  /* API callbacks. */
  ot->exec = volume_import_exec;
  ot->invoke = volume_import_invoke;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  /* properties */
  WM_operator_properties_filesel(ot,
                                 FILE_TYPE_FOLDER | FILE_TYPE_VOLUME,
                                 FILE_SPECIAL,
                                 FILE_OPENFILE,
                                 WM_FILESEL_FILEPATH | WM_FILESEL_DIRECTORY | WM_FILESEL_FILES |
                                     WM_FILESEL_RELPATH,
                                 FILE_DEFAULTDISPLAY,
                                 FILE_SORT_DEFAULT);

  BLR_def_boolean(
      ot->srna,
      "use_sequence_detection",
      true,
      "Detect Sequences",
      "Automatically detect animated sequences in selected volume files (based on file names)");

  add_generic_props(ot, false);
}

}  // namespace blinder::ed::object

/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editor/io
 */

#include <fmt/format.h>

#include "BLD_path_utils.hh"
#include "BLD_string.hh"

#include "BLDT_translation.hh"

#include "BLK_context.hh"
#include "BLK_main.hh"

#include "BLD_space_types.h"

#include "BLR_access.hh"
#include "BLR_prototypes.hh"

#include "WM_api.hh"

#include "io_utils.hh"

namespace blinder::ed::io {

wmOperatorStatus filesel_drop_import_invoke(bContext *C, wmOperator *op, const wmEvent * /*event*/)
{

  PropertyRNA *filepath_prop = BLR_struct_find_property(op->ptr, "filepath");
  PropertyRNA *directory_prop = BLR_struct_find_property(op->ptr, "directory");
  if ((filepath_prop && BLR_property_is_set(op->ptr, filepath_prop)) ||
      (directory_prop && BLR_property_is_set(op->ptr, directory_prop)))
  {
    std::string title;
    PropertyRNA *files_prop = BLR_struct_find_property(op->ptr, "files");
    if (directory_prop && files_prop) {
      const auto files = paths_from_operator_properties(op->ptr);
      if (files.size() == 1) {
        title = files[0];
      }
      else {
        title = fmt::format(fmt::runtime(TIP_("Import {} files")), files.size());
      }
    }
    else {
      char filepath[FILE_MAX];
      BLR_string_get(op->ptr, "filepath", filepath);
      title = filepath;
    }
    return WM_operator_props_dialog_popup(
        C, op, 350, std::move(title), WM_operatortype_name(op->type, op->ptr));
  }

  WM_event_add_fileselect(C, op);
  return OPERATOR_RUNNING_MODAL;
}

bool poll_file_object_drop(const bContext *C, bke::FileHandlerType * /*fh*/)
{
  View3D *v3d = CTX_wm_view3d(C);
  SpaceOutliner *space_outliner = CTX_wm_space_outliner(C);
  ARegion *region = CTX_wm_region(C);
  if (!region || region->regiontype != RGN_TYPE_WINDOW) {
    return false;
  }
  if (v3d) {
    return true;
  }
  if (space_outliner && space_outliner->outlinevis == SO_VIEW_LAYER) {
    return true;
  }
  return false;
}

Vector<std::string> paths_from_operator_properties(PointerRNA *ptr)
{
  Vector<std::string> paths;
  PropertyRNA *directory_prop = BLR_struct_find_property(ptr, "directory");
  PropertyRNA *relative_path_prop = BLR_struct_find_property(ptr, "relative_path");
  const bool is_relative_path = relative_path_prop ?
                                    BLR_property_boolean_get(ptr, relative_path_prop) :
                                    false;
  if (BLR_property_is_set(ptr, directory_prop)) {
    char directory[FILE_MAX], name[FILE_MAX];

    BLR_string_get(ptr, "directory", directory);
    if (is_relative_path && !BLD_path_is_rel(directory)) {
      BLD_path_rel(directory, BLK_main_blendfile_path_from_global());
    }

    PropertyRNA *files_prop = BLR_struct_find_collection_property_check(
        *ptr, "files", BLR_OperatorFileListElement);

    BLD_assert(files_prop);

    BLR_PROP_BEGIN (ptr, file_ptr, files_prop) {
      BLR_string_get(&file_ptr, "name", name);
      char path[FILE_MAX];
      BLD_path_join(path, sizeof(path), directory, name);
      BLD_path_normalize(path);
      paths.append_non_duplicates(path);
    }
    BLR_PROP_END;
  }
  PropertyRNA *filepath_prop = BLR_struct_find_property(ptr, "filepath");
  if (filepath_prop && BLR_property_is_set(ptr, filepath_prop)) {
    char filepath[FILE_MAX];
    BLR_string_get(ptr, "filepath", filepath);
    if (is_relative_path && !BLD_path_is_rel(filepath)) {
      BLD_path_rel(filepath, BLK_main_blendfile_path_from_global());
    }
    paths.append_non_duplicates(filepath);
  }
  return paths;
}

void paths_to_operator_properties(PointerRNA *ptr, const Span<std::string> paths)
{
  char dir[FILE_MAX];
  BLD_path_split_dir_part(paths[0].c_str(), dir, sizeof(dir));
  BLR_string_set(ptr, "directory", dir);

  BLR_collection_clear(ptr, "files");
  for (const auto &path : paths) {
    char file[FILE_MAX];
    STRNCPY(file, path.c_str());
    BLD_path_rel(file, dir);

    PointerRNA itemptr{};
    BLR_collection_add(ptr, "files", &itemptr);
    BLD_assert_msg(BLD_path_is_rel(file), "Expected path to be relative (start with '//')");
    BLR_string_set(&itemptr, "name", file + 2);
  }
}

}  // namespace blinder::ed::io

/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_meta_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "MEM_guardedalloc.h"

#  include "BLD_listbase.hh"
#  include "BLD_math_rotation_c.hh"
#  include "BLD_math_vector_c.hh"

#  include "BLD_object_types.h"
#  include "BLD_scene_types.h"

#  include "BLK_main.hh"
#  include "BLK_mball.hh"
#  include "BLK_scene.hh"

#  include "DEG_depsgraph.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

namespace blinder {

static int rna_Meta_texspace_editable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  MetaBall *mb = static_cast<MetaBall *>(ptr->data);
  return (mb->texspace_flag & MB_TEXSPACE_FLAG_AUTO) ? 0 : int(PROP_EDITABLE);
}

static void rna_Meta_texspace_location_get(PointerRNA *ptr, float *values)
{
  MetaBall *mb = static_cast<MetaBall *>(ptr->data);

  /* tex_space_mball() needs object.. ugh */

  copy_v3_v3(values, mb->texspace_location);
}

static void rna_Meta_texspace_location_set(PointerRNA *ptr, const float *values)
{
  MetaBall *mb = static_cast<MetaBall *>(ptr->data);

  copy_v3_v3(mb->texspace_location, values);
}

static void rna_Meta_texspace_size_get(PointerRNA *ptr, float *values)
{
  MetaBall *mb = static_cast<MetaBall *>(ptr->data);

  /* tex_space_mball() needs object.. ugh */

  copy_v3_v3(values, mb->texspace_size);
}

static void rna_Meta_texspace_size_set(PointerRNA *ptr, const float *values)
{
  MetaBall *mb = static_cast<MetaBall *>(ptr->data);

  copy_v3_v3(mb->texspace_size, values);
}

static void rna_MetaBall_redraw_data(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  DEG_id_tag_update(id, ID_RECALC_SYNC_TO_EVAL);
  WM_main_add_notifier(NC_GEOM | ND_DATA, id);
}

static void rna_MetaBall_update_data(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  MetaBall *mb = id_cast<MetaBall *>(ptr->owner_id);

  /* NOTE: The check on the number of users allows to avoid many repetitive (slow) updates in some
   * cases, like e.g. importers. Calling `BLK_mball_properties_copy` on an obdata with no users
   * would be meaningless anyway, as by definition it would not be used by any object, so not part
   * of any meta-ball group. */
  if (mb->id.us > 0) {
    BLK_mball_properties_copy(bmain, mb);

    DEG_id_tag_update(&mb->id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, mb);
  }
}

static void rna_MetaBall_update_rotation(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  MetaElem *ml = static_cast<MetaElem *>(ptr->data);
  normalize_qt(ml->quat);
  rna_MetaBall_update_data(bmain, scene, ptr);
}

static MetaElem *rna_MetaBall_elements_new(MetaBall *mb, int type)
{
  MetaElem *ml = BLK_mball_element_add(mb, type);

  /* cheating way for importers to avoid slow updates */
  if (mb->id.us > 0) {
    DEG_id_tag_update(&mb->id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, &mb->id);
  }

  return ml;
}

static void rna_MetaBall_elements_remove(MetaBall *mb, ReportList *reports, PointerRNA *ml_ptr)
{
  MetaElem *ml = static_cast<MetaElem *>(ml_ptr->data);

  if (BLD_remlink_safe(&mb->elems, ml) == false) {
    BLK_reportf(
        reports, RPT_ERROR, "Metaball '%s' does not contain spline given", mb->id.name + 2);
    return;
  }

  MEM_delete(ml);
  ml_ptr->invalidate();

  /* cheating way for importers to avoid slow updates */
  if (mb->id.us > 0) {
    DEG_id_tag_update(&mb->id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, &mb->id);
  }
}

static void rna_MetaBall_elements_clear(MetaBall *mb)
{
  mb->elems.free_no_destruct();

  /* cheating way for importers to avoid slow updates */
  if (mb->id.us > 0) {
    DEG_id_tag_update(&mb->id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, &mb->id);
  }
}

static bool rna_Meta_is_editmode_get(PointerRNA *ptr)
{
  MetaBall *mb = id_cast<MetaBall *>(ptr->owner_id);
  return (mb->editelems != nullptr);
}

static std::optional<std::string> rna_MetaElement_path(const PointerRNA *ptr)
{
  const MetaBall *mb = id_cast<MetaBall *>(ptr->owner_id);
  const MetaElem *ml = static_cast<MetaElem *>(ptr->data);
  int index = -1;

  if (mb->editelems) {
    index = BLD_findindex(mb->editelems, ml);
  }
  if (index == -1) {
    index = BLD_findindex(&mb->elems, ml);
  }
  if (index == -1) {
    return std::nullopt;
  }

  return fmt::format("elements[{}]", index);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_metaelement(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MetaElement", nullptr);
  BLR_def_struct_sdna(srna, "MetaElem");
  BLR_def_struct_ui_text(srna, "Metaball Element", "Blobby element in a metaball data-block");
  BLR_def_struct_path_func(srna, "rna_MetaElement_path");
  BLR_def_struct_ui_icon(srna, ICON_OUTLINER_DATA_META);

  /* enums */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_metaelem_type_items);
  BLR_def_property_ui_text(prop, "Type", "Metaball type");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  /* number values */
  prop = BLR_def_property(srna, "co", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Location", "");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_QUATERNION);
  BLR_def_property_float_sdna(prop, nullptr, "quat");
  BLR_def_property_ui_text(prop, "Rotation", "Normalized quaternion rotation");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_rotation");

  prop = BLR_def_property(srna, "radius", PROP_FLOAT, PROP_UNSIGNED | PROP_UNIT_LENGTH);
  BLR_def_property_float_sdna(prop, nullptr, "rad");
  BLR_def_property_ui_text(prop, "Radius", "");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "size_x", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "expx");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_ui_text(
      prop, "Size X", "Size of element, use of components depends on element type");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "size_y", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "expy");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_ui_text(
      prop, "Size Y", "Size of element, use of components depends on element type");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "size_z", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "expz");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_ui_text(
      prop, "Size Z", "Size of element, use of components depends on element type");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "stiffness", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "s");
  BLR_def_property_range(prop, 0.0f, 10.0f);
  BLR_def_property_ui_text(prop, "Stiffness", "Stiffness defines how much of the element to fill");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  /* flags */
  prop = BLR_def_property(srna, "use_negative", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MB_NEGATIVE);
  BLR_def_property_ui_text(prop, "Negative", "Set metaball as negative one");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "use_scale_stiffness", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", MB_SCALE_RAD);
  BLR_def_property_ui_text(prop, "Scale Stiffness", "Scale stiffness instead of radius");
  BLR_def_property_update(prop, 0, "rna_MetaBall_redraw_data");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", 1); /* SELECT */
  BLR_def_property_ui_text(prop, "Select", "Select element");
  BLR_def_property_update(prop, 0, "rna_MetaBall_redraw_data");

  prop = BLR_def_property(srna, "hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MB_HIDE);
  BLR_def_property_ui_text(prop, "Hide", "Hide element");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  static const EnumPropertyItem element_kernel_items[] = {
      {MB_KERNEL_DEFAULT, "DEFAULT", 0, "Default", "Use the metaball object's kernel"},
      {MB_KERNEL_BLINN, "BLINN", 0, "Blinn", "Blinn Gaussian with a smooth cutoff"},
      {MB_KERNEL_WYVILL, "WYVILL", 0, "Wyvill", "Wyvill degree-six soft-object polynomial"},
      {MB_KERNEL_LINKS, "LINKS", 0, "Links", "Nishimura / Links piecewise quadratic"},
      {MB_KERNEL_HART, "HART", 0, "Hart", "Hart quintic kernel"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  prop = BLR_def_property(srna, "kernel", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "kernel");
  BLR_def_property_enum_items(prop, element_kernel_items);
  BLR_def_property_ui_text(prop, "Kernel", "Field kernel for this element");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");
}

/* mball.elements */
static void rna_def_metaball_elements(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "MetaBallElements");
  srna = BLR_def_struct(brna, "MetaBallElements", nullptr);
  BLR_def_struct_sdna(srna, "MetaBall");
  BLR_def_struct_ui_text(srna, "Metaball Elements", "Collection of metaball elements");

  func = BLR_def_function(srna, "new", "rna_MetaBall_elements_new");
  BLR_def_function_ui_description(func, "Add a new element to the metaball");
  BLR_def_enum(func,
               "type",
               rna_enum_metaelem_type_items,
               MB_BALL,
               "",
               "Type for the new metaball element");
  parm = BLR_def_pointer(func, "element", "MetaElement", "", "The newly created metaball element");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_MetaBall_elements_remove");
  BLR_def_function_ui_description(func, "Remove an element from the metaball");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "element", "MetaElement", "", "The element to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  func = BLR_def_function(srna, "clear", "rna_MetaBall_elements_clear");
  BLR_def_function_ui_description(func, "Remove all elements from the metaball");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "lastelem");
  BLR_def_property_ui_text(prop, "Active Element", "Last selected element");
}

static void rna_def_metaball(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  static const EnumPropertyItem prop_update_items[] = {
      {MB_UPDATE_ALWAYS, "UPDATE_ALWAYS", 0, "Always", "While editing, update metaball always"},
      {MB_UPDATE_HALFRES,
       "HALFRES",
       0,
       "Half",
       "While editing, update metaball in half resolution"},
      {MB_UPDATE_FAST, "FAST", 0, "Fast", "While editing, update metaball without polygonization"},
      {MB_UPDATE_NEVER, "NEVER", 0, "Never", "While editing, don't update metaball at all"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MetaBall", "ID");
  BLR_def_struct_ui_text(srna, "MetaBall", "Metaball data-block to define blobby surfaces");
  BLR_def_struct_ui_icon(srna, ICON_META_DATA);

  prop = BLR_def_property(srna, "elements", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "elems", nullptr);
  BLR_def_property_struct_type(prop, "MetaElement");
  BLR_def_property_ui_text(prop, "Elements", "Metaball elements");
  rna_def_metaball_elements(brna, prop);

  /* enums */
  prop = BLR_def_property(srna, "update_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, prop_update_items);
  BLR_def_property_ui_text(prop, "Update", "Metaball edit update behavior");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  /* number values */
  prop = BLR_def_property(srna, "resolution", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "wiresize");
  BLR_def_property_range(prop, 0.005f, 10000.0f);
  BLR_def_property_ui_range(prop, 0.05f, 1000.0f, 2.5f, 3);
  BLR_def_property_ui_text(prop, "Viewport Size", "Polygonization resolution in the 3D viewport");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "render_resolution", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "rendersize");
  BLR_def_property_range(prop, 0.005f, 10000.0f);
  BLR_def_property_ui_range(prop, 0.025f, 1000.0f, 2.5f, 3);
  BLR_def_property_ui_text(prop, "Render Size", "Polygonization resolution in rendering");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "threshold", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "thresh");
  BLR_def_property_range(prop, 0.0f, 5.0f);
  BLR_def_property_ui_text(prop, "Threshold", "Influence of metaball elements");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  static const EnumPropertyItem object_kernel_items[] = {
      {MB_KERNEL_DEFAULT, "DEFAULT", 0, "Default", "Historical cubic falloff"},
      {MB_KERNEL_BLINN, "BLINN", 0, "Blinn", "Blinn Gaussian with a smooth cutoff"},
      {MB_KERNEL_WYVILL, "WYVILL", 0, "Wyvill", "Wyvill degree-six soft-object polynomial"},
      {MB_KERNEL_LINKS, "LINKS", 0, "Links", "Nishimura / Links piecewise quadratic"},
      {MB_KERNEL_HART, "HART", 0, "Hart", "Hart quintic kernel"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  prop = BLR_def_property(srna, "kernel", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "kernel");
  BLR_def_property_enum_items(prop, object_kernel_items);
  BLR_def_property_ui_text(
      prop, "Kernel", "Default field kernel for elements that do not set their own");
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  /* texture space */
  prop = BLR_def_property(srna, "use_auto_texspace", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "texspace_flag", MB_TEXSPACE_FLAG_AUTO);
  BLR_def_property_ui_text(
      prop,
      "Auto Texture Space",
      "Adjust active object's texture space automatically when transforming object");

  prop = BLR_def_property(srna, "texspace_location", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Texture Space Location", "Texture space location");
  BLR_def_property_editable_func(prop, "rna_Meta_texspace_editable");
  BLR_def_property_float_funcs(
      prop, "rna_Meta_texspace_location_get", "rna_Meta_texspace_location_set", nullptr);
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  prop = BLR_def_property(srna, "texspace_size", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_array(prop, 3);
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(prop, "Texture Space Size", "Texture space size");
  BLR_def_property_editable_func(prop, "rna_Meta_texspace_editable");
  BLR_def_property_float_funcs(
      prop, "rna_Meta_texspace_size_get", "rna_Meta_texspace_size_set", nullptr);
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");

  /* not supported yet */
#  if 0
  prop = BLR_def_property(srna, "texspace_rot", PROP_FLOAT, PROP_EULER);
  BLR_def_property_float(prop, nullptr, "rot");
  BLR_def_property_ui_text(prop, "Texture Space Rotation", "Texture space rotation");
  BLR_def_property_editable_func(prop, "rna_Meta_texspace_editable");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, 0, "rna_MetaBall_update_data");
#  endif

  /* materials */
  prop = BLR_def_property(srna, "materials", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "mat", "totcol");
  BLR_def_property_struct_type(prop, "Material");
  BLR_def_property_ui_text(prop, "Materials", "");
  BLR_def_property_srna(prop, "IDMaterials"); /* see rna_ID.cc */
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_IDMaterials_assign_int");

  prop = BLR_def_property(srna, "is_editmode", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_Meta_is_editmode_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Is Editmode", "True when used in editmode");

  /* anim */
  rna_def_animdata_common(srna);

  BLR_api_meta(srna);
}

void BLR_def_meta(BlenderRNA *brna)
{
  rna_def_metaelement(brna);
  rna_def_metaball(brna);
}

}  // namespace blinder

#endif

/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "BLD_brush_types.h"

#  include "BLD_listbase.hh"
#  include "BLD_math_color_c.hh"

#  include "BLK_library.hh"
#  include "BLK_paint.hh"
#  include "BLK_report.hh"

namespace blinder {

static PaletteColor *rna_Palette_color_new(Palette *palette)
{
  if (!ID_IS_EDITABLE(palette) || ID_IS_OVERRIDE_LIBRARY(palette)) {
    return nullptr;
  }

  PaletteColor *color = BLK_palette_color_add(palette);
  return color;
}

static void rna_Palette_color_remove(Palette *palette, ReportList *reports, PointerRNA *color_ptr)
{
  if (!ID_IS_EDITABLE(palette) || ID_IS_OVERRIDE_LIBRARY(palette)) {
    return;
  }

  PaletteColor *color = static_cast<PaletteColor *>(color_ptr->data);

  if (BLD_findindex(&palette->colors, color) == -1) {
    BLK_reportf(
        reports, RPT_ERROR, "Palette '%s' does not contain color given", palette->id.name + 2);
    return;
  }

  BLK_palette_color_remove(palette, color);

  color_ptr->invalidate();
}

static void rna_Palette_color_clear(Palette *palette)
{
  if (!ID_IS_EDITABLE(palette) || ID_IS_OVERRIDE_LIBRARY(palette)) {
    return;
  }

  BLK_palette_clear(palette);
}

static void rna_PaletteColor_color_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  /* For forward compatibility. */
  PaletteColor *color = static_cast<PaletteColor *>(ptr->data);
  BLK_palette_color_sync_legacy(color);
}

static PointerRNA rna_Palette_active_color_get(PointerRNA *ptr)
{
  Palette *palette = static_cast<Palette *>(ptr->data);
  PaletteColor *color;

  color = static_cast<PaletteColor *>(BLD_findlink(&palette->colors, palette->active_color));

  if (color) {
    return BLR_pointer_create_with_parent(*ptr, BLR_PaletteColor, color);
  }

  return {};
}

static void rna_Palette_active_color_set(PointerRNA *ptr,
                                         PointerRNA value,
                                         ReportList * /*reports*/)
{
  Palette *palette = static_cast<Palette *>(ptr->data);
  const PaletteColor *color = static_cast<const PaletteColor *>(value.data);

  /* -1 is ok for an unset index */
  if (color == nullptr) {
    palette->active_color = -1;
  }
  else {
    palette->active_color = BLD_findindex(&palette->colors, color);
  }
}

}  // namespace blinder

#else

namespace blinder {

/* palette.colors */
static void rna_def_palettecolors(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "PaletteColors");
  srna = BLR_def_struct(brna, "PaletteColors", nullptr);
  BLR_def_struct_sdna(srna, "Palette");
  BLR_def_struct_ui_text(srna, "Palette Splines", "Collection of palette colors");

  func = BLR_def_function(srna, "new", "rna_Palette_color_new");
  BLR_def_function_ui_description(func, "Add a new color to the palette");
  parm = BLR_def_pointer(func, "color", "PaletteColor", "", "The newly created color");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Palette_color_remove");
  BLR_def_function_ui_description(func, "Remove a color from the palette");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "color", "PaletteColor", "", "The color to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  func = BLR_def_function(srna, "clear", "rna_Palette_color_clear");
  BLR_def_function_ui_description(func, "Remove all colors from the palette");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "PaletteColor");
  BLR_def_property_pointer_funcs(
      prop, "rna_Palette_active_color_get", "rna_Palette_active_color_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Palette Color", "");
}

static void rna_def_palettecolor(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "PaletteColor", nullptr);
  BLR_def_struct_ui_text(srna, "Palette Color", "");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color", "");
  BLR_def_property_update(prop, NC_SCENE | ND_TOOLSETTINGS, "rna_PaletteColor_color_update");

  prop = BLR_def_property(srna, "strength", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "value");
  BLR_def_property_ui_text(prop, "Value", "");
  BLR_def_property_update(prop, NC_SCENE | ND_TOOLSETTINGS, nullptr);

  prop = BLR_def_property(srna, "weight", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "value");
  BLR_def_property_ui_text(prop, "Weight", "");
  BLR_def_property_update(prop, NC_SCENE | ND_TOOLSETTINGS, nullptr);
}

static void rna_def_palette(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Palette", "ID");
  BLR_def_struct_ui_text(srna, "Palette", "");
  BLR_def_struct_ui_icon(srna, ICON_COLOR);

  prop = BLR_def_property(srna, "colors", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "PaletteColor");
  rna_def_palettecolors(brna, prop);
}

void BLR_def_palette(BlenderRNA *brna)
{
  /* *** Non-Animated *** */
  BLR_define_animate_sdna(false);
  rna_def_palettecolor(brna);
  rna_def_palette(brna);
  BLR_define_animate_sdna(true);
}

}  // namespace blinder

#endif

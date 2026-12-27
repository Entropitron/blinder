/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs and enums for removed dynamic paint subsystem.
 */

#include "BLD_dynamicpaint_types.h"
#include "BLD_modifier_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "rna_internal.hh"

namespace blinder {

const EnumPropertyItem rna_enum_prop_dynamicpaint_type_items[] = {
    {MOD_DYNAMICPAINT_TYPE_CANVAS, "CANVAS", 0, "Canvas", ""},
    {MOD_DYNAMICPAINT_TYPE_BRUSH, "BRUSH", 0, "Brush", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifndef BLR_RUNTIME

namespace blinder {

static void def_dp_struct(BlenderRNA *brna, const char *name, const char *sdna)
{
  StructRNA *srna = BLR_def_struct(brna, name, nullptr);
  BLR_def_struct_sdna(srna, sdna);
}

void BLR_def_dynamic_paint(BlenderRNA *brna)
{
  def_dp_struct(brna, "DynamicPaintSurfaces", "DynamicPaintCanvasSettings");
  def_dp_struct(brna, "DynamicPaintSurface", "DynamicPaintSurface");
  def_dp_struct(brna, "DynamicPaintCanvasSettings", "DynamicPaintCanvasSettings");
  def_dp_struct(brna, "DynamicPaintBrushSettings", "DynamicPaintBrushSettings");
}

}  // namespace blinder

#endif

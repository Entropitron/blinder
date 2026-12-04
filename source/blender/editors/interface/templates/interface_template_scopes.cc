/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 */

#include "BLI_string_ref.hh"

#include "BLD_color_types.h"

#include "BLR_access.hh"
#include "BLR_prototypes.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"

namespace blinder::ui {

/* -------------------------------------------------------------------- */
/** \name Histogram Template
 * \{ */

void template_histogram(Layout *layout, PointerRNA *ptr, const StringRefNull propname)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname.c_str());

  if (!prop || BLR_property_type(prop) != PROP_POINTER) {
    return;
  }

  const PointerRNA cptr = BLR_property_pointer_get(ptr, prop);
  if (!cptr || !BLR_struct_is_a(cptr.type, BLR_Histogram)) {
    return;
  }
  Histogram *hist = static_cast<Histogram *>(cptr.data);

  if (hist->height < UI_UNIT_Y) {
    hist->height = UI_UNIT_Y;
  }
  else if (hist->height > UI_UNIT_Y * 20) {
    hist->height = UI_UNIT_Y * 20;
  }

  Layout &col = layout->column(true);
  Block *block = col.block();

  uiDefBut(block, ButtonType::Histogram, "", 0, 0, UI_UNIT_X * 10, hist->height, hist, 0, 0, "");

  /* Resize grip. */
  uiDefIconButV(block,
                ButtonType::Grip,
                ICON_GRIP,
                0,
                0,
                UI_UNIT_X * 10,
                short(UI_UNIT_Y * 0.3f),
                &hist->height,
                UI_UNIT_Y,
                UI_UNIT_Y * 20.0f,
                "");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Waveform Template
 * \{ */

void template_waveform(Layout *layout, PointerRNA *ptr, const StringRefNull propname)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname.c_str());

  if (!prop || BLR_property_type(prop) != PROP_POINTER) {
    return;
  }

  const PointerRNA cptr = BLR_property_pointer_get(ptr, prop);
  if (!cptr || !BLR_struct_is_a(cptr.type, BLR_Scopes)) {
    return;
  }
  Scopes *scopes = static_cast<Scopes *>(cptr.data);

  Layout &col = layout->column(true);
  Block *block = col.block();

  if (scopes->wavefrm_height < UI_UNIT_Y) {
    scopes->wavefrm_height = UI_UNIT_Y;
  }
  else if (scopes->wavefrm_height > UI_UNIT_Y * 20) {
    scopes->wavefrm_height = UI_UNIT_Y * 20;
  }

  uiDefBut(block,
           ButtonType::Waveform,
           "",
           0,
           0,
           UI_UNIT_X * 10,
           scopes->wavefrm_height,
           scopes,
           0,
           0,
           "");

  /* Resize grip. */
  uiDefIconButV(block,
                ButtonType::Grip,
                ICON_GRIP,
                0,
                0,
                UI_UNIT_X * 10,
                short(UI_UNIT_Y * 0.3f),
                &scopes->wavefrm_height,
                UI_UNIT_Y,
                UI_UNIT_Y * 20.0f,
                "");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Vector-Scope Template
 * \{ */

void template_vectorscope(Layout *layout, PointerRNA *ptr, const StringRefNull propname)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname.c_str());

  if (!prop || BLR_property_type(prop) != PROP_POINTER) {
    return;
  }

  const PointerRNA cptr = BLR_property_pointer_get(ptr, prop);
  if (!cptr || !BLR_struct_is_a(cptr.type, BLR_Scopes)) {
    return;
  }
  Scopes *scopes = static_cast<Scopes *>(cptr.data);

  if (scopes->vecscope_height < UI_UNIT_Y) {
    scopes->vecscope_height = UI_UNIT_Y;
  }
  else if (scopes->vecscope_height > UI_UNIT_Y * 20) {
    scopes->vecscope_height = UI_UNIT_Y * 20;
  }

  Layout &col = layout->column(true);
  Block *block = col.block();

  uiDefBut(block,
           ButtonType::Vectorscope,
           "",
           0,
           0,
           UI_UNIT_X * 10,
           scopes->vecscope_height,
           scopes,
           0,
           0,
           "");

  /* Resize grip. */
  uiDefIconButV(block,
                ButtonType::Grip,
                ICON_GRIP,
                0,
                0,
                UI_UNIT_X * 10,
                short(UI_UNIT_Y * 0.3f),
                &scopes->vecscope_height,
                UI_UNIT_Y,
                UI_UNIT_Y * 20.0f,
                "");
}

/** \} */

}  // namespace blinder::ui

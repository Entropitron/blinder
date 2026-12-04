/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 */

#include "BLK_context.hh"

#include "BLR_access.hh"
#include "BLR_prototypes.hh"

#include "WM_api.hh"

#include "UI_interface_layout.hh"
#include "interface_intern.hh"

namespace blinder::ui {

static void keymap_item_modified(bContext * /*C*/, void *kmi_p, void * /*unused*/)
{
  wmKeyMapItem *kmi = static_cast<wmKeyMapItem *>(kmi_p);
  WM_keyconfig_update_tag(nullptr, kmi);
  U.runtime.is_dirty = true;
}

static void template_keymap_item_properties(Layout &layout, const char *title, PointerRNA *ptr)
{
  layout.separator();

  if (title) {
    layout.label(title, ICON_NONE);
  }

  Layout &flow = layout.column_flow(2, false);

  BLR_STRUCT_BEGIN_SKIP_RNA_TYPE (ptr, prop) {
    const bool is_set = BLR_property_is_set(ptr, prop);
    Button *but;

    /* recurse for nested properties */
    if (BLR_property_type(prop) == PROP_POINTER) {
      PointerRNA propptr = BLR_property_pointer_get(ptr, prop);

      if (propptr && BLR_struct_is_a(propptr.type, BLR_OperatorProperties)) {
        const char *name = BLR_property_ui_name(prop);
        template_keymap_item_properties(layout, name, &propptr);
        continue;
      }
    }

    Layout &box = flow.box();
    box.active_set(is_set);
    Layout &row = box.row(false);

    /* property value */
    row.prop(ptr, prop, -1, 0, UI_ITEM_NONE, std::nullopt, ICON_NONE);

    if (is_set) {
      /* unset operator */
      Block *block = row.block();
      block_emboss_set(block, EmbossType::None);
      but = uiDefIconButO(block,
                          ButtonType::But,
                          "UI_OT_unset_property_button",
                          wm::OpCallContext::ExecDefault,
                          ICON_X,
                          0,
                          0,
                          UI_UNIT_X,
                          UI_UNIT_Y,
                          std::nullopt);
      but->rnapoin = *ptr;
      but->rnaprop = prop;
      block_emboss_set(block, EmbossType::Emboss);
    }
  }
  BLR_STRUCT_END;
}

void uiTemplateKeymapItemProperties(Layout *layout, PointerRNA *ptr)
{
  PointerRNA propptr = BLR_pointer_get(ptr, "properties");

  if (propptr) {
    Block *block = layout->block();
    const int old_but_count = layout->block()->buttons_ptrs.size();

    WM_operator_properties_sanitize(&propptr, false);
    template_keymap_item_properties(*layout, nullptr, &propptr);
    if (old_but_count < 0) {
      return;
    }
    /* attach callbacks to compensate for missing properties update,
     * we don't know which keymap (item) is being modified there */
    for (Button &but : block->buttons() | std::views::drop(old_but_count)) {
      /* operator buttons may store props for use (file selector, #36492) */
      if (but.rnaprop) {
        button_func_set(&but, keymap_item_modified, ptr->data, nullptr);

        /* Otherwise the keymap will be re-generated which we're trying to edit,
         * see: #47685 */
        button_flag_enable(&but, BUT_UPDATE_DELAY);
      }
    }
  }
}

}  // namespace blinder::ui

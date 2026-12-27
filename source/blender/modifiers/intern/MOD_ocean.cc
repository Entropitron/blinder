/* SPDX-FileCopyrightText: Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup modifiers
 */

#include "BLD_color_types.hh"
#include "BLD_math_base_c.hh"
#include "BLD_task_c.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLD_customdata_types.h"
#include "BLD_mesh_types.h"
#include "BLD_meshdata_types.h"
#include "BLD_modifier_types.h"
#include "BLD_object_types.h"
#include "BLD_screen_types.h"

#include "BLK_attribute.h"
#include "BLK_attribute.hh"
#include "BLK_lib_id.hh"
#include "BLK_mesh.hh"
#include "BLK_modifier.hh"
#include "BLK_ocean.h"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

#include "BLR_access.hh"
#include "BLR_prototypes.hh"

#include "WM_types.hh" /* For UI free bake operator. */

#include "DEG_depsgraph_query.hh"

#include "MOD_ui_common.hh"

namespace blinder {


/* Modifier Code */

static void init_data(ModifierData *md)
{
  UNUSED_VARS(md);
}

static void free_data(ModifierData *md)
{
  /* unused */
  (void)md;
}

static void copy_data(const ModifierData *md, ModifierData *target, const int flag)
{
  /* unused */
  (void)md;
  (void)target;
  (void)flag;
}

static void required_data_mask(ModifierData * /*md*/, CustomData_MeshMasks * /*r_cddata_masks*/) {}

static Mesh *doOcean(ModifierData * /*md*/, const ModifierEvalContext * /*ctx*/, Mesh *mesh)
{
  return mesh;
}

static Mesh *modify_mesh(ModifierData *md, const ModifierEvalContext *ctx, Mesh *mesh)
{
  return doOcean(md, ctx, mesh);
}
// #define WITH_OCEANSIM
static void panel_draw(const bContext * /*C*/, Panel *panel)
{
  ui::Layout &layout = *panel->layout;
  layout.label(RPT_("Built without Ocean modifier"), ICON_NONE);
}


static void panel_register(ARegionType *region_type)
{
  PanelType *panel_type = modifier_panel_register(region_type, eModifierType_Ocean, panel_draw);
  UNUSED_VARS(panel_type);
}

static void blend_read(BlendDataReader * /*reader*/, ModifierData *md)
{
  OceanModifierData *omd = reinterpret_cast<OceanModifierData *>(md);
  omd->oceancache = nullptr;
  omd->ocean = nullptr;
}

ModifierTypeInfo modifierType_Ocean = {
    /*idname*/ "Ocean",
    /*name*/ N_("Ocean"),
    /*struct_name*/ "OceanModifierData",
    /*struct_size*/ sizeof(OceanModifierData),
    /*srna*/ &BLR_OceanModifier,
    /*type*/ ModifierTypeType::Constructive,
    /*flags*/ eModifierTypeFlag_AcceptsMesh | eModifierTypeFlag_SupportsEditmode |
        eModifierTypeFlag_EnableInEditmode,
    /*icon*/ ICON_MOD_OCEAN,

    /*copy_data*/ copy_data,
    /*deform_verts*/ nullptr,

    /*deform_matrices*/ nullptr,
    /*deform_verts_EM*/ nullptr,
    /*deform_matrices_EM*/ nullptr,
    /*modify_mesh*/ modify_mesh,
    /*modify_geometry_set*/ nullptr,

    /*init_data*/ init_data,
    /*required_data_mask*/ required_data_mask,
    /*free_data*/ free_data,
    /*is_disabled*/ nullptr,
    /*update_depsgraph*/ nullptr,
    /*depends_on_time*/ nullptr,
    /*depends_on_normals*/ nullptr,
    /*foreach_ID_link*/ nullptr,
    /*foreach_tex_link*/ nullptr,
    /*free_runtime_data*/ nullptr,
    /*panel_register*/ panel_register,
    /*blend_write*/ nullptr,
    /*blend_read*/ blend_read,
    /*foreach_cache*/ nullptr,
    /*foreach_working_space_color*/ nullptr,
};

}  // namespace blinder

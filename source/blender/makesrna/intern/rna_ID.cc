/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_ID.h"
#include "BLD_material_types.h"

#include "BLK_lib_id.hh"
#include "BLK_library.hh"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "UI_interface_c.hh"

#include "WM_types.hh"

#include "rna_internal.hh"

namespace blinder {

/* enum of ID-block types
 * NOTE: need to keep this in line with the other defines for these
 */
const EnumPropertyItem rna_enum_id_type_items[] = {
    {ID_AC, "ACTION", ICON_ACTION, "Action", ""},
    {ID_AR, "ARMATURE", ICON_ARMATURE_DATA, "Armature", ""},
    {ID_BR, "BRUSH", ICON_BRUSH_DATA, "Brush", ""},
    {ID_CF, "CACHEFILE", ICON_FILE, "Cache File", ""},
    {ID_CA, "CAMERA", ICON_CAMERA_DATA, "Camera", ""},
    {ID_GR, "COLLECTION", ICON_OUTLINER_COLLECTION, "Collection", ""},
    {ID_CU_LEGACY, "CURVE", ICON_CURVE_DATA, "Curve", ""},
    {ID_CV, "CURVES", ICON_CURVES_DATA, "Curves", ""},
    {ID_VF, "FONT", ICON_FONT_DATA, "Font", ""},
    {ID_GD_LEGACY, "GREASEPENCIL", ICON_GREASEPENCIL, "Grease Pencil", ""},
    {ID_GP, "GREASEPENCIL_V3", ICON_GREASEPENCIL, "Grease Pencil v3", ""},
    {ID_IM, "IMAGE", ICON_IMAGE_DATA, "Image", ""},
    {ID_KE, "KEY", ICON_SHAPEKEY_DATA, "Key", ""},
    {ID_LT, "LATTICE", ICON_LATTICE_DATA, "Lattice", ""},
    {ID_LI, "LIBRARY", ICON_LIBRARY_DATA_DIRECT, "Library", ""},
    {ID_LA, "LIGHT", ICON_LIGHT_DATA, "Light", ""},
    {ID_LP, "LIGHT_PROBE", ICON_LIGHTPROBE_SPHERE, "Light Probe", ""},
    {ID_LS, "LINESTYLE", ICON_LINE_DATA, "Line Style", ""},
    {ID_MSK, "MASK", ICON_MOD_MASK, "Mask", ""},
    {ID_MA, "MATERIAL", ICON_MATERIAL_DATA, "Material", ""},
    {ID_ME, "MESH", ICON_MESH_DATA, "Mesh", ""},
    {ID_MB, "META", ICON_META_DATA, "Metaball", ""},
    {ID_MC, "MOVIECLIP", ICON_TRACKER, "Movie Clip", ""},
    {ID_NT, "NODETREE", ICON_NODETREE, "Node Tree", ""},
    {ID_OB, "OBJECT", ICON_OBJECT_DATA, "Object", ""},
    {ID_PC, "PAINTCURVE", ICON_CURVE_BEZCURVE, "Paint Curve", ""},
    {ID_PAL, "PALETTE", ICON_COLOR, "Palette", ""},
    {ID_PA, "PARTICLE", ICON_PARTICLE_DATA, "Particle", ""},
    {ID_PT, "POINTCLOUD", ICON_POINTCLOUD_DATA, "Point Cloud", ""},
    {ID_SCE, "SCENE", ICON_SCENE_DATA, "Scene", ""},
    {ID_SCR, "SCREEN", ICON_WORKSPACE, "Screen", ""},
    {ID_SO, "SOUND", ICON_SOUND, "Sound", ""},
    {ID_SPK, "SPEAKER", ICON_SPEAKER, "Speaker", ""},
    {ID_TXT, "TEXT", ICON_TEXT, "Text", ""},
    {ID_TE, "TEXTURE", ICON_TEXTURE_DATA, "Texture", ""},
    {ID_VO, "VOLUME", ICON_VOLUME_DATA, "Volume", ""},
    {ID_WM, "WINDOWMANAGER", ICON_WINDOW, "Window Manager", ""},
    {ID_WS, "WORKSPACE", ICON_WORKSPACE, "Workspace", ""},
    {ID_WO, "WORLD", ICON_WORLD_DATA, "World", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_override_library_property_operation_items[] = {
    {LIBOVERRIDE_OP_NOOP,
     "NOOP",
     0,
     "No-Op",
     "Does nothing, prevents adding actual overrides (NOT USED)"},
    {LIBOVERRIDE_OP_REPLACE,
     "REPLACE",
     0,
     "Replace",
     "Replace value of reference by overriding one"},
    {LIBOVERRIDE_OP_ADD,
     "DIFF_ADD",
     0,
     "Differential",
     "Stores and apply difference between reference and local value (NOT USED)"},
    {LIBOVERRIDE_OP_SUBTRACT,
     "DIFF_SUB",
     0,
     "Differential",
     "Stores and apply difference between reference and local value (NOT USED)"},
    {LIBOVERRIDE_OP_MULTIPLY,
     "FACT_MULTIPLY",
     0,
     "Factor",
     "Stores and apply multiplication factor between reference and local value (NOT USED)"},
    {LIBOVERRIDE_OP_INSERT_AFTER,
     "INSERT_AFTER",
     0,
     "Insert After",
     "Insert a new item into collection after the one referenced in "
     "subitem_reference_name/_id or _index"},
    {LIBOVERRIDE_OP_INSERT_BEFORE,
     "INSERT_BEFORE",
     0,
     "Insert Before",
     "Insert a new item into collection before the one referenced in "
     "subitem_reference_name/_id or _index (NOT USED)"},
    {LIBOVERRIDE_OP_CUSTOM,
     "CUSTOM",
     0,
     "Custom",
     "Custom operation, specific to a RNA property, and handled through dedicated callbacks (used "
     "in specific cases, e.g. to handle data not actually exposed in RNA)"},
    {0, nullptr, 0, nullptr, nullptr},
};

/**
 * \note Uses #IDFilterEnumPropertyItem, not EnumPropertyItem, to support 64 bit items.
 */
const IDFilterEnumPropertyItem rna_enum_id_type_filter_items[] = {
    /* Datablocks */
    {FILTER_ID_AC, "filter_action", ICON_ACTION, "Actions", "Show Action data-blocks"},
    {FILTER_ID_AR,
     "filter_armature",
     ICON_ARMATURE_DATA,
     "Armatures",
     "Show Armature data-blocks"},
    {FILTER_ID_BR, "filter_brush", ICON_BRUSH_DATA, "Brushes", "Show Brushes data-blocks"},
    {FILTER_ID_CA, "filter_camera", ICON_CAMERA_DATA, "Cameras", "Show Camera data-blocks"},
    {FILTER_ID_CF, "filter_cachefile", ICON_FILE, "Cache Files", "Show Cache File data-blocks"},
    {FILTER_ID_CU_LEGACY, "filter_curve", ICON_CURVE_DATA, "Curves", "Show Curve data-blocks"},
    {FILTER_ID_GD_LEGACY,
     "filter_annotations",
     ICON_OUTLINER_DATA_GREASEPENCIL,
     "Annotations",
     "Show Annotation data-blocks"},
    {FILTER_ID_GP,
     "filter_grease_pencil",
     ICON_GREASEPENCIL,
     "Grease Pencil",
     "Show Grease Pencil data-blocks"},
    {FILTER_ID_GR, "filter_group", ICON_GROUP, "Collections", "Show Collection data-blocks"},
    {FILTER_ID_CV,
     "filter_curves",
     ICON_CURVES_DATA,
     "Hair Curves",
     "Show/hide Curves data-blocks"},
    {FILTER_ID_IM, "filter_image", ICON_IMAGE_DATA, "Images", "Show Image data-blocks"},
    {FILTER_ID_LA, "filter_light", ICON_LIGHT_DATA, "Lights", "Show Light data-blocks"},
    {FILTER_ID_LP,
     "filter_light_probe",
     ICON_OUTLINER_DATA_LIGHTPROBE,
     "Light Probes",
     "Show Light Probe data-blocks"},
    {FILTER_ID_LS,
     "filter_linestyle",
     ICON_LINE_DATA,
     "Freestyle Linestyles",
     "Show Freestyle's Line Style data-blocks"},
    {FILTER_ID_LT, "filter_lattice", ICON_LATTICE_DATA, "Lattices", "Show Lattice data-blocks"},
    {FILTER_ID_MA,
     "filter_material",
     ICON_MATERIAL_DATA,
     "Materials",
     "Show Material data-blocks"},
    {FILTER_ID_MB, "filter_metaball", ICON_META_DATA, "Metaballs", "Show Metaball data-blocks"},
    {FILTER_ID_MC,
     "filter_movie_clip",
     ICON_TRACKER,
     "Movie Clips",
     "Show Movie Clip data-blocks"},
    {FILTER_ID_ME, "filter_mesh", ICON_MESH_DATA, "Meshes", "Show Mesh data-blocks"},
    {FILTER_ID_MSK, "filter_mask", ICON_MOD_MASK, "Masks", "Show Mask data-blocks"},
    {FILTER_ID_NT, "filter_node_tree", ICON_NODETREE, "Node Trees", "Show Node Tree data-blocks"},
    {FILTER_ID_OB, "filter_object", ICON_OBJECT_DATA, "Objects", "Show Object data-blocks"},
    {FILTER_ID_PA,
     "filter_particle_settings",
     ICON_PARTICLE_DATA,
     "Particles Settings",
     "Show Particle Settings data-blocks"},
    {FILTER_ID_PAL, "filter_palette", ICON_COLOR, "Palettes", "Show Palette data-blocks"},
    {FILTER_ID_PC,
     "filter_paint_curve",
     ICON_CURVE_BEZCURVE,
     "Paint Curves",
     "Show Paint Curve data-blocks"},
    {FILTER_ID_PT,
     "filter_pointcloud",
     ICON_POINTCLOUD_DATA,
     "Point Clouds",
     "Show/hide Point Cloud data-blocks"},
    {FILTER_ID_SCE, "filter_scene", ICON_SCENE_DATA, "Scenes", "Show Scene data-blocks"},
    {FILTER_ID_SPK, "filter_speaker", ICON_SPEAKER, "Speakers", "Show Speaker data-blocks"},
    {FILTER_ID_SO, "filter_sound", ICON_SOUND, "Sounds", "Show Sound data-blocks"},
    {FILTER_ID_TE, "filter_texture", ICON_TEXTURE_DATA, "Textures", "Show Texture data-blocks"},
    {FILTER_ID_TXT, "filter_text", ICON_TEXT, "Texts", "Show Text data-blocks"},
    {FILTER_ID_VF, "filter_font", ICON_FONT_DATA, "Fonts", "Show Font data-blocks"},
    {FILTER_ID_VO, "filter_volume", ICON_VOLUME_DATA, "Volumes", "Show/hide Volume data-blocks"},
    {FILTER_ID_WO, "filter_world", ICON_WORLD_DATA, "Worlds", "Show World data-blocks"},
    {FILTER_ID_WS,
     "filter_work_space",
     ICON_WORKSPACE,
     "Workspaces",
     "Show workspace data-blocks"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include "BLD_anim_types.h"

#  include "BLI_listbase.hh"
#  include "BLI_math_base_c.hh"
#  include "BLI_string.hh"

#  include "BLDT_translation.hh"

#  include "BLO_readfile.hh"

#  include "BLK_anim_data.hh"
#  include "BLK_global.hh" /* XXX, remove me */
#  include "BLK_icons.hh"
#  include "BLK_idprop.hh"
#  include "BLK_asset.hh"
#  include "BLK_idtype.hh"
#  include "BLK_lib_override.hh"
#  include "BLK_lib_query.hh"
#  include "BLK_lib_remap.hh"
#  include "BLK_library.hh"
#  include "BLK_main_invariants.hh"
#  include "BLK_material.hh"
#  include "BLK_preview_image.hh"
#  include "BLK_vfont.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"


#  include "WM_api.hh"

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

namespace blinder {

void rna_ID_override_library_property_operation_refname_get(PointerRNA *ptr, char *value)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  strcpy(value, (opop->subitem_reference_name == nullptr) ? "" : opop->subitem_reference_name);
}

int rna_ID_override_library_property_operation_refname_length(PointerRNA *ptr)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  return (opop->subitem_reference_name == nullptr) ? 0 : strlen(opop->subitem_reference_name);
}

void rna_ID_override_library_property_operation_locname_get(PointerRNA *ptr, char *value)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  strcpy(value, (opop->subitem_local_name == nullptr) ? "" : opop->subitem_local_name);
}

int rna_ID_override_library_property_operation_locname_length(PointerRNA *ptr)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  return (opop->subitem_local_name == nullptr) ? 0 : strlen(opop->subitem_local_name);
}

void rna_ID_override_library_property_operation_label_get(PointerRNA *ptr, char *value)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  strcpy(value, (opop->label == nullptr) ? "" : opop->label);
}

int rna_ID_override_library_property_operation_label_length(PointerRNA *ptr)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  return (opop->label == nullptr) ? 0 : strlen(opop->label);
}

void rna_ID_override_library_property_operation_tooltip_get(PointerRNA *ptr, char *value)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  strcpy(value, (opop->tooltip == nullptr) ? "" : opop->tooltip);
}

int rna_ID_override_library_property_operation_tooltip_length(PointerRNA *ptr)
{
  IDOverrideLibraryPropertyOperation *opop = static_cast<IDOverrideLibraryPropertyOperation *>(
      ptr->data);
  return (opop->tooltip == nullptr) ? 0 : strlen(opop->tooltip);
}

/* name functions that ignore the first two ID characters */
void rna_ID_name_get(PointerRNA *ptr, char *value)
{
  ID *id = static_cast<ID *>(ptr->data);
  strcpy(value, id->name + 2);
}

int rna_ID_name_length(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return strlen(id->name + 2);
}

static int rna_ID_rename(ID *self, Main *bmain, const char *new_name, const int mode)
{
  IDNewNameResult result = BLK_id_rename(*bmain, *self, new_name, IDNewNameMode(mode));
  return int(result.action);
}

void rna_ID_name_set(PointerRNA *ptr, const char *value)
{
  ID *id = static_cast<ID *>(ptr->data);

  rna_ID_rename(id, G_MAIN, value, int(IDNewNameMode::RenameExistingNever));
}

static int rna_ID_name_editable(const PointerRNA *ptr, const char **r_info)
{
  ID *id = static_cast<ID *>(ptr->data);

  /* NOTE: For the time being, allow rename of local liboverrides from the RNA API.
   *       While this is not allowed from the UI, this should work with modern liboverride code,
   *       and could be useful in some cases. */
  if (!ID_IS_EDITABLE(id)) {
    if (r_info) {
      if (ID_IS_PACKED(id)) {
        *r_info = N_("Packed data-blocks cannot be renamed");
      }
      else {
        *r_info = N_("Linked data-blocks cannot be renamed");
      }
    }
    return 0;
  }

  if (GS(id->name) == ID_VF) {
    VFont *vfont = reinterpret_cast<VFont *>(id);
    if (BLK_vfont_is_builtin(vfont)) {
      if (r_info) {
        *r_info = N_("Built-in fonts cannot be renamed");
      }
      return 0;
    }
  }
  else if (!BLK_id_is_in_global_main(id)) {
    if (r_info) {
      *r_info = N_("Data-blocks not in global Main data-base cannot be renamed");
    }
    return 0;
  }

  return PROP_EDITABLE;
}

void rna_ID_name_full_get(PointerRNA *ptr, char *value)
{
  ID *id = static_cast<ID *>(ptr->data);
  BLK_id_full_name_get(value, id, 0);
}

int rna_ID_name_full_length(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  char name[MAX_ID_FULL_NAME];
  BLK_id_full_name_get(name, id, 0);
  return strlen(name);
}

static int rna_ID_type_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return GS(id->name);
}

static bool rna_ID_is_evaluated_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);

  return DEG_get_original(id) != id;
}

static PointerRNA rna_ID_original_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);

  return BLR_id_pointer_create(DEG_get_original(id));
}

short BLR_type_to_ID_code(const StructRNA *type)
{
  const StructRNA *base_type = BLR_struct_base_child_of(type, BLR_ID);
  if (base_type == nullptr) [[unlikely]] {
    return 0;
  }
  if (base_type == BLR_Action) {
    return ID_AC;
  }
  if (base_type == BLR_Armature) {
    return ID_AR;
  }
  if (base_type == BLR_Brush) {
    return ID_BR;
  }
  if (base_type == BLR_CacheFile) {
    return ID_CF;
  }
  if (base_type == BLR_Camera) {
    return ID_CA;
  }
  if (base_type == BLR_Curve) {
    return ID_CU_LEGACY;
  }
  if (base_type == BLR_Annotation) {
    return ID_GD_LEGACY;
  }
  if (base_type == BLR_GreasePencil) {
    return ID_GP;
  }
  if (base_type == BLR_Collection) {
    return ID_GR;
  }
  if (base_type == BLR_Image) {
    return ID_IM;
  }
  if (base_type == BLR_Key) {
    return ID_KE;
  }
  if (base_type == BLR_Light) {
    return ID_LA;
  }
  if (base_type == BLR_Library) {
    return ID_LI;
  }
  if (base_type == BLR_FreestyleLineStyle) {
    return ID_LS;
  }
  if (base_type == BLR_Curves) {
    return ID_CV;
  }
  if (base_type == BLR_Lattice) {
    return ID_LT;
  }
  if (base_type == BLR_Material) {
    return ID_MA;
  }
  if (base_type == BLR_MetaBall) {
    return ID_MB;
  }
  if (base_type == BLR_MovieClip) {
    return ID_MC;
  }
  if (base_type == BLR_Mesh) {
    return ID_ME;
  }
  if (base_type == BLR_Mask) {
    return ID_MSK;
  }
  if (base_type == BLR_NodeTree) {
    return ID_NT;
  }
  if (base_type == BLR_Object) {
    return ID_OB;
  }
  if (base_type == BLR_ParticleSettings) {
    return ID_PA;
  }
  if (base_type == BLR_Palette) {
    return ID_PAL;
  }
  if (base_type == BLR_PaintCurve) {
    return ID_PC;
  }
  if (base_type == BLR_PointCloud) {
    return ID_PT;
  }
  if (base_type == BLR_LightProbe) {
    return ID_LP;
  }
  if (base_type == BLR_Scene) {
    return ID_SCE;
  }
  if (base_type == BLR_Screen) {
    return ID_SCR;
  }
  if (base_type == BLR_Sound) {
    return ID_SO;
  }
  if (base_type == BLR_Speaker) {
    return ID_SPK;
  }
  if (base_type == BLR_Texture) {
    return ID_TE;
  }
  if (base_type == BLR_Text) {
    return ID_TXT;
  }
  if (base_type == BLR_VectorFont) {
    return ID_VF;
  }
  if (base_type == BLR_Volume) {
    return ID_VO;
  }
  if (base_type == BLR_WorkSpace) {
    return ID_WS;
  }
  if (base_type == BLR_World) {
    return ID_WO;
  }
  if (base_type == BLR_WindowManager) {
    return ID_WM;
  }

  return 0;
}

StructRNA *ID_code_to_RNA_type(short idcode)
{
  /* NOTE: this switch doesn't use a 'default',
   * so adding new ID's causes a warning. */
  switch (ID_Type(idcode)) {
    case ID_AC:
      return BLR_Action;
    case ID_AR:
      return BLR_Armature;
    case ID_BR:
      return BLR_Brush;
    case ID_CA:
      return BLR_Camera;
    case ID_CF:
      return BLR_CacheFile;
    case ID_CU_LEGACY:
      return BLR_Curve;
    case ID_GD_LEGACY:
      return BLR_Annotation;
    case ID_GP:
      return BLR_GreasePencil;
    case ID_GR:
      return BLR_Collection;
    case ID_CV:
      return BLR_Curves;
    case ID_IM:
      return BLR_Image;
    case ID_KE:
      return BLR_Key;
    case ID_LA:
      return BLR_Light;
    case ID_LI:
      return BLR_Library;
    case ID_LS:
      return BLR_FreestyleLineStyle;
    case ID_LT:
      return BLR_Lattice;
    case ID_MA:
      return BLR_Material;
    case ID_MB:
      return BLR_MetaBall;
    case ID_MC:
      return BLR_MovieClip;
    case ID_ME:
      return BLR_Mesh;
    case ID_MSK:
      return BLR_Mask;
    case ID_NT:
      return BLR_NodeTree;
    case ID_OB:
      return BLR_Object;
    case ID_PA:
      return BLR_ParticleSettings;
    case ID_PAL:
      return BLR_Palette;
    case ID_PC:
      return BLR_PaintCurve;
    case ID_PT:
      return BLR_PointCloud;
    case ID_LP:
      return BLR_LightProbe;
    case ID_SCE:
      return BLR_Scene;
    case ID_SCR:
      return BLR_Screen;
    case ID_SO:
      return BLR_Sound;
    case ID_SPK:
      return BLR_Speaker;
    case ID_TE:
      return BLR_Texture;
    case ID_TXT:
      return BLR_Text;
    case ID_VF:
      return BLR_VectorFont;
    case ID_VO:
      return BLR_Volume;
    case ID_WM:
      return BLR_WindowManager;
    case ID_WO:
      return BLR_World;
    case ID_WS:
      return BLR_WorkSpace;
  }

  return BLR_ID;
}

StructRNA *rna_ID_refine(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);

  return ID_code_to_RNA_type(GS(id->name));
}

IDProperty **rna_ID_idprops(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return &id->properties;
}

IDProperty **rna_ID_system_idprops(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return &id->system_properties;
}

int rna_ID_is_runtime_editable(const PointerRNA *ptr, const char **r_info)
{
  ID *id = static_cast<ID *>(ptr->data);
  /* TODO: This should be abstracted in a BKE function or define, somewhat related to #88555. */
  if (id->tag & (ID_TAG_NO_MAIN | ID_TAG_TEMP_MAIN | ID_TAG_LOCALIZED | ID_TAG_COPIED_ON_EVAL)) {
    *r_info = N_(
        "Cannot edit 'runtime' status of non-blendfile data-blocks, as they are by definition "
        "always runtime");
    return 0;
  }

  return PROP_EDITABLE;
}

bool rna_ID_is_runtime_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  /* TODO: This should be abstracted in a BKE function or define, somewhat related to #88555. */
  if (id->tag & (ID_TAG_NO_MAIN | ID_TAG_TEMP_MAIN | ID_TAG_LOCALIZED | ID_TAG_COPIED_ON_EVAL)) {
    return true;
  }

  return (id->tag & ID_TAG_RUNTIME) != 0;
}

bool rna_ID_is_editable_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return ID_IS_EDITABLE(id);
}

void rna_ID_fake_user_set(PointerRNA *ptr, bool value)
{
  ID *id = static_cast<ID *>(ptr->data);

  if (value) {
    id_fake_user_set(id);
  }
  else {
    id_fake_user_clear(id);
  }
}

void rna_ID_extra_user_set(PointerRNA *ptr, bool value)
{
  ID *id = static_cast<ID *>(ptr->data);

  if (value) {
    id_us_ensure_real(id);
  }
  else {
    id_us_clear_real(id);
  }
}

IDProperty **rna_PropertyGroup_idprops(PointerRNA *ptr)
{
  return reinterpret_cast<IDProperty **>(&ptr->data);
}

bool rna_PropertyGroup_unregister(Main *bmain, StructRNA *type)
{
  ui::refresh_for_srna_unregister(bmain, type);
#  ifdef WITH_PYTHON
  /* Ensure that a potential py object representing this RNA type is properly dereferenced. */
  BPY_free_srna_pytype(type);
#  endif

  BLR_struct_free(&BLR_blender_rna_get(), type);
  return true;
}

StructRNA *rna_PropertyGroup_register(Main * /*bmain*/,
                                      ReportList *reports,
                                      void *data,
                                      const char *identifier,
                                      StructValidateFunc validate,
                                      StructCallbackFunc /*call*/,
                                      StructFreeFunc /*free*/)
{
  /* create dummy pointer */
  PointerRNA dummy_ptr = BLR_pointer_create_discrete(nullptr, BLR_PropertyGroup, nullptr);

  /* validate the python class */
  if (validate(&dummy_ptr, data, nullptr) != 0) {
    return nullptr;
  }

  /* NOTE: it looks like there is no length limit on the srna id since its
   * just a char pointer, but take care here, also be careful that python
   * owns the string pointer which it could potentially free while blender
   * is running. */
  if (BLI_strnlen(identifier, MAX_IDPROP_NAME) == MAX_IDPROP_NAME) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Registering id property class: '%s' is too long, maximum length is %d",
                identifier,
                MAX_IDPROP_NAME);
    return nullptr;
  }

  return BLR_def_struct_ptr(&BLR_blender_rna_get(), identifier, BLR_PropertyGroup); /* XXX */
}

StructRNA *rna_PropertyGroup_refine(PointerRNA *ptr)
{
  return ptr->type;
}

static ID *rna_ID_evaluated_get(ID *id, Depsgraph *depsgraph)
{
  return DEG_get_evaluated(depsgraph, id);
}

static ID *rna_ID_copy(ID *id, Main *bmain)
{
  ID *newid = BLK_id_copy_for_use_in_bmain(bmain, id);

  if (newid != nullptr) {
    id_us_min(newid);
    BLK_main_ensure_invariants(*bmain, *newid);
  }

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return newid;
}

static void rna_ID_asset_mark(ID *id)
{

  if (id->asset_data || !BLK_id_can_be_asset(id)) {
    return;
  }
  id_fake_user_set(id);
  const IDTypeInfo *id_type_info = BLK_idtype_get_info_from_id(id);
  id->asset_data = BLK_asset_metadata_create();
  if (AssetTypeInfo *type_info = id_type_info->asset_type_info) {
    id->asset_data->local_type_info = type_info;
    type_info->on_mark_asset_fn(id, id->asset_data);
  }
  WM_main_add_notifier(NC_ID | NA_EDITED, nullptr);
  WM_main_add_notifier(NC_ASSET | NA_ADDED, nullptr);

}

static void rna_ID_asset_generate_preview(ID *id, bContext *C)
{

  (void)id;
  (void)C;

}

static void rna_ID_asset_clear(ID *id)
{

  if (!id->asset_data) {
    return;
  }
  const IDTypeInfo *id_type_info = BLK_idtype_get_info_from_id(id);
  if (AssetTypeInfo *type_info = id_type_info->asset_type_info) {
    if (type_info->on_clear_asset_fn) {
      type_info->on_clear_asset_fn(id, id->asset_data);
    }
  }
  BLK_asset_metadata_free(&id->asset_data);
  id_fake_user_clear(id);
  WM_main_add_notifier(NC_ID | NA_EDITED, nullptr);
  WM_main_add_notifier(NC_ASSET | NA_REMOVED, nullptr);

}

static void rna_ID_asset_data_set(PointerRNA *ptr, PointerRNA value, ReportList *reports)
{

  ID *destination = static_cast<ID *>(ptr->data);
  if (destination->asset_data == nullptr) {
    BLK_report(reports,
               RPT_ERROR,
               "Asset data can only be assigned to assets. Use asset_mark() to mark as an asset.");
    return;
  }
  const AssetMetaData *asset_data = static_cast<const AssetMetaData *>(value.data);
  if (asset_data == nullptr) {
    BLK_report(reports, RPT_ERROR, "Asset data cannot be None");
    return;
  }
  if (!BLK_id_can_be_asset(destination)) {
    BLK_reportf(
        reports, RPT_ERROR, "'%s' is of a type that cannot be an asset", destination->name + 2);
    return;
  }
  BLK_asset_metadata_free(&destination->asset_data);
  destination->asset_data = BLK_asset_metadata_copy(asset_data);
  WM_main_add_notifier(NC_ASSET | NA_EDITED, nullptr);
  WM_main_add_notifier(NC_ID | NA_EDITED, nullptr);

}

static ID *rna_ID_override_create(ID *id, Main *bmain, bool remap_local_usages)
{
  if (!ID_IS_OVERRIDABLE_LIBRARY(id)) {
    return nullptr;
  }

  if (remap_local_usages) {
    BLK_main_id_tag_all(bmain, ID_TAG_DOIT, true);
  }

  ID *local_id = nullptr;
#  ifdef WITH_PYTHON
  BLPy_BEGIN_ALLOW_THREADS;
#  endif

  local_id = BLK_lib_override_library_create_from_id(bmain, id, remap_local_usages);

#  ifdef WITH_PYTHON
  BLPy_END_ALLOW_THREADS;
#  endif

  if (remap_local_usages) {
    BLK_main_id_tag_all(bmain, ID_TAG_DOIT, false);
  }

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);
  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);

  return local_id;
}

static ID *rna_ID_override_hierarchy_create(ID *id,
                                            Main *bmain,
                                            Scene *scene,
                                            ViewLayer *view_layer,
                                            ID *id_instance_hint,
                                            bool do_fully_editable)
{
  if (!ID_IS_OVERRIDABLE_LIBRARY(id)) {
    return nullptr;
  }

  BLK_main_id_tag_all(bmain, ID_TAG_DOIT, false);

  ID *id_root_override = nullptr;

#  ifdef WITH_PYTHON
  BLPy_BEGIN_ALLOW_THREADS;
#  endif

  BLK_lib_override_library_create(bmain,
                                  scene,
                                  view_layer,
                                  nullptr,
                                  id,
                                  id,
                                  id_instance_hint,
                                  &id_root_override,
                                  do_fully_editable);

#  ifdef WITH_PYTHON
  BLPy_END_ALLOW_THREADS;
#  endif

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);
  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);

  return id_root_override;
}

static void rna_ID_override_library_operations_update(ID *id,
                                                      IDOverrideLibrary * /*override_library*/,
                                                      Main *bmain,
                                                      ReportList *reports)
{
  if (!ID_IS_OVERRIDE_LIBRARY_REAL(id)) {
    BLK_reportf(reports, RPT_ERROR, "ID '%s' isn't an override", id->name);
    return;
  }

  if (ID_IS_LINKED(id)) {
    BLK_reportf(reports, RPT_ERROR, "ID '%s' is linked, cannot edit its overrides", id->name);
    return;
  }

  BLK_lib_override_library_operations_create(bmain, id, nullptr);

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
}

static void rna_ID_override_library_reset(ID *id,
                                          IDOverrideLibrary * /*override_library*/,
                                          Main *bmain,
                                          ReportList *reports,
                                          bool do_hierarchy,
                                          bool set_system_override)
{
  if (!ID_IS_OVERRIDE_LIBRARY_REAL(id)) {
    BLK_reportf(reports, RPT_ERROR, "ID '%s' isn't an override", id->name);
    return;
  }

  if (do_hierarchy) {
    BLK_lib_override_library_id_hierarchy_reset(bmain, id, set_system_override);
  }
  else {
    BLK_lib_override_library_id_reset(bmain, id, set_system_override);
  }

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
}

static void rna_ID_override_library_destroy(ID *id,
                                            IDOverrideLibrary * /*override_library*/,
                                            Main *bmain,
                                            ReportList *reports,
                                            bool do_hierarchy)
{
  if (!ID_IS_OVERRIDE_LIBRARY_REAL(id)) {
    BLK_reportf(reports, RPT_ERROR, "ID '%s' isn't an override", id->name);
    return;
  }

  if (do_hierarchy) {
    BLK_lib_override_library_delete(bmain, id);
  }
  else {
    BLK_libblock_remap(bmain, id, id->override_library->reference, ID_REMAP_SKIP_INDIRECT_USAGE);
    BLK_id_delete(bmain, id);
  }

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
}

static bool rna_ID_override_library_resync(ID *id,
                                           IDOverrideLibrary *override_library,
                                           Main *bmain,
                                           ReportList *reports,
                                           Scene *scene,
                                           ViewLayer *view_layer,
                                           Collection *override_resync_residual_storage,
                                           bool do_hierarchy_enforce,
                                           bool do_whole_hierarchy)
{
  BLI_assert(id->override_library == override_library);

  if (!override_library->hierarchy_root ||
      (override_library->flag & LIBOVERRIDE_FLAG_NO_HIERARCHY) != 0)
  {
    BLK_reportf(
        reports,
        RPT_ERROR_INVALID_INPUT,
        "Data-block '%s' is not a library override, or not part of a library override hierarchy",
        id->name);
    return false;
  }

  ID *id_root = do_whole_hierarchy ? override_library->hierarchy_root : id;
  BlendFileReadReport bf_reports = {};
  bf_reports.reports = reports;

  const bool success = BLK_lib_override_library_resync(bmain,
                                                       scene,
                                                       view_layer,
                                                       id_root,
                                                       override_resync_residual_storage,
                                                       do_hierarchy_enforce,
                                                       &bf_reports);

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  return success;
}

static IDOverrideLibraryProperty *rna_ID_override_library_properties_add(
    IDOverrideLibrary *override_library, ReportList *reports, const char rna_path[])
{
  bool created;
  IDOverrideLibraryProperty *result = BLK_lib_override_library_property_get(
      override_library, rna_path, &created);

  if (!created) {
    BLK_report(reports, RPT_DEBUG, "No new override property created, property already exists");
  }

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  return result;
}

static void rna_ID_override_library_properties_remove(IDOverrideLibrary *override_library,
                                                      ReportList *reports,
                                                      IDOverrideLibraryProperty *override_property)
{
  if (BLI_findindex(&override_library->properties, override_property) == -1) {
    BLK_report(reports, RPT_ERROR, "Override property cannot be removed");
    return;
  }

  BLK_lib_override_library_property_delete(override_library, override_property);

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
}

static IDOverrideLibraryPropertyOperation *rna_ID_override_library_property_operations_add(
    IDOverrideLibraryProperty *override_property,
    ReportList *reports,
    int operation,
    const bool use_id,
    const char *subitem_refname,
    const char *subitem_locname,
    ID *subitem_refid,
    ID *subitem_locid,
    int subitem_refindex,
    int subitem_locindex)
{
  bool created;
  bool strict;
  IDOverrideLibraryPropertyOperation *result = BLK_lib_override_library_property_operation_get(
      override_property,
      eID_OverrideLib_Op(operation),
      subitem_refname,
      subitem_locname,
      use_id ? std::optional(subitem_refid) : std::nullopt,
      use_id ? std::optional(subitem_locid) : std::nullopt,
      subitem_refindex,
      subitem_locindex,
      false,
      &strict,
      &created);
  if (!created) {
    BLK_report(reports, RPT_DEBUG, "No new override operation created, operation already exists");
  }

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  return result;
}

static void rna_ID_override_library_property_operations_remove(
    IDOverrideLibraryProperty *override_property,
    ReportList *reports,
    IDOverrideLibraryPropertyOperation *override_operation)
{
  if (BLI_findindex(&override_property->operations, override_operation) == -1) {
    BLK_report(reports, RPT_ERROR, "Override operation cannot be removed");
    return;
  }

  BLK_lib_override_library_property_operation_delete(override_property, override_operation);

  WM_main_add_notifier(NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
}

static void rna_ID_deephash_get(PointerRNA *ptr, char *value)
{
  ID *id = ptr->data_as<ID>();
  memcpy(value, id->deep_hash.data, sizeof(id->deep_hash.data));
  value[sizeof(id->deep_hash.data)] = '\0';
}

static int rna_ID_deephash_len(PointerRNA *ptr)
{
  ID *id = ptr->data_as<ID>();
  return sizeof(id->deep_hash.data);
}

static void rna_ID_update_tag(ID *id, Main *bmain, ReportList *reports, int flag)
{
/* XXX, new function for this! */
#  if 0
  if (ob->type == OB_FONT) {
    Curve *cu = ob->data;
    freedisplist(&cu->disp);
    BLK_vfont_to_curve(bmain, sce, ob, FO_EDIT, nullptr);
  }
#  endif

  if (flag == 0) {
    /* pass */
  }
  else {
    int allow_flag = 0;

    /* ensure flag us correct for the type */
    switch (GS(id->name)) {
      case ID_OB:
        /* TODO(sergey): This is kind of difficult to predict since different
         * object types supports different flags. Maybe does not worth checking
         * for this at all. Or maybe let dependency graph to return whether
         * the tag was valid or not. */
        allow_flag = ID_RECALC_ALL;
        break;
/* Could add particle updates later */
#  if 0
      case ID_PA:
        allow_flag = OB_RECALC_ALL | PSYS_RECALC;
        break;
#  endif
      case ID_AC:
        allow_flag = ID_RECALC_ANIMATION;
        break;
      default:
        if (id_can_have_animdata(id)) {
          allow_flag = ID_RECALC_ANIMATION;
        }
    }

    if (flag & ~allow_flag) {
      StructRNA *srna = ID_code_to_RNA_type(GS(id->name));
      BLK_reportf(reports,
                  RPT_ERROR,
                  allow_flag ? N_("%s is not compatible with the specified 'refresh' options") :
                               N_("%s is not compatible with any 'refresh' options"),
                  BLR_struct_identifier(srna));
      return;
    }
  }

  DEG_id_tag_update_ex(bmain, id, flag);
}

static void rna_ID_user_clear(ID *id)
{
  id_fake_user_clear(id);
  id->us = 0; /* don't save */
}

static void rna_ID_user_remap(ID *id, Main *bmain, ID *new_id)
{
  if ((GS(id->name) == GS(new_id->name)) && (id != new_id)) {
    /* For now, do not allow remapping data in linked data from here... */
    BLK_libblock_remap(
        bmain, id, new_id, ID_REMAP_SKIP_INDIRECT_USAGE | ID_REMAP_SKIP_NEVER_NULL_USAGE);

    WM_main_add_notifier(NC_WINDOW, nullptr);
  }
}

static ID *rna_ID_make_local(
    ID *self, Main *bmain, bool /*clear_proxy*/, bool clear_liboverride, bool clear_asset_data)
{
  if (ID_IS_LINKED(self)) {
    int flags = 0;
    if (clear_asset_data) {
      flags |= LIB_ID_MAKELOCAL_ASSET_DATA_CLEAR;
    }

    BLK_lib_id_make_local(bmain, self, flags);
  }
  else if (ID_IS_OVERRIDE_LIBRARY_REAL(self)) {
    BLK_lib_override_library_make_local(bmain, self);
  }

  ID *ret_id = self->newid ? self->newid : self;
  BLK_id_newptr_and_tag_clear(self);

  if (clear_liboverride && ID_IS_OVERRIDE_LIBRARY_REAL(ret_id)) {
    BLK_lib_override_library_make_local(bmain, ret_id);
  }

  return ret_id;
}

static AnimData *rna_ID_animation_data_create(ID *id, Main *bmain)
{
  AnimData *adt = BLK_animdata_ensure_id(id);
  DEG_relations_tag_update(bmain);
  return adt;
}

static void rna_ID_animation_data_free(ID *id, Main *bmain)
{
  BLK_animdata_free(id, true);
  DEG_relations_tag_update(bmain);
}

#  ifdef WITH_PYTHON
void **rna_ID_instance(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  return &id->py_instance;
}
#  endif

static void rna_IDPArray_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  IDProperty *prop = static_cast<IDProperty *>(ptr->data);
  rna_iterator_array_begin(
      iter, ptr, IDP_property_array_get(prop), sizeof(IDProperty), prop->len, 0, nullptr);
}

static int rna_IDPArray_length(PointerRNA *ptr)
{
  IDProperty *prop = static_cast<IDProperty *>(ptr->data);
  return prop->len;
}

bool rna_IDMaterials_assign_int(PointerRNA *ptr, int key, const PointerRNA *assign_ptr)
{
  ID *id = ptr->owner_id;
  short *totcol = BLK_id_material_len_p(id);
  Material *mat_id = id_cast<Material *>(assign_ptr->owner_id);
  if (totcol && (key >= 0 && key < *totcol)) {
    BLI_assert(BLK_id_is_in_global_main(id));
    BLI_assert(BLK_id_is_in_global_main(&mat_id->id));
    BLK_id_material_assign(G_MAIN, id, mat_id, key + 1);
    return true;
  }
  else {
    return false;
  }
}

static void rna_IDMaterials_append_id(ID *id, Main *bmain, Material *ma)
{
  BLK_id_material_append(bmain, id, ma);

  WM_main_add_notifier(NC_OBJECT | ND_DRAW, id);
  WM_main_add_notifier(NC_OBJECT | ND_OB_SHADING, id);
}

static Material *rna_IDMaterials_pop_id(ID *id, Main *bmain, ReportList *reports, int index_i)
{
  Material *ma;
  short *totcol = BLK_id_material_len_p(id);
  const short totcol_orig = *totcol;
  if (index_i < 0) {
    index_i += (*totcol);
  }

  if ((index_i < 0) || (index_i >= (*totcol))) {
    BLK_report(reports, RPT_ERROR, "Index out of range");
    return nullptr;
  }

  ma = BLK_id_material_pop(bmain, id, index_i);

  if (*totcol == totcol_orig) {
    BLK_report(reports, RPT_ERROR, "No material to removed");
    return nullptr;
  }

  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, id);
  WM_main_add_notifier(NC_OBJECT | ND_OB_SHADING, id);

  return ma;
}

static void rna_IDMaterials_clear_id(ID *id, Main *bmain)
{
  BLK_id_material_clear(bmain, id);

  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, id);
  WM_main_add_notifier(NC_OBJECT | ND_OB_SHADING, id);
}

static void rna_Library_filepath_set(PointerRNA *ptr, const char *value)
{
  Library *lib = static_cast<Library *>(ptr->data);
  BLI_assert(BLK_id_is_in_global_main(&lib->id));
  BLK_library_filepath_set(G_MAIN, lib, value);
}

/* ***** ImagePreview ***** */

static void rna_ImagePreview_is_custom_set(PointerRNA *ptr, int value, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  if ((value && (prv_img->flag[size] & PRV_USER_EDITED)) ||
      (!value && !(prv_img->flag[size] & PRV_USER_EDITED)))
  {
    return;
  }

  if (value) {
    prv_img->flag[size] |= PRV_USER_EDITED;
  }
  else {
    prv_img->flag[size] &= ~PRV_USER_EDITED;
  }

  prv_img->flag[size] |= PRV_CHANGED;

  BLK_previewimg_clear_single(prv_img, size);
}

static void rna_ImagePreview_size_get(PointerRNA *ptr, int *values, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_ensure(prv_img, size);

  values[0] = prv_img->w[size];
  values[1] = prv_img->h[size];
}

static void rna_ImagePreview_size_set(PointerRNA *ptr, const int *values, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_clear_single(prv_img, size);

  if (values[0] && values[1]) {
    prv_img->rect[size] = MEM_new_array_zeroed<uint>(size_t(values[0]) * size_t(values[1]),
                                                     "prv_rect");

    prv_img->w[size] = values[0];
    prv_img->h[size] = values[1];
  }

  prv_img->flag[size] |= (PRV_CHANGED | PRV_USER_EDITED);
}

static int rna_ImagePreview_pixels_get_length(const PointerRNA *ptr,
                                              int length[BLR_MAX_ARRAY_DIMENSION],
                                              enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_ensure(prv_img, size);

  length[0] = prv_img->w[size] * prv_img->h[size];

  return length[0];
}

static void rna_ImagePreview_pixels_get(PointerRNA *ptr, int *values, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_ensure(prv_img, size);

  memcpy(values, prv_img->rect[size], prv_img->w[size] * prv_img->h[size] * sizeof(uint));
}

static void rna_ImagePreview_pixels_set(PointerRNA *ptr, const int *values, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  memcpy(prv_img->rect[size], values, prv_img->w[size] * prv_img->h[size] * sizeof(uint));
  prv_img->flag[size] |= PRV_USER_EDITED;
}

static int rna_ImagePreview_pixels_float_get_length(const PointerRNA *ptr,
                                                    int length[BLR_MAX_ARRAY_DIMENSION],
                                                    enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  BLI_assert(sizeof(uint) == 4);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_ensure(prv_img, size);

  length[0] = prv_img->w[size] * prv_img->h[size] * 4;

  return length[0];
}

static void rna_ImagePreview_pixels_float_get(PointerRNA *ptr, float *values, enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  uchar *data = reinterpret_cast<uchar *>(prv_img->rect[size]);
  const size_t len = prv_img->w[size] * prv_img->h[size] * 4;
  size_t i;

  BLI_assert(sizeof(uint) == 4);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  BLK_previewimg_ensure(prv_img, size);

  for (i = 0; i < len; i++) {
    values[i] = data[i] * (1.0f / 255.0f);
  }
}

static void rna_ImagePreview_pixels_float_set(PointerRNA *ptr,
                                              const float *values,
                                              enum eIconSizes size)
{
  ID *id = ptr->owner_id;
  PreviewImage *prv_img = static_cast<PreviewImage *>(ptr->data);

  uchar *data = reinterpret_cast<uchar *>(prv_img->rect[size]);
  const size_t len = prv_img->w[size] * prv_img->h[size] * 4;
  size_t i;

  BLI_assert(sizeof(uint) == 4);

  if (id != nullptr) {
    BLI_assert(prv_img == BLK_previewimg_id_ensure(id));
  }

  for (i = 0; i < len; i++) {
    data[i] = unit_float_to_uchar_clamp(values[i]);
  }
  prv_img->flag[size] |= PRV_USER_EDITED;
}

static void rna_ImagePreview_is_image_custom_set(PointerRNA *ptr, bool value)
{
  rna_ImagePreview_is_custom_set(ptr, value, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_size_get(PointerRNA *ptr, int *values)
{
  rna_ImagePreview_size_get(ptr, values, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_size_set(PointerRNA *ptr, const int *values)
{
  rna_ImagePreview_size_set(ptr, values, ICON_SIZE_PREVIEW);
}

static int rna_ImagePreview_image_pixels_get_length(const PointerRNA *ptr,
                                                    int length[BLR_MAX_ARRAY_DIMENSION])
{
  return rna_ImagePreview_pixels_get_length(ptr, length, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_pixels_get(PointerRNA *ptr, int *values)
{
  rna_ImagePreview_pixels_get(ptr, values, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_pixels_set(PointerRNA *ptr, const int *values)
{
  rna_ImagePreview_pixels_set(ptr, values, ICON_SIZE_PREVIEW);
}

static int rna_ImagePreview_image_pixels_float_get_length(const PointerRNA *ptr,
                                                          int length[BLR_MAX_ARRAY_DIMENSION])
{
  return rna_ImagePreview_pixels_float_get_length(ptr, length, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_pixels_float_get(PointerRNA *ptr, float *values)
{
  rna_ImagePreview_pixels_float_get(ptr, values, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_image_pixels_float_set(PointerRNA *ptr, const float *values)
{
  rna_ImagePreview_pixels_float_set(ptr, values, ICON_SIZE_PREVIEW);
}

static void rna_ImagePreview_is_icon_custom_set(PointerRNA *ptr, bool value)
{
  rna_ImagePreview_is_custom_set(ptr, value, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_size_get(PointerRNA *ptr, int *values)
{
  rna_ImagePreview_size_get(ptr, values, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_size_set(PointerRNA *ptr, const int *values)
{
  rna_ImagePreview_size_set(ptr, values, ICON_SIZE_ICON);
}

static int rna_ImagePreview_icon_pixels_get_length(const PointerRNA *ptr,
                                                   int length[BLR_MAX_ARRAY_DIMENSION])
{
  return rna_ImagePreview_pixels_get_length(ptr, length, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_pixels_get(PointerRNA *ptr, int *values)
{
  rna_ImagePreview_pixels_get(ptr, values, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_pixels_set(PointerRNA *ptr, const int *values)
{
  rna_ImagePreview_pixels_set(ptr, values, ICON_SIZE_ICON);
}

static int rna_ImagePreview_icon_pixels_float_get_length(const PointerRNA *ptr,
                                                         int length[BLR_MAX_ARRAY_DIMENSION])
{
  return rna_ImagePreview_pixels_float_get_length(ptr, length, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_pixels_float_get(PointerRNA *ptr, float *values)
{
  rna_ImagePreview_pixels_float_get(ptr, values, ICON_SIZE_ICON);
}

static void rna_ImagePreview_icon_pixels_float_set(PointerRNA *ptr, const float *values)
{
  rna_ImagePreview_pixels_float_set(ptr, values, ICON_SIZE_ICON);
}

static int rna_ImagePreview_icon_id_get(PointerRNA *ptr)
{
  /* Using a callback here allows us to only generate icon matching
   * that preview when icon_id is requested. */
  return BLK_icon_preview_ensure(ptr->owner_id, static_cast<PreviewImage *>(ptr->data));
}
static void rna_ImagePreview_icon_reload(PreviewImage *prv)
{
  /* will lazy load on next use, but only in case icon is not user-modified! */
  if (!(prv->flag[ICON_SIZE_ICON] & PRV_USER_EDITED) &&
      !(prv->flag[ICON_SIZE_PREVIEW] & PRV_USER_EDITED))
  {
    BLK_previewimg_clear(prv);
  }
}

static PointerRNA rna_IDPreview_get(PointerRNA *ptr)
{
  ID *id = static_cast<ID *>(ptr->data);
  PreviewImage *prv_img = BLK_previewimg_id_get(id);

  return BLR_pointer_create_with_parent(*ptr, BLR_ImagePreview, prv_img);
}

static IDProperty **rna_IDPropertyWrapPtr_idprops(PointerRNA *ptr)
{
  if (ptr == nullptr) {
    return nullptr;
  }
  return reinterpret_cast<IDProperty **>(&ptr->data);
}

static void rna_Library_version_get(PointerRNA *ptr, int *value)
{
  Library *lib = static_cast<Library *>(ptr->data);
  value[0] = lib->runtime->versionfile / 100;
  value[1] = lib->runtime->versionfile % 100;
  value[2] = lib->runtime->subversionfile;
}

static void rna_Library_archive_libraries_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  iter->parent = *ptr;
  Library *lib = static_cast<Library *>(ptr->data);

  Library **archive_libraries_iter = lib->runtime->archived_libraries.begin();
  iter->internal.custom = archive_libraries_iter;

  iter->valid = archive_libraries_iter != lib->runtime->archived_libraries.end();
}

static void rna_Library_archive_libraries_next(CollectionPropertyIterator *iter)
{
  Library *lib = static_cast<Library *>(iter->parent.data);
  Library **archive_libraries_iter = static_cast<Library **>(iter->internal.custom);

  archive_libraries_iter++;
  iter->internal.custom = archive_libraries_iter;

  iter->valid = archive_libraries_iter != lib->runtime->archived_libraries.end();
}

static PointerRNA rna_Library_archive_libraries_get(CollectionPropertyIterator *iter)
{
  Library **archive_libraries_iter = static_cast<Library **>(iter->internal.custom);
  return BLR_pointer_create_with_parent(iter->parent, BLR_Library, *archive_libraries_iter);
}

static int rna_Library_archive_libraries_length(PointerRNA *ptr)
{
  Library *lib = static_cast<Library *>(ptr->data);
  return int(lib->runtime->archived_libraries.size());
}

static bool rna_Library_archive_libraries_lookupint(PointerRNA *ptr, int key, PointerRNA *r_ptr)
{
  Library *lib = static_cast<Library *>(ptr->data);
  if (key < 0 || key >= lib->runtime->archived_libraries.size()) {
    return false;
  }

  Library *archive_library = lib->runtime->archived_libraries[key];
  rna_pointer_create_with_ancestors(*ptr, BLR_Library, archive_library, *r_ptr);
  return true;
}

static PointerRNA rna_Library_parent_get(PointerRNA *ptr)
{
  Library *lib = ptr->data_as<Library>();
  Library *parent = lib->runtime->parent;
  return BLR_id_pointer_create(reinterpret_cast<ID *>(parent));
}

static void rna_Library_reload(Library *lib, bContext *C, ReportList *reports)
{
#  ifdef WITH_PYTHON
  BLPy_BEGIN_ALLOW_THREADS;
#  endif

  WM_lib_reload(lib, C, reports);

#  ifdef WITH_PYTHON
  BLPy_END_ALLOW_THREADS;
#  endif
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_ID_properties(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* this is struct is used for holding the virtual
   * PropertyRNA's for ID properties */
  srna = BLR_def_struct(brna, "PropertyGroupItem", nullptr);
  BLR_def_struct_sdna(srna, "IDProperty");
  BLR_def_struct_ui_text(
      srna, "ID Property", "Property that stores arbitrary, user defined properties");

  /* IDP_STRING */
  prop = BLR_def_property(srna, "string", PROP_STRING, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  /* IDP_INT */
  prop = BLR_def_property(srna, "int", PROP_INT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  prop = BLR_def_property(srna, "int_array", PROP_INT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_array(prop, 1);

  /* IDP_FLOAT */
  prop = BLR_def_property(srna, "float", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  prop = BLR_def_property(srna, "float_array", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_array(prop, 1);

  /* IDP_DOUBLE */
  prop = BLR_def_property(srna, "double", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  prop = BLR_def_property(srna, "double_array", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_array(prop, 1);

  /* IDP_BOOLEAN */
  prop = BLR_def_property(srna, "bool", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  prop = BLR_def_property(srna, "bool_array", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_array(prop, 1);

  /* IDP_ENUM */
  prop = BLR_def_property(srna, "enum", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_dummy_DEFAULT_items);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

  /* IDP_GROUP */
  prop = BLR_def_property(srna, "group", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_struct_type(prop, "PropertyGroup");

  prop = BLR_def_property(srna, "collection", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_struct_type(prop, "PropertyGroup");

  prop = BLR_def_property(srna, "idp_array", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "PropertyGroup");
  BLR_def_property_collection_funcs(prop,
                                    "rna_IDPArray_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_IDPArray_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);

/* never tested, maybe its useful to have this? */
#  if 0
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Name", "Unique name used in the code and scripting");
  BLR_def_struct_name_property(srna, prop);
#  endif

  /* IDP_ID */
  prop = BLR_def_property(srna, "id", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY | PROP_EDITABLE);
  BLR_def_property_struct_type(prop, "ID");

  /* ID property groups > level 0, since level 0 group is merged
   * with native RNA properties. the builtin_properties will take
   * care of the properties here */
  srna = BLR_def_struct(brna, "PropertyGroup", nullptr);
  BLR_def_struct_sdna(srna, "IDPropertyGroup");
  BLR_def_struct_ui_text(srna, "ID Property Group", "Group of ID properties");
  /* For property groups, both 'user-defined' and system-defined properties are the same.
   * The user-defined access is kept to allow 'dict-type' subscripting in python. */
  BLR_def_struct_idprops_func(srna, "rna_PropertyGroup_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_PropertyGroup_idprops");
  BLR_def_struct_register_funcs(
      srna, "rna_PropertyGroup_register", "rna_PropertyGroup_unregister", nullptr);
  BLR_def_struct_refine_func(srna, "rna_PropertyGroup_refine");

  /* Important so that python types can have their name used in list views.
   *
   * Note that python types can override this by defining their own `name` string property, see
   * also #pyrna_register_class.
   */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_flag(prop, PROP_IDPROPERTY);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Name",
                           "Unique name used in the code and scripting, can be re-defined in "
                           "Python sub-classes if needed");
  BLR_def_struct_name_property(srna, prop);
}

static void rna_def_ID_materials(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  /* For mesh/meta-ball/curve materials. */
  srna = BLR_def_struct(brna, "IDMaterials", nullptr);
  BLR_def_struct_sdna(srna, "ID");
  BLR_def_struct_ui_text(srna, "ID Materials", "Collection of materials");

  func = BLR_def_function(srna, "append", "rna_IDMaterials_append_id");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Add a new material to the data-block");
  parm = BLR_def_pointer(func, "material", "Material", "", "Material to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "pop", "rna_IDMaterials_pop_id");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Remove a material from the data-block");
  parm = BLR_def_int(
      func, "index", -1, -MAXMAT, MAXMAT, "", "Index of material to remove", 0, MAXMAT);
  parm = BLR_def_pointer(func, "material", "Material", "", "Material to remove");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "clear", "rna_IDMaterials_clear_id");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Remove all materials from the data-block");
}

static void rna_def_image_preview(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ImagePreview", nullptr);
  BLR_def_struct_sdna(srna, "PreviewImage");
  BLR_def_struct_ui_text(srna, "Image Preview", "Preview image and icon");

  prop = BLR_def_property(srna, "is_image_custom", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag[ICON_SIZE_PREVIEW]", PRV_USER_EDITED);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_ImagePreview_is_image_custom_set");
  BLR_def_property_ui_text(prop,
                           "Custom Image",
                           "True if this preview image has been modified by py script, "
                           "and is no more auto-generated by Blender");

  prop = BLR_def_int_vector(
      srna, "image_size", 2, nullptr, 0, 0, "Image Size", "Width and height in pixels", 0, 0);
  BLR_def_property_subtype(prop, PROP_PIXEL);
  BLR_def_property_int_funcs(
      prop, "rna_ImagePreview_image_size_get", "rna_ImagePreview_image_size_set", nullptr);

  prop = BLR_def_property(srna, "image_pixels", PROP_INT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_multi_array(prop, 1, nullptr);
  BLR_def_property_ui_text(prop, "Image Pixels", "Image pixels, as bytes (always 32-bit RGBA)");
  BLR_def_property_dynamic_array_funcs(prop, "rna_ImagePreview_image_pixels_get_length");
  BLR_def_property_int_funcs(
      prop, "rna_ImagePreview_image_pixels_get", "rna_ImagePreview_image_pixels_set", nullptr);

  prop = BLR_def_property(srna, "image_pixels_float", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_multi_array(prop, 1, nullptr);
  BLR_def_property_ui_text(
      prop, "Float Image Pixels", "Image pixels components, as floats (RGBA concatenated values)");
  BLR_def_property_dynamic_array_funcs(prop, "rna_ImagePreview_image_pixels_float_get_length");
  BLR_def_property_float_funcs(prop,
                               "rna_ImagePreview_image_pixels_float_get",
                               "rna_ImagePreview_image_pixels_float_set",
                               nullptr);

  prop = BLR_def_property(srna, "is_icon_custom", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag[ICON_SIZE_ICON]", PRV_USER_EDITED);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_ImagePreview_is_icon_custom_set");
  BLR_def_property_ui_text(prop,
                           "Custom Icon",
                           "True if this preview icon has been modified by py script, "
                           "and is no more auto-generated by Blender");

  prop = BLR_def_int_vector(
      srna, "icon_size", 2, nullptr, 0, 0, "Icon Size", "Width and height in pixels", 0, 0);
  BLR_def_property_subtype(prop, PROP_PIXEL);
  BLR_def_property_int_funcs(
      prop, "rna_ImagePreview_icon_size_get", "rna_ImagePreview_icon_size_set", nullptr);

  prop = BLR_def_property(srna, "icon_pixels", PROP_INT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_multi_array(prop, 1, nullptr);
  BLR_def_property_ui_text(prop, "Icon Pixels", "Icon pixels, as bytes (always 32-bit RGBA)");
  BLR_def_property_dynamic_array_funcs(prop, "rna_ImagePreview_icon_pixels_get_length");
  BLR_def_property_int_funcs(
      prop, "rna_ImagePreview_icon_pixels_get", "rna_ImagePreview_icon_pixels_set", nullptr);

  prop = BLR_def_property(srna, "icon_pixels_float", PROP_FLOAT, PROP_NONE);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_multi_array(prop, 1, nullptr);
  BLR_def_property_ui_text(
      prop, "Float Icon Pixels", "Icon pixels components, as floats (RGBA concatenated values)");
  BLR_def_property_dynamic_array_funcs(prop, "rna_ImagePreview_icon_pixels_float_get_length");
  BLR_def_property_float_funcs(prop,
                               "rna_ImagePreview_icon_pixels_float_get",
                               "rna_ImagePreview_icon_pixels_float_set",
                               nullptr);

  prop = BLR_def_int(srna,
                     "icon_id",
                     0,
                     INT_MIN,
                     INT_MAX,
                     "Icon ID",
                     "Unique integer identifying this preview as an icon (zero means invalid)",
                     INT_MIN,
                     INT_MAX);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_int_funcs(prop, "rna_ImagePreview_icon_id_get", nullptr, nullptr);

  func = BLR_def_function(srna, "reload", "rna_ImagePreview_icon_reload");
  BLR_def_function_ui_description(func, "Reload the preview from its source path");
}

static void rna_def_ID_override_library_property_operation(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem override_library_property_flag_items[] = {
      {LIBOVERRIDE_OP_FLAG_MANDATORY,
       "MANDATORY",
       0,
       "Mandatory",
       "For templates, prevents the user from removing predefined operation (NOT USED)"},
      {LIBOVERRIDE_OP_FLAG_LOCKED,
       "LOCKED",
       0,
       "Locked",
       "Prevents the user from modifying that override operation (NOT USED)"},
      {LIBOVERRIDE_OP_FLAG_IDPOINTER_MATCH_REFERENCE,
       "IDPOINTER_MATCH_REFERENCE",
       0,
       "Match Reference",
       "The ID pointer overridden by this operation is expected to match the reference hierarchy"},
      {LIBOVERRIDE_OP_FLAG_IDPOINTER_ITEM_USE_ID,
       "IDPOINTER_ITEM_USE_ID",
       0,
       "ID Item Use ID Pointer",
       "RNA collections of IDs only, the reference to the item also uses the ID pointer itself, "
       "not only its name"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "IDOverrideLibraryPropertyOperation", nullptr);
  BLR_def_struct_ui_text(srna,
                         "ID Library Override Property Operation",
                         "Description of an override operation over an overridden property");

  prop = BLR_def_enum(srna,
                      "operation",
                      rna_enum_override_library_property_operation_items,
                      LIBOVERRIDE_OP_REPLACE,
                      "Operation",
                      "What override operation is performed");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_enum_flag(
      srna, "flag", override_library_property_flag_items, 0, "Flags", "Status flags");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_string(srna,
                        "subitem_reference_name",
                        nullptr,
                        INT_MAX,
                        "Subitem Reference Name",
                        "Used to handle changes into collection");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */
  BLR_def_property_string_funcs(prop,
                                "rna_ID_override_library_property_operation_refname_get",
                                "rna_ID_override_library_property_operation_refname_length",
                                nullptr);

  prop = BLR_def_string(srna,
                        "subitem_local_name",
                        nullptr,
                        INT_MAX,
                        "Subitem Local Name",
                        "Used to handle changes into collection");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */
  BLR_def_property_string_funcs(prop,
                                "rna_ID_override_library_property_operation_locname_get",
                                "rna_ID_override_library_property_operation_locname_length",
                                nullptr);

  prop = BLR_def_pointer(srna,
                         "subitem_reference_id",
                         "ID",
                         "Subitem Reference ID",
                         "Collection of IDs only, used to disambiguate between potential IDs with "
                         "same name from different libraries");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_pointer(srna,
                         "subitem_local_id",
                         "ID",
                         "Subitem Local ID",
                         "Collection of IDs only, used to disambiguate between potential IDs with "
                         "same name from different libraries");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_int(srna,
                     "subitem_reference_index",
                     -1,
                     -1,
                     INT_MAX,
                     "Subitem Reference Index",
                     "Used to handle changes into collection",
                     -1,
                     INT_MAX);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_int(srna,
                     "subitem_local_index",
                     -1,
                     -1,
                     INT_MAX,
                     "Subitem Local Index",
                     "Used to handle changes into collection",
                     -1,
                     INT_MAX);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_string(srna,
                        "label",
                        nullptr,
                        0,
                        "UI Label",
                        "UI label to display in dedicated view of the Outliner, in place of the "
                        "actual UI widget to edit the value");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */
  BLR_def_property_string_funcs(prop,
                                "rna_ID_override_library_property_operation_label_get",
                                "rna_ID_override_library_property_operation_label_length",
                                nullptr);

  prop = BLR_def_string(srna,
                        "tooltip",
                        nullptr,
                        0,
                        "UI Tooltip",
                        "UI tooltip to display in dedicated view of the Outliner, when the label "
                        "itself cannot provide all required information");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */
  BLR_def_property_string_funcs(prop,
                                "rna_ID_override_library_property_operation_tooltip_get",
                                "rna_ID_override_library_property_operation_tooltip_length",
                                nullptr);
}

static void rna_def_ID_override_library_property_operations(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "IDOverrideLibraryPropertyOperations");
  srna = BLR_def_struct(brna, "IDOverrideLibraryPropertyOperations", nullptr);
  BLR_def_struct_sdna(srna, "IDOverrideLibraryProperty");
  BLR_def_struct_ui_text(srna, "Override Operations", "Collection of override operations");

  /* Add Property */
  func = BLR_def_function(srna, "add", "rna_ID_override_library_property_operations_add");
  BLR_def_function_ui_description(func, "Add a new operation");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_enum(func,
                      "operation",
                      rna_enum_override_library_property_operation_items,
                      LIBOVERRIDE_OP_REPLACE,
                      "Operation",
                      "What override operation is performed");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_boolean(
      func,
      "use_id",
      false,
      "Use ID Pointer Subitem",
      "Whether the found or created liboverride operation should use ID pointers or not");
  parm = BLR_def_string(func,
                        "subitem_reference_name",
                        nullptr,
                        INT_MAX,
                        "Subitem Reference Name",
                        "Used to handle insertions or ID replacements into collection");
  parm = BLR_def_string(func,
                        "subitem_local_name",
                        nullptr,
                        INT_MAX,
                        "Subitem Local Name",
                        "Used to handle insertions or ID replacements into collection");
  parm = BLR_def_pointer(func,
                         "subitem_reference_id",
                         "ID",
                         "Subitem Reference ID",
                         "Used to handle ID replacements into collection");
  parm = BLR_def_pointer(func,
                         "subitem_local_id",
                         "ID",
                         "Subitem Local ID",
                         "Used to handle ID replacements into collection");
  parm = BLR_def_int(func,
                     "subitem_reference_index",
                     -1,
                     -1,
                     INT_MAX,
                     "Subitem Reference Index",
                     "Used to handle insertions or ID replacements into collection",
                     -1,
                     INT_MAX);
  parm = BLR_def_int(func,
                     "subitem_local_index",
                     -1,
                     -1,
                     INT_MAX,
                     "Subitem Local Index",
                     "Used to handle insertions or ID replacements into collection",
                     -1,
                     INT_MAX);
  parm = BLR_def_pointer(func,
                         "property",
                         "IDOverrideLibraryPropertyOperation",
                         "New Operation",
                         "Created operation");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_ID_override_library_property_operations_remove");
  BLR_def_function_ui_description(func, "Remove and delete an operation");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func,
                         "operation",
                         "IDOverrideLibraryPropertyOperation",
                         "Operation",
                         "Override operation to be deleted");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_ID_override_library_property(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "IDOverrideLibraryProperty", nullptr);
  BLR_def_struct_ui_text(
      srna, "ID Library Override Property", "Description of an overridden property");

  /* String pointer, we *should* add get/set/etc.
   * But nullptr rna_path would be a nasty bug anyway. */
  prop = BLR_def_string(srna,
                        "rna_path",
                        nullptr,
                        INT_MAX,
                        "RNA Path",
                        "RNA path leading to that property, from owning ID");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* For now. */

  prop = BLR_def_collection(srna,
                            "operations",
                            "IDOverrideLibraryPropertyOperation",
                            "Operations",
                            "List of overriding operations for a property");
  BLR_def_property_update(prop, NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  rna_def_ID_override_library_property_operations(brna, prop);

  rna_def_ID_override_library_property_operation(brna);
}

static void rna_def_ID_override_library_properties(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "IDOverrideLibraryProperties");
  srna = BLR_def_struct(brna, "IDOverrideLibraryProperties", nullptr);
  BLR_def_struct_sdna(srna, "IDOverrideLibrary");
  BLR_def_struct_ui_text(srna, "Override Properties", "Collection of override properties");

  /* Add Property */
  func = BLR_def_function(srna, "add", "rna_ID_override_library_properties_add");
  BLR_def_function_ui_description(
      func, "Add a property to the override library when it doesn't exist yet");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func,
                         "property",
                         "IDOverrideLibraryProperty",
                         "New Property",
                         "Newly created override property or existing one");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  parm = BLR_def_string(
      func, "rna_path", nullptr, 256, "RNA Path", "RNA-Path of the property to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "remove", "rna_ID_override_library_properties_remove");
  BLR_def_function_ui_description(func, "Remove and delete a property");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func,
                         "property",
                         "IDOverrideLibraryProperty",
                         "Property",
                         "Override property to be deleted");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_ID_override_library(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "IDOverrideLibrary", nullptr);
  BLR_def_struct_ui_text(
      srna, "ID Library Override", "Struct gathering all data needed by overridden linked IDs");

  prop = BLR_def_pointer(
      srna, "reference", "ID", "Reference ID", "Linked ID used as reference by this override");
  BLR_def_property_update(prop, NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);

  BLR_def_pointer(
      srna,
      "hierarchy_root",
      "ID",
      "Hierarchy Root ID",
      "Library override ID used as root of the override hierarchy this ID is a member of");

  prop = BLR_def_boolean(srna,
                         "is_in_hierarchy",
                         true,
                         "Is In Hierarchy",
                         "Whether this library override is defined as part of a library "
                         "hierarchy, or as a single, isolated and autonomous override");
  BLR_def_property_update(prop, NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", LIBOVERRIDE_FLAG_NO_HIERARCHY);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_boolean(srna,
                         "is_system_override",
                         false,
                         "Is System Override",
                         "Whether this library override exists only for the override hierarchy, "
                         "or if it is actually editable by the user");
  BLR_def_property_update(prop, NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIBOVERRIDE_FLAG_SYSTEM_DEFINED);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_collection(srna,
                            "properties",
                            "IDOverrideLibraryProperty",
                            "Properties",
                            "List of overridden properties");
  BLR_def_property_update(prop, NC_WM | ND_LIB_OVERRIDE_CHANGED, nullptr);
  rna_def_ID_override_library_properties(brna, prop);

  /* Update function. */
  func = BLR_def_function(srna, "operations_update", "rna_ID_override_library_operations_update");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func,
                                  "Update the library override operations based on the "
                                  "differences between this override ID and its reference");

  func = BLR_def_function(srna, "reset", "rna_ID_override_library_reset");
  BLR_def_function_ui_description(func,
                                  "Reset this override to match again its linked reference ID");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_boolean(
      func,
      "do_hierarchy",
      true,
      "",
      "Also reset all the dependencies of this override to match their reference linked IDs");
  BLR_def_boolean(func,
                  "set_system_override",
                  false,
                  "",
                  "Reset all user-editable overrides as (non-editable) system overrides");

  func = BLR_def_function(srna, "destroy", "rna_ID_override_library_destroy");
  BLR_def_function_ui_description(
      func, "Delete this override ID and remap its usages to its linked reference ID instead");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_boolean(func,
                  "do_hierarchy",
                  true,
                  "",
                  "Also delete all the dependencies of this override and remap their usages to "
                  "their reference linked IDs");

  func = BLR_def_function(srna, "resync", "rna_ID_override_library_resync");
  BLR_def_function_ui_description(
      func, "Resync the data-block and its sub-hierarchy, or the whole hierarchy if requested");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  parm = BLR_def_boolean(
      func, "success", false, "Success", "Whether the resync process was successful or not");
  BLR_def_function_return(func, parm);
  parm = BLR_def_pointer(
      func,
      "scene",
      "Scene",
      "",
      "The scene to operate in (for contextual things like keeping active object active, ensuring "
      "all overridden objects remain instantiated, etc.)");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_pointer(func,
                         "view_layer",
                         "ViewLayer",
                         "",
                         "The view layer to operate in (same usage as the ``scene`` data, in case "
                         "it is not provided the scene's collection will be used instead)");
  parm = BLR_def_pointer(
      func,
      "residual_storage",
      "Collection",
      "",
      "Collection where to store objects that are instantiated in any other collection anymore "
      "(garbage collection, will be created if needed and none is provided)");
  BLR_def_boolean(func,
                  "do_hierarchy_enforce",
                  false,
                  "",
                  "Enforce restoring the dependency hierarchy between data-blocks to match the "
                  "one from the reference linked hierarchy (WARNING: if some ID pointers have "
                  "been purposely overridden, these will be reset to their default value)");
  BLR_def_boolean(
      func,
      "do_whole_hierarchy",
      false,
      "",
      "Resync the whole hierarchy this data-block belongs to, not only its own sub-hierarchy");

  rna_def_ID_override_library_property(brna);
}

static void rna_def_ID(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop, *parm;

  static const EnumPropertyItem update_flag_items[] = {
      {ID_RECALC_TRANSFORM, "OBJECT", 0, "Object", ""},
      {ID_RECALC_GEOMETRY, "DATA", 0, "Data", ""},
      {ID_RECALC_ANIMATION, "TIME", 0, "Time", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem rename_mode_items[] = {
      {int(IDNewNameMode::RenameExistingNever),
       "NEVER",
       0,
       "Never Rename",
       "Never rename an existing ID whose name would conflict, the currently renamed ID will get "
       "a numeric suffix appended to its new name"},
      {int(IDNewNameMode::RenameExistingAlways),
       "ALWAYS",
       0,
       "Always Rename",
       "Always rename an existing ID whose name would conflict, ensuring that the currently "
       "renamed ID will get requested name"},
      {int(IDNewNameMode::RenameExistingSameRoot),
       "SAME_ROOT",
       0,
       "Rename If Same Root",
       "Only rename an existing ID whose name would conflict if its name root (everything besides "
       "the numerical suffix) is the same as the existing name of the currently renamed ID"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem rename_result_items[] = {
      {int(IDNewNameResult::Action::UNCHANGED),
       "UNCHANGED",
       0,
       "Unchanged",
       "The ID was not renamed, e.g. because it is already named as requested"},
      {int(IDNewNameResult::Action::UNCHANGED_COLLISION),
       "UNCHANGED_COLLISION",
       0,
       "Unchanged Due to Collision",
       "The ID was not renamed, because requested name would have collided with another existing "
       "ID's name, and the automatically adjusted name was the same as the current ID's name"},
      {int(IDNewNameResult::Action::RENAMED_NO_COLLISION),
       "RENAMED_NO_COLLISION",
       0,
       "Renamed Without Collision",
       "The ID was renamed as requested, without creating any name collision"},
      {int(IDNewNameResult::Action::RENAMED_COLLISION_ADJUSTED),
       "RENAMED_COLLISION_ADJUSTED",
       0,
       "Renamed With Collision",
       "The ID was renamed with adjustment of the requested name, to avoid a name collision"},
      {int(IDNewNameResult::Action::RENAMED_COLLISION_FORCED),
       "RENAMED_COLLISION_FORCED",
       0,
       "Renamed Enforced With Collision",
       "The ID was renamed as requested, also renaming another ID to avoid a name collision"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "ID", nullptr);
  BLR_def_struct_ui_text(
      srna,
      "ID",
      "Base type for data-blocks, defining a unique name, linking from other libraries "
      "and garbage collection");
  BLR_def_struct_flag(srna, STRUCT_ID | STRUCT_ID_REFCOUNT);
  BLR_def_struct_refine_func(srna, "rna_ID_refine");
  BLR_def_struct_idprops_func(srna, "rna_ID_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_ID_system_idprops");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Name", "Unique data-block ID name (within a same type and library)");
  BLR_def_property_string_funcs(prop, "rna_ID_name_get", "rna_ID_name_length", "rna_ID_name_set");
  BLR_def_property_string_maxlength(prop, MAX_ID_NAME - 2);
  BLR_def_property_editable_func(prop, "rna_ID_name_editable");
  BLR_def_property_update(prop, NC_ID | NA_RENAME, nullptr);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "name_full", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Full Name", "Unique data-block ID name, including library one if any");
  BLR_def_property_string_funcs(prop, "rna_ID_name_full_get", "rna_ID_name_full_length", nullptr);
  BLR_def_property_string_maxlength(prop, MAX_ID_FULL_NAME);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "id_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_ui_text(prop, "Type", "Type identifier of this data-block");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_ID);
  BLR_def_property_enum_items(prop, rna_enum_id_type_items);
  BLR_def_property_enum_funcs(prop, "rna_ID_type_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);

  prop = BLR_def_property(srna, "session_uid", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Session UID",
      "A session-wide unique identifier for the data block that remains the "
      "same across renames and internal reallocations, unchanged when reloading the file");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "deep_hash", PROP_STRING, PROP_BYTESTRING);
  BLR_def_property_string_sdna(prop, nullptr, "deep_hash.data");
  BLR_def_property_ui_text(
      prop,
      "Linked Packed Deep Hash",
      "Hash representing a unique version of a packed linked data and all of its dependencies");
  BLR_def_property_string_maxlength(prop, int(sizeof(ID::deep_hash.data)) + 1);
  BLR_def_property_string_funcs(prop, "rna_ID_deephash_get", "rna_ID_deephash_len", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "is_evaluated", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Is Evaluated",
      "Whether this ID is runtime-only, evaluated data-block, or actual data from .blend file");
  BLR_def_property_boolean_funcs(prop, "rna_ID_is_evaluated_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "original", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "ID");
  BLR_def_property_ui_text(
      prop,
      "Original ID",
      "Actual data-block from .blend file (Main database) that generated that evaluated one");
  BLR_def_property_pointer_funcs(prop, "rna_ID_original_get", nullptr, nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_flag(prop, PROP_HIDDEN);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);

  prop = BLR_def_property(srna, "users", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "us");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Users", "Number of times this data-block is referenced");

  prop = BLR_def_property(srna, "use_fake_user", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ID_FLAG_FAKEUSER);
  BLR_def_property_ui_text(prop, "Fake User", "Save this data-block even if it has no users");
  BLR_def_property_ui_icon(prop, ICON_FAKE_USER_OFF, true);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_ID_fake_user_set");

  prop = BLR_def_property(srna, "use_extra_user", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tag", ID_TAG_EXTRAUSER);
  BLR_def_property_ui_text(
      prop,
      "Extra User",
      "Indicates whether an extra user is set or not (mainly for internal/debug usages)");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_ID_extra_user_set");

  prop = BLR_def_property(srna, "is_embedded_data", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ID_FLAG_EMBEDDED_DATA);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop,
      "Embedded Data",
      "This data-block is not an independent one, but is actually a sub-data of another ID "
      "(typical example: root node trees or master collections)");

  prop = BLR_def_property(srna, "is_linked_packed", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ID_FLAG_LINKED_AND_PACKED);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop, "Linked Packed", "This data-block is linked and packed into the .blend file");

  prop = BLR_def_property(srna, "is_missing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tag", ID_TAG_MISSING);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Missing Data",
                           "This data-block is a place-holder for missing linked data (i.e. it is "
                           "[an override of] a linked data that could not be found anymore)");

  prop = BLR_def_property(srna, "is_runtime_data", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tag", ID_TAG_RUNTIME);
  BLR_def_property_editable_func(prop, "rna_ID_is_runtime_editable");
  BLR_def_property_boolean_funcs(prop, "rna_ID_is_runtime_get", nullptr);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop,
                           "Runtime Data",
                           "This data-block is runtime data, i.e. it won't be saved in .blend "
                           "file. Note that e.g. evaluated IDs are always runtime, so this value "
                           "is only editable for data-blocks in Main data-base.");

  prop = BLR_def_property(srna, "is_editable", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_ID_is_editable_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Editable",
                           "This data-block is editable in the user interface. Linked data-blocks "
                           "are not editable, except if they were loaded as editable assets.");

  prop = BLR_def_property(srna, "tag", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tag", ID_TAG_DOIT);
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);
  BLR_def_property_ui_text(prop,
                           "Tag",
                           "Tools can use this to tag data for their own purposes "
                           "(initial state is undefined)");

  prop = BLR_def_property(srna, "is_library_indirect", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tag", ID_TAG_INDIRECT);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Is Indirect", "Is this ID block linked indirectly");

  prop = BLR_def_property(srna, "library", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "lib");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop, "Library", "Library file the data-block is linked from");

  prop = BLR_def_pointer(
      srna,
      "library_weak_reference",
      "LibraryWeakReference",
      "Library Weak Reference",
      "Weak reference to the data-block in a library .blend file this "
      "originated from. For re-use of already appended data and linked editable assets");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);

  prop = BLR_def_property(srna, "asset_data", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_pointer_funcs(prop, nullptr, "rna_ID_asset_data_set", nullptr, nullptr);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop, "Asset Data", "Additional data for an asset data-block");

  prop = BLR_def_pointer(
      srna, "override_library", "IDOverrideLibrary", "Library Override", "Library override data");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop,
                                 PROPOVERRIDE_NO_COMPARISON | PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_pointer(srna,
                         "preview",
                         "ImagePreview",
                         "Preview",
                         "Preview image and icon of this data-block (always None if not supported "
                         "for this type of data)");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_pointer_funcs(prop, "rna_IDPreview_get", nullptr, nullptr, nullptr);

  /* functions */
  func = BLR_def_function(srna, "rename", "rna_ID_rename");
  BLR_def_function_ui_description(
      func, "More refined handling in case the new name collides with another ID's name");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_string(func,
                        "name",
                        nullptr,
                        MAX_NAME,
                        "",
                        "New name to rename the ID to, if empty will re-use the current ID name");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "mode",
                      rename_mode_items,
                      int(IDNewNameMode::RenameExistingNever),
                      "",
                      "How to handle name collision, in case the requested new name is already "
                      "used by another ID of the same type");
  parm = BLR_def_enum(func,
                      "id_rename_result",
                      rename_result_items,
                      int(IDNewNameResult::Action::UNCHANGED),
                      "",
                      "How did the renaming of the data-block went on");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "evaluated_get", "rna_ID_evaluated_get");
  BLR_def_function_ui_description(
      func,
      "Get corresponding evaluated ID from the given dependency graph. Note that this does not "
      "ensure the dependency graph is fully evaluated, it just returns the result of the last "
      "evaluation.");
  parm = BLR_def_pointer(
      func, "depsgraph", "Depsgraph", "", "Dependency graph to perform lookup in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_pointer(func, "id", "ID", "", "New copy of the ID");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "copy", "rna_ID_copy");
  BLR_def_function_ui_description(
      func,
      "Create a copy of this data-block (not supported for all data-blocks). "
      "The result is added to the Blend-File Data (Main database), with all references to other "
      "data-blocks ensured to be from within the same Blend-File Data.");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "id", "ID", "", "New copy of the ID");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "asset_mark", "rna_ID_asset_mark");
  BLR_def_function_ui_description(
      func,
      "Enable easier reuse of the data-block through the Asset Browser, with the help of "
      "customizable metadata (like previews, descriptions and tags)");

  func = BLR_def_function(srna, "asset_clear", "rna_ID_asset_clear");
  BLR_def_function_ui_description(
      func,
      "Delete all asset metadata and turn the asset data-block back into a normal data-block");

  func = BLR_def_function(srna, "asset_generate_preview", "rna_ID_asset_generate_preview");
  BLR_def_function_ui_description(
      func, "Generate preview image (might be scheduled in a background thread)");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "override_create", "rna_ID_override_create");
  BLR_def_function_ui_description(func,
                                  "Create an overridden local copy of this linked data-block (not "
                                  "supported for all data-blocks)");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "id", "ID", "", "New overridden local copy of the ID");
  BLR_def_function_return(func, parm);
  BLR_def_boolean(func,
                  "remap_local_usages",
                  false,
                  "",
                  "Whether local usages of the linked ID should be remapped to the new "
                  "library override of it");

  func = BLR_def_function(srna, "override_hierarchy_create", "rna_ID_override_hierarchy_create");
  BLR_def_function_ui_description(
      func,
      "Create an overridden local copy of this linked data-block, and most of its dependencies "
      "when it is a Collection or and Object");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "id", "ID", "", "New overridden local copy of the root ID");
  BLR_def_function_return(func, parm);
  parm = BLR_def_pointer(
      func, "scene", "Scene", "", "In which scene the new overrides should be instantiated");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_pointer(func,
                         "view_layer",
                         "ViewLayer",
                         "",
                         "In which view layer the new overrides should be instantiated");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  BLR_def_pointer(func,
                  "reference",
                  "ID",
                  "",
                  "Another ID (usually an Object or Collection) used as a hint to decide where to "
                  "instantiate the new overrides");
  BLR_def_boolean(func,
                  "do_fully_editable",
                  false,
                  "",
                  "Make all library overrides generated by this call fully editable by the user "
                  "(none will be 'system overrides')");

  func = BLR_def_function(srna, "user_clear", "rna_ID_user_clear");
  BLR_def_function_ui_description(func,
                                  "Clear the user count of a data-block so its not saved, "
                                  "on reload the data will be removed");

  func = BLR_def_function(srna, "user_remap", "rna_ID_user_remap");
  BLR_def_function_ui_description(
      func, "Replace all usage in the .blend file of this ID by new given one");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "new_id", "ID", "", "New ID to use");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  func = BLR_def_function(srna, "make_local", "rna_ID_make_local");
  BLR_def_function_ui_description(
      func,
      "Make this data-block local, return local one "
      "(may be a copy of the original, in case it is also indirectly used)");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_boolean(func, "clear_proxy", true, "", "Deprecated, has no effect");
  parm = BLR_def_boolean(func,
                         "clear_liboverride",
                         false,
                         "",
                         "Remove potential library override data from the newly made local data");
  BLR_def_boolean(
      func,
      "clear_asset_data",
      true,
      "",
      "Remove potential asset metadata so the newly local data-block is not treated as asset "
      "data-block and won't show up in asset libraries");
  parm = BLR_def_pointer(func, "id", "ID", "", "This ID, or the new ID if it was copied");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "user_of_id", "BLK_library_ID_use_ID");
  BLR_def_function_ui_description(func,
                                  "Count the number of times that ID uses/references given one");
  parm = BLR_def_pointer(func, "id", "ID", "", "ID to count usages");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_int(func,
                     "count",
                     0,
                     0,
                     INT_MAX,
                     "",
                     "Number of usages/references of given id by current data-block",
                     0,
                     INT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "animation_data_create", "rna_ID_animation_data_create");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(
      func, "Create animation data to this ID, note that not all ID types support this");
  parm = BLR_def_pointer(func, "anim_data", "AnimData", "", "New animation data or None");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "animation_data_clear", "rna_ID_animation_data_free");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Clear animation on this ID");

  func = BLR_def_function(srna, "update_tag", "rna_ID_update_tag");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func,
                                  "Tag the ID to update its display data, "
                                  "e.g. when calling :class:`blinder.types.ViewLayer.update`");
  BLR_def_enum_flag(func, "refresh", update_flag_items, 0, "", "Type of updates to perform");

  func = BLR_def_function(srna, "preview_ensure", "BLK_previewimg_id_ensure");
  BLR_def_function_ui_description(func,
                                  "Ensure that this ID has preview data (if ID type supports it)");
  parm = BLR_def_pointer(
      func, "preview_image", "ImagePreview", "", "The existing or created preview");
  BLR_def_function_return(func, parm);

#  ifdef WITH_PYTHON
  BLR_def_struct_register_funcs(srna, nullptr, nullptr, "rna_ID_instance");
#  endif
}

static void rna_def_library(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Library", "ID");
  BLR_def_struct_ui_text(srna, "Library", "External .blend file from which data is linked");
  BLR_def_struct_ui_icon(srna, ICON_LIBRARY_DATA_DIRECT);

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "filepath");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_ui_text(prop,
                           "File Path",
                           "Path to the library .blend file. WARNING: Typically, this value "
                           "should be considered read-only, changing this path without proper "
                           "processing afterwards can leave Blender data in an invalid state");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Library_filepath_set");

  prop = BLR_def_property(srna, "parent", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_funcs(prop, "rna_Library_parent_get", nullptr, nullptr, nullptr);
  BLR_def_property_struct_type(prop, "Library");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop, "Parent", "");

  prop = BLR_def_property(srna, "packed_file", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "packedfile");
  BLR_def_property_ui_text(prop, "Packed File", "");

  prop = BLR_def_int_vector(srna,
                            "version",
                            3,
                            nullptr,
                            0,
                            INT_MAX,
                            "Version",
                            "Version of Blender the library .blend was saved with",
                            0,
                            INT_MAX);
  BLR_def_property_int_funcs(prop, "rna_Library_version_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_THICK_WRAP);

  prop = BLR_def_property(srna, "needs_liboverride_resync", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "runtime->tag", LIBRARY_TAG_RESYNC_REQUIRED);
  BLR_def_property_ui_text(prop,
                           "Library Overrides Need resync",
                           "True if this library contains library overrides that are linked in "
                           "current blend-file, and that had to be recursively resynced on load "
                           "(it is recommended to open and re-save that library blend-file then)");

  prop = BLR_def_property(srna, "is_editable", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "runtime->tag", LIBRARY_ASSET_EDITABLE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Editable",
                           "Data-blocks in this library are editable despite being linked. "
                           "Used by brush assets and their dependencies.");

  prop = BLR_def_property(srna, "is_archive", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIBRARY_FLAG_IS_ARCHIVE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Is Archive",
                           "This library is an 'archive' storage for packed linked IDs "
                           "originally linked from its 'archive parent' library.");

  prop = BLR_def_property(srna, "archive_parent_library", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "archive_parent_library");
  BLR_def_property_struct_type(prop, "Library");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop,
                           "Parent Archive Library",
                           "Source library from which this archive of packed IDs was generated");

  prop = BLR_def_property(srna, "archive_libraries", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Library");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Library_archive_libraries_begin",
                                    "rna_Library_archive_libraries_next",
                                    nullptr,
                                    "rna_Library_archive_libraries_get",
                                    "rna_Library_archive_libraries_length",
                                    "rna_Library_archive_libraries_lookupint",
                                    nullptr,
                                    nullptr);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(
      prop,
      "Archive Libraries",
      "Archive libraries of packed IDs, generated (and owned) by this source library");

  func = BLR_def_function(srna, "reload", "rna_Library_reload");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Reload this library and all its linked data-blocks");
}

static void rna_def_library_weak_reference(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LibraryWeakReference", nullptr);
  BLR_def_struct_ui_text(
      srna,
      "LibraryWeakReference",
      "Read-only external reference to a linked data-block and its library file");

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "library_filepath");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_ui_text(prop, "File Path", "Path to the library .blend file");

  prop = BLR_def_property(srna, "id_name", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "library_id_name");
  BLR_def_property_ui_text(
      prop,
      "ID name",
      "Full ID name in the library .blend file (including the two leading 'id type' chars)");
}

/**
 * \attention This is separate from the above. It allows for RNA functions to
 * return an IDProperty *. See MovieClip.metadata for a usage example.
 */
static void rna_def_idproperty_wrap_ptr(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "IDPropertyWrapPtr", nullptr);
  /* For property groups, both 'user-defined' and system-defined properties are the same.
   * The user-defined access is kept to allow 'dict-type' subscripting in python. */
  BLR_def_struct_idprops_func(srna, "rna_IDPropertyWrapPtr_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_IDPropertyWrapPtr_idprops");
  BLR_def_struct_flag(srna, STRUCT_NO_DATABLOCK_IDPROPERTIES);
}

void BLR_def_ID(BlenderRNA *brna)
{
  StructRNA *srna;

  /* built-in unknown type */
  srna = BLR_def_struct(brna, "UnknownType", nullptr);
  BLR_def_struct_ui_text(
      srna, "Unknown Type", "Stub RNA type used for pointers to unknown or internal data");

  /* built-in any type */
  srna = BLR_def_struct(brna, "AnyType", nullptr);
  BLR_def_struct_ui_text(srna, "Any Type", "RNA type used for pointers to any possible data");

  rna_def_ID(brna);
  rna_def_ID_override_library(brna);
  rna_def_image_preview(brna);
  rna_def_ID_properties(brna);
  rna_def_ID_materials(brna);
  rna_def_library(brna);
  rna_def_library_weak_reference(brna);
  rna_def_idproperty_wrap_ptr(brna);
}

}  // namespace blinder

#endif

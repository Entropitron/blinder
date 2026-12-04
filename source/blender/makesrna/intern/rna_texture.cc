/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cfloat>
#include <cstdlib>

#include "BLD_texture_types.h"

#include "BLK_paint.hh"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_texture_type_items[] = {
    {0, "NONE", 0, "None", ""},
    {TEX_BLEND, "BLEND", ICON_TEXTURE, "Blend", "Procedural - create a ramp texture"},
    {TEX_CLOUDS,
     "CLOUDS",
     ICON_TEXTURE,
     "Clouds",
     "Procedural - create a cloud-like fractal noise texture"},
    {TEX_DISTNOISE,
     "DISTORTED_NOISE",
     ICON_TEXTURE,
     "Distorted Noise",
     "Procedural - noise texture distorted by two noise algorithms"},
    {TEX_IMAGE,
     "IMAGE",
     ICON_IMAGE_DATA,
     "Image or Movie",
     "Allow for images or movies to be used as textures"},
    {TEX_MAGIC,
     "MAGIC",
     ICON_TEXTURE,
     "Magic",
     "Procedural - color texture based on trigonometric functions"},
    {TEX_MARBLE,
     "MARBLE",
     ICON_TEXTURE,
     "Marble",
     "Procedural - marble-like noise texture with wave generated bands"},
    {TEX_MUSGRAVE,
     "MUSGRAVE",
     ICON_TEXTURE,
     "Musgrave",
     "Procedural - highly flexible fractal noise texture"},
    {TEX_NOISE,
     "NOISE",
     ICON_TEXTURE,
     "Noise",
     "Procedural - random noise, gives a different result every time, for every frame, for every "
     "pixel"},
    {TEX_STUCCI, "STUCCI", ICON_TEXTURE, "Stucci", "Procedural - create a fractal noise texture"},
    {TEX_VORONOI,
     "VORONOI",
     ICON_TEXTURE,
     "Voronoi",
     "Procedural - create cell-like patterns based on Worley noise"},
    {TEX_WOOD,
     "WOOD",
     ICON_TEXTURE,
     "Wood",
     "Procedural - wave generated bands or rings, with optional noise"},
    {0, nullptr, 0, nullptr, nullptr},
};

#ifndef BLR_RUNTIME
static const EnumPropertyItem blend_type_items[] = {
    {MTEX_BLEND, "MIX", 0, "Mix", ""},
    BLR_ENUM_ITEM_SEPR,
    {MTEX_DARK, "DARKEN", 0, "Darken", ""},
    {MTEX_MUL, "MULTIPLY", 0, "Multiply", ""},
    BLR_ENUM_ITEM_SEPR,
    {MTEX_LIGHT, "LIGHTEN", 0, "Lighten", ""},
    {MTEX_SCREEN, "SCREEN", 0, "Screen", ""},
    {MTEX_ADD, "ADD", 0, "Add", ""},
    BLR_ENUM_ITEM_SEPR,
    {MTEX_OVERLAY, "OVERLAY", 0, "Overlay", ""},
    {MTEX_SOFT_LIGHT, "SOFT_LIGHT", 0, "Soft Light", ""},
    {MTEX_LIN_LIGHT, "LINEAR_LIGHT", 0, "Linear Light", ""},
    BLR_ENUM_ITEM_SEPR,
    {MTEX_DIFF, "DIFFERENCE", 0, "Difference", ""},
    {MTEX_SUB, "SUBTRACT", 0, "Subtract", ""},
    {MTEX_DIV, "DIVIDE", 0, "Divide", ""},
    BLR_ENUM_ITEM_SEPR,
    {MTEX_BLEND_HUE, "HUE", 0, "Hue", ""},
    {MTEX_BLEND_SAT, "SATURATION", 0, "Saturation", ""},
    {MTEX_BLEND_COLOR, "COLOR", 0, "Color", ""},
    {MTEX_BLEND_VAL, "VALUE", 0, "Value", ""},
    {0, nullptr, 0, nullptr, nullptr},
};
#endif

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLD_particle_types.h"

#  include "MEM_guardedalloc.h"

#  include "BLR_access.hh"

#  include "BLD_string.hh"

#  include "BLK_brush.hh"
#  include "BLK_colorband.hh"
#  include "BLK_context.hh"
#  include "BLK_image.hh"
#  include "BLK_main.hh"
#  include "BLK_main_invariants.hh"
#  include "BLK_node_legacy_types.hh"
#  include "BLK_node_runtime.hh"
#  include "BLK_node_tree_update.hh"
#  include "BLK_texture.h"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "ED_node.hh"
#  include "ED_render.hh"

namespace blinder {

static StructRNA *rna_Texture_refine(PointerRNA *ptr)
{
  Tex *tex = static_cast<Tex *>(ptr->data);

  switch (tex->type) {
    case TEX_BLEND:
      return BLR_BlendTexture;
    case TEX_CLOUDS:
      return BLR_CloudsTexture;
    case TEX_DISTNOISE:
      return BLR_DistortedNoiseTexture;
    case TEX_IMAGE:
      return BLR_ImageTexture;
    case TEX_MAGIC:
      return BLR_MagicTexture;
    case TEX_MARBLE:
      return BLR_MarbleTexture;
    case TEX_MUSGRAVE:
      return BLR_MusgraveTexture;
    case TEX_NOISE:
      return BLR_NoiseTexture;
    case TEX_STUCCI:
      return BLR_StucciTexture;
    case TEX_VORONOI:
      return BLR_VoronoiTexture;
    case TEX_WOOD:
      return BLR_WoodTexture;
    default:
      return BLR_Texture;
  }
}

static void rna_Texture_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  if (GS(id->name) == ID_TE) {
    Tex *tex = id_cast<Tex *>(ptr->owner_id);

    DEG_id_tag_update(&tex->id, 0);
    DEG_id_tag_update(&tex->id, ID_RECALC_EDITORS);
    WM_main_add_notifier(NC_TEXTURE, tex);
    WM_main_add_notifier(NC_MATERIAL | ND_SHADING_DRAW, nullptr);
  }
  else if (GS(id->name) == ID_NT) {
    bNodeTree *ntree = id_cast<bNodeTree *>(ptr->owner_id);
    BLK_main_ensure_invariants(*bmain, ntree->id);
  }
}

static void rna_Texture_mapping_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;
  TexMapping *texmap = static_cast<TexMapping *>(ptr->data);
  BLK_texture_mapping_init(texmap);

  if (GS(id->name) == ID_NT) {
    bNodeTree *ntree = id_cast<bNodeTree *>(ptr->owner_id);
    /* Try to find and tag the node that this #TexMapping belongs to. */
    for (bNode *node : ntree->all_nodes()) {
      /* This assumes that the #TexMapping is stored at the beginning of the node storage. This is
       * generally true, see #NodeTexBase. If the assumption happens to be false, there might be a
       * missing update. */
      if (node->storage == texmap) {
        BLK_ntree_update_tag_node_property(ntree, node);
      }
    }
  }

  rna_Texture_update(bmain, scene, ptr);
}

static void rna_Color_mapping_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  /* nothing to do */
}

/* Used for Texture Properties, used (also) for/in Nodes */
static void rna_Texture_nodes_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Tex *tex = id_cast<Tex *>(ptr->owner_id);

  DEG_id_tag_update(&tex->id, 0);
  DEG_id_tag_update(&tex->id, ID_RECALC_EDITORS);
  WM_main_add_notifier(NC_TEXTURE | ND_NODES, tex);
}

static void rna_Texture_type_set(PointerRNA *ptr, int value)
{
  Tex *tex = static_cast<Tex *>(ptr->data);

  BLK_texture_type_set(tex, eTex_Type(value));
}

void rna_TextureSlotTexture_update(bContext *C, PointerRNA *ptr)
{
  DEG_relations_tag_update(CTX_data_main(C));
  rna_TextureSlot_update(C, ptr);
}

void rna_TextureSlot_update(bContext *C, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  DEG_id_tag_update(id, 0);

  switch (GS(id->name)) {
    case ID_MA:
      WM_main_add_notifier(NC_MATERIAL | ND_SHADING, id);
      WM_main_add_notifier(NC_MATERIAL | ND_SHADING_DRAW, id);
      break;
    case ID_WO:
      WM_main_add_notifier(NC_WORLD, id);
      break;
    case ID_LA:
      WM_main_add_notifier(NC_LAMP | ND_LIGHTING, id);
      WM_main_add_notifier(NC_LAMP | ND_LIGHTING_DRAW, id);
      break;
    case ID_BR: {
      Scene *scene = CTX_data_scene(C);
      MTex *mtex = static_cast<MTex *>(ptr->data);
      bke::paint::invalidate_overlay_tex(*scene, mtex->tex);
      BLK_brush_tag_unsaved_changes(reinterpret_cast<Brush *>(id));
      WM_main_add_notifier(NC_BRUSH, id);
      break;
    }
    case ID_LS:
      WM_main_add_notifier(NC_LINESTYLE, id);
      break;
    case ID_PA: {
      MTex *mtex = static_cast<MTex *>(ptr->data);
      int recalc = ID_RECALC_GEOMETRY;

      if (mtex->mapto & PAMAP_INIT) {
        recalc |= ID_RECALC_PSYS_RESET;
      }
      if (mtex->mapto & PAMAP_CHILD) {
        recalc |= ID_RECALC_PSYS_CHILD;
      }

      DEG_id_tag_update(id, recalc);
      WM_main_add_notifier(NC_OBJECT | ND_PARTICLE | NA_EDITED, nullptr);
      break;
    }
    default:
      break;
  }
}

std::optional<std::string> rna_TextureSlot_path(const PointerRNA *ptr)
{
  MTex *mtex = static_cast<MTex *>(ptr->data);

  /* if there is ID-data, resolve the path using the index instead of by name,
   * since the name used is the name of the texture assigned, but the texture
   * may be used multiple times in the same stack
   */
  if (ptr->owner_id) {
    if (GS(ptr->owner_id->name) == ID_BR) {
      return "texture_slot";
    }
    else {
      PropertyRNA *prop;

      /* find the 'textures' property of the ID-struct */
      PointerRNA id_ptr = BLR_id_pointer_create(ptr->owner_id);
      prop = BLR_struct_find_property(&id_ptr, "texture_slots");

      /* get an iterator for this property, and try to find the relevant index */
      if (prop) {
        int index = BLR_property_collection_lookup_index(&id_ptr, prop, ptr);

        if (index != -1) {
          return fmt::format("texture_slots[{}]", index);
        }
      }
    }
  }

  /* this is a compromise for the remaining cases... */
  if (mtex->tex) {
    char name_esc[(sizeof(mtex->tex->id.name) - 2) * 2];

    BLD_str_escape(name_esc, mtex->tex->id.name + 2, sizeof(name_esc));
    return fmt::format("texture_slots[\"{}\"]", name_esc);
  }

  return "texture_slots[0]";
}

static int rna_TextureSlot_name_length(PointerRNA *ptr)
{
  MTex *mtex = static_cast<MTex *>(ptr->data);

  if (mtex->tex) {
    return strlen(mtex->tex->id.name + 2);
  }

  return 0;
}

static void rna_TextureSlot_name_get(PointerRNA *ptr, char *value)
{
  MTex *mtex = static_cast<MTex *>(ptr->data);

  if (mtex->tex) {
    strcpy(value, mtex->tex->id.name + 2);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_TextureSlot_output_node_get(PointerRNA *ptr)
{
  MTex *mtex = static_cast<MTex *>(ptr->data);
  Tex *tex = mtex->tex;
  int cur = mtex->which_output;

  if (tex) {
    bNodeTree *ntree = tex->nodetree;
    bNode *node;
    if (ntree) {
      for (node = ntree->nodes.first(); node; node = node->next) {
        if (node->type_legacy == TEX_NODE_OUTPUT) {
          if (cur == node->custom1) {
            return cur;
          }
        }
      }
    }
  }

  mtex->which_output = 0;
  return 0;
}

static const EnumPropertyItem *rna_TextureSlot_output_node_itemf(bContext * /*C*/,
                                                                 PointerRNA *ptr,
                                                                 PropertyRNA * /*prop*/,
                                                                 bool *r_free)
{
  MTex *mtex = static_cast<MTex *>(ptr->data);
  Tex *tex = mtex->tex;
  EnumPropertyItem *item = nullptr;
  int totitem = 0;

  if (tex) {
    bNodeTree *ntree = tex->nodetree;
    if (ntree) {
      EnumPropertyItem tmp = {0, "", 0, "", ""};
      bNode *node;

      tmp.value = 0;
      tmp.name = "Not Specified";
      tmp.identifier = "NOT_SPECIFIED";
      BLR_enum_item_add(&item, &totitem, &tmp);

      for (node = ntree->nodes.first(); node; node = node->next) {
        if (node->type_legacy == TEX_NODE_OUTPUT) {
          tmp.value = node->custom1;
          tmp.name = (static_cast<TexNodeOutput *>(node->storage))->name;
          tmp.identifier = tmp.name;
          BLR_enum_item_add(&item, &totitem, &tmp);
        }
      }
    }
  }

  BLR_enum_item_end(&item, &totitem);
  *r_free = true;

  return item;
}

static void rna_Texture_use_color_ramp_set(PointerRNA *ptr, bool value)
{
  Tex *tex = static_cast<Tex *>(ptr->data);

  if (value) {
    tex->flag |= TEX_COLORBAND;
  }
  else {
    tex->flag &= ~TEX_COLORBAND;
  }

  if ((tex->flag & TEX_COLORBAND) && tex->coba == nullptr) {
    tex->coba = BLK_colorband_add(false);
  }
}

static void rna_Texture_use_nodes_update(bContext *C, PointerRNA *ptr)
{
  Tex *tex = static_cast<Tex *>(ptr->data);

  if (tex->use_nodes) {
    tex->type = eTex_Type{};

    if (tex->nodetree == nullptr) {
      ED_node_texture_default(C, tex);
    }
  }

  rna_Texture_nodes_update(CTX_data_main(C), CTX_data_scene(C), ptr);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_texmapping(BlenderRNA *brna)
{
  static const EnumPropertyItem prop_mapping_items[] = {
      {MTEX_FLAT, "FLAT", 0, "Flat", "Map X and Y coordinates directly"},
      {MTEX_CUBE, "CUBE", 0, "Cube", "Map using the normal vector"},
      {MTEX_TUBE, "TUBE", 0, "Tube", "Map with Z as central axis"},
      {MTEX_SPHERE, "SPHERE", 0, "Sphere", "Map with Z as central axis"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_xyz_mapping_items[] = {
      {0, "NONE", 0, "None", ""},
      {1, "X", 0, "X", ""},
      {2, "Y", 0, "Y", ""},
      {3, "Z", 0, "Z", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "TexMapping", nullptr);
  BLR_def_struct_ui_text(srna, "Texture Mapping", "Texture coordinate mapping settings");

  prop = BLR_def_property(srna, "vector_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_property_enum_items(prop, rna_enum_mapping_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of vector that the mapping transforms");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "translation", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "loc");
  BLR_def_property_ui_text(prop, "Location", "");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  /* Not PROP_XYZ, this is now in radians, no more degrees */
  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_EULER);
  BLR_def_property_float_sdna(prop, nullptr, "rot");
  BLR_def_property_ui_text(prop, "Rotation", "");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "size");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(prop, "Scale", "");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "min", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "min");
  BLR_def_property_ui_text(prop, "Minimum", "Minimum value for clipping");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "max", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "max");
  BLR_def_property_ui_text(prop, "Maximum", "Maximum value for clipping");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "use_min", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEXMAP_CLIP_MIN);
  BLR_def_property_ui_text(prop, "Has Minimum", "Whether to use minimum clipping value");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "use_max", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEXMAP_CLIP_MAX);
  BLR_def_property_ui_text(prop, "Has Maximum", "Whether to use maximum clipping value");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "mapping_x", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projx");
  BLR_def_property_enum_items(prop, prop_xyz_mapping_items);
  BLR_def_property_ui_text(prop, "X Mapping", "");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "mapping_y", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projy");
  BLR_def_property_enum_items(prop, prop_xyz_mapping_items);
  BLR_def_property_ui_text(prop, "Y Mapping", "");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "mapping_z", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projz");
  BLR_def_property_enum_items(prop, prop_xyz_mapping_items);
  BLR_def_property_ui_text(prop, "Z Mapping", "");
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");

  prop = BLR_def_property(srna, "mapping", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, prop_mapping_items);
  BLR_def_property_ui_text(prop, "Mapping", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_IMAGE);
  BLR_def_property_update(prop, 0, "rna_Texture_mapping_update");
}

static void rna_def_colormapping(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ColorMapping", nullptr);
  BLR_def_struct_ui_text(srna, "Color Mapping", "Color mapping settings");

  prop = BLR_def_property(srna, "use_color_ramp", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", COLORMAP_USE_RAMP);
  BLR_def_property_ui_text(prop, "Use Color Ramp", "Toggle color ramp operations");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "color_ramp", PROP_POINTER, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "coba");
  BLR_def_property_struct_type(prop, "ColorRamp");
  BLR_def_property_ui_text(prop, "Color Ramp", "");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "brightness", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "bright");
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Brightness", "Adjust the brightness of the texture");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "contrast", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 5);
  BLR_def_property_ui_range(prop, 0, 5, 1, 3);
  BLR_def_property_ui_text(prop, "Contrast", "Adjust the contrast of the texture");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "saturation", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Saturation", "Adjust the saturation of colors in the texture");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "blend_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, blend_type_items);
  BLR_def_property_ui_text(prop, "Blend Type", "Mode used to mix with texture output color");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_COLOR);
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "blend_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color", "Blend color to mix with texture output color");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");

  prop = BLR_def_property(srna, "blend_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Blend Factor", "");
  BLR_def_property_update(prop, 0, "rna_Color_mapping_update");
}

static void rna_def_mtex(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "TextureSlot", nullptr);
  BLR_def_struct_sdna(srna, "MTex");
  BLR_def_struct_ui_text(
      srna, "Texture Slot", "Texture slot defining the mapping and influence of a texture");
  BLR_def_struct_path_func(srna, "rna_TextureSlot_path");
  BLR_def_struct_ui_icon(srna, ICON_TEXTURE_DATA);

  prop = BLR_def_property(srna, "texture", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "tex");
  BLR_def_property_struct_type(prop, "Texture");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_CONTEXT_UPDATE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Texture", "Texture data-block used by this texture slot");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING_LINKS, "rna_TextureSlotTexture_update");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(
      prop, "rna_TextureSlot_name_get", "rna_TextureSlot_name_length", nullptr);
  BLR_def_property_ui_text(prop, "Name", "Texture slot name");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  /* mapping */
  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "ofs");
  BLR_def_property_ui_range(prop, -10, 10, 10, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(
      prop, "Offset", "Fine tune of the texture mapping X, Y and Z locations");
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "size");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL | PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_range(prop, -100, 100, 10, 2);
  BLR_def_property_ui_text(prop, "Size", "Set scaling for the texture's X, Y and Z sizes");
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "r");
  BLR_def_property_array(prop, 3);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(
      prop,
      "Color",
      "Default color for textures that don't return RGB or when RGB to intensity is enabled");
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  prop = BLR_def_property(srna, "blend_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blendtype");
  BLR_def_property_enum_items(prop, blend_type_items);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(prop, "Blend Type", "Mode used to apply the texture");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_COLOR);
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  prop = BLR_def_property(srna, "default_value", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "def_var");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_range(prop, 0, 1, 10, 3);
  BLR_def_property_ui_text(
      prop,
      "Default Value",
      "Value to use for Ref, Spec, Amb, Emit, Alpha, RayMir, TransLu and Hard");
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");

  prop = BLR_def_property(srna, "output_node", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "which_output");
  BLR_def_property_enum_items(prop, rna_enum_dummy_DEFAULT_items);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_enum_funcs(
      prop, "rna_TextureSlot_output_node_get", nullptr, "rna_TextureSlot_output_node_itemf");
  BLR_def_property_ui_text(
      prop, "Output Node", "Which output node to use, for node-based textures");
  BLR_def_property_update(prop, 0, "rna_TextureSlot_update");
}

static void rna_def_filter_common(StructRNA *srna)
{
  PropertyRNA *prop;
  prop = BLR_def_property(srna, "filter_size", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "filtersize");
  BLR_def_property_range(prop, 0.1, 50.0);
  BLR_def_property_ui_range(prop, 0.1, 50.0, 1, 2);
  BLR_def_property_ui_text(prop, "Filter Size", "Multiply the filter size used by interpolation");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static const EnumPropertyItem prop_noise_basis_items[] = {
    {TEX_BLENDER,
     "BLENDER_ORIGINAL",
     0,
     "Blender Original",
     "Noise algorithm - Blender original: Smooth interpolated noise"},
    {TEX_STDPERLIN,
     "ORIGINAL_PERLIN",
     0,
     "Original Perlin",
     "Noise algorithm - Original Perlin: Smooth interpolated noise"},
    {TEX_NEWPERLIN,
     "IMPROVED_PERLIN",
     0,
     "Improved Perlin",
     "Noise algorithm - Improved Perlin: Smooth interpolated noise"},
    {TEX_VORONOI_F1,
     "VORONOI_F1",
     0,
     "Voronoi F1",
     "Noise algorithm - Voronoi F1: Returns distance to the closest feature point"},
    {TEX_VORONOI_F2,
     "VORONOI_F2",
     0,
     "Voronoi F2",
     "Noise algorithm - Voronoi F2: Returns distance to the 2nd closest feature point"},
    {TEX_VORONOI_F3,
     "VORONOI_F3",
     0,
     "Voronoi F3",
     "Noise algorithm - Voronoi F3: Returns distance to the 3rd closest feature point"},
    {TEX_VORONOI_F4,
     "VORONOI_F4",
     0,
     "Voronoi F4",
     "Noise algorithm - Voronoi F4: Returns distance to the 4th closest feature point"},
    {TEX_VORONOI_F2F1, "VORONOI_F2_F1", 0, "Voronoi F2-F1", "Noise algorithm - Voronoi F1-F2"},
    {TEX_VORONOI_CRACKLE,
     "VORONOI_CRACKLE",
     0,
     "Voronoi Crackle",
     "Noise algorithm - Voronoi Crackle: Voronoi tessellation with sharp edges"},
    {TEX_CELLNOISE,
     "CELL_NOISE",
     0,
     "Cell Noise",
     "Noise algorithm - Cell Noise: Square cell tessellation"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem prop_noise_type[] = {
    {TEX_NOISESOFT, "SOFT_NOISE", 0, "Soft", "Generate soft noise (smooth transitions)"},
    {TEX_NOISEPERL, "HARD_NOISE", 0, "Hard", "Generate hard noise (sharp transitions)"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_texture_clouds(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_clouds_stype[] = {
      {TEX_DEFAULT, "GRAYSCALE", 0, "Grayscale", ""},
      {TEX_COLOR, "COLOR", 0, "Color", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "CloudsTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Clouds Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_depth", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "noisedepth");
  BLR_def_property_range(prop, 0, 30);
  BLR_def_property_ui_range(prop, 0, 24, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Depth", "Depth of the cloud calculation");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisetype");
  BLR_def_property_enum_items(prop, prop_noise_type);
  BLR_def_property_ui_text(prop, "Noise Type", "");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "cloud_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_clouds_stype);
  BLR_def_property_ui_text(
      prop, "Color", "Determine whether Noise returns grayscale or RGB values");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_wood(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_wood_stype[] = {
      {TEX_BAND, "BANDS", 0, "Bands", "Use standard wood texture in bands"},
      {TEX_RING, "RINGS", 0, "Rings", "Use wood texture in rings"},
      {TEX_BANDNOISE, "BANDNOISE", 0, "Band Noise", "Add noise to standard wood"},
      {TEX_RINGNOISE, "RINGNOISE", 0, "Ring Noise", "Add noise to rings"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_wood_noisebasis2[] = {
      {TEX_SIN, "SIN", 0, "Sine", "Use a sine wave to produce bands"},
      {TEX_SAW, "SAW", 0, "Saw", "Use a saw wave to produce bands"},
      {TEX_TRI, "TRI", 0, "Tri", "Use a triangle wave to produce bands"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "WoodTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Wood Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "turbulence", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "turbul");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 200, 10, 2);
  BLR_def_property_ui_text(prop, "Turbulence", "Turbulence of the bandnoise and ringnoise types");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisetype");
  BLR_def_property_enum_items(prop, prop_noise_type);
  BLR_def_property_ui_text(prop, "Noise Type", "");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "wood_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_wood_stype);
  BLR_def_property_ui_text(prop, "Pattern", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_TEXTURE);
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_basis_2", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis2");
  BLR_def_property_enum_items(prop, prop_wood_noisebasis2);
  BLR_def_property_ui_text(prop, "Noise Basis 2", "");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_marble(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_marble_stype[] = {
      {TEX_SOFT, "SOFT", 0, "Soft", "Use soft marble"},
      {TEX_SHARP, "SHARP", 0, "Sharp", "Use more clearly defined marble"},
      {TEX_SHARPER, "SHARPER", 0, "Sharper", "Use very clearly defined marble"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_marble_noisebasis2[] = {
      {TEX_SIN, "SIN", 0, "Sin", "Use a sine wave to produce bands"},
      {TEX_SAW, "SAW", 0, "Saw", "Use a saw wave to produce bands"},
      {TEX_TRI, "TRI", 0, "Tri", "Use a triangle wave to produce bands"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MarbleTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Marble Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "turbulence", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "turbul");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 200, 10, 2);
  BLR_def_property_ui_text(prop, "Turbulence", "Turbulence of the bandnoise and ringnoise types");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_depth", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "noisedepth");
  BLR_def_property_range(prop, 0, 30);
  BLR_def_property_ui_range(prop, 0, 24, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Depth", "Depth of the cloud calculation");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisetype");
  BLR_def_property_enum_items(prop, prop_noise_type);
  BLR_def_property_ui_text(prop, "Noise Type", "");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "marble_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_marble_stype);
  BLR_def_property_ui_text(prop, "Pattern", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_TEXTURE);
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_basis_2", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis2");
  BLR_def_property_enum_items(prop, prop_marble_noisebasis2);
  BLR_def_property_ui_text(prop, "Noise Basis 2", "");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_magic(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MagicTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Magic Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "turbulence", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "turbul");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 200, 10, 2);
  BLR_def_property_ui_text(prop, "Turbulence", "Turbulence of the noise");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_depth", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "noisedepth");
  BLR_def_property_range(prop, 0, 30);
  BLR_def_property_ui_range(prop, 0, 24, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Depth", "Depth of the noise");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_blend(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_blend_progression[] = {
      {TEX_LIN, "LINEAR", 0, "Linear", "Create a linear progression"},
      {TEX_QUAD, "QUADRATIC", 0, "Quadratic", "Create a quadratic progression"},
      {TEX_EASE, "EASING", 0, "Easing", "Create a progression easing from one step to the next"},
      {TEX_DIAG, "DIAGONAL", 0, "Diagonal", "Create a diagonal progression"},
      {TEX_SPHERE, "SPHERICAL", 0, "Spherical", "Create a spherical progression"},
      {TEX_HALO,
       "QUADRATIC_SPHERE",
       0,
       "Quadratic Sphere",
       "Create a quadratic progression in the shape of a sphere"},
      {TEX_RAD, "RADIAL", 0, "Radial", "Create a radial progression"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_flip_axis_items[] = {
      {0, "HORIZONTAL", 0, "Horizontal", "No flipping"},
      {TEX_FLIPBLEND, "VERTICAL", 0, "Vertical", "Flip the texture's X and Y axis"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "BlendTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Blend Texture", "Procedural color blending texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "progression", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_blend_progression);
  BLR_def_property_ui_text(prop, "Progression", "Style of the color blending");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "use_flip_axis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, prop_flip_axis_items);
  BLR_def_property_ui_text(prop, "Flip Axis", "Flip the texture's X and Y axis");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");
}

static void rna_def_texture_stucci(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_stucci_stype[] = {
      {TEX_PLASTIC, "PLASTIC", 0, "Plastic", "Use standard stucci"},
      {TEX_WALLIN, "WALL_IN", 0, "Wall In", "Create Dimples"},
      {TEX_WALLOUT, "WALL_OUT", 0, "Wall Out", "Create Ridges"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "StucciTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Stucci Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "turbulence", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "turbul");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 200, 10, 2);
  BLR_def_property_ui_text(prop, "Turbulence", "Turbulence of the noise");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisetype");
  BLR_def_property_enum_items(prop, prop_noise_type);
  BLR_def_property_ui_text(prop, "Noise Type", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "stucci_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_stucci_stype);
  BLR_def_property_ui_text(prop, "Pattern", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_TEXTURE);
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_noise(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "NoiseTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Noise Texture", "Procedural noise texture");
  BLR_def_struct_sdna(srna, "Tex");
}

static void rna_def_texture_image(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_image_extension[] = {
      {TEX_EXTEND, "EXTEND", 0, "Extend", "Extend by repeating edge pixels of the image"},
      {TEX_CLIP, "CLIP", 0, "Clip", "Clip to image size and set exterior pixels as transparent"},
      {TEX_CLIPCUBE,
       "CLIP_CUBE",
       0,
       "Clip Cube",
       "Clip to cubic-shaped area around the image and set exterior pixels as transparent"},
      {TEX_REPEAT, "REPEAT", 0, "Repeat", "Cause the image to repeat horizontally and vertically"},
      {TEX_CHECKER, "CHECKER", 0, "Checker", "Cause the image to repeat in checker board pattern"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "ImageTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Image Texture", "");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "use_interpolation", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "imaflag", TEX_INTERPOL);
  BLR_def_property_ui_text(prop, "Interpolation", "Interpolate pixels using selected filter");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  /* XXX: I think flip_axis should be a generic Texture property,
   * enabled for all the texture types. */
  prop = BLR_def_property(srna, "use_flip_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "imaflag", TEX_IMAROT);
  BLR_def_property_ui_text(prop, "Flip Axis", "Flip the texture's X and Y axis");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "imaflag", TEX_USEALPHA);
  BLR_def_property_ui_text(prop, "Use Alpha", "Use the alpha channel information in the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_calculate_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "imaflag", TEX_CALCALPHA);
  BLR_def_property_ui_text(
      prop, "Calculate Alpha", "Calculate an alpha channel based on RGB values in the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "invert_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_NEGALPHA);
  BLR_def_property_ui_text(prop, "Invert Alpha", "Invert all the alpha values in the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  rna_def_filter_common(srna);

  prop = BLR_def_property(srna, "extension", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "extend");
  BLR_def_property_enum_items(prop, prop_image_extension);
  BLR_def_property_ui_text(
      prop, "Extension", "How the image is extrapolated past its original bounds");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_IMAGE);
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "repeat_x", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "xrepeat");
  BLR_def_property_range(prop, 1, 512);
  BLR_def_property_ui_text(prop, "Repeat X", "Repetition multiplier in the X direction");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "repeat_y", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "yrepeat");
  BLR_def_property_range(prop, 1, 512);
  BLR_def_property_ui_text(prop, "Repeat Y", "Repetition multiplier in the Y direction");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_mirror_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_REPEAT_XMIR);
  BLR_def_property_ui_text(prop, "Mirror X", "Mirror the image repetition on the X direction");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_mirror_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_REPEAT_YMIR);
  BLR_def_property_ui_text(prop, "Mirror Y", "Mirror the image repetition on the Y direction");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_checker_odd", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_CHECKER_ODD);
  BLR_def_property_ui_text(prop, "Checker Odd", "Odd checker tiles");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_checker_even", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_CHECKER_EVEN);
  BLR_def_property_ui_text(prop, "Checker Even", "Even checker tiles");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "checker_distance", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "checkerdist");
  BLR_def_property_range(prop, 0.0, 0.99);
  BLR_def_property_ui_range(prop, 0.0, 0.99, 0.1, 2);
  BLR_def_property_ui_text(prop, "Checker Distance", "Distance between checker tiles");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

#  if 0

  /* XXX: did this as an array, but needs better descriptions than "1 2 3 4"
   * perhaps a new sub-type could be added?
   * --I actually used single values for this, maybe change later with a BLR_Rect thing? */
  prop = BLR_def_property(srna, "crop_rectangle", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "cropxmin");
  BLR_def_property_array(prop, 4);
  BLR_def_property_range(prop, -10, 10);
  BLR_def_property_ui_text(prop, "Crop Rectangle", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

#  endif

  prop = BLR_def_property(srna, "crop_min_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "cropxmin");
  BLR_def_property_range(prop, -10.0, 10.0);
  BLR_def_property_ui_range(prop, -10.0, 10.0, 1, 2);
  BLR_def_property_ui_text(prop, "Crop Minimum X", "Minimum X value to crop the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "crop_min_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "cropymin");
  BLR_def_property_range(prop, -10.0, 10.0);
  BLR_def_property_ui_range(prop, -10.0, 10.0, 1, 2);
  BLR_def_property_ui_text(prop, "Crop Minimum Y", "Minimum Y value to crop the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "crop_max_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "cropxmax");
  BLR_def_property_range(prop, -10.0, 10.0);
  BLR_def_property_ui_range(prop, -10.0, 10.0, 1, 2);
  BLR_def_property_ui_text(prop, "Crop Maximum X", "Maximum X value to crop the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "crop_max_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "cropymax");
  BLR_def_property_range(prop, -10.0, 10.0);
  BLR_def_property_ui_range(prop, -10.0, 10.0, 1, 2);
  BLR_def_property_ui_text(prop, "Crop Maximum Y", "Maximum Y value to crop the image");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "image", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "ima");
  BLR_def_property_struct_type(prop, "Image");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Image", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
  BLR_def_property_pointer_funcs(
      prop, nullptr, nullptr, nullptr, "rna_Image_no_renderresult_or_viewer_poll");

  prop = BLR_def_property(srna, "image_user", PROP_POINTER, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "iuser");
  BLR_def_property_ui_text(
      prop,
      "Image User",
      "Parameters defining which layer, pass and frame of the image is displayed");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  /* Normal Map */
  prop = BLR_def_property(srna, "use_normal_map", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "imaflag", TEX_NORMALMAP);
  BLR_def_property_ui_text(prop, "Normal Map", "Use image RGB values for normal mapping");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_musgrave(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_musgrave_type[] = {
      {TEX_MFRACTAL, "MULTIFRACTAL", 0, "Multifractal", "Use Perlin noise as a basis"},
      {TEX_RIDGEDMF,
       "RIDGED_MULTIFRACTAL",
       0,
       "Ridged Multifractal",
       "Use Perlin noise with inflection as a basis"},
      {TEX_HYBRIDMF,
       "HYBRID_MULTIFRACTAL",
       0,
       "Hybrid Multifractal",
       "Use Perlin noise as a basis, with extended controls"},
      {TEX_FBM, "FBM", 0, "fBM", "Fractal Brownian Motion, use Brownian noise as a basis"},
      {TEX_HTERRAIN, "HETERO_TERRAIN", 0, "Hetero Terrain", "Similar to multifractal"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MusgraveTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Musgrave", "Procedural musgrave texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "musgrave_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "stype");
  BLR_def_property_enum_items(prop, prop_musgrave_type);
  BLR_def_property_ui_text(prop, "Type", "Fractal noise algorithm");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "dimension_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "mg_H");
  BLR_def_property_range(prop, 0.0001, 2);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Highest Dimension", "Highest fractal dimension");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "lacunarity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "mg_lacunarity");
  BLR_def_property_range(prop, 0, 6);
  BLR_def_property_ui_range(prop, 0, 6, 1, 2);
  BLR_def_property_ui_text(prop, "Lacunarity", "Gap between successive frequencies");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "octaves", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "mg_octaves");
  BLR_def_property_range(prop, 0, 8);
  BLR_def_property_ui_range(prop, 0, 8, 1, 2);
  BLR_def_property_ui_text(prop, "Octaves", "Number of frequencies used");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "mg_offset");
  BLR_def_property_range(prop, 0, 6);
  BLR_def_property_ui_range(prop, 0, 6, 1, 2);
  BLR_def_property_ui_text(prop, "Offset", "The fractal offset");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "gain", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "mg_gain");
  BLR_def_property_range(prop, 0, 6);
  BLR_def_property_ui_range(prop, 0, 6, 1, 2);
  BLR_def_property_ui_text(prop, "Gain", "The gain multiplier");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "ns_outscale");
  BLR_def_property_range(prop, 0, 10);
  BLR_def_property_ui_range(prop, 0, 10, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Intensity", "Intensity of the noise");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_voronoi(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_distance_metric_items[] = {
      {TEX_DISTANCE, "DISTANCE", 0, "Actual Distance", "sqrt(x*x+y*y+z*z)"},
      {TEX_DISTANCE_SQUARED, "DISTANCE_SQUARED", 0, "Distance Squared", "(x*x+y*y+z*z)"},
      {TEX_MANHATTAN,
       "MANHATTAN",
       0,
       "Manhattan",
       "The length of the distance in axial directions"},
      {TEX_CHEBYCHEV, "CHEBYCHEV", 0, "Chebychev", "The length of the longest Axial journey"},
      {TEX_MINKOVSKY_HALF, "MINKOVSKY_HALF", 0, "Minkowski 1/2", "Set Minkowski variable to 0.5"},
      {TEX_MINKOVSKY_FOUR, "MINKOVSKY_FOUR", 0, "Minkowski 4", "Set Minkowski variable to 4"},
      {TEX_MINKOVSKY,
       "MINKOVSKY",
       0,
       "Minkowski",
       "Use the Minkowski function to calculate distance "
       "(exponent value determines the shape of the boundaries)"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_coloring_items[] = {
      /* XXX: OK names / descriptions? */
      {TEX_INTENSITY, "INTENSITY", 0, "Intensity", "Only calculate intensity"},
      {TEX_COL1, "POSITION", 0, "Position", "Color cells by position"},
      {TEX_COL2,
       "POSITION_OUTLINE",
       0,
       "Position and Outline",
       "Use position plus an outline based on F2-F1"},
      {TEX_COL3,
       "POSITION_OUTLINE_INTENSITY",
       0,
       "Position, Outline, and Intensity",
       "Multiply position and outline by intensity"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "VoronoiTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Voronoi", "Procedural voronoi texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "weight_1", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vn_w1");
  BLR_def_property_range(prop, -2, 2);
  BLR_def_property_ui_text(prop, "Weight 1", "Voronoi feature weight 1");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "weight_2", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vn_w2");
  BLR_def_property_range(prop, -2, 2);
  BLR_def_property_ui_text(prop, "Weight 2", "Voronoi feature weight 2");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "weight_3", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vn_w3");
  BLR_def_property_range(prop, -2, 2);
  BLR_def_property_ui_text(prop, "Weight 3", "Voronoi feature weight 3");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "weight_4", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vn_w4");
  BLR_def_property_range(prop, -2, 2);
  BLR_def_property_ui_text(prop, "Weight 4", "Voronoi feature weight 4");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "minkovsky_exponent", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vn_mexp");
  BLR_def_property_range(prop, 0.01, 10);
  BLR_def_property_ui_text(prop, "Minkowski Exponent", "Minkowski exponent");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "distance_metric", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "vn_distm");
  BLR_def_property_enum_items(prop, prop_distance_metric_items);
  BLR_def_property_ui_text(
      prop,
      "Distance Metric",
      "Algorithm used to calculate distance of sample points to feature points");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "color_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "vn_coltype");
  BLR_def_property_enum_items(prop, prop_coloring_items);
  BLR_def_property_ui_text(prop, "Coloring", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "ns_outscale");
  BLR_def_property_range(prop, 0.01, 10);
  BLR_def_property_ui_text(prop, "Noise Intensity", "Scales the intensity of the noise");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture_distorted_noise(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "DistortedNoiseTexture", "Texture");
  BLR_def_struct_ui_text(srna, "Distorted Noise", "Procedural distorted noise texture");
  BLR_def_struct_sdna(srna, "Tex");

  prop = BLR_def_property(srna, "distortion", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "dist_amount");
  BLR_def_property_range(prop, 0, 10);
  BLR_def_property_ui_text(prop, "Distortion Amount", "Amount of distortion");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "noisesize");
  BLR_def_property_range(prop, 0.0001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Noise Size", "Scaling for noise input");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "noise_basis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis2");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Basis", "Noise basis used for turbulence");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "noise_distortion", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "noisebasis");
  BLR_def_property_enum_items(prop, prop_noise_basis_items);
  BLR_def_property_ui_text(prop, "Noise Distortion", "Noise basis for the distortion");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  prop = BLR_def_property(srna, "nabla", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001, 0.1);
  BLR_def_property_ui_range(prop, 0.001, 0.1, 1, 2);
  BLR_def_property_ui_text(prop, "Nabla", "Size of derivative offset used for calculating normal");
  BLR_def_property_update(prop, 0, "rna_Texture_update");
}

static void rna_def_texture(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Texture", "ID");
  BLR_def_struct_sdna(srna, "Tex");
  BLR_def_struct_ui_text(
      srna, "Texture", "Texture data-block used by materials, lights, worlds and brushes");
  BLR_def_struct_ui_icon(srna, ICON_TEXTURE_DATA);
  BLR_def_struct_refine_func(srna, "rna_Texture_refine");

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  // BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_property_enum_items(prop, rna_enum_texture_type_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_Texture_type_set", nullptr);
  BLR_def_property_ui_text(prop, "Type", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_clamp", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", TEX_NO_CLAMP);
  BLR_def_property_ui_text(prop,
                           "Clamp",
                           "Set negative texture RGB and intensity values to zero, for some uses "
                           "like displacement this option can be disabled to get the full range");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "use_color_ramp", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_COLORBAND);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Texture_use_color_ramp_set");
  BLR_def_property_ui_text(prop,
                           "Use Color Ramp",
                           "Map the texture intensity to the color ramp. "
                           "Note that the alpha value is used for image textures, "
                           "enable \"Calculate Alpha\" for images without an alpha channel.");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "color_ramp", PROP_POINTER, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "coba");
  BLR_def_property_struct_type(prop, "ColorRamp");
  BLR_def_property_ui_text(prop, "Color Ramp", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "bright");
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Brightness", "Adjust the brightness of the texture");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "contrast", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 5);
  BLR_def_property_ui_range(prop, 0, 5, 1, 3);
  BLR_def_property_ui_text(prop, "Contrast", "Adjust the contrast of the texture");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "saturation", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Saturation", "Adjust the saturation of colors in the texture");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  /* RGB Factor */
  prop = BLR_def_property(srna, "factor_red", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "rfac");
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Factor Red", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "factor_green", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "gfac");
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Factor Green", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  prop = BLR_def_property(srna, "factor_blue", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "bfac");
  BLR_def_property_range(prop, 0, 2);
  BLR_def_property_ui_range(prop, 0, 2, 1, 3);
  BLR_def_property_ui_text(prop, "Factor Blue", "");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  /* Alpha for preview render */
  prop = BLR_def_property(srna, "use_preview_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TEX_PRV_ALPHA);
  BLR_def_property_ui_text(prop, "Show Alpha", "Show Alpha in Preview Render");
  BLR_def_property_update(prop, 0, "rna_Texture_update");

  /* nodetree */
  prop = BLR_def_property(srna, "use_nodes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_nodes", 1);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(prop, "Use Nodes", "Make this a node-based texture");
  BLR_def_property_update(prop, 0, "rna_Texture_use_nodes_update");

  prop = BLR_def_property(srna, "node_tree", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "nodetree");
  BLR_def_property_clear_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Node Tree", "Node tree for node-based textures");
  BLR_def_property_update(prop, 0, "rna_Texture_nodes_update");

  rna_def_animdata_common(srna);

  /* specific types */
  rna_def_texture_clouds(brna);
  rna_def_texture_wood(brna);
  rna_def_texture_marble(brna);
  rna_def_texture_magic(brna);
  rna_def_texture_blend(brna);
  rna_def_texture_stucci(brna);
  rna_def_texture_noise(brna);
  rna_def_texture_image(brna);
  rna_def_texture_musgrave(brna);
  rna_def_texture_voronoi(brna);
  rna_def_texture_distorted_noise(brna);
  /* XXX add more types here. */

  BLR_api_texture(srna);
}

void BLR_def_texture(BlenderRNA *brna)
{
  rna_def_texture(brna);
  rna_def_mtex(brna);
  rna_def_texmapping(brna);
  rna_def_colormapping(brna);
}

}  // namespace blinder

#endif

/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cerrno>
#include <cstdlib>

#include "BLD_ID.h"
#include "BLD_space_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#ifdef BLR_RUNTIME

#  include "BLD_string.hh"
#  include "BLD_string_utf8.hh"

#  include "BLK_action.hh"
#  include "BLK_annotations.h"
#  include "BLK_armature.hh"
#  include "BLK_brush.hh"
#  include "BLK_camera.h"
#  include "BLK_collection.hh"
#  include "BLK_curve.hh"
#  include "BLK_curves.h"
#  include "BLK_grease_pencil.hh"
#  include "BLK_idtype.hh"
#  include "BLK_image.hh"
#  include "BLK_lattice.hh"
#  include "BLK_lib_id.hh"
#  include "BLK_lib_remap.hh"
#  include "BLK_library.hh"
#  include "BLK_light.h"
#  include "BLK_lightprobe.h"
#  include "BLK_linestyle.h"
#  include "BLK_main_invariants.hh"
#  include "BLK_mask.hh"
#  include "BLK_material.hh"
#  include "BLK_mball.hh"
#  include "BLK_mesh.hh"
#  include "BLK_movieclip.hh"
#  include "BLK_node.hh"
#  include "BLK_object.hh"
#  include "BLK_paint.hh"
#  include "BLK_particle.h"
#  include "BLK_pointcloud.hh"
#  include "BLK_scene.hh"
#  include "BLK_sound.hh"
#  include "BLK_speaker.hh"
#  include "BLK_text.h"
#  include "BLK_texture.h"
#  include "BLK_vfont.hh"
#  include "BLK_volume.hh"
#  include "BLK_world.h"

#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"

#  include "BLD_anim_types.h"
#  include "BLD_armature_types.h"
#  include "BLD_brush_types.h"
#  include "BLD_camera_types.h"
#  include "BLD_collection_types.h"
#  include "BLD_curve_types.h"
#  include "BLD_curves_types.h"
#  include "BLD_gpencil_legacy_types.h"
#  include "BLD_lattice_types.h"
#  include "BLD_light_types.h"
#  include "BLD_lightprobe_types.h"
#  include "BLD_mask_types.h"
#  include "BLD_material_types.h"
#  include "BLD_mesh_types.h"
#  include "BLD_meta_types.h"
#  include "BLD_movieclip_types.h"
#  include "BLD_node_types.h"
#  include "BLD_particle_types.h"
#  include "BLD_pointcloud_types.h"
#  include "BLD_sound_types.h"
#  include "BLD_speaker_types.h"
#  include "BLD_text_types.h"
#  include "BLD_texture_types.h"
#  include "BLD_vfont_types.h"
#  include "BLD_volume_types.h"
#  include "BLD_world_types.h"

#  include "ED_node.hh"
#  include "ED_scene.hh"

#  include "NOD_defaults.hh"

#  include "BLDT_translation.hh"

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

#  include "WM_api.hh"
#  include "WM_types.hh"

namespace blinder {

static void rna_idname_validate(const char *name, char *r_name)
{
  const size_t r_name_len = BLD_strncpy_rlen(r_name, name, MAX_ID_NAME - 2);
  BLD_str_utf8_invalid_strip(r_name, r_name_len);
}

static void rna_Main_ID_remove(Main *bmain,
                               ReportList *reports,
                               PointerRNA *id_ptr,
                               bool do_unlink,
                               bool do_id_user,
                               bool do_ui_user)
{
  ID *id = static_cast<ID *>(id_ptr->data);
  if (id->tag & ID_TAG_NO_MAIN) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is outside of main database and cannot be removed from it",
                BLK_idtype_idcode_to_name(GS(id->name)),
                id->name + 2);
    return;
  }

  const LightProbe *light_probe = nullptr;
  if (GS(id->name) == ID_OB) {
    const Object *ob = reinterpret_cast<Object *>(id);
    if (ob->type == OB_LIGHTPROBE) {
      light_probe = reinterpret_cast<LightProbe *>(ob->data);
    }
  }
  else if (GS(id->name) == ID_LP) {
    light_probe = reinterpret_cast<LightProbe *>(id);
  }

  /* Volume light probes being baked cannot be removed. */
  if (light_probe && light_probe->type == LIGHTPROBE_TYPE_VOLUME) {
    wmWindowManager *wm = bmain->wm.first();
    if (wm && WM_jobs_has_running(wm, nullptr, WM_JOB_TYPE_LIGHT_BAKE)) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "Cannot remove volume light probes while light probe baking is running");
      return;
    }
  }

  if (do_unlink) {
    BLK_id_delete(bmain, id);
    id_ptr->invalidate();
    /* Force full redraw, mandatory to avoid crashes when running this from UI... */
    WM_main_add_notifier(NC_WINDOW, nullptr);
    WM_main_add_notifier(NC_SCENE | ND_OB_ACTIVE, nullptr);
    WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  }
  else if (ID_REAL_USERS(id) <= 0) {
    const int flag = (do_id_user ? 0 : LIB_ID_FREE_NO_USER_REFCOUNT) |
                     (do_ui_user ? 0 : LIB_ID_FREE_NO_UI_USER);
    /* Still using ID flags here, this is in-between commit anyway... */
    BLK_id_free_ex(bmain, id, flag, true);
    id_ptr->invalidate();
  }
  else {
    BLK_reportf(
        reports,
        RPT_ERROR,
        "%s '%s' must have zero users to be removed, found %d (try with do_unlink=True parameter)",
        BLK_idtype_idcode_to_name(GS(id->name)),
        id->name + 2,
        ID_REAL_USERS(id));
  }
}

static ID *rna_Main_pack_linked_ids_hierarchy(struct BlendData *blenddata,
                                              ReportList *reports,
                                              ID *root_id)
{
  if (!ID_IS_LINKED(root_id)) {
    BLK_reportf(reports, RPT_ERROR, "Only linked IDs can be packed");
    return nullptr;
  }
  if (ID_IS_PACKED(root_id)) {
    /* Nothing to do. */
    return root_id;
  }

  Main *bmain = reinterpret_cast<Main *>(blenddata);
  bke::library::pack_linked_id_hierarchy(*bmain, *root_id);

  ID *packed_root_id = root_id->newid;
  BLK_main_id_newptr_and_tag_clear(bmain);

  return packed_root_id;
}

static Camera *rna_Main_cameras_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Camera *camera = BLK_camera_add(bmain, safe_name);
  id_us_min(&camera->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return camera;
}

static Scene *rna_Main_scenes_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Scene *scene = BLK_scene_add(bmain, safe_name);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return scene;
}
static void rna_Main_scenes_remove(
    Main *bmain, bContext *C, ReportList *reports, PointerRNA *scene_ptr, bool do_unlink)
{
  /* don't call BLK_id_free(...) directly */
  Scene *scene = static_cast<Scene *>(scene_ptr->data);

  if (BLK_scene_can_be_removed(bmain, scene)) {
    if (do_unlink) {
      Scene *scene_new = BLK_scene_find_replacement(*bmain, *scene);
      if (scene_new && ED_scene_replace_active_for_deletion(*C, *bmain, *scene, scene_new)) {
        rna_Main_ID_remove(bmain, reports, scene_ptr, do_unlink, true, true);
        return;
      }
    }
    else {
      rna_Main_ID_remove(bmain, reports, scene_ptr, do_unlink, true, true);
      return;
    }
  }

  BLK_reportf(reports,
              RPT_ERROR,
              "Scene '%s' is the last local one, cannot be removed",
              scene->id.name + 2);
}

static Object *rna_Main_objects_new(Main *bmain, ReportList *reports, const char *name, ID *data)
{
  if (data != nullptr && (data->tag & ID_TAG_NO_MAIN)) {
    BLK_report(reports,
               RPT_ERROR,
               "Cannot create object in main database with an evaluated data data-block");
    return nullptr;
  }

  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Object *ob;
  int type = OB_EMPTY;

  if (data) {
    type = BLK_object_obdata_to_type(data);
    if (type == -1) {
      const char *idname;
      if (BLR_enum_id_from_value(rna_enum_id_type_items, GS(data->name), &idname) == 0) {
        idname = "UNKNOWN";
      }

      BLK_reportf(reports, RPT_ERROR, "ID type '%s' is not valid for an object", idname);
      return nullptr;
    }

    id_us_plus(data);
  }

  ob = BLK_object_add_only_object(bmain, ObjectType(type), safe_name);

  ob->data = data;
  BLK_object_materials_sync_length(bmain, ob, ob->data);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return ob;
}

static Material *rna_Main_materials_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Material *material = BLK_material_add(bmain, safe_name);
  id_us_min(&material->id);

  nodes::node_tree_shader_default(nullptr, bmain, &material->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return material;
}

static void rna_Main_materials_gpencil_data(Main * /*bmain*/, PointerRNA *id_ptr)
{
  ID *id = static_cast<ID *>(id_ptr->data);
  Material *ma = id_cast<Material *>(id);
  BLK_gpencil_material_attr_init(ma);
}

static void rna_Main_materials_gpencil_remove(Main * /*bmain*/, PointerRNA *id_ptr)
{
  ID *id = static_cast<ID *>(id_ptr->data);
  Material *ma = id_cast<Material *>(id);
  if (ma->gp_style) {
    MEM_SAFE_DELETE(ma->gp_style);
  }
}

static const EnumPropertyItem *rna_Main_nodetree_type_itemf(bContext * /*C*/,
                                                            PointerRNA * /*ptr*/,
                                                            PropertyRNA * /*prop*/,
                                                            bool *r_free)
{
  return rna_node_tree_type_itemf(nullptr, nullptr, r_free);
}
static bNodeTree *rna_Main_nodetree_new(Main *bmain, const char *name, int type)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  bke::bNodeTreeType *typeinfo = rna_node_tree_type_from_enum(type);
  if (typeinfo) {
    bNodeTree *ntree = bke::node_tree_add_tree(bmain, safe_name, typeinfo->idname.ref());
    BLK_main_ensure_invariants(*bmain);

    id_us_min(&ntree->id);
    return ntree;
  }
  else {
    return nullptr;
  }
}

static Mesh *rna_Main_meshes_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Mesh *mesh = BLK_mesh_add(bmain, safe_name);
  id_us_min(&mesh->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return mesh;
}

/* copied from Mesh_getFromObject and adapted to RNA interface */
static Mesh *rna_Main_meshes_new_from_object(Main *bmain,
                                             ReportList *reports,
                                             Object *object,
                                             bool preserve_all_data_layers,
                                             Depsgraph *depsgraph)
{
  switch (object->type) {
    case OB_FONT:
    case OB_CURVES_LEGACY:
    case OB_SURF:
    case OB_MBALL:
    case OB_MESH:
      break;
    default:
      BLK_report(reports, RPT_ERROR, "Object does not have geometry data");
      return nullptr;
  }

  Mesh *mesh = BLK_mesh_new_from_object_to_bmain(
      bmain, depsgraph, object, preserve_all_data_layers);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return mesh;
}

static Light *rna_Main_lights_new(Main *bmain, const char *name, int type)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Light *lamp = BLK_light_add(bmain, safe_name);
  lamp->type = eLightType(type);
  id_us_min(&lamp->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return lamp;
}

static Image *rna_Main_images_new(Main *bmain,
                                  const char *name,
                                  int width,
                                  int height,
                                  bool alpha,
                                  bool float_buffer,
                                  bool stereo3d,
                                  bool is_data,
                                  bool tiled)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  float color[4] = {0.0, 0.0, 0.0, 1.0};
  Image *image = BLK_image_add_generated(bmain,
                                         width,
                                         height,
                                         safe_name,
                                         alpha ? 32 : 24,
                                         float_buffer,
                                         0,
                                         color,
                                         stereo3d,
                                         is_data,
                                         tiled);
  id_us_min(&image->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return image;
}
static Image *rna_Main_images_load(Main *bmain,
                                   ReportList *reports,
                                   const char *filepath,
                                   bool check_existing)
{
  Image *ima;

  errno = 0;
  if (check_existing) {
    ima = BLK_image_load_exists(bmain, filepath);
  }
  else {
    ima = BLK_image_load(bmain, filepath);
  }

  if (!ima) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Cannot read '%s': %s",
                filepath,
                errno ? strerror(errno) : RPT_("unsupported image format"));
  }

  id_us_min(id_cast<ID *>(ima));

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return ima;
}

static Lattice *rna_Main_lattices_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Lattice *lt = BLK_lattice_add(bmain, safe_name);
  id_us_min(&lt->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return lt;
}

static Curve *rna_Main_curves_new(Main *bmain, const char *name, int type)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Curve *cu = BLK_curve_add(bmain, safe_name, ObjectType(type));
  id_us_min(&cu->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return cu;
}

static MetaBall *rna_Main_metaballs_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  MetaBall *mb = BLK_mball_add(bmain, safe_name);
  id_us_min(&mb->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return mb;
}

static VFont *rna_Main_fonts_load(Main *bmain,
                                  ReportList *reports,
                                  const char *filepath,
                                  bool check_existing)
{
  VFont *font;
  errno = 0;

  if (check_existing) {
    font = BLK_vfont_load_exists(bmain, filepath);
  }
  else {
    font = BLK_vfont_load(bmain, filepath);
  }

  if (!font) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Cannot read '%s': %s",
                filepath,
                errno ? strerror(errno) : RPT_("unsupported font format"));
  }

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return font;
}

static Tex *rna_Main_textures_new(Main *bmain, const char *name, int type)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Tex *tex = BLK_texture_add(bmain, safe_name);
  BLK_texture_type_set(tex, eTex_Type(type));
  id_us_min(&tex->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return tex;
}

static Brush *rna_Main_brushes_new(Main *bmain, const char *name, int mode)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Brush *brush = BLK_brush_add(bmain, safe_name, eObjectMode(mode));
  id_us_min(&brush->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return brush;
}

static void rna_Main_brush_gpencil_data(Main * /*bmain*/, PointerRNA *id_ptr)
{
  ID *id = static_cast<ID *>(id_ptr->data);
  Brush *brush = reinterpret_cast<Brush *>(id);
  BLK_brush_init_gpencil_settings(brush);
}

static World *rna_Main_worlds_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  World *world = BLK_world_add(bmain, safe_name);
  id_us_min(&world->id);

  nodes::node_tree_shader_default(nullptr, bmain, &world->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return world;
}

static Collection *rna_Main_collections_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Collection *collection = BLK_collection_add(bmain, nullptr, safe_name);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return collection;
}

static Speaker *rna_Main_speakers_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Speaker *speaker = BLK_speaker_add(bmain, safe_name);
  id_us_min(&speaker->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return speaker;
}

static bSound *rna_Main_sounds_load(Main *bmain, const char *name, bool check_existing)
{
  bSound *sound;

  if (check_existing) {
    sound = BLK_sound_new_file_exists(bmain, name);
  }
  else {
    sound = BLK_sound_new_file(bmain, name);
  }

  id_us_min(&sound->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return sound;
}

static Text *rna_Main_texts_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Text *text = BLK_text_add(bmain, safe_name);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return text;
}

static Text *rna_Main_texts_load(Main *bmain,
                                 ReportList *reports,
                                 const char *filepath,
                                 bool is_internal)
{
  Text *txt;

  errno = 0;
  txt = BLK_text_load_ex(bmain, filepath, BLK_main_blendfile_path(bmain), is_internal);

  if (!txt) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Cannot read '%s': %s",
                filepath,
                errno ? strerror(errno) : RPT_("unable to load text"));
  }

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return txt;
}

static bArmature *rna_Main_armatures_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  bArmature *arm = BLK_armature_add(bmain, safe_name);
  id_us_min(&arm->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return arm;
}

static bAction *rna_Main_actions_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  bAction *act = BLK_action_add(bmain, safe_name);
  id_fake_user_clear(&act->id);
  id_us_min(&act->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return act;
}

static ParticleSettings *rna_Main_particles_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  ParticleSettings *part = BLK_particlesettings_add(bmain, safe_name);
  id_us_min(&part->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return part;
}

static Palette *rna_Main_palettes_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Palette *palette = BLK_palette_add(bmain, safe_name);
  id_us_min(&palette->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return static_cast<Palette *>(palette);
}

static MovieClip *rna_Main_movieclip_load(Main *bmain,
                                          ReportList *reports,
                                          const char *filepath,
                                          bool check_existing)
{
  MovieClip *clip;

  errno = 0;

  if (check_existing) {
    clip = BLK_movieclip_file_add_exists(bmain, filepath);
  }
  else {
    clip = BLK_movieclip_file_add(bmain, filepath);
  }

  if (clip != nullptr) {
    DEG_relations_tag_update(bmain);
  }
  else {
    BLK_reportf(reports,
                RPT_ERROR,
                "Cannot read '%s': %s",
                filepath,
                errno ? strerror(errno) : RPT_("unable to load movie clip"));
  }

  id_us_min(id_cast<ID *>(clip));

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return clip;
}

static Mask *rna_Main_mask_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Mask *mask = BLK_mask_new(bmain, safe_name);
  id_us_min(&mask->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return mask;
}

static FreestyleLineStyle *rna_Main_linestyles_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  FreestyleLineStyle *linestyle = BLK_linestyle_new(bmain, safe_name);
  id_us_min(&linestyle->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return linestyle;
}

static LightProbe *rna_Main_lightprobe_new(Main *bmain, const char *name, int type)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  LightProbe *probe = BLK_lightprobe_add(bmain, safe_name);

  BLK_lightprobe_type_set(probe, eLightProbeType(type));

  id_us_min(&probe->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return probe;
}

static bGPdata *rna_Main_annotations_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  bGPdata *gpd = BLK_annotations_data_addnew(bmain, safe_name);
  id_us_min(&gpd->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return gpd;
}

static GreasePencil *rna_Main_grease_pencils_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  GreasePencil *grease_pencil = BLK_grease_pencil_add(bmain, safe_name);
  id_us_min(&grease_pencil->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return grease_pencil;
}

static Curves *rna_Main_hair_curves_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Curves *curves = BLK_curves_add(bmain, safe_name);
  id_us_min(&curves->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return curves;
}

static PointCloud *rna_Main_pointclouds_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  PointCloud *pointcloud = BLK_pointcloud_add(bmain, safe_name);
  id_us_min(&pointcloud->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return pointcloud;
}

static Volume *rna_Main_volumes_new(Main *bmain, const char *name)
{
  char safe_name[MAX_ID_NAME - 2];
  rna_idname_validate(name, safe_name);

  Volume *volume = BLK_volume_add(bmain, safe_name);
  id_us_min(&volume->id);

  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);

  return volume;
}

/* tag functions, all the same */
#  define BLR_MAIN_ID_TAG_FUNCS_DEF(_func_name, _listbase_name, _id_type) \
    static void rna_Main_##_func_name##_tag(Main *bmain, bool value) \
    { \
      BLK_main_id_tag_listbase(&bmain->_listbase_name.cast<ID>(), ID_TAG_DOIT, value); \
    }

BLR_MAIN_ID_TAG_FUNCS_DEF(cameras, cameras, ID_CA)
BLR_MAIN_ID_TAG_FUNCS_DEF(scenes, scenes, ID_SCE)
BLR_MAIN_ID_TAG_FUNCS_DEF(objects, objects, ID_OB)
BLR_MAIN_ID_TAG_FUNCS_DEF(materials, materials, ID_MA)
BLR_MAIN_ID_TAG_FUNCS_DEF(node_groups, nodetrees, ID_NT)
BLR_MAIN_ID_TAG_FUNCS_DEF(meshes, meshes, ID_ME)
BLR_MAIN_ID_TAG_FUNCS_DEF(lights, lights, ID_LA)
BLR_MAIN_ID_TAG_FUNCS_DEF(libraries, libraries, ID_LI)
BLR_MAIN_ID_TAG_FUNCS_DEF(screens, screens, ID_SCR)
BLR_MAIN_ID_TAG_FUNCS_DEF(window_managers, wm, ID_WM)
BLR_MAIN_ID_TAG_FUNCS_DEF(images, images, ID_IM)
BLR_MAIN_ID_TAG_FUNCS_DEF(lattices, lattices, ID_LT)
BLR_MAIN_ID_TAG_FUNCS_DEF(curves, curves, ID_CU_LEGACY)
BLR_MAIN_ID_TAG_FUNCS_DEF(metaballs, metaballs, ID_MB)
BLR_MAIN_ID_TAG_FUNCS_DEF(fonts, fonts, ID_VF)
BLR_MAIN_ID_TAG_FUNCS_DEF(textures, textures, ID_TE)
BLR_MAIN_ID_TAG_FUNCS_DEF(brushes, brushes, ID_BR)
BLR_MAIN_ID_TAG_FUNCS_DEF(worlds, worlds, ID_WO)
BLR_MAIN_ID_TAG_FUNCS_DEF(collections, collections, ID_GR)
// BLR_MAIN_ID_TAG_FUNCS_DEF(shape_keys, key, ID_KE)
BLR_MAIN_ID_TAG_FUNCS_DEF(texts, texts, ID_TXT)
BLR_MAIN_ID_TAG_FUNCS_DEF(speakers, speakers, ID_SPK)
BLR_MAIN_ID_TAG_FUNCS_DEF(sounds, sounds, ID_SO)
BLR_MAIN_ID_TAG_FUNCS_DEF(armatures, armatures, ID_AR)
BLR_MAIN_ID_TAG_FUNCS_DEF(actions, actions, ID_AC)
BLR_MAIN_ID_TAG_FUNCS_DEF(particles, particles, ID_PA)
BLR_MAIN_ID_TAG_FUNCS_DEF(palettes, palettes, ID_PAL)
BLR_MAIN_ID_TAG_FUNCS_DEF(gpencils, gpencils, ID_GD_LEGACY)
BLR_MAIN_ID_TAG_FUNCS_DEF(grease_pencils, grease_pencils, ID_GP)
BLR_MAIN_ID_TAG_FUNCS_DEF(movieclips, movieclips, ID_MC)
BLR_MAIN_ID_TAG_FUNCS_DEF(masks, masks, ID_MSK)
BLR_MAIN_ID_TAG_FUNCS_DEF(linestyle, linestyles, ID_LS)
BLR_MAIN_ID_TAG_FUNCS_DEF(cachefiles, cachefiles, ID_CF)
BLR_MAIN_ID_TAG_FUNCS_DEF(paintcurves, paintcurves, ID_PC)
BLR_MAIN_ID_TAG_FUNCS_DEF(workspaces, workspaces, ID_WS)
BLR_MAIN_ID_TAG_FUNCS_DEF(lightprobes, lightprobes, ID_LP)
BLR_MAIN_ID_TAG_FUNCS_DEF(hair_curves, hair_curves, ID_CV)
BLR_MAIN_ID_TAG_FUNCS_DEF(pointclouds, pointclouds, ID_PT)
BLR_MAIN_ID_TAG_FUNCS_DEF(volumes, volumes, ID_VO)

#  undef BLR_MAIN_ID_TAG_FUNCS_DEF

}  // namespace blinder

#else

namespace blinder {

void BLR_api_main(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

#  if 0
  /* maybe we want to add functions in 'blinder.data' still?
   * for now they are all in collections blinder.data.images.new(...) */
  func = BLR_def_function(srna, "add_image", "rna_Main_add_image");
  BLR_def_function_ui_description(func, "Add a new image");
  parm = BLR_def_string_file_path(
      func, "filepath", nullptr, 0, "", "File path to load image from");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  parm = BLR_def_pointer(func, "image", "Image", "", "New image");
  BLR_def_function_return(func, parm);
#  endif

  func = BLR_def_function(srna, "pack_linked_ids_hierarchy", "rna_Main_pack_linked_ids_hierarchy");
  BLR_def_function_ui_description(
      func, "Pack the given linked ID and its dependencies into current blendfile");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "root_id", "ID", "", "Root linked ID to pack");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "packed_id", "ID", "", "The packed ID matching the given root ID");
  BLR_def_function_return(func, parm);
}

void BLR_def_main_cameras(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataCameras");
  srna = BLR_def_struct(brna, "BlendDataCameras", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Cameras", "Collection of cameras");

  func = BLR_def_function(srna, "new", "rna_Main_cameras_new");
  BLR_def_function_ui_description(func, "Add a new camera to the main database");
  parm = BLR_def_string(func, "name", "Camera", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "camera", "Camera", "", "New camera data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a camera from the current blendfile");
  parm = BLR_def_pointer(func, "camera", "Camera", "", "Camera to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this camera before deleting it "
                  "(WARNING: will also delete objects instancing that camera data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this camera");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this camera");

  func = BLR_def_function(srna, "tag", "rna_Main_cameras_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_scenes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataScenes");
  srna = BLR_def_struct(brna, "BlendDataScenes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Scenes", "Collection of scenes");

  func = BLR_def_function(srna, "new", "rna_Main_scenes_new");
  BLR_def_function_ui_description(func, "Add a new scene to the main database");
  parm = BLR_def_string(func, "name", "Scene", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "scene", "Scene", "", "New scene data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_scenes_remove");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a scene from the current blendfile");
  parm = BLR_def_pointer(func, "scene", "Scene", "", "Scene to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this scene before deleting it");

  func = BLR_def_function(srna, "tag", "rna_Main_scenes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_objects(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataObjects");
  srna = BLR_def_struct(brna, "BlendDataObjects", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Objects", "Collection of objects");

  func = BLR_def_function(srna, "new", "rna_Main_objects_new");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Add a new object to the main database");
  parm = BLR_def_string(func, "name", "Object", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "object_data", "ID", "", "Object data or None for an empty object");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* return type */
  parm = BLR_def_pointer(func, "object", "Object", "", "New object data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_ui_description(func, "Remove an object from the current blendfile");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "object", "Object", "", "Object to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this object before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this object");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this object");

  func = BLR_def_function(srna, "tag", "rna_Main_objects_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_materials(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataMaterials");
  srna = BLR_def_struct(brna, "BlendDataMaterials", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Materials", "Collection of materials");

  func = BLR_def_function(srna, "new", "rna_Main_materials_new");
  BLR_def_function_ui_description(func, "Add a new material to the main database");
  parm = BLR_def_string(func, "name", "Material", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "material", "Material", "", "New material data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "create_gpencil_data", "rna_Main_materials_gpencil_data");
  BLR_def_function_ui_description(func, "Add Grease Pencil material settings");
  parm = BLR_def_pointer(func, "material", "Material", "", "Material");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "remove_gpencil_data", "rna_Main_materials_gpencil_remove");
  BLR_def_function_ui_description(func, "Remove Grease Pencil material settings");
  parm = BLR_def_pointer(func, "material", "Material", "", "Material");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a material from the current blendfile");
  parm = BLR_def_pointer(func, "material", "Material", "", "Material to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this material before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this material");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this material");

  func = BLR_def_function(srna, "tag", "rna_Main_materials_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_node_groups(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataNodeTrees");
  srna = BLR_def_struct(brna, "BlendDataNodeTrees", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Node Trees", "Collection of node trees");

  func = BLR_def_function(srna, "new", "rna_Main_nodetree_new");
  BLR_def_function_ui_description(func, "Add a new node tree to the main database");
  parm = BLR_def_string(func, "name", "NodeGroup", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "type", rna_enum_dummy_DEFAULT_items, 0, "Type", "The type of node_group to add");
  BLR_def_property_enum_funcs(parm, nullptr, nullptr, "rna_Main_nodetree_type_itemf");
  BLR_def_parameter_flags(parm, PROP_ENUM_NO_CONTEXT, PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "tree", "NodeTree", "", "New node tree data-block");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a node tree from the current blendfile");
  parm = BLR_def_pointer(func, "tree", "NodeTree", "", "Node tree to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this node tree before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this node tree");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this node tree");

  func = BLR_def_function(srna, "tag", "rna_Main_node_groups_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_meshes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataMeshes");
  srna = BLR_def_struct(brna, "BlendDataMeshes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Meshes", "Collection of meshes");

  func = BLR_def_function(srna, "new", "rna_Main_meshes_new");
  BLR_def_function_ui_description(func, "Add a new mesh to the main database");
  parm = BLR_def_string(func, "name", "Mesh", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "mesh", "Mesh", "", "New mesh data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "new_from_object", "rna_Main_meshes_new_from_object");
  BLR_def_function_ui_description(
      func,
      "Add a new mesh created from given object (undeformed geometry if object is original, and "
      "final evaluated geometry, with all modifiers etc., if object is evaluated)");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "object", "Object", "", "Object to create mesh from");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "preserve_all_data_layers",
                  false,
                  "",
                  "Preserve all data layers in the mesh, like UV maps and vertex groups. "
                  "By default Blinder only computes the subset of data layers needed for viewport "
                  "display and rendering, for better performance.");
  BLR_def_pointer(
      func,
      "depsgraph",
      "Depsgraph",
      "Dependency Graph",
      "Evaluated dependency graph which is required when preserve_all_data_layers is true");
  parm = BLR_def_pointer(func,
                         "mesh",
                         "Mesh",
                         "",
                         "Mesh created from object, remove it if it is only used for export");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a mesh from the current blendfile");
  parm = BLR_def_pointer(func, "mesh", "Mesh", "", "Mesh to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this mesh before deleting it "
                  "(WARNING: will also delete objects instancing that mesh data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this mesh data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this mesh data");

  func = BLR_def_function(srna, "tag", "rna_Main_meshes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_lights(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataLights");
  srna = BLR_def_struct(brna, "BlendDataLights", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Lights", "Collection of lights");

  func = BLR_def_function(srna, "new", "rna_Main_lights_new");
  BLR_def_function_ui_description(func, "Add a new light to the main database");
  parm = BLR_def_string(func, "name", "Light", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "type", rna_enum_light_type_items, 0, "Type", "The type of light to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "light", "Light", "", "New light data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a light from the current blendfile");
  parm = BLR_def_pointer(func, "light", "Light", "", "Light to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this light before deleting it "
                  "(WARNING: will also delete objects instancing that light data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this light data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this light data");

  func = BLR_def_function(srna, "tag", "rna_Main_lights_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_libraries(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataLibraries");
  srna = BLR_def_struct(brna, "BlendDataLibraries", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Libraries", "Collection of libraries");

  func = BLR_def_function(srna, "tag", "rna_Main_libraries_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a library from the current blendfile");
  parm = BLR_def_pointer(func, "library", "Library", "", "Library to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this library before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this library");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this library");
}

void BLR_def_main_screens(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataScreens");
  srna = BLR_def_struct(brna, "BlendDataScreens", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Screens", "Collection of screens");

  func = BLR_def_function(srna, "tag", "rna_Main_screens_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_window_managers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataWindowManagers");
  srna = BLR_def_struct(brna, "BlendDataWindowManagers", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Window Managers", "Collection of window managers");

  func = BLR_def_function(srna, "tag", "rna_Main_window_managers_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_images(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataImages");
  srna = BLR_def_struct(brna, "BlendDataImages", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Images", "Collection of images");

  func = BLR_def_function(srna, "new", "rna_Main_images_new");
  BLR_def_function_ui_description(func, "Add a new image to the main database");
  parm = BLR_def_string(func, "name", "Image", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "width", 1024, 1, INT_MAX, "", "Width of the image", 1, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "height", 1024, 1, INT_MAX, "", "Height of the image", 1, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(func, "alpha", false, "Alpha", "Use alpha channel");
  BLR_def_boolean(
      func, "float_buffer", false, "Float Buffer", "Create an image with floating-point color");
  BLR_def_boolean(func, "stereo3d", false, "Stereo 3D", "Create left and right views");
  BLR_def_boolean(
      func, "is_data", false, "Is Data", "Create image with non-color data color space");
  BLR_def_boolean(func, "tiled", false, "Tiled", "Create a tiled image");
  /* return type */
  parm = BLR_def_pointer(func, "image", "Image", "", "New image data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "load", "rna_Main_images_load");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Load a new image into the main database");
  parm = BLR_def_string_file_path(
      func, "filepath", "File Path", 0, "", "Path of the file to load");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "check_existing",
                  false,
                  "",
                  "Using existing data-block if this file is already loaded");
  /* return type */
  parm = BLR_def_pointer(func, "image", "Image", "", "New image data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove an image from the current blendfile");
  parm = BLR_def_pointer(func, "image", "Image", "", "Image to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this image before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this image");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this image");

  func = BLR_def_function(srna, "tag", "rna_Main_images_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_lattices(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataLattices");
  srna = BLR_def_struct(brna, "BlendDataLattices", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Lattices", "Collection of lattices");

  func = BLR_def_function(srna, "new", "rna_Main_lattices_new");
  BLR_def_function_ui_description(func, "Add a new lattice to the main database");
  parm = BLR_def_string(func, "name", "Lattice", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "lattice", "Lattice", "", "New lattice data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a lattice from the current blendfile");
  parm = BLR_def_pointer(func, "lattice", "Lattice", "", "Lattice to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this lattice before deleting it "
                  "(WARNING: will also delete objects instancing that lattice data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this lattice data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this lattice data");

  func = BLR_def_function(srna, "tag", "rna_Main_lattices_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_curves(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataCurves");
  srna = BLR_def_struct(brna, "BlendDataCurves", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Curves", "Collection of curves");

  func = BLR_def_function(srna, "new", "rna_Main_curves_new");
  BLR_def_function_ui_description(func, "Add a new curve to the main database");
  parm = BLR_def_string(func, "name", "Curve", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "type", rna_enum_object_type_curve_items, 0, "Type", "The type of curve to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "curve", "Curve", "", "New curve data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a curve from the current blendfile");
  parm = BLR_def_pointer(func, "curve", "Curve", "", "Curve to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this curve before deleting it "
                  "(WARNING: will also delete objects instancing that curve data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this curve data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this curve data");

  func = BLR_def_function(srna, "tag", "rna_Main_curves_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_metaballs(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataMetaBalls");
  srna = BLR_def_struct(brna, "BlendDataMetaBalls", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Metaballs", "Collection of metaballs");

  func = BLR_def_function(srna, "new", "rna_Main_metaballs_new");
  BLR_def_function_ui_description(func, "Add a new metaball to the main database");
  parm = BLR_def_string(func, "name", "MetaBall", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "metaball", "MetaBall", "", "New metaball data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a metaball from the current blendfile");
  parm = BLR_def_pointer(func, "metaball", "MetaBall", "", "Metaball to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this metaball before deleting it "
                  "(WARNING: will also delete objects instancing that metaball data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this metaball data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this metaball data");

  func = BLR_def_function(srna, "tag", "rna_Main_metaballs_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_fonts(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataFonts");
  srna = BLR_def_struct(brna, "BlendDataFonts", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Fonts", "Collection of fonts");

  func = BLR_def_function(srna, "load", "rna_Main_fonts_load");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Load a new font into the main database");
  parm = BLR_def_string_file_path(
      func, "filepath", "File Path", 0, "", "path of the font to load");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "check_existing",
                  false,
                  "",
                  "Using existing data-block if this file is already loaded");
  /* return type */
  parm = BLR_def_pointer(func, "vfont", "VectorFont", "", "New font data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a font from the current blendfile");
  parm = BLR_def_pointer(func, "vfont", "VectorFont", "", "Font to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this font before deleting it");
  BLR_def_boolean(
      func, "do_id_user", true, "", "Decrement user counter of all data-blocks used by this font");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this font");

  func = BLR_def_function(srna, "tag", "rna_Main_fonts_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_textures(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataTextures");
  srna = BLR_def_struct(brna, "BlendDataTextures", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Textures", "Collection of textures");

  func = BLR_def_function(srna, "new", "rna_Main_textures_new");
  BLR_def_function_ui_description(func, "Add a new texture to the main database");
  parm = BLR_def_string(func, "name", "Texture", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "type", rna_enum_texture_type_items, 0, "Type", "The type of texture to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "texture", "Texture", "", "New texture data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a texture from the current blendfile");
  parm = BLR_def_pointer(func, "texture", "Texture", "", "Texture to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this texture before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this texture");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this texture");

  func = BLR_def_function(srna, "tag", "rna_Main_textures_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_brushes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataBrushes");
  srna = BLR_def_struct(brna, "BlendDataBrushes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Brushes", "Collection of brushes");

  func = BLR_def_function(srna, "new", "rna_Main_brushes_new");
  BLR_def_function_ui_description(func, "Add a new brush to the main database");
  parm = BLR_def_string(func, "name", "Brush", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "mode",
                      rna_enum_object_mode_items,
                      OB_MODE_TEXTURE_PAINT,
                      "",
                      "Paint Mode for the new brush");
  /* return type */
  parm = BLR_def_pointer(func, "brush", "Brush", "", "New brush data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a brush from the current blendfile");
  parm = BLR_def_pointer(func, "brush", "Brush", "", "Brush to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this brush before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this brush");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this brush");

  func = BLR_def_function(srna, "tag", "rna_Main_brushes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "create_gpencil_data", "rna_Main_brush_gpencil_data");
  BLR_def_function_ui_description(func, "Add Grease Pencil brush settings");
  parm = BLR_def_pointer(func, "brush", "Brush", "", "Brush");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
}

void BLR_def_main_worlds(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataWorlds");
  srna = BLR_def_struct(brna, "BlendDataWorlds", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Worlds", "Collection of worlds");

  func = BLR_def_function(srna, "new", "rna_Main_worlds_new");
  BLR_def_function_ui_description(func, "Add a new world to the main database");
  parm = BLR_def_string(func, "name", "World", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "world", "World", "", "New world data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a world from the current blendfile");
  parm = BLR_def_pointer(func, "world", "World", "", "World to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this world before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this world");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this world");

  func = BLR_def_function(srna, "tag", "rna_Main_worlds_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_collections(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataCollections");
  srna = BLR_def_struct(brna, "BlendDataCollections", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Collections", "Collection of collections");

  func = BLR_def_function(srna, "new", "rna_Main_collections_new");
  BLR_def_function_ui_description(func, "Add a new collection to the main database");
  parm = BLR_def_string(func, "name", "Collection", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "collection", "Collection", "", "New collection data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_ui_description(func, "Remove a collection from the current blendfile");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "collection", "Collection", "", "Collection to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this collection before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this collection");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this collection");

  func = BLR_def_function(srna, "tag", "rna_Main_collections_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_speakers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataSpeakers");
  srna = BLR_def_struct(brna, "BlendDataSpeakers", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Speakers", "Collection of speakers");

  func = BLR_def_function(srna, "new", "rna_Main_speakers_new");
  BLR_def_function_ui_description(func, "Add a new speaker to the main database");
  parm = BLR_def_string(func, "name", "Speaker", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "speaker", "Speaker", "", "New speaker data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a speaker from the current blendfile");
  parm = BLR_def_pointer(func, "speaker", "Speaker", "", "Speaker to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this speaker before deleting it "
                  "(WARNING: will also delete objects instancing that speaker data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this speaker data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this speaker data");

  func = BLR_def_function(srna, "tag", "rna_Main_speakers_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_texts(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataTexts");
  srna = BLR_def_struct(brna, "BlendDataTexts", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Texts", "Collection of texts");

  func = BLR_def_function(srna, "new", "rna_Main_texts_new");
  BLR_def_function_ui_description(func, "Add a new text to the main database");
  parm = BLR_def_string(func, "name", "Text", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "text", "Text", "", "New text data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_ui_description(func, "Remove a text from the current blendfile");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "text", "Text", "", "Text to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this text before deleting it");
  BLR_def_boolean(
      func, "do_id_user", true, "", "Decrement user counter of all data-blocks used by this text");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this text");

  /* load func */
  func = BLR_def_function(srna, "load", "rna_Main_texts_load");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Add a new text to the main database from a file");
  parm = BLR_def_string_file_path(
      func, "filepath", "Path", FILE_MAX, "", "path for the data-block");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  parm = BLR_def_boolean(
      func, "internal", false, "Make internal", "Make text file internal after loading");
  /* return type */
  parm = BLR_def_pointer(func, "text", "Text", "", "New text data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "tag", "rna_Main_texts_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_sounds(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataSounds");
  srna = BLR_def_struct(brna, "BlendDataSounds", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Sounds", "Collection of sounds");

  /* load func */
  func = BLR_def_function(srna, "load", "rna_Main_sounds_load");
  BLR_def_function_ui_description(func, "Add a new sound to the main database from a file");
  parm = BLR_def_string_file_path(
      func, "filepath", "Path", FILE_MAX, "", "path for the data-block");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "check_existing",
                  false,
                  "",
                  "Using existing data-block if this file is already loaded");
  /* return type */
  parm = BLR_def_pointer(func, "sound", "Sound", "", "New text data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a sound from the current blendfile");
  parm = BLR_def_pointer(func, "sound", "Sound", "", "Sound to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this sound before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this sound");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this sound");

  func = BLR_def_function(srna, "tag", "rna_Main_sounds_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_armatures(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataArmatures");
  srna = BLR_def_struct(brna, "BlendDataArmatures", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Armatures", "Collection of armatures");

  func = BLR_def_function(srna, "new", "rna_Main_armatures_new");
  BLR_def_function_ui_description(func, "Add a new armature to the main database");
  parm = BLR_def_string(func, "name", "Armature", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "armature", "Armature", "", "New armature data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove an armature from the current blendfile");
  parm = BLR_def_pointer(func, "armature", "Armature", "", "Armature to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this armature before deleting it "
                  "(WARNING: will also delete objects instancing that armature data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this armature data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this armature data");

  func = BLR_def_function(srna, "tag", "rna_Main_armatures_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_actions(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataActions");
  srna = BLR_def_struct(brna, "BlendDataActions", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Actions", "Collection of actions");

  func = BLR_def_function(srna, "new", "rna_Main_actions_new");
  BLR_def_function_ui_description(func, "Add a new action to the main database");
  parm = BLR_def_string(func, "name", "Action", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "action", "Action", "", "New action data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove an action from the current blendfile");
  parm = BLR_def_pointer(func, "action", "Action", "", "Action to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this action before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this action");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this action");

  func = BLR_def_function(srna, "tag", "rna_Main_actions_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_particles(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataParticles");
  srna = BLR_def_struct(brna, "BlendDataParticles", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Particle Settings", "Collection of particle settings");

  func = BLR_def_function(srna, "new", "rna_Main_particles_new");
  BLR_def_function_ui_description(func,
                                  "Add a new particle settings instance to the main database");
  parm = BLR_def_string(func, "name", "ParticleSettings", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(
      func, "particle", "ParticleSettings", "", "New particle settings data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(
      func, "Remove a particle settings instance from the current blendfile");
  parm = BLR_def_pointer(func, "particle", "ParticleSettings", "", "Particle Settings to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of those particle settings before deleting them");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this particle settings");
  BLR_def_boolean(func,
                  "do_ui_user",
                  true,
                  "",
                  "Make sure interface does not reference this particle settings");

  func = BLR_def_function(srna, "tag", "rna_Main_particles_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_palettes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataPalettes");
  srna = BLR_def_struct(brna, "BlendDataPalettes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Palettes", "Collection of palettes");

  func = BLR_def_function(srna, "new", "rna_Main_palettes_new");
  BLR_def_function_ui_description(func, "Add a new palette to the main database");
  parm = BLR_def_string(func, "name", "Palette", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "palette", "Palette", "", "New palette data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a palette from the current blendfile");
  parm = BLR_def_pointer(func, "palette", "Palette", "", "Palette to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this palette before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this palette");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this palette");

  func = BLR_def_function(srna, "tag", "rna_Main_palettes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_cachefiles(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataCacheFiles");
  srna = BLR_def_struct(brna, "BlendDataCacheFiles", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Cache Files", "Collection of cache files");

  func = BLR_def_function(srna, "tag", "rna_Main_cachefiles_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_paintcurves(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataPaintCurves");
  srna = BLR_def_struct(brna, "BlendDataPaintCurves", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Paint Curves", "Collection of paint curves");

  func = BLR_def_function(srna, "tag", "rna_Main_paintcurves_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}
void BLR_def_main_annotations(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataAnnotations");
  srna = BLR_def_struct(brna, "BlendDataAnnotations", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Annotations", "Collection of annotations");

  func = BLR_def_function(srna, "tag", "rna_Main_gpencils_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "new", "rna_Main_annotations_new");
  BLR_def_function_ui_description(func, "Add a new annotation data-block to the main database");
  parm = BLR_def_string(func, "name", "Annotation", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "annotation", "Annotation", "", "New annotation data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove annotation instance from the current blendfile");
  parm = BLR_def_pointer(func, "annotation", "Annotation", "", "Grease Pencil to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this annotation before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this annotation");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this annotation");
}

void BLR_def_main_grease_pencil(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataGreasePencilsV3");
  srna = BLR_def_struct(brna, "BlendDataGreasePencilsV3", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Grease Pencils", "Collection of Grease Pencils");

  func = BLR_def_function(srna, "tag", "rna_Main_grease_pencils_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "new", "rna_Main_grease_pencils_new");
  BLR_def_function_ui_description(func, "Add a new Grease Pencil data-block to the main database");
  parm = BLR_def_string(func, "name", "GreasePencil", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(
      func, "grease_pencil", "GreasePencil", "", "New Grease Pencil data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func,
                                  "Remove a Grease Pencil instance from the current blendfile");
  parm = BLR_def_pointer(func, "grease_pencil", "GreasePencil", "", "Grease Pencil to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this Grease Pencil before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this Grease Pencil");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this Grease Pencil");
}

void BLR_def_main_movieclips(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataMovieClips");
  srna = BLR_def_struct(brna, "BlendDataMovieClips", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Movie Clips", "Collection of movie clips");

  func = BLR_def_function(srna, "tag", "rna_Main_movieclips_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a movie clip from the current blendfile.");
  parm = BLR_def_pointer(func, "clip", "MovieClip", "", "Movie clip to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this movie clip before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this movie clip");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this movie clip");

  /* load func */
  func = BLR_def_function(srna, "load", "rna_Main_movieclip_load");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(
      func,
      "Add a new movie clip to the main database from a file "
      "(while ``check_existing`` is disabled for consistency with other load functions, "
      "behavior with multiple movie-clips using the same file may incorrectly generate proxies)");
  parm = BLR_def_string_file_path(
      func, "filepath", "Path", FILE_MAX, "", "path for the data-block");
  BLR_def_parameter_flags(parm, PROP_PATH_SUPPORTS_BLEND_RELATIVE, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "check_existing",
                  false,
                  "",
                  "Using existing data-block if this file is already loaded");
  /* return type */
  parm = BLR_def_pointer(func, "clip", "MovieClip", "", "New movie clip data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
}

void BLR_def_main_masks(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataMasks");
  srna = BLR_def_struct(brna, "BlendDataMasks", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Masks", "Collection of masks");

  func = BLR_def_function(srna, "tag", "rna_Main_masks_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* new func */
  func = BLR_def_function(srna, "new", "rna_Main_mask_new");
  BLR_def_function_ui_description(func, "Add a new mask with a given name to the main database");
  parm = BLR_def_string(
      func, "name", nullptr, MAX_ID_NAME - 2, "Mask", "Name of new mask data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "mask", "Mask", "", "New mask data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  /* remove func */
  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a mask from the current blendfile");
  parm = BLR_def_pointer(func, "mask", "Mask", "", "Mask to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this mask before deleting it");
  BLR_def_boolean(
      func, "do_id_user", true, "", "Decrement user counter of all data-blocks used by this mask");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this mask");
}

void BLR_def_main_linestyles(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataLineStyles");
  srna = BLR_def_struct(brna, "BlendDataLineStyles", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Line Styles", "Collection of line styles");

  func = BLR_def_function(srna, "tag", "rna_Main_linestyle_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "new", "rna_Main_linestyles_new");
  BLR_def_function_ui_description(func, "Add a new line style instance to the main database");
  parm = BLR_def_string(func, "name", "FreestyleLineStyle", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "linestyle", "FreestyleLineStyle", "", "New line style data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a line style instance from the current blendfile");
  parm = BLR_def_pointer(func, "linestyle", "FreestyleLineStyle", "", "Line style to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(
      func, "do_unlink", true, "", "Unlink all usages of this line style before deleting it");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this line style");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this line style");
}

void BLR_def_main_workspaces(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataWorkSpaces");
  srna = BLR_def_struct(brna, "BlendDataWorkSpaces", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Workspaces", "Collection of workspaces");

  func = BLR_def_function(srna, "tag", "rna_Main_workspaces_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_lightprobes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataProbes");
  srna = BLR_def_struct(brna, "BlendDataProbes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Light Probes", "Collection of light probes");

  func = BLR_def_function(srna, "new", "rna_Main_lightprobe_new");
  BLR_def_function_ui_description(func, "Add a new light probe to the main database");
  parm = BLR_def_string(func, "name", "Probe", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "type", rna_enum_lightprobes_type_items, 0, "Type", "The type of light probe to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "lightprobe", "LightProbe", "", "New light probe data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a light probe from the current blendfile");
  parm = BLR_def_pointer(func, "lightprobe", "LightProbe", "", "Light probe to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this light probe before deleting it "
                  "(WARNING: will also delete objects instancing that light probe data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this light probe");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this light probe");

  func = BLR_def_function(srna, "tag", "rna_Main_lightprobes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_hair_curves(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataHairCurves");
  srna = BLR_def_struct(brna, "BlendDataHairCurves", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Hair Curves", "Collection of hair curves");

  func = BLR_def_function(srna, "new", "rna_Main_hair_curves_new");
  BLR_def_function_ui_description(func, "Add a new hair to the main database");
  parm = BLR_def_string(func, "name", "Curves", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "curves", "Curves", "", "New curves data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a curves data-block from the current blendfile");
  parm = BLR_def_pointer(func, "curves", "Curves", "", "Curves data-block to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this curves before deleting it "
                  "(WARNING: will also delete objects instancing that curves data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this curves data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this curves data");

  func = BLR_def_function(srna, "tag", "rna_Main_hair_curves_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_pointclouds(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataPointClouds");
  srna = BLR_def_struct(brna, "BlendDataPointClouds", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Point Clouds", "Collection of point clouds");

  func = BLR_def_function(srna, "new", "rna_Main_pointclouds_new");
  BLR_def_function_ui_description(func, "Add a new point cloud to the main database");
  parm = BLR_def_string(func, "name", "PointCloud", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "pointcloud", "PointCloud", "", "New point cloud data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a point cloud from the current blendfile");
  parm = BLR_def_pointer(func, "pointcloud", "PointCloud", "", "Point cloud to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this point cloud before deleting it "
                  "(WARNING: will also delete objects instancing that point cloud data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this point cloud data");
  BLR_def_boolean(func,
                  "do_ui_user",
                  true,
                  "",
                  "Make sure interface does not reference this point cloud data");

  func = BLR_def_function(srna, "tag", "rna_Main_pointclouds_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_def_main_volumes(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "BlendDataVolumes");
  srna = BLR_def_struct(brna, "BlendDataVolumes", nullptr);
  BLR_def_struct_sdna(srna, "Main");
  BLR_def_struct_ui_text(srna, "Main Volumes", "Collection of volumes");

  func = BLR_def_function(srna, "new", "rna_Main_volumes_new");
  BLR_def_function_ui_description(func, "Add a new volume to the main database");
  parm = BLR_def_string(func, "name", "Volume", 0, "", "New name for the data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "volume", "Volume", "", "New volume data-block");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Main_ID_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a volume from the current blendfile");
  parm = BLR_def_pointer(func, "volume", "Volume", "", "Volume to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_boolean(func,
                  "do_unlink",
                  true,
                  "",
                  "Unlink all usages of this volume before deleting it "
                  "(WARNING: will also delete objects instancing that volume data)");
  BLR_def_boolean(func,
                  "do_id_user",
                  true,
                  "",
                  "Decrement user counter of all data-blocks used by this volume data");
  BLR_def_boolean(
      func, "do_ui_user", true, "", "Make sure interface does not reference this volume data");

  func = BLR_def_function(srna, "tag", "rna_Main_volumes_tag");
  parm = BLR_def_boolean(func, "value", false, "Value", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

}  // namespace blinder

#endif

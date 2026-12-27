/* SPDX-FileCopyrightText: 2010 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <optional>

#include <fmt/format.h>

#include "MEM_guardedalloc.h"

#include "BLD_layer_types.h"
#include "BLD_linestyle_types.h"
#include "BLD_material_types.h" /* for ramp blend */
#include "BLD_object_types.h"
#include "BLD_sdna_type_ids.hh"
#include "BLD_texture_types.h"

#include "BLD_listbase.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLK_colorband.hh"
#include "BLK_colortools.hh"
#include "BLK_context.hh"
#include "BLK_freestyle.h"
#include "BLK_idtype.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_linestyle.h"
#include "BLK_node.hh"
#include "BLK_node_legacy_types.hh"
#include "BLK_node_tree_update.hh"
#include "BLK_texture.h"

#include "BLO_read_write.hh"

namespace blinder {

using dna::sdna_struct_id_get;

static void linestyle_init_data(ID *id)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);
  INIT_DEFAULT_STRUCT_AFTER(linestyle, id);

  BLK_linestyle_geometry_modifier_add(linestyle, nullptr, LS_MODIFIER_SAMPLING);
}

static void linestyle_copy_data(Main *bmain,
                                std::optional<Library *> owner_library,
                                ID *id_dst,
                                const ID *id_src,
                                const int flag)
{
  FreestyleLineStyle *linestyle_dst = id_cast<FreestyleLineStyle *>(id_dst);
  const FreestyleLineStyle *linestyle_src = id_cast<const FreestyleLineStyle *>(id_src);

  /* Never handle user-count here for own sub-data. */
  const int flag_subdata = flag | LIB_ID_CREATE_NO_USER_REFCOUNT;
  /* Always need allocation of the embedded ID data. */
  const int flag_embedded_id_data = flag_subdata & ~LIB_ID_CREATE_NO_ALLOCATE;

  for (int a = 0; a < MAX_MTEX; a++) {
    if (linestyle_src->mtex[a]) {
      linestyle_dst->mtex[a] = MEM_new<MTex>(__func__);
      *linestyle_dst->mtex[a] = dna::shallow_copy(*linestyle_src->mtex[a]);
    }
  }

  if (linestyle_src->nodetree) {
    BLK_id_copy_in_lib(bmain,
                       owner_library,
                       &linestyle_src->nodetree->id,
                       &linestyle_dst->id,
                       reinterpret_cast<ID **>(&linestyle_dst->nodetree),
                       flag_embedded_id_data);
  }

  linestyle_dst->color_modifiers.clear_no_delete();
  for (LineStyleModifier &linestyle_modifier : linestyle_src->color_modifiers) {
    BLK_linestyle_color_modifier_copy(linestyle_dst, &linestyle_modifier, flag_subdata);
  }

  linestyle_dst->alpha_modifiers.clear_no_delete();
  for (LineStyleModifier &linestyle_modifier : linestyle_src->alpha_modifiers) {
    BLK_linestyle_alpha_modifier_copy(linestyle_dst, &linestyle_modifier, flag_subdata);
  }

  linestyle_dst->thickness_modifiers.clear_no_delete();
  for (LineStyleModifier &linestyle_modifier : linestyle_src->thickness_modifiers) {
    BLK_linestyle_thickness_modifier_copy(linestyle_dst, &linestyle_modifier, flag_subdata);
  }

  linestyle_dst->geometry_modifiers.clear_no_delete();
  for (LineStyleModifier &linestyle_modifier : linestyle_src->geometry_modifiers) {
    BLK_linestyle_geometry_modifier_copy(linestyle_dst, &linestyle_modifier, flag_subdata);
  }
}

static void linestyle_free_data(ID *id)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);
  LineStyleModifier *linestyle_modifier;

  for (int material_slot_index = 0; material_slot_index < MAX_MTEX; material_slot_index++) {
    MEM_SAFE_DELETE(linestyle->mtex[material_slot_index]);
  }

  /* is no lib link block, but linestyle extension */
  if (linestyle->nodetree) {
    bke::node_tree_free_embedded_tree(linestyle->nodetree);
    MEM_delete(linestyle->nodetree);
    linestyle->nodetree = nullptr;
  }

  while ((linestyle_modifier = linestyle->color_modifiers.first())) {
    BLK_linestyle_color_modifier_remove(linestyle, linestyle_modifier);
  }
  while ((linestyle_modifier = linestyle->alpha_modifiers.first())) {
    BLK_linestyle_alpha_modifier_remove(linestyle, linestyle_modifier);
  }
  while ((linestyle_modifier = linestyle->thickness_modifiers.first())) {
    BLK_linestyle_thickness_modifier_remove(linestyle, linestyle_modifier);
  }
  while ((linestyle_modifier = linestyle->geometry_modifiers.first())) {
    BLK_linestyle_geometry_modifier_remove(linestyle, linestyle_modifier);
  }
}

static void linestyle_foreach_id(ID *id, LibraryForeachIDData *data)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);

  for (int i = 0; i < MAX_MTEX; i++) {
    if (linestyle->mtex[i]) {
      BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
          data, BLK_texture_mtex_foreach_id(data, linestyle->mtex[i]));
    }
  }
  if (linestyle->nodetree) {
    /* nodetree **are owned by IDs**, treat them as mere sub-data and not real ID! */
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, BLK_library_foreach_ID_embedded(data, (ID **)&linestyle->nodetree));
  }

  for (LineStyleModifier &lsm : linestyle->color_modifiers) {
    if (lsm.type == LS_MODIFIER_DISTANCE_FROM_OBJECT) {
      LineStyleColorModifier_DistanceFromObject *p =
          reinterpret_cast<LineStyleColorModifier_DistanceFromObject *>(&lsm);
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, p->target, IDWALK_CB_NOP);
    }
  }
  for (LineStyleModifier &lsm : linestyle->alpha_modifiers) {
    if (lsm.type == LS_MODIFIER_DISTANCE_FROM_OBJECT) {
      LineStyleAlphaModifier_DistanceFromObject *p =
          reinterpret_cast<LineStyleAlphaModifier_DistanceFromObject *>(&lsm);
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, p->target, IDWALK_CB_NOP);
    }
  }
  for (LineStyleModifier &lsm : linestyle->thickness_modifiers) {
    if (lsm.type == LS_MODIFIER_DISTANCE_FROM_OBJECT) {
      LineStyleThicknessModifier_DistanceFromObject *p =
          reinterpret_cast<LineStyleThicknessModifier_DistanceFromObject *>(&lsm);
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, p->target, IDWALK_CB_NOP);
    }
  }
}

static void linestyle_foreach_working_space_color(ID *id,
                                                  const IDTypeForeachColorFunctionCallback &fn)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);

  fn.single(&linestyle->r);
}

static void write_linestyle_color_modifiers(BlendWriter *writer,
                                            ListBaseT<LineStyleModifier> *modifiers)
{
  for (LineStyleModifier &m : *modifiers) {
    int struct_nr;
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_AlongStroke>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_DistanceFromCamera>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_DistanceFromObject>();
        break;
      case LS_MODIFIER_MATERIAL:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_Material>();
        break;
      case LS_MODIFIER_TANGENT:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_Tangent>();
        break;
      case LS_MODIFIER_NOISE:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_Noise>();
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_CreaseAngle>();
        break;
      case LS_MODIFIER_CURVATURE_3D:
        struct_nr = sdna_struct_id_get<LineStyleColorModifier_Curvature_3D>();
        break;
      default:
        struct_nr = sdna_struct_id_get<LineStyleModifier>(); /* this should not happen */
    }
    writer->write_struct_by_id(struct_nr, &m);
  }
  for (LineStyleModifier &m : *modifiers) {
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_AlongStroke *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_DistanceFromCamera *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_DistanceFromObject *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_MATERIAL:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_Material *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_TANGENT:
        writer->write_struct((reinterpret_cast<LineStyleColorModifier_Tangent *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_NOISE:
        writer->write_struct((reinterpret_cast<LineStyleColorModifier_Noise *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_CreaseAngle *>(&m))->color_ramp);
        break;
      case LS_MODIFIER_CURVATURE_3D:
        writer->write_struct(
            (reinterpret_cast<LineStyleColorModifier_Curvature_3D *>(&m))->color_ramp);
        break;
      default:
        break;
    }
  }
}

static void write_linestyle_alpha_modifiers(BlendWriter *writer,
                                            ListBaseT<LineStyleModifier> *modifiers)
{
  for (LineStyleModifier &m : *modifiers) {
    int struct_nr;
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_AlongStroke>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_DistanceFromCamera>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_DistanceFromObject>();
        break;
      case LS_MODIFIER_MATERIAL:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_Material>();
        break;
      case LS_MODIFIER_TANGENT:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_Tangent>();
        break;
      case LS_MODIFIER_NOISE:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_Noise>();
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_CreaseAngle>();
        break;
      case LS_MODIFIER_CURVATURE_3D:
        struct_nr = sdna_struct_id_get<LineStyleAlphaModifier_Curvature_3D>();
        break;
      default:
        struct_nr = sdna_struct_id_get<LineStyleModifier>(); /* this should not happen */
    }
    writer->write_struct_by_id(struct_nr, &m);
  }
  for (LineStyleModifier &m : *modifiers) {
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_AlongStroke *>(&m))->curve);
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_DistanceFromCamera *>(&m))->curve);
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_DistanceFromObject *>(&m))->curve);
        break;
      case LS_MODIFIER_MATERIAL:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_Material *>(&m))->curve);
        break;
      case LS_MODIFIER_TANGENT:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_Tangent *>(&m))->curve);
        break;
      case LS_MODIFIER_NOISE:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_Noise *>(&m))->curve);
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_CreaseAngle *>(&m))->curve);
        break;
      case LS_MODIFIER_CURVATURE_3D:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleAlphaModifier_Curvature_3D *>(&m))->curve);
        break;
      default:
        break;
    }
  }
}

static void write_linestyle_thickness_modifiers(BlendWriter *writer,
                                                ListBaseT<LineStyleModifier> *modifiers)
{
  for (LineStyleModifier &m : *modifiers) {
    int struct_nr;
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_AlongStroke>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_DistanceFromCamera>();
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_DistanceFromObject>();
        break;
      case LS_MODIFIER_MATERIAL:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_Material>();
        break;
      case LS_MODIFIER_CALLIGRAPHY:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_Calligraphy>();
        break;
      case LS_MODIFIER_TANGENT:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_Tangent>();
        break;
      case LS_MODIFIER_NOISE:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_Noise>();
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_CreaseAngle>();
        break;
      case LS_MODIFIER_CURVATURE_3D:
        struct_nr = sdna_struct_id_get<LineStyleThicknessModifier_Curvature_3D>();
        break;
      default:
        struct_nr = sdna_struct_id_get<LineStyleModifier>(); /* this should not happen */
    }
    writer->write_struct_by_id(struct_nr, &m);
  }
  for (LineStyleModifier &m : *modifiers) {
    switch (m.type) {
      case LS_MODIFIER_ALONG_STROKE:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleThicknessModifier_AlongStroke *>(&m))->curve);
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        BLK_curvemapping_blend_write(
            writer,
            (reinterpret_cast<LineStyleThicknessModifier_DistanceFromCamera *>(&m))->curve);
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        BLK_curvemapping_blend_write(
            writer,
            (reinterpret_cast<LineStyleThicknessModifier_DistanceFromObject *>(&m))->curve);
        break;
      case LS_MODIFIER_MATERIAL:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleThicknessModifier_Material *>(&m))->curve);
        break;
      case LS_MODIFIER_TANGENT:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleThicknessModifier_Tangent *>(&m))->curve);
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleThicknessModifier_CreaseAngle *>(&m))->curve);
        break;
      case LS_MODIFIER_CURVATURE_3D:
        BLK_curvemapping_blend_write(
            writer, (reinterpret_cast<LineStyleThicknessModifier_Curvature_3D *>(&m))->curve);
        break;
      default:
        break;
    }
  }
}

static void write_linestyle_geometry_modifiers(BlendWriter *writer,
                                               ListBaseT<LineStyleModifier> *modifiers)
{
  for (LineStyleModifier &m : *modifiers) {
    int struct_nr;
    switch (m.type) {
      case LS_MODIFIER_SAMPLING:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_Sampling>();
        break;
      case LS_MODIFIER_BEZIER_CURVE:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_BezierCurve>();
        break;
      case LS_MODIFIER_SINUS_DISPLACEMENT:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_SinusDisplacement>();
        break;
      case LS_MODIFIER_SPATIAL_NOISE:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_SpatialNoise>();
        break;
      case LS_MODIFIER_PERLIN_NOISE_1D:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_PerlinNoise1D>();
        break;
      case LS_MODIFIER_PERLIN_NOISE_2D:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_PerlinNoise2D>();
        break;
      case LS_MODIFIER_BACKBONE_STRETCHER:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_BackboneStretcher>();
        break;
      case LS_MODIFIER_TIP_REMOVER:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_TipRemover>();
        break;
      case LS_MODIFIER_POLYGONIZATION:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_Polygonalization>();
        break;
      case LS_MODIFIER_GUIDING_LINES:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_GuidingLines>();
        break;
      case LS_MODIFIER_BLUEPRINT:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_Blueprint>();
        break;
      case LS_MODIFIER_2D_OFFSET:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_2DOffset>();
        break;
      case LS_MODIFIER_2D_TRANSFORM:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_2DTransform>();
        break;
      case LS_MODIFIER_SIMPLIFICATION:
        struct_nr = sdna_struct_id_get<LineStyleGeometryModifier_Simplification>();
        break;
      default:
        struct_nr = sdna_struct_id_get<LineStyleModifier>(); /* this should not happen */
    }
    writer->write_struct_by_id(struct_nr, &m);
  }
}

static void linestyle_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);

  writer->write_id_struct(id_address, linestyle);
  BLK_id_blend_write(writer, &linestyle->id);

  write_linestyle_color_modifiers(writer, &linestyle->color_modifiers);
  write_linestyle_alpha_modifiers(writer, &linestyle->alpha_modifiers);
  write_linestyle_thickness_modifiers(writer, &linestyle->thickness_modifiers);
  write_linestyle_geometry_modifiers(writer, &linestyle->geometry_modifiers);
  for (int a = 0; a < MAX_MTEX; a++) {
    if (linestyle->mtex[a]) {
      writer->write_struct(linestyle->mtex[a]);
    }
  }
  if (linestyle->nodetree) {
    BLO_Write_IDBuffer temp_embedded_id_buffer{linestyle->nodetree->id, writer};
    bNodeTree *temp_ntree = reinterpret_cast<bNodeTree *>(temp_embedded_id_buffer.get());
    writer->write_embedded_id_struct(linestyle->nodetree, temp_ntree);
    bke::node_tree_blend_write(writer, temp_ntree);
  }
}

static void direct_link_linestyle_color_modifier(BlendDataReader *reader,
                                                 LineStyleModifier *modifier)
{
  switch (modifier->type) {
    case LS_MODIFIER_ALONG_STROKE: {
      LineStyleColorModifier_AlongStroke *m =
          reinterpret_cast<LineStyleColorModifier_AlongStroke *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_CAMERA: {
      LineStyleColorModifier_DistanceFromCamera *m =
          reinterpret_cast<LineStyleColorModifier_DistanceFromCamera *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_OBJECT: {
      LineStyleColorModifier_DistanceFromObject *m =
          reinterpret_cast<LineStyleColorModifier_DistanceFromObject *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_MATERIAL: {
      LineStyleColorModifier_Material *m = reinterpret_cast<LineStyleColorModifier_Material *>(
          modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_TANGENT: {
      LineStyleColorModifier_Tangent *m = reinterpret_cast<LineStyleColorModifier_Tangent *>(
          modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_NOISE: {
      LineStyleColorModifier_Noise *m = reinterpret_cast<LineStyleColorModifier_Noise *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_CREASE_ANGLE: {
      LineStyleColorModifier_CreaseAngle *m =
          reinterpret_cast<LineStyleColorModifier_CreaseAngle *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    case LS_MODIFIER_CURVATURE_3D: {
      LineStyleColorModifier_Curvature_3D *m =
          reinterpret_cast<LineStyleColorModifier_Curvature_3D *>(modifier);
      BLO_read_struct(reader, ColorBand, &m->color_ramp);
      break;
    }
    default:
      break;
  }
}

static void direct_link_linestyle_alpha_modifier(BlendDataReader *reader,
                                                 LineStyleModifier *modifier)
{
  switch (modifier->type) {
    case LS_MODIFIER_ALONG_STROKE: {
      LineStyleAlphaModifier_AlongStroke *m =
          reinterpret_cast<LineStyleAlphaModifier_AlongStroke *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_CAMERA: {
      LineStyleAlphaModifier_DistanceFromCamera *m =
          reinterpret_cast<LineStyleAlphaModifier_DistanceFromCamera *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_OBJECT: {
      LineStyleAlphaModifier_DistanceFromObject *m =
          reinterpret_cast<LineStyleAlphaModifier_DistanceFromObject *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_MATERIAL: {
      LineStyleAlphaModifier_Material *m = reinterpret_cast<LineStyleAlphaModifier_Material *>(
          modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_TANGENT: {
      LineStyleAlphaModifier_Tangent *m = reinterpret_cast<LineStyleAlphaModifier_Tangent *>(
          modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_NOISE: {
      LineStyleAlphaModifier_Noise *m = reinterpret_cast<LineStyleAlphaModifier_Noise *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_CREASE_ANGLE: {
      LineStyleAlphaModifier_CreaseAngle *m =
          reinterpret_cast<LineStyleAlphaModifier_CreaseAngle *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_CURVATURE_3D: {
      LineStyleAlphaModifier_Curvature_3D *m =
          reinterpret_cast<LineStyleAlphaModifier_Curvature_3D *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    default:
      break;
  }
}

static void direct_link_linestyle_thickness_modifier(BlendDataReader *reader,
                                                     LineStyleModifier *modifier)
{
  switch (modifier->type) {
    case LS_MODIFIER_ALONG_STROKE: {
      LineStyleThicknessModifier_AlongStroke *m =
          reinterpret_cast<LineStyleThicknessModifier_AlongStroke *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_CAMERA: {
      LineStyleThicknessModifier_DistanceFromCamera *m =
          reinterpret_cast<LineStyleThicknessModifier_DistanceFromCamera *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_DISTANCE_FROM_OBJECT: {
      LineStyleThicknessModifier_DistanceFromObject *m =
          reinterpret_cast<LineStyleThicknessModifier_DistanceFromObject *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_MATERIAL: {
      LineStyleThicknessModifier_Material *m =
          reinterpret_cast<LineStyleThicknessModifier_Material *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_TANGENT: {
      LineStyleThicknessModifier_Tangent *m =
          reinterpret_cast<LineStyleThicknessModifier_Tangent *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_CREASE_ANGLE: {
      LineStyleThicknessModifier_CreaseAngle *m =
          reinterpret_cast<LineStyleThicknessModifier_CreaseAngle *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    case LS_MODIFIER_CURVATURE_3D: {
      LineStyleThicknessModifier_Curvature_3D *m =
          reinterpret_cast<LineStyleThicknessModifier_Curvature_3D *>(modifier);
      BLO_read_struct(reader, CurveMapping, &m->curve);
      BLK_curvemapping_blend_read(reader, m->curve);
      break;
    }
    default:
      break;
  }
}

static void direct_link_linestyle_geometry_modifier(BlendDataReader * /*reader*/,
                                                    LineStyleModifier * /*modifier*/)
{
}

static size_t color_modifier_struct_size(eLineStyleModifier_Type type);
static size_t alpha_modifier_struct_size(eLineStyleModifier_Type type);
static size_t thickness_modifier_struct_size(eLineStyleModifier_Type type);
static size_t geometry_modifier_struct_size(eLineStyleModifier_Type type);

static void linestyle_modifiers_read(BlendDataReader *reader,
                                     ListBaseT<LineStyleModifier> *modifiers,
                                     size_t (*struct_size)(eLineStyleModifier_Type))
{
  BLO_read_struct_list_with_type_size<LineStyleModifier>(
      reader, modifiers, [&](const LineStyleModifier &modifier) {
        return std::max(struct_size(modifier.type), sizeof(LineStyleModifier));
      });
}

static void linestyle_blend_read_data(BlendDataReader *reader, ID *id)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(id);

  linestyle_modifiers_read(reader, &linestyle->color_modifiers, color_modifier_struct_size);
  for (LineStyleModifier &modifier : linestyle->color_modifiers) {
    direct_link_linestyle_color_modifier(reader, &modifier);
  }
  linestyle_modifiers_read(reader, &linestyle->alpha_modifiers, alpha_modifier_struct_size);
  for (LineStyleModifier &modifier : linestyle->alpha_modifiers) {
    direct_link_linestyle_alpha_modifier(reader, &modifier);
  }
  linestyle_modifiers_read(
      reader, &linestyle->thickness_modifiers, thickness_modifier_struct_size);
  for (LineStyleModifier &modifier : linestyle->thickness_modifiers) {
    direct_link_linestyle_thickness_modifier(reader, &modifier);
  }
  linestyle_modifiers_read(reader, &linestyle->geometry_modifiers, geometry_modifier_struct_size);
  for (LineStyleModifier &modifier : linestyle->geometry_modifiers) {
    direct_link_linestyle_geometry_modifier(reader, &modifier);
  }
  for (int a = 0; a < MAX_MTEX; a++) {
    BLO_read_struct(reader, MTex, &linestyle->mtex[a]);
  }
}

IDTypeInfo IDType_ID_LS = {
    .id_code = FreestyleLineStyle::id_type,
    .id_filter = FILTER_ID_LS,
    .dependencies_id_types = FILTER_ID_TE | FILTER_ID_OB,
    .main_listbase_index = INDEX_ID_LS,
    .struct_size = sizeof(FreestyleLineStyle),
    .name = "FreestyleLineStyle",
    .name_plural = N_("linestyles"),
    .translation_context = BLDT_I18NCONTEXT_ID_FREESTYLELINESTYLE,
    .flags = IDTYPE_FLAGS_APPEND_IS_REUSABLE,
    .asset_type_info = nullptr,

    .init_data = linestyle_init_data,
    .copy_data = linestyle_copy_data,
    .free_data = linestyle_free_data,
    .make_local = nullptr,
    .foreach_id = linestyle_foreach_id,
    .foreach_cache = nullptr,
    .foreach_path = nullptr,
    .foreach_working_space_color = linestyle_foreach_working_space_color,
    .foreach_asset_weak_reference = nullptr,
    .owner_pointer_get = nullptr,

    .blend_write = linestyle_blend_write,
    .blend_read_data = linestyle_blend_read_data,
    .blend_read_after_liblink = nullptr,

    .blend_read_undo_preserve = nullptr,

    .lib_override_apply_post = nullptr,
};


static size_t color_modifier_struct_size(const eLineStyleModifier_Type type)
{
  switch (type) {
    case LS_MODIFIER_ALONG_STROKE:
      return sizeof(LineStyleColorModifier_AlongStroke);
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return sizeof(LineStyleColorModifier_DistanceFromCamera);
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return sizeof(LineStyleColorModifier_DistanceFromObject);
    case LS_MODIFIER_MATERIAL:
      return sizeof(LineStyleColorModifier_Material);
    case LS_MODIFIER_TANGENT:
      return sizeof(LineStyleColorModifier_Tangent);
    case LS_MODIFIER_NOISE:
      return sizeof(LineStyleColorModifier_Noise);
    case LS_MODIFIER_CREASE_ANGLE:
      return sizeof(LineStyleColorModifier_CreaseAngle);
    case LS_MODIFIER_CURVATURE_3D:
      return sizeof(LineStyleColorModifier_Curvature_3D);
    default:
      return 0;
  }
}

static size_t alpha_modifier_struct_size(const eLineStyleModifier_Type type)
{
  switch (type) {
    case LS_MODIFIER_ALONG_STROKE:
      return sizeof(LineStyleAlphaModifier_AlongStroke);
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return sizeof(LineStyleAlphaModifier_DistanceFromCamera);
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return sizeof(LineStyleAlphaModifier_DistanceFromObject);
    case LS_MODIFIER_MATERIAL:
      return sizeof(LineStyleAlphaModifier_Material);
    case LS_MODIFIER_TANGENT:
      return sizeof(LineStyleAlphaModifier_Tangent);
    case LS_MODIFIER_NOISE:
      return sizeof(LineStyleAlphaModifier_Noise);
    case LS_MODIFIER_CREASE_ANGLE:
      return sizeof(LineStyleAlphaModifier_CreaseAngle);
    case LS_MODIFIER_CURVATURE_3D:
      return sizeof(LineStyleAlphaModifier_Curvature_3D);
    default:
      return 0;
  }
}

static size_t thickness_modifier_struct_size(const eLineStyleModifier_Type type)
{
  switch (type) {
    case LS_MODIFIER_ALONG_STROKE:
      return sizeof(LineStyleThicknessModifier_AlongStroke);
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return sizeof(LineStyleThicknessModifier_DistanceFromCamera);
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return sizeof(LineStyleThicknessModifier_DistanceFromObject);
    case LS_MODIFIER_MATERIAL:
      return sizeof(LineStyleThicknessModifier_Material);
    case LS_MODIFIER_CALLIGRAPHY:
      return sizeof(LineStyleThicknessModifier_Calligraphy);
    case LS_MODIFIER_TANGENT:
      return sizeof(LineStyleThicknessModifier_Tangent);
    case LS_MODIFIER_NOISE:
      return sizeof(LineStyleThicknessModifier_Noise);
    case LS_MODIFIER_CREASE_ANGLE:
      return sizeof(LineStyleThicknessModifier_CreaseAngle);
    case LS_MODIFIER_CURVATURE_3D:
      return sizeof(LineStyleThicknessModifier_Curvature_3D);
    default:
      return 0;
  }
}

static size_t geometry_modifier_struct_size(const eLineStyleModifier_Type type)
{
  switch (type) {
    case LS_MODIFIER_SAMPLING:
      return sizeof(LineStyleGeometryModifier_Sampling);
    case LS_MODIFIER_BEZIER_CURVE:
      return sizeof(LineStyleGeometryModifier_BezierCurve);
    case LS_MODIFIER_SINUS_DISPLACEMENT:
      return sizeof(LineStyleGeometryModifier_SinusDisplacement);
    case LS_MODIFIER_SPATIAL_NOISE:
      return sizeof(LineStyleGeometryModifier_SpatialNoise);
    case LS_MODIFIER_PERLIN_NOISE_1D:
      return sizeof(LineStyleGeometryModifier_PerlinNoise1D);
    case LS_MODIFIER_PERLIN_NOISE_2D:
      return sizeof(LineStyleGeometryModifier_PerlinNoise2D);
    case LS_MODIFIER_BACKBONE_STRETCHER:
      return sizeof(LineStyleGeometryModifier_BackboneStretcher);
    case LS_MODIFIER_TIP_REMOVER:
      return sizeof(LineStyleGeometryModifier_TipRemover);
    case LS_MODIFIER_POLYGONIZATION:
      return sizeof(LineStyleGeometryModifier_Polygonalization);
    case LS_MODIFIER_GUIDING_LINES:
      return sizeof(LineStyleGeometryModifier_GuidingLines);
    case LS_MODIFIER_BLUEPRINT:
      return sizeof(LineStyleGeometryModifier_Blueprint);
    case LS_MODIFIER_2D_OFFSET:
      return sizeof(LineStyleGeometryModifier_2DOffset);
    case LS_MODIFIER_2D_TRANSFORM:
      return sizeof(LineStyleGeometryModifier_2DTransform);
    case LS_MODIFIER_SIMPLIFICATION:
      return sizeof(LineStyleGeometryModifier_Simplification);
    default:
      return 0;
  }
}

static LineStyleModifier *modifier_new(const char *name, eLineStyleModifier_Type type, size_t size)
{
  if (size == 0) {
    return nullptr;
  }
  LineStyleModifier *m = static_cast<LineStyleModifier *>(MEM_new_zeroed(size, "line style modifier"));
  m->type = type;
  m->influence = 1.0f;
  if (name) {
    STRNCPY_UTF8(m->name, name);
  }
  return m;
}

static void color_modifier_copy_nested(LineStyleModifier *dst, const LineStyleModifier *src)
{
  switch (src->type) {
    case LS_MODIFIER_ALONG_STROKE:
      reinterpret_cast<LineStyleColorModifier_AlongStroke *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_AlongStroke *>(src)->color_ramp);
      break;
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      reinterpret_cast<LineStyleColorModifier_DistanceFromCamera *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_DistanceFromCamera *>(src)->color_ramp);
      break;
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      reinterpret_cast<LineStyleColorModifier_DistanceFromObject *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_DistanceFromObject *>(src)->color_ramp);
      break;
    case LS_MODIFIER_MATERIAL:
      reinterpret_cast<LineStyleColorModifier_Material *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_Material *>(src)->color_ramp);
      break;
    case LS_MODIFIER_TANGENT:
      reinterpret_cast<LineStyleColorModifier_Tangent *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_Tangent *>(src)->color_ramp);
      break;
    case LS_MODIFIER_NOISE:
      reinterpret_cast<LineStyleColorModifier_Noise *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_Noise *>(src)->color_ramp);
      break;
    case LS_MODIFIER_CREASE_ANGLE:
      reinterpret_cast<LineStyleColorModifier_CreaseAngle *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_CreaseAngle *>(src)->color_ramp);
      break;
    case LS_MODIFIER_CURVATURE_3D:
      reinterpret_cast<LineStyleColorModifier_Curvature_3D *>(dst)->color_ramp = MEM_dupalloc(
          reinterpret_cast<const LineStyleColorModifier_Curvature_3D *>(src)->color_ramp);
      break;
    default:
      break;
  }
}

static void curve_modifier_copy_nested(LineStyleModifier *dst, const LineStyleModifier *src, bool alpha)
{
  CurveMapping **dst_curve = nullptr;
  CurveMapping *src_curve = nullptr;
  if (alpha) {
    switch (src->type) {
      case LS_MODIFIER_ALONG_STROKE:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_AlongStroke *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_AlongStroke *>(src)->curve;
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_DistanceFromCamera *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_DistanceFromCamera *>(src)->curve;
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_DistanceFromObject *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_DistanceFromObject *>(src)->curve;
        break;
      case LS_MODIFIER_MATERIAL:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_Material *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_Material *>(src)->curve;
        break;
      case LS_MODIFIER_TANGENT:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_Tangent *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_Tangent *>(src)->curve;
        break;
      case LS_MODIFIER_NOISE:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_Noise *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_Noise *>(src)->curve;
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_CreaseAngle *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_CreaseAngle *>(src)->curve;
        break;
      case LS_MODIFIER_CURVATURE_3D:
        dst_curve = &reinterpret_cast<LineStyleAlphaModifier_Curvature_3D *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleAlphaModifier_Curvature_3D *>(src)->curve;
        break;
      default:
        break;
    }
  }
  else {
    switch (src->type) {
      case LS_MODIFIER_ALONG_STROKE:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_AlongStroke *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_AlongStroke *>(src)->curve;
        break;
      case LS_MODIFIER_DISTANCE_FROM_CAMERA:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_DistanceFromCamera *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_DistanceFromCamera *>(src)->curve;
        break;
      case LS_MODIFIER_DISTANCE_FROM_OBJECT:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_DistanceFromObject *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_DistanceFromObject *>(src)->curve;
        break;
      case LS_MODIFIER_MATERIAL:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_Material *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_Material *>(src)->curve;
        break;
      case LS_MODIFIER_TANGENT:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_Tangent *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_Tangent *>(src)->curve;
        break;
      case LS_MODIFIER_CREASE_ANGLE:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_CreaseAngle *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_CreaseAngle *>(src)->curve;
        break;
      case LS_MODIFIER_CURVATURE_3D:
        dst_curve = &reinterpret_cast<LineStyleThicknessModifier_Curvature_3D *>(dst)->curve;
        src_curve = reinterpret_cast<const LineStyleThicknessModifier_Curvature_3D *>(src)->curve;
        break;
      default:
        break;
    }
  }
  if (dst_curve && src_curve) {
    *dst_curve = BLK_curvemapping_copy(src_curve);
  }
}

static LineStyleModifier *modifier_copy(const LineStyleModifier *src, size_t size)
{
  if (src == nullptr || size == 0) {
    return nullptr;
  }
  LineStyleModifier *dst = static_cast<LineStyleModifier *>(
      MEM_new_uninitialized(size, "line style modifier copy"));
  memcpy(static_cast<void *>(dst), static_cast<const void *>(src), size);
  dst->next = dst->prev = nullptr;
  return dst;
}

static int modifier_remove(ListBaseT<LineStyleModifier> *list, LineStyleModifier *modifier)
{
  if (modifier == nullptr || BLD_findindex(list, modifier) == -1) {
    return 0;
  }
  BLD_remlink(list, modifier);
  MEM_delete_void(static_cast<void *>(modifier));
  return 1;
}

static bool modifier_move(ListBaseT<LineStyleModifier> *list, LineStyleModifier *modifier, int direction)
{
  return BLD_listbase_link_move(list, modifier, direction);
}

void BLK_linestyle_init(FreestyleLineStyle *linestyle)
{
  linestyle_init_data(&linestyle->id);
}

FreestyleLineStyle *BLK_linestyle_new(Main *bmain, const char *name)
{
  FreestyleLineStyle *linestyle = static_cast<FreestyleLineStyle *>(BLK_libblock_alloc(bmain, ID_LS, name, 0));
  BLK_linestyle_init(linestyle);
  return linestyle;
}

FreestyleLineStyle *BLK_linestyle_active_from_view_layer(ViewLayer *view_layer)
{
  FreestyleConfig *config = &view_layer->freestyle_config;
  FreestyleLineSet *lineset = BLK_freestyle_lineset_get_active(config);
  return (lineset) ? lineset->linestyle : nullptr;
}

LineStyleModifier *BLK_linestyle_color_modifier_add(FreestyleLineStyle *linestyle,
                                                    const char *name,
                                                    eLineStyleModifier_Type type)
{
  LineStyleModifier *m = modifier_new(name, type, color_modifier_struct_size(type));
  if (m) {
    BLD_addtail(&linestyle->color_modifiers, m);
  }
  return m;
}

LineStyleModifier *BLK_linestyle_alpha_modifier_add(FreestyleLineStyle *linestyle,
                                                    const char *name,
                                                    eLineStyleModifier_Type type)
{
  LineStyleModifier *m = modifier_new(name, type, alpha_modifier_struct_size(type));
  if (m) {
    BLD_addtail(&linestyle->alpha_modifiers, m);
  }
  return m;
}

LineStyleModifier *BLK_linestyle_thickness_modifier_add(FreestyleLineStyle *linestyle,
                                                        const char *name,
                                                        eLineStyleModifier_Type type)
{
  LineStyleModifier *m = modifier_new(name, type, thickness_modifier_struct_size(type));
  if (m) {
    BLD_addtail(&linestyle->thickness_modifiers, m);
  }
  return m;
}

LineStyleModifier *BLK_linestyle_geometry_modifier_add(FreestyleLineStyle *linestyle,
                                                       const char *name,
                                                       eLineStyleModifier_Type type)
{
  LineStyleModifier *m = modifier_new(name, type, geometry_modifier_struct_size(type));
  if (m) {
    BLD_addtail(&linestyle->geometry_modifiers, m);
  }
  return m;
}

LineStyleModifier *BLK_linestyle_color_modifier_copy(FreestyleLineStyle *linestyle,
                                                     const LineStyleModifier *m,
                                                     int /*flag*/)
{
  LineStyleModifier *n = modifier_copy(m, color_modifier_struct_size(m->type));
  if (n) {
    color_modifier_copy_nested(n, m);
    BLD_addtail(&linestyle->color_modifiers, n);
  }
  return n;
}

LineStyleModifier *BLK_linestyle_alpha_modifier_copy(FreestyleLineStyle *linestyle,
                                                     const LineStyleModifier *m,
                                                     int /*flag*/)
{
  LineStyleModifier *n = modifier_copy(m, alpha_modifier_struct_size(m->type));
  if (n) {
    curve_modifier_copy_nested(n, m, true);
    BLD_addtail(&linestyle->alpha_modifiers, n);
  }
  return n;
}

LineStyleModifier *BLK_linestyle_thickness_modifier_copy(FreestyleLineStyle *linestyle,
                                                         const LineStyleModifier *m,
                                                         int /*flag*/)
{
  LineStyleModifier *n = modifier_copy(m, thickness_modifier_struct_size(m->type));
  if (n) {
    curve_modifier_copy_nested(n, m, false);
    BLD_addtail(&linestyle->thickness_modifiers, n);
  }
  return n;
}

LineStyleModifier *BLK_linestyle_geometry_modifier_copy(FreestyleLineStyle *linestyle,
                                                        const LineStyleModifier *m,
                                                        int /*flag*/)
{
  LineStyleModifier *n = modifier_copy(m, geometry_modifier_struct_size(m->type));
  if (n) {
    BLD_addtail(&linestyle->geometry_modifiers, n);
  }
  return n;
}

int BLK_linestyle_color_modifier_remove(FreestyleLineStyle *linestyle, LineStyleModifier *modifier)
{
  return modifier_remove(&linestyle->color_modifiers, modifier);
}

int BLK_linestyle_alpha_modifier_remove(FreestyleLineStyle *linestyle, LineStyleModifier *modifier)
{
  return modifier_remove(&linestyle->alpha_modifiers, modifier);
}

int BLK_linestyle_thickness_modifier_remove(FreestyleLineStyle *linestyle, LineStyleModifier *modifier)
{
  return modifier_remove(&linestyle->thickness_modifiers, modifier);
}

int BLK_linestyle_geometry_modifier_remove(FreestyleLineStyle *linestyle, LineStyleModifier *modifier)
{
  return modifier_remove(&linestyle->geometry_modifiers, modifier);
}

bool BLK_linestyle_color_modifier_move(FreestyleLineStyle *linestyle,
                                       LineStyleModifier *modifier,
                                       int direction)
{
  return modifier_move(&linestyle->color_modifiers, modifier, direction);
}

bool BLK_linestyle_alpha_modifier_move(FreestyleLineStyle *linestyle,
                                       LineStyleModifier *modifier,
                                       int direction)
{
  return modifier_move(&linestyle->alpha_modifiers, modifier, direction);
}

bool BLK_linestyle_thickness_modifier_move(FreestyleLineStyle *linestyle,
                                           LineStyleModifier *modifier,
                                           int direction)
{
  return modifier_move(&linestyle->thickness_modifiers, modifier, direction);
}

bool BLK_linestyle_geometry_modifier_move(FreestyleLineStyle *linestyle,
                                          LineStyleModifier *modifier,
                                          int direction)
{
  return modifier_move(&linestyle->geometry_modifiers, modifier, direction);
}

void BLK_linestyle_modifier_list_color_ramps(FreestyleLineStyle * /*linestyle*/,
                                             ListBaseT<LinkData> *listbase)
{
  listbase->clear_no_delete();
}

std::optional<std::string> BLK_linestyle_path_to_color_ramp(FreestyleLineStyle * /*linestyle*/,
                                                            const ColorBand * /*color_ramp*/)
{
  return std::nullopt;
}

bool BLK_linestyle_use_textures(FreestyleLineStyle * /*linestyle*/, bool /*use_shading_nodes*/)
{
  return false;
}

void BLK_linestyle_default_shader(const bContext * /*C*/, FreestyleLineStyle * /*linestyle*/) {}

}  // namespace blinder

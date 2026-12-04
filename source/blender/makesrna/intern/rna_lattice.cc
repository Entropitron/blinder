/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_lattice_types.h"
#include "BLD_object_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "rna_internal.hh"

#ifdef BLR_RUNTIME

#  include <algorithm>
#  include <fmt/format.h>

#  include "BLD_string.hh"

#  include "BLD_curve_types.h"
#  include "BLD_meshdata_types.h"
#  include "BLD_scene_types.h"

#  include "BLK_deform.hh"
#  include "BLK_lattice.hh"
#  include "BLK_main.hh"

#  include "DEG_depsgraph.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

namespace blinder {

static void rna_LatticePoint_co_get(PointerRNA *ptr, float *values)
{
  Lattice *lt = id_cast<Lattice *>(ptr->owner_id);
  BPoint *bp = static_cast<BPoint *>(ptr->data);
  int index = bp - lt->def;
  int u, v, w;

  BLK_lattice_index_to_uvw(lt, index, &u, &v, &w);

  values[0] = lt->fu + u * lt->du;
  values[1] = lt->fv + v * lt->dv;
  values[2] = lt->fw + w * lt->dw;
}

static void rna_LatticePoint_groups_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Lattice *lt = id_cast<Lattice *>(ptr->owner_id);

  if (lt->dvert) {
    BPoint *bp = static_cast<BPoint *>(ptr->data);
    MDeformVert *dvert = lt->dvert + (bp - lt->def);

    rna_iterator_array_begin(iter,
                             ptr,
                             static_cast<void *>(dvert->dw),
                             sizeof(MDeformWeight),
                             dvert->totweight,
                             0,
                             nullptr);
  }
  else {
    rna_iterator_array_begin(iter, ptr, nullptr, 0, 0, 0, nullptr);
  }
}

static void rna_Lattice_points_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);
  int tot = lt->pntsu * lt->pntsv * lt->pntsw;

  if (lt->editlatt && lt->editlatt->latt->def) {
    rna_iterator_array_begin(
        iter, ptr, static_cast<void *>(lt->editlatt->latt->def), sizeof(BPoint), tot, 0, nullptr);
  }
  else if (lt->def) {
    rna_iterator_array_begin(
        iter, ptr, static_cast<void *>(lt->def), sizeof(BPoint), tot, 0, nullptr);
  }
  else {
    rna_iterator_array_begin(iter, ptr, nullptr, 0, 0, 0, nullptr);
  }
}

static void rna_Lattice_update_data(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  DEG_id_tag_update(id, 0);
  WM_main_add_notifier(NC_GEOM | ND_DATA, id);
}

/**
 * Copy settings to edit-lattice, we could split this up differently
 * (one update call per property) but for now that's overkill.
 */
static void rna_Lattice_update_data_editlatt(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;
  const Lattice *lt = id_cast<Lattice *>(ptr->owner_id);
  if (lt->editlatt) {
    Lattice *lt_em = lt->editlatt->latt;
    BLK_lattice_params_copy(lt_em, lt);
  }

  DEG_id_tag_update(id, 0);
  WM_main_add_notifier(NC_GEOM | ND_DATA, id);
}

static void rna_Lattice_update_size(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Lattice *lt = id_cast<Lattice *>(ptr->owner_id);
  Object *ob;
  int newu, newv, neww;

  /* We don't modify the actual `pnts`, but go through `opnts` instead. */
  newu = (lt->opntsu > 0) ? lt->opntsu : lt->pntsu;
  newv = (lt->opntsv > 0) ? lt->opntsv : lt->pntsv;
  neww = (lt->opntsw > 0) ? lt->opntsw : lt->pntsw;

  /* #BLK_lattice_resize needs an object, any object will have the same result */
  for (ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (ob->data == id_cast<const ID *>(lt)) {
      BLK_lattice_resize(lt, newu, newv, neww, ob);
      if (lt->editlatt) {
        BLK_lattice_resize(lt->editlatt->latt, newu, newv, neww, ob);
      }
      break;
    }
  }

  /* otherwise without, means old points are not repositioned */
  if (!ob) {
    BLK_lattice_resize(lt, newu, newv, neww, nullptr);
    if (lt->editlatt) {
      BLK_lattice_resize(lt->editlatt->latt, newu, newv, neww, nullptr);
    }
  }

  lt->opntsu = lt->opntsv = lt->opntsw = 0;

  rna_Lattice_update_data(bmain, scene, ptr);
}

static void rna_Lattice_use_outside_set(PointerRNA *ptr, bool value)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);

  if (value) {
    lt->flag |= LT_OUTSIDE;
  }
  else {
    lt->flag &= ~LT_OUTSIDE;
  }

  outside_lattice(lt);

  if (lt->editlatt) {
    if (value) {
      lt->editlatt->latt->flag |= LT_OUTSIDE;
    }
    else {
      lt->editlatt->latt->flag &= ~LT_OUTSIDE;
    }

    outside_lattice(lt->editlatt->latt);
  }
}

static int rna_Lattice_size_editable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);

  return (lt->key == nullptr) ? int(PROP_EDITABLE) : 0;
}

static int rna_Lattice_points_u_get(PointerRNA *ptr)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);
  return (lt->opntsu > 0) ? lt->opntsu : lt->pntsu;
}

static void rna_Lattice_points_u_set(PointerRNA *ptr, int value)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);

  lt->opntsu = std::clamp(value, 1, 64);
}

static int rna_Lattice_points_v_get(PointerRNA *ptr)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);
  return (lt->opntsv > 0) ? lt->opntsv : lt->pntsv;
}

static void rna_Lattice_points_v_set(PointerRNA *ptr, int value)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);

  lt->opntsv = std::clamp(value, 1, 64);
}

static int rna_Lattice_points_w_get(PointerRNA *ptr)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);
  return (lt->opntsw > 0) ? lt->opntsw : lt->pntsw;
}

static void rna_Lattice_points_w_set(PointerRNA *ptr, int value)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);

  lt->opntsw = std::clamp(value, 1, 64);
}

static void rna_Lattice_vg_name_set(PointerRNA *ptr, const char *value)
{
  Lattice *lt = static_cast<Lattice *>(ptr->data);
  STRNCPY(lt->vgroup, value);

  if (lt->editlatt) {
    STRNCPY(lt->editlatt->latt->vgroup, value);
  }
}

/* annoying, but is a consequence of RNA structures... */
static std::optional<std::string> rna_LatticePoint_path(const PointerRNA *ptr)
{
  const Lattice *lt = id_cast<Lattice *>(ptr->owner_id);
  const void *point = ptr->data;
  const BPoint *points = nullptr;

  if (lt->editlatt && lt->editlatt->latt->def) {
    points = lt->editlatt->latt->def;
  }
  else {
    points = lt->def;
  }

  if (points && point) {
    int tot = lt->pntsu * lt->pntsv * lt->pntsw;

    /* only return index if in range */
    if ((point >= (void *)points) && (point < (void *)(points + tot))) {
      int pt_index = int((BPoint *)point - points);

      return fmt::format("points[{}]", pt_index);
    }
  }

  return "";
}

static bool rna_Lattice_is_editmode_get(PointerRNA *ptr)
{
  Lattice *lt = id_cast<Lattice *>(ptr->owner_id);
  return (lt->editlatt != nullptr);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_latticepoint(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LatticePoint", nullptr);
  BLR_def_struct_sdna(srna, "BPoint");
  BLR_def_struct_ui_text(srna, "LatticePoint", "Point in the lattice grid");
  BLR_def_struct_path_func(srna, "rna_LatticePoint_path");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "f1", SELECT);
  BLR_def_property_ui_text(prop, "Point selected", "Selection status");

  prop = BLR_def_property(srna, "co", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 3);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_funcs(prop, "rna_LatticePoint_co_get", nullptr, nullptr);
  BLR_def_property_ui_text(
      prop,
      "Location",
      "Original undeformed location used to calculate the strength of the deform effect "
      "(edit/animate the Deformed Location instead)");

  prop = BLR_def_property(srna, "co_deform", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "vec");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Deformed Location", "");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data");

  prop = BLR_def_property(srna, "weight_softbody", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "weight");
  BLR_def_property_range(prop, 0.01f, 100.0f);
  BLR_def_property_ui_text(prop, "Weight", "Softbody goal weight");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data");

  prop = BLR_def_property(srna, "groups", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_LatticePoint_groups_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_struct_type(prop, "VertexGroupElement");
  BLR_def_property_ui_text(
      prop, "Groups", "Weights for the vertex groups this point is member of");
}

static void rna_def_lattice(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Lattice", "ID");
  BLR_def_struct_ui_text(
      srna, "Lattice", "Lattice data-block defining a grid for deforming other objects");
  BLR_def_struct_ui_icon(srna, ICON_LATTICE_DATA);

  prop = BLR_def_property(srna, "points_u", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "pntsu");
  BLR_def_property_int_funcs(
      prop, "rna_Lattice_points_u_get", "rna_Lattice_points_u_set", nullptr);
  BLR_def_property_range(prop, 1, 64);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "U", "Points in U direction (cannot be changed when there are shape keys)");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_size");
  BLR_def_property_editable_func(prop, "rna_Lattice_size_editable");

  prop = BLR_def_property(srna, "points_v", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "pntsv");
  BLR_def_property_int_funcs(
      prop, "rna_Lattice_points_v_get", "rna_Lattice_points_v_set", nullptr);
  BLR_def_property_range(prop, 1, 64);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "V", "Points in V direction (cannot be changed when there are shape keys)");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_size");
  BLR_def_property_editable_func(prop, "rna_Lattice_size_editable");

  prop = BLR_def_property(srna, "points_w", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "pntsw");
  BLR_def_property_int_funcs(
      prop, "rna_Lattice_points_w_get", "rna_Lattice_points_w_set", nullptr);
  BLR_def_property_range(prop, 1, 64);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "W", "Points in W direction (cannot be changed when there are shape keys)");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_size");
  BLR_def_property_editable_func(prop, "rna_Lattice_size_editable");

  prop = BLR_def_property(srna, "interpolation_type_u", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "typeu");
  BLR_def_property_enum_items(prop, rna_enum_keyblock_type_items);
  BLR_def_property_ui_text(prop, "Interpolation Type U", "");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data_editlatt");

  prop = BLR_def_property(srna, "interpolation_type_v", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "typev");
  BLR_def_property_enum_items(prop, rna_enum_keyblock_type_items);
  BLR_def_property_ui_text(prop, "Interpolation Type V", "");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data_editlatt");

  prop = BLR_def_property(srna, "interpolation_type_w", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "typew");
  BLR_def_property_enum_items(prop, rna_enum_keyblock_type_items);
  BLR_def_property_ui_text(prop, "Interpolation Type W", "");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data_editlatt");

  prop = BLR_def_property(srna, "use_outside", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LT_OUTSIDE);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Lattice_use_outside_set");
  BLR_def_property_ui_text(
      prop, "Outside", "Only display and take into account the outer vertices");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data_editlatt");

  prop = BLR_def_property(srna, "vertex_group", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "vgroup");
  BLR_def_property_ui_text(
      prop, "Vertex Group", "Vertex group to apply the influence of the lattice");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Lattice_vg_name_set");
  BLR_def_property_update(prop, 0, "rna_Lattice_update_data_editlatt");

  prop = BLR_def_property(srna, "shape_keys", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "key");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_clear_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_ui_text(prop, "Shape Keys", "");

  prop = BLR_def_property(srna, "points", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "LatticePoint");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Lattice_points_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop, "Points", "Points of the lattice");

  prop = BLR_def_property(srna, "is_editmode", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_Lattice_is_editmode_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Is Editmode", "True when used in editmode");

  /* pointers */
  rna_def_animdata_common(srna);

  BLR_api_lattice(srna);
}

void BLR_def_lattice(BlenderRNA *brna)
{
  rna_def_lattice(brna);
  rna_def_latticepoint(brna);
}

}  // namespace blinder

#endif

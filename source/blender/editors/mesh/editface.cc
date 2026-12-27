/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 */

#include "BLD_atomic_disjoint_set.hh"
#include "BLD_math_matrix_c.hh"
#include "BLD_math_vector.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_task.hh"
#include "BLD_vector_set.hh"

#include "BLD_mesh_types.h"
#include "BLD_meshdata_types.h"
#include "BLD_object_types.h"

#include "BLK_attribute.hh"
#include "BLK_context.hh"
#include "BLK_customdata.hh"
#include "BLK_mesh.hh"
#include "BLK_mesh_mapping.hh"
#include "BLK_object.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"
#include "ED_select_utils.hh"
#include "ED_view3d.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

namespace blinder {

/* own include */

void paintface_flush_flags(bContext *C,
                           Object *ob,
                           const bool flush_selection,
                           const bool flush_hidden)
{
  Mesh *mesh = BLK_mesh_from_object(ob);
  const int *index_array = nullptr;

  BLD_assert(flush_selection || flush_hidden);

  if (mesh == nullptr) {
    return;
  }

  /* NOTE: call #BLK_mesh_flush_hidden_from_verts_ex first when changing hidden flags. */

  /* we could call this directly in all areas that change selection,
   * since this could become slow for realtime updates (circle-select for eg) */
  if (flush_selection) {
    bke::mesh_select_face_flush(*mesh);
  }

  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  Object *ob_eval = DEG_get_evaluated(depsgraph, ob);

  if (ob_eval == nullptr) {
    return;
  }

  bke::AttributeAccessor attributes_me = mesh->attributes();
  Mesh *me_orig = id_cast<Mesh *>(ob_eval->runtime->data_orig);
  bke::MutableAttributeAccessor attributes_orig = me_orig->attributes_for_write();
  Mesh *mesh_eval = id_cast<Mesh *>(ob_eval->runtime->data_eval);
  bke::MutableAttributeAccessor attributes_eval = mesh_eval->attributes_for_write();
  bool updated = false;

  if (me_orig != nullptr && mesh_eval != nullptr && me_orig->faces_num == mesh->faces_num) {
    /* Update the evaluated copy of the mesh. */
    if (flush_hidden) {
      const VArray<bool> hide_poly_me = *attributes_me.lookup_or_default<bool>(
          ".hide_poly", bke::AttrDomain::Face, false);
      bke::SpanAttributeWriter<bool> hide_poly_orig =
          attributes_orig.lookup_or_add_for_write_only_span<bool>(".hide_poly",
                                                                  bke::AttrDomain::Face);
      hide_poly_me.materialize(hide_poly_orig.span);
      hide_poly_orig.finish();
    }
    if (flush_selection) {
      const VArray<bool> select_poly_me = *attributes_me.lookup_or_default<bool>(
          ".select_poly", bke::AttrDomain::Face, false);
      bke::SpanAttributeWriter<bool> select_poly_orig =
          attributes_orig.lookup_or_add_for_write_only_span<bool>(".select_poly",
                                                                  bke::AttrDomain::Face);
      select_poly_me.materialize(select_poly_orig.span);
      select_poly_orig.finish();
    }

    /* Mesh faces => Final derived faces */
    if ((index_array = static_cast<const int *>(
             CustomData_get_layer(&mesh_eval->face_data, CD_ORIGINDEX))))
    {
      if (flush_hidden) {
        const VArray<bool> hide_poly_orig = *attributes_orig.lookup_or_default<bool>(
            ".hide_poly", bke::AttrDomain::Face, false);
        bke::SpanAttributeWriter<bool> hide_poly_eval =
            attributes_eval.lookup_or_add_for_write_only_span<bool>(".hide_poly",
                                                                    bke::AttrDomain::Face);
        for (const int i : IndexRange(mesh_eval->faces_num)) {
          const int orig_face_index = index_array[i];
          if (orig_face_index != ORIGINDEX_NONE) {
            hide_poly_eval.span[i] = hide_poly_orig[orig_face_index];
          }
        }
        hide_poly_eval.finish();
      }
      if (flush_selection) {
        const VArray<bool> select_poly_orig = *attributes_orig.lookup_or_default<bool>(
            ".select_poly", bke::AttrDomain::Face, false);
        bke::SpanAttributeWriter<bool> select_poly_eval =
            attributes_eval.lookup_or_add_for_write_only_span<bool>(".select_poly",
                                                                    bke::AttrDomain::Face);
        for (const int i : IndexRange(mesh_eval->faces_num)) {
          const int orig_face_index = index_array[i];
          if (orig_face_index != ORIGINDEX_NONE) {
            select_poly_eval.span[i] = select_poly_orig[orig_face_index];
          }
        }
        select_poly_eval.finish();
      }

      updated = true;
    }
  }

  if (updated) {
    if (flush_hidden) {
      BLK_mesh_batch_cache_dirty_tag(mesh_eval, BLK_MESH_BATCH_DIRTY_ALL);
    }
    else {
      BLK_mesh_batch_cache_dirty_tag(mesh_eval, BLK_MESH_BATCH_DIRTY_SELECT_PAINT);
    }

    DEG_id_tag_update(ob->data, ID_RECALC_SELECT);
  }
  else {
    DEG_id_tag_update(ob->data, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_SELECT);
  }

  WM_event_add_notifier(C, NC_GEOM | ND_SELECT, ob->data);
}

bool paintface_deselect_all_visible(bContext *C, Object *ob, int action, bool flush_flags)
{
  Mesh *mesh = BLK_mesh_from_object(ob);
  if (mesh == nullptr) {
    return false;
  }

  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  const VArray<bool> hide_poly = *attributes.lookup_or_default<bool>(
      ".hide_poly", bke::AttrDomain::Face, false);
  bke::SpanAttributeWriter<bool> select_poly = attributes.lookup_or_add_for_write_span<bool>(
      ".select_poly", bke::AttrDomain::Face);

  if (action == SEL_TOGGLE) {
    action = SEL_SELECT;

    for (int i = 0; i < mesh->faces_num; i++) {
      if (!hide_poly[i] && select_poly.span[i]) {
        action = SEL_DESELECT;
        break;
      }
    }
  }

  bool changed = false;

  for (int i = 0; i < mesh->faces_num; i++) {
    if (hide_poly[i]) {
      continue;
    }
    const bool old_selection = select_poly.span[i];
    switch (action) {
      case SEL_SELECT:
        select_poly.span[i] = true;
        break;
      case SEL_DESELECT:
        select_poly.span[i] = false;
        break;
      case SEL_INVERT:
        select_poly.span[i] = !select_poly.span[i];
        changed = true;
        break;
    }
    if (old_selection != select_poly.span[i]) {
      changed = true;
    }
  }

  select_poly.finish();

  if (changed) {
    if (flush_flags) {
      paintface_flush_flags(C, ob, true, false);
    }
  }
  return changed;
}

bool paintface_mouse_select(bContext *C,
                            const int mval[2],
                            const SelectPick_Params &params,
                            Object *ob)
{
  uint index;
  bool changed = false;
  bool found = false;

  /* Get the face under the cursor */
  Mesh *mesh = BLK_mesh_from_object(ob);

  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  const VArray<bool> hide_poly = *attributes.lookup_or_default<bool>(
      ".hide_poly", bke::AttrDomain::Face, false);
  bke::AttributeWriter<bool> select_poly = attributes.lookup_or_add_for_write<bool>(
      ".select_poly", bke::AttrDomain::Face);

  if (ED_mesh_pick_face(C, ob, mval, ED_MESH_PICK_DEFAULT_FACE_DIST, &index)) {
    if (index < mesh->faces_num) {
      if (!hide_poly[index]) {
        found = true;
      }
    }
  }

  if (params.sel_op == SEL_OP_SET) {
    if ((found && params.select_passthrough) && select_poly.varray[index]) {
      found = false;
    }
    else if (found || params.deselect_all) {
      /* Deselect everything. */
      changed |= paintface_deselect_all_visible(C, ob, SEL_DESELECT, false);
    }
  }

  if (found) {
    mesh->act_face = int(index);

    switch (params.sel_op) {
      case SEL_OP_SET:
      case SEL_OP_ADD:
        select_poly.varray.set(index, true);
        break;
      case SEL_OP_SUB:
        select_poly.varray.set(index, false);
        break;
      case SEL_OP_XOR:
        select_poly.varray.set(index, !select_poly.varray[index]);
        break;
      case SEL_OP_AND:
        BLD_assert_unreachable(); /* Doesn't make sense for picking. */
        break;
    }

    /* image window redraw */

    paintface_flush_flags(C, ob, true, false);
    ED_region_tag_redraw(CTX_wm_region(C)); /* XXX: should redraw all 3D views. */
    changed = true;
  }
  select_poly.finish();
  return changed || found;
}

void paintvert_flush_flags(Object *ob)
{
  Mesh *mesh = BLK_mesh_from_object(ob);
  Mesh *mesh_eval = BLK_object_get_evaluated_mesh(ob);
  if (mesh == nullptr) {
    return;
  }

  /* we could call this directly in all areas that change selection,
   * since this could become slow for realtime updates (circle-select for eg) */
  bke::mesh_select_vert_flush(*mesh);

  if (mesh_eval == nullptr) {
    return;
  }

  const bke::AttributeAccessor attributes_orig = mesh->attributes();
  bke::MutableAttributeAccessor attributes_eval = mesh_eval->attributes_for_write();

  const int *orig_indices = static_cast<const int *>(
      CustomData_get_layer(&mesh_eval->vert_data, CD_ORIGINDEX));

  const VArray<bool> hide_vert_orig = *attributes_orig.lookup_or_default<bool>(
      ".hide_vert", bke::AttrDomain::Point, false);
  bke::SpanAttributeWriter<bool> hide_vert_eval =
      attributes_eval.lookup_or_add_for_write_only_span<bool>(".hide_vert",
                                                              bke::AttrDomain::Point);
  if (orig_indices) {
    for (const int i : hide_vert_eval.span.index_range()) {
      if (orig_indices[i] != ORIGINDEX_NONE) {
        hide_vert_eval.span[i] = hide_vert_orig[orig_indices[i]];
      }
    }
  }
  else {
    hide_vert_orig.materialize(hide_vert_eval.span);
  }
  hide_vert_eval.finish();

  const VArray<bool> select_vert_orig = *attributes_orig.lookup_or_default<bool>(
      ".select_vert", bke::AttrDomain::Point, false);
  bke::SpanAttributeWriter<bool> select_vert_eval =
      attributes_eval.lookup_or_add_for_write_only_span<bool>(".select_vert",
                                                              bke::AttrDomain::Point);
  if (orig_indices) {
    for (const int i : select_vert_eval.span.index_range()) {
      if (orig_indices[i] != ORIGINDEX_NONE) {
        select_vert_eval.span[i] = select_vert_orig[orig_indices[i]];
      }
    }
  }
  else {
    select_vert_orig.materialize(select_vert_eval.span);
  }
  select_vert_eval.finish();

  BLK_mesh_batch_cache_dirty_tag(mesh, BLK_MESH_BATCH_DIRTY_ALL);
}

void paintvert_tag_select_update(bContext *C, Object *ob)
{
  DEG_id_tag_update(ob->data, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_SELECT);
  WM_event_add_notifier(C, NC_GEOM | ND_SELECT, ob->data);
}

bool paintvert_deselect_all_visible(Object *ob, int action, bool flush_flags)
{
  Mesh *mesh = BLK_mesh_from_object(ob);
  if (mesh == nullptr) {
    return false;
  }

  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  const VArray<bool> hide_vert = *attributes.lookup_or_default<bool>(
      ".hide_vert", bke::AttrDomain::Point, false);
  bke::SpanAttributeWriter<bool> select_vert = attributes.lookup_or_add_for_write_span<bool>(
      ".select_vert", bke::AttrDomain::Point);

  if (action == SEL_TOGGLE) {
    action = SEL_SELECT;

    for (int i = 0; i < mesh->verts_num; i++) {
      if (!hide_vert[i] && select_vert.span[i]) {
        action = SEL_DESELECT;
        break;
      }
    }
  }

  bool changed = false;
  for (int i = 0; i < mesh->verts_num; i++) {
    if (hide_vert[i]) {
      continue;
    }
    const bool old_selection = select_vert.span[i];
    switch (action) {
      case SEL_SELECT:
        select_vert.span[i] = true;
        break;
      case SEL_DESELECT:
        select_vert.span[i] = false;
        break;
      case SEL_INVERT:
        select_vert.span[i] = !select_vert.span[i];
        break;
    }
    if (old_selection != select_vert.span[i]) {
      changed = true;
    }
  }

  select_vert.finish();

  if (changed) {
    /* handle mselect */
    if (action == SEL_SELECT) {
      /* pass */
    }
    else if (ELEM(action, SEL_DESELECT, SEL_INVERT)) {
      BLK_mesh_mselect_clear(mesh);
    }
    else {
      BLK_mesh_mselect_validate(mesh);
    }

    if (flush_flags) {
      paintvert_flush_flags(ob);
    }
  }
  return changed;
}

}  // namespace blinder


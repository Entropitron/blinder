/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "BLD_action_types.h"
#include "BLD_anim_types.h"
#include "BLD_object_types.h"

#include "BLI_math_base_c.hh"

#include "BLI_string_utf8_symbols.hh"

#include "UI_resources.hh"

#include "WM_types.hh"

#include "ANIM_rna.hh"

namespace blinder {

/* Bone and Group Color Sets */
const EnumPropertyItem rna_enum_color_sets_items[] = {
    {0, "DEFAULT", 0, "Default Colors", ""},
    {1, "THEME01", ICON_COLORSET_01_VEC, "01 - Theme Color Set", ""},
    {2, "THEME02", ICON_COLORSET_02_VEC, "02 - Theme Color Set", ""},
    {3, "THEME03", ICON_COLORSET_03_VEC, "03 - Theme Color Set", ""},
    {4, "THEME04", ICON_COLORSET_04_VEC, "04 - Theme Color Set", ""},
    {5, "THEME05", ICON_COLORSET_05_VEC, "05 - Theme Color Set", ""},
    {6, "THEME06", ICON_COLORSET_06_VEC, "06 - Theme Color Set", ""},
    {7, "THEME07", ICON_COLORSET_07_VEC, "07 - Theme Color Set", ""},
    {8, "THEME08", ICON_COLORSET_08_VEC, "08 - Theme Color Set", ""},
    {9, "THEME09", ICON_COLORSET_09_VEC, "09 - Theme Color Set", ""},
    {10, "THEME10", ICON_COLORSET_10_VEC, "10 - Theme Color Set", ""},
    {11, "THEME11", ICON_COLORSET_11_VEC, "11 - Theme Color Set", ""},
    {12, "THEME12", ICON_COLORSET_12_VEC, "12 - Theme Color Set", ""},
    {13, "THEME13", ICON_COLORSET_13_VEC, "13 - Theme Color Set", ""},
    {14, "THEME14", ICON_COLORSET_14_VEC, "14 - Theme Color Set", ""},
    {15, "THEME15", ICON_COLORSET_15_VEC, "15 - Theme Color Set", ""},
    {16, "THEME16", ICON_COLORSET_16_VEC, "16 - Theme Color Set", ""},
    {17, "THEME17", ICON_COLORSET_17_VEC, "17 - Theme Color Set", ""},
    {18, "THEME18", ICON_COLORSET_18_VEC, "18 - Theme Color Set", ""},
    {19, "THEME19", ICON_COLORSET_19_VEC, "19 - Theme Color Set", ""},
    {20, "THEME20", ICON_COLORSET_20_VEC, "20 - Theme Color Set", ""},
    {-1, "CUSTOM", 0, "Custom Color Set", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <algorithm>

#  include <fmt/format.h>

#  include "BLI_listbase.hh"
#  include "BLI_math_vector_c.hh"
#  include "BLI_string.hh"
#  include "BLI_string_utf8.hh"

#  include "MEM_guardedalloc.h"

#  include "BLD_constraint_types.h"

#  include "BIK_api.h"

#  include "BLK_action.hh"
#  include "BLK_armature.hh"
#  include "BLK_constraint.h"
#  include "BLK_context.hh"
#  include "BLK_global.hh"
#  include "BLK_lib_id.hh"
#  include "BLK_main.hh"
#  include "BLK_report.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "ED_anim_api.hh"
#  include "ED_anim_transformable.hh"
#  include "ED_armature.hh"
#  include "ED_object.hh"

#  include "WM_api.hh"

#  include "BLR_access.hh"

namespace blinder {

static void rna_Pose_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_POSE, ptr->owner_id);
}

static void rna_PoseBone_visibility_update(Main * /* bmain */,
                                           Scene * /* scene */,
                                           PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_BONE_SELECT, ptr->owner_id);
}

static void rna_Pose_dependency_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_relations_tag_update(bmain);

  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_POSE, ptr->owner_id);
}

static void rna_Pose_IK_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);

  DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_POSE, ptr->owner_id);

  BIK_clear_data(ob->pose);
}

static std::optional<std::string> rna_Pose_path(const PointerRNA * /*ptr*/)
{
  return "pose";
}

static std::optional<std::string> rna_PoseBone_path(const PointerRNA *ptr)
{
  const bPoseChannel *pchan = static_cast<const bPoseChannel *>(ptr->data);
  return animrig::get_pose_bone_rna_path(*pchan);
}

/* shared for actions groups and bone groups */

static bool rna_bone_group_poll(Object *ob, ReportList *reports)
{
  if (ID_IS_OVERRIDE_LIBRARY(ob)) {
    BLK_report(reports, RPT_ERROR, "Cannot edit bone groups for library overrides");
    return false;
  }

  return true;
}

void rna_ActionGroup_colorset_set(PointerRNA *ptr, int value)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  if (!rna_bone_group_poll(ob, nullptr)) {
    return;
  }

  bActionGroup *grp = static_cast<bActionGroup *>(ptr->data);

  /* ensure only valid values get set */
  if ((value >= -1) && (value < 21)) {
    grp->customCol = value;

    /* sync colors stored with theme colors based on the index specified */
    action_group_colors_sync(grp);
  }
}

bool rna_ActionGroup_is_custom_colorset_get(PointerRNA *ptr)
{
  bActionGroup *grp = static_cast<bActionGroup *>(ptr->data);

  return (grp->customCol < 0);
}

static IDProperty **rna_PoseBone_idprops(PointerRNA *ptr)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  return &pchan->prop;
}

static IDProperty **rna_PoseBone_system_idprops(PointerRNA *ptr)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  return &pchan->system_properties;
}

static void rna_Pose_ik_solver_set(PointerRNA *ptr, int value)
{
  bPose *pose = static_cast<bPose *>(ptr->data);

  if (pose->iksolver != value) {
    /* the solver has changed, must clean any temporary structures */
    BIK_clear_data(pose);
    MEM_SAFE_DELETE(pose->ikparam);
    pose->iksolver = ePose_IKSolverType(value);
    BLK_pose_ikparam_init(pose);
  }
}

static void rna_Pose_ik_solver_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bPose *pose = static_cast<bPose *>(ptr->data);
  BLI_assert(ob->pose == pose);

  BLK_pose_tag_recalc(bmain, pose); /* checks & sorts pose channels */
  DEG_relations_tag_update(bmain);

  BLK_pose_update_constraint_flags(*ob);

  ed::object::object_test_constraints(bmain, ob);

  DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY | ID_RECALC_TRANSFORM);
}

/* rotation - axis-angle */
static void rna_PoseChannel_rotation_axis_angle_get(PointerRNA *ptr, float *value)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* for now, assume that rotation mode is axis-angle */
  value[0] = pchan->rotAngle;
  copy_v3_v3(&value[1], pchan->rotAxis);
}

/* rotation - axis-angle */
static void rna_PoseChannel_rotation_axis_angle_set(PointerRNA *ptr, const float *value)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* for now, assume that rotation mode is axis-angle */
  pchan->rotAngle = value[0];
  copy_v3_v3(pchan->rotAxis, &value[1]);

  /* TODO: validate axis? */
}

static void rna_PoseChannel_rotation_mode_set(PointerRNA *ptr, int value)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* use API Method for conversions... */
  BLK_rotMode_change_values(pchan->quat,
                            pchan->eul,
                            pchan->rotAxis,
                            &pchan->rotAngle,
                            pchan->rotmode,
                            eRotationModes(value));

  /* finally, set the new rotation type */
  pchan->rotmode = eRotationModes(clamp_i(value, ROT_MODE_MIN, ROT_MODE_MAX));
}

static void rna_PoseChannel_convert_rotation_mode(
    ID *id, bPoseChannel *pchan, bContext *C, const short rotation_mode, const bool bake)
{
  if (rotation_mode < ROT_MODE_MIN || rotation_mode > ROT_MODE_MAX) {
    return;
  }

  Object *ob = id_cast<Object *>(id);
  ed::AnimTransformable transformable(*ob, *pchan);

  convert_to_rotation_mode(*C, transformable, eRotationModes(rotation_mode), bake);
}

static float rna_PoseChannel_length_get(PointerRNA *ptr)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  return len_v3v3(pchan->pose_head, pchan->pose_tail);
}

static void rna_PoseChannel_name_set(PointerRNA *ptr, const char *value)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  char oldname[sizeof(pchan->name)], newname[sizeof(pchan->name)];

  /* need to be on the stack */
  STRNCPY_UTF8(newname, value);
  STRNCPY(oldname, pchan->name); /* Allow non UTF8 encoding for the old name. */

  BLI_assert(BLK_id_is_in_global_main(&ob->id));
  BLI_assert(BLK_id_is_in_global_main(ob->data));
  ED_armature_bone_rename(G_MAIN, id_cast<bArmature *>(ob->data), oldname, newname);
}

/* See rna_Bone_update_renamed() */
static void rna_PoseChannel_name_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  /* Redraw Outliner / Dope-sheet. */
  WM_main_add_notifier(NC_GEOM | ND_DATA | NA_RENAME, id);

  /* update animation channels */
  WM_main_add_notifier(NC_ANIMATION | ND_ANIMCHAN, id);
}

static PointerRNA rna_PoseChannel_bone_get(PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  PointerRNA tmp_ptr = *ptr;

  /* Replace the id_data pointer with the Armature ID. */
  tmp_ptr.owner_id = ob->data;

  return BLR_pointer_create_with_parent(tmp_ptr, BLR_Bone, pchan->bone_get(*ob));
}

static bool rna_PoseChannel_has_ik_get(PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  return BLK_pose_channel_in_IK_chain(ob, pchan);
}

static StructRNA *rna_IKParam_refine(PointerRNA *ptr)
{
  bIKParam *param = static_cast<bIKParam *>(ptr->data);

  switch (param->iksolver) {
    case IKSOLVER_ITASC:
      return BLR_Itasc;
    default:
      return BLR_IKParam;
  }
}

static PointerRNA rna_Pose_ikparam_get(PointerRNA *ptr)
{
  bPose *pose = static_cast<bPose *>(ptr->data);
  return BLR_pointer_create_with_parent(*ptr, BLR_IKParam, pose->ikparam);
}

static StructRNA *rna_Pose_ikparam_typef(PointerRNA *ptr)
{
  bPose *pose = static_cast<bPose *>(ptr->data);

  switch (pose->iksolver) {
    case IKSOLVER_ITASC:
      return BLR_Itasc;
    default:
      return BLR_IKParam;
  }
}

static void rna_Itasc_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bItasc *itasc = static_cast<bItasc *>(ptr->data);

  /* verify values */
  itasc->precision = std::max(itasc->precision, 0.0001f);
  itasc->minstep = std::max(itasc->minstep, 0.001f);
  itasc->maxstep = std::max(itasc->maxstep, itasc->minstep);
  itasc->feedback = std::max(itasc->feedback, 0.01f);
  itasc->feedback = std::min(itasc->feedback, 100.0f);
  itasc->maxvel = std::max(itasc->maxvel, 0.01f);
  itasc->maxvel = std::min(itasc->maxvel, 100.0f);
  BIK_update_param(ob->pose);

  DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
}

static void rna_Itasc_update_rebuild(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Object *ob = id_cast<Object *>(ptr->owner_id);
  bPose *pose = ob->pose;

  BLK_pose_tag_recalc(bmain, pose); /* checks & sorts pose channels */
  rna_Itasc_update(bmain, scene, ptr);
}

static PointerRNA rna_PoseChannel_active_constraint_get(PointerRNA *ptr)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  bConstraint *con = BLK_constraints_active_get(&pchan->constraints);
  return BLR_pointer_create_with_parent(*ptr, BLR_Constraint, con);
}

static void rna_PoseChannel_active_constraint_set(PointerRNA *ptr,
                                                  PointerRNA value,
                                                  ReportList * /*reports*/)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  BLK_constraints_active_set(&pchan->constraints, static_cast<bConstraint *>(value.data));
}

static bConstraint *rna_PoseChannel_constraints_new(
    ID *id, bPoseChannel *pchan, Main *main, int type, const char *name)
{
  Object *ob = id_cast<Object *>(id);
  bConstraint *new_con = BLK_constraint_add_for_pose(ob, pchan, name, eBConstraint_Types(type));

  ed::object::constraint_dependency_tag_update(main, ob, new_con);
  WM_main_add_notifier(NC_OBJECT | ND_CONSTRAINT | NA_ADDED, id);

  return new_con;
}

static void rna_PoseChannel_constraints_remove(
    ID *id, bPoseChannel *pchan, Main *bmain, ReportList *reports, PointerRNA *con_ptr)
{
  bConstraint *con = static_cast<bConstraint *>(con_ptr->data);
  const bool is_ik = ELEM(con->type, CONSTRAINT_TYPE_KINEMATIC, CONSTRAINT_TYPE_SPLINEIK);
  Object *ob = id_cast<Object *>(id);

  if (BLI_findindex(&pchan->constraints, con) == -1) {
    BLK_reportf(
        reports, RPT_ERROR, "Constraint '%s' not found in pose bone '%s'", con->name, pchan->name);
    return;
  }

  BLK_constraint_remove_ex(&pchan->constraints, ob, con);
  con_ptr->invalidate();

  ed::object::constraint_update(bmain, ob);
  DEG_relations_tag_update(bmain);

  /* XXX(@ideasman42): is this really needed? */
  BLK_constraints_active_set(&pchan->constraints, nullptr);

  WM_main_add_notifier(NC_OBJECT | ND_CONSTRAINT | NA_REMOVED, id);

  if (is_ik) {
    BIK_clear_data(ob->pose);
  }
}

static void rna_PoseChannel_constraints_move(
    ID *id, bPoseChannel *pchan, Main *bmain, ReportList *reports, int from, int to)
{
  Object *ob = id_cast<Object *>(id);

  if (from == to) {
    return;
  }

  if (!BLI_listbase_move_index(&pchan->constraints, from, to)) {
    BLK_reportf(reports, RPT_ERROR, "Could not move constraint from index '%d' to '%d'", from, to);
    return;
  }

  ed::object::constraint_tag_update(bmain, ob, nullptr);
  WM_main_add_notifier(NC_OBJECT | ND_CONSTRAINT, ob);
}

static bConstraint *rna_PoseChannel_constraints_copy(ID *id,
                                                     bPoseChannel *pchan,
                                                     Main *bmain,
                                                     PointerRNA *con_ptr)
{
  Object *ob = id_cast<Object *>(id);
  bConstraint *con = static_cast<bConstraint *>(con_ptr->data);
  bConstraint *new_con = BLK_constraint_copy_for_pose(ob, pchan, con);
  new_con->flag |= CONSTRAINT_OVERRIDE_LIBRARY_LOCAL;

  ed::object::constraint_dependency_tag_update(bmain, ob, new_con);
  WM_main_add_notifier(NC_OBJECT | ND_CONSTRAINT | NA_ADDED, id);

  return new_con;
}

bool rna_PoseChannel_constraints_override_apply(Main *bmain,
                                                RNAPropertyOverrideApplyContext &rnaapply_ctx)
{
  PointerRNA *ptr_dst = &rnaapply_ctx.ptr_dst;
  PointerRNA *ptr_src = &rnaapply_ctx.ptr_src;
  PropertyRNA *prop_dst = rnaapply_ctx.prop_dst;
  IDOverrideLibraryPropertyOperation *opop = rnaapply_ctx.liboverride_operation;

  BLI_assert_msg(opop->operation == LIBOVERRIDE_OP_INSERT_AFTER,
                 "Unsupported RNA override operation on constraints collection");

  bPoseChannel *pchan_dst = static_cast<bPoseChannel *>(ptr_dst->data);
  bPoseChannel *pchan_src = static_cast<bPoseChannel *>(ptr_src->data);

  /* Remember that insertion operations are defined and stored in correct order, which means that
   * even if we insert several items in a row, we always insert first one, then second one, etc.
   * So we should always find 'anchor' constraint in both _src *and* _dst */
  const size_t name_offset = offsetof(bConstraint, name);
  bConstraint *con_anchor = static_cast<bConstraint *>(
      BLI_listbase_string_or_index_find(&pchan_dst->constraints,
                                        opop->subitem_reference_name,
                                        name_offset,
                                        opop->subitem_reference_index));
  /* If `con_anchor` is nullptr, `con_src` will be inserted in first position. */

  bConstraint *con_src = static_cast<bConstraint *>(BLI_listbase_string_or_index_find(
      &pchan_src->constraints, opop->subitem_local_name, name_offset, opop->subitem_local_index));

  if (con_src == nullptr) {
    BLI_assert(con_src != nullptr);
    return false;
  }

  bConstraint *con_dst = BLK_constraint_duplicate_ex(con_src, 0, true);

  /* This handles nullptr anchor as expected by adding at head of list. */
  BLI_insertlinkafter(&pchan_dst->constraints, con_anchor, con_dst);

  /* This should actually *not* be needed in typical cases.
   * However, if overridden source was edited,
   * we *may* have some new conflicting names. */
  BLK_constraint_unique_name(con_dst, &pchan_dst->constraints);

  //  printf("%s: We inserted a constraint...\n", __func__);
  BLR_property_update_main(bmain, nullptr, ptr_dst, prop_dst);
  return true;
}

static int rna_PoseChannel_proxy_editable(const PointerRNA * /*ptr*/, const char ** /*r_info*/)
{
#  if 0
  Object *ob = (Object *)ptr->owner_id;
  bArmature *arm = ob->data;
  bPoseChannel *pchan = (bPoseChannel *)ptr->data;
  Bone *bone = pchan->bone_get(*ob);
  if (bone && (bone->layer & arm->layer_protected)) {
    *r_info = "Can't edit property of a proxy on a protected layer";
    return 0;
  }
#  endif

  return PROP_EDITABLE;
}

static int rna_PoseChannel_location_editable(const PointerRNA *ptr, int index)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* only if the axis in question is locked, not editable... */
  if ((index == 0) && (pchan->protectflag & OB_LOCK_LOCX)) {
    return 0;
  }
  if ((index == 1) && (pchan->protectflag & OB_LOCK_LOCY)) {
    return 0;
  }
  if ((index == 2) && (pchan->protectflag & OB_LOCK_LOCZ)) {
    return 0;
  }
  return PROP_EDITABLE;
}

static int rna_PoseChannel_scale_editable(const PointerRNA *ptr, int index)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* only if the axis in question is locked, not editable... */
  if ((index == 0) && (pchan->protectflag & OB_LOCK_SCALEX)) {
    return 0;
  }
  if ((index == 1) && (pchan->protectflag & OB_LOCK_SCALEY)) {
    return 0;
  }
  if ((index == 2) && (pchan->protectflag & OB_LOCK_SCALEZ)) {
    return 0;
  }
  return PROP_EDITABLE;
}

static int rna_PoseChannel_rotation_euler_editable(const PointerRNA *ptr, int index)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* only if the axis in question is locked, not editable... */
  if ((index == 0) && (pchan->protectflag & OB_LOCK_ROTX)) {
    return 0;
  }
  if ((index == 1) && (pchan->protectflag & OB_LOCK_ROTY)) {
    return 0;
  }
  if ((index == 2) && (pchan->protectflag & OB_LOCK_ROTZ)) {
    return 0;
  }
  return PROP_EDITABLE;
}

static int rna_PoseChannel_rotation_4d_editable(const PointerRNA *ptr, int index)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);

  /* only consider locks if locking components individually... */
  if (pchan->protectflag & OB_LOCK_ROT4D) {
    /* only if the axis in question is locked, not editable... */
    if ((index == 0) && (pchan->protectflag & OB_LOCK_ROTW)) {
      return 0;
    }
    if ((index == 1) && (pchan->protectflag & OB_LOCK_ROTX)) {
      return 0;
    }
    if ((index == 2) && (pchan->protectflag & OB_LOCK_ROTY)) {
      return 0;
    }
    if ((index == 3) && (pchan->protectflag & OB_LOCK_ROTZ)) {
      return 0;
    }
  }

  return PROP_EDITABLE;
}

/* not essential, but much faster than the default lookup function */
static bool rna_PoseBones_lookup_string(PointerRNA *ptr, const char *key, PointerRNA *r_ptr)
{
  bPose *pose = static_cast<bPose *>(ptr->data);
  bPoseChannel *pchan = BLK_pose_channel_find_name(pose, key);
  if (pchan) {
    rna_pointer_create_with_ancestors(*ptr, BLR_PoseBone, pchan, *r_ptr);
    return true;
  }
  return false;
}

static void rna_PoseChannel_matrix_basis_get(PointerRNA *ptr, float *values)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  Object *ob = id_cast<Object *>(ptr->owner_id);
  BLK_pchan_to_mat4({pchan, pchan->bone_get(*ob)}, reinterpret_cast<float (*)[4]>(values));
}

static void rna_PoseChannel_matrix_basis_set(PointerRNA *ptr, const float *values)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  /* No compatibility for predictable result. */
  BLK_pchan_apply_mat4(pchan, reinterpret_cast<const float (*)[4]>(values), false);
}

static void rna_PoseChannel_matrix_set(PointerRNA *ptr, const float *values)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  Object *ob = id_cast<Object *>(ptr->owner_id);
  float tmat[4][4];

  BLK_armature_mat_pose_to_bone_ex(
      nullptr, ob, pchan, reinterpret_cast<const float (*)[4]>(values), tmat);

  /* No compatibility for predictable result. */
  BLK_pchan_apply_mat4(pchan, tmat, false);
}

static bPoseChannel *rna_PoseChannel_ensure_own_pchan(Object *ob,
                                                      Object *ref_ob,
                                                      bPoseChannel *ref_pchan)
{
  if (ref_ob != ob) {
    /* We are trying to set a pchan from another object! Forbidden,
     * try to find by name, or abort. */
    if (ref_pchan != nullptr) {
      ref_pchan = BLK_pose_channel_find_name(ob->pose, ref_pchan->name);
    }
  }
  return ref_pchan;
}

static void rna_PoseChannel_custom_shape_transform_set(PointerRNA *ptr,
                                                       PointerRNA value,
                                                       ReportList * /*reports*/)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  Object *ob = id_cast<Object *>(ptr->owner_id);

  pchan->custom_tx = rna_PoseChannel_ensure_own_pchan(
      ob, id_cast<Object *>(value.owner_id), static_cast<bPoseChannel *>(value.data));
}

void rna_Pose_custom_shape_set(PointerRNA *ptr, PointerRNA value, struct ReportList *reports)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr->data);
  Object *custom_shape = static_cast<Object *>(value.data);

  if (!custom_shape) {
    id_us_min(reinterpret_cast<ID *>(pchan->custom));
    pchan->custom = nullptr;
    return;
  }

  /* This should be ensured by the RNA property type. */
  BLI_assert(GS(custom_shape->id.name) == ID_OB);

  if (custom_shape->type == OB_ARMATURE) {
    BLK_report(reports, RPT_ERROR, "Cannot use armature object as custom bone shape");
    return;
  }

  id_us_min(reinterpret_cast<ID *>(pchan->custom));
  pchan->custom = custom_shape;
  id_us_plus(reinterpret_cast<ID *>(pchan->custom));
}

bool rna_Pose_custom_shape_object_poll(PointerRNA * /*ptr*/, PointerRNA value)
{
  return (reinterpret_cast<Object *>(value.owner_id))->type != OB_ARMATURE;
}

static void rna_Pose_select_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  if (!id) {
    /* There shouldn't be a pose bone without an object. */
    BLI_assert_unreachable();
    return;
  }
  BLI_assert(GS(id->name) == ID_OB);
  Object *ob = id_cast<Object *>(id);
  bArmature *arm = id_cast<bArmature *>(ob->data);

  if (arm->flag & ARM_HAS_VIZ_DEPS) {
    DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  }

  DEG_id_tag_update(&arm->id, ID_RECALC_SYNC_TO_EVAL);

  WM_main_add_notifier(NC_GEOM | ND_DATA, id);
  WM_main_add_notifier(NC_ANIMATION | ND_ANIMCHAN, id);
}

}  // namespace blinder

#else

namespace blinder {

void rna_def_actionbone_group_common(StructRNA *srna, int update_flag, const char *update_cb)
{
  PropertyRNA *prop;

  /* color set + colors */
  prop = BLR_def_property(srna, "color_set", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "customCol");
  BLR_def_property_enum_items(prop, rna_enum_color_sets_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_ActionGroup_colorset_set", nullptr);
  BLR_def_property_ui_text(prop, "Color Set", "Custom color set to use");
  BLR_def_property_update(prop, update_flag, update_cb);

  prop = BLR_def_property(srna, "is_custom_color_set", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_ActionGroup_is_custom_colorset_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop, "Custom Color Set", "Color set is user-defined instead of a fixed theme color set");

  /* TODO: editing the colors for this should result in changes to the color type... */
  prop = BLR_def_property(srna, "colors", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeBoneColorSet");
  /* NOTE: the DNA data is not really a pointer, but this code works :) */
  BLR_def_property_pointer_sdna(prop, nullptr, "cs");
  BLR_def_property_ui_text(
      prop, "Colors", "Copy of the colors associated with the group's color set");
  BLR_def_property_update(prop, update_flag, update_cb);
}

static const EnumPropertyItem prop_iksolver_items[] = {
    {IKSOLVER_STANDARD, "LEGACY", 0, "Standard", "Original IK solver"},
    {IKSOLVER_ITASC, "ITASC", 0, "iTaSC", "Multi constraint, stateful IK solver"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem prop_solver_items[] = {
    {ITASC_SOLVER_SDLS, "SDLS", 0, "SDLS", "Selective Damped Least Square"},
    {ITASC_SOLVER_DLS, "DLS", 0, "DLS", "Damped Least Square with Numerical Filtering"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_pose_channel_constraints(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "PoseBoneConstraints");
  srna = BLR_def_struct(brna, "PoseBoneConstraints", nullptr);
  BLR_def_struct_sdna(srna, "bPoseChannel");
  BLR_def_struct_ui_text(srna, "PoseBone Constraints", "Collection of pose bone constraints");

  /* Collection active property */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Constraint");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_PoseChannel_active_constraint_get",
                                 "rna_PoseChannel_active_constraint_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Constraint", "Active PoseChannel constraint");

  /* Constraint collection */
  func = BLR_def_function(srna, "new", "rna_PoseChannel_constraints_new");
  BLR_def_function_ui_description(func, "Add a constraint to this object");
  BLR_def_function_flag(func,
                        FUNC_USE_MAIN | FUNC_USE_SELF_ID); /* ID and Main needed for refresh */
  /* return type */
  parm = BLR_def_pointer(func, "constraint", "Constraint", "", "New constraint");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  /* constraint to add */
  parm = BLR_def_enum(
      func, "type", rna_enum_constraint_type_items, 1, "", "Constraint type to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_string(func,
                 "name",
                 nullptr,
                 0,
                 "",
                 "Name of the new constraint. If empty, the name of the constraint type is used");

  func = BLR_def_function(srna, "remove", "rna_PoseChannel_constraints_remove");
  BLR_def_function_ui_description(func, "Remove a constraint from this object");
  BLR_def_function_flag(
      func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS); /* ID needed for refresh */
  /* constraint to remove */
  parm = BLR_def_pointer(func, "constraint", "Constraint", "", "Removed constraint");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  func = BLR_def_function(srna, "move", "rna_PoseChannel_constraints_move");
  BLR_def_function_ui_description(func, "Move a constraint to a different position");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = BLR_def_int(
      func, "from_index", -1, INT_MIN, INT_MAX, "From Index", "Index to move", 0, 10000);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "to_index", -1, INT_MIN, INT_MAX, "To Index", "Target index", 0, 10000);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "copy", "rna_PoseChannel_constraints_copy");
  BLR_def_function_ui_description(func, "Add a new constraint that is a copy of the given one");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_SELF_ID);
  /* constraint to copy */
  parm = BLR_def_pointer(func,
                         "constraint",
                         "Constraint",
                         "",
                         "Constraint to copy - may belong to a different object");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  /* return type */
  parm = BLR_def_pointer(func, "new_constraint", "Constraint", "", "New constraint");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
}

static void rna_def_pose_channel(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "PoseBone", nullptr);
  BLR_def_struct_sdna(srna, "bPoseChannel");
  BLR_def_struct_ui_text(srna, "Pose Bone", "Channel defining pose data for a bone in a Pose");
  BLR_def_struct_path_func(srna, "rna_PoseBone_path");
  BLR_def_struct_idprops_func(srna, "rna_PoseBone_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_PoseBone_system_idprops");
  BLR_def_struct_ui_icon(srna, ICON_BONE_DATA);

  /* Bone Constraints */
  prop = BLR_def_property(srna, "constraints", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Constraint");
  BLR_def_property_override_flag(
      prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY | PROPOVERRIDE_LIBRARY_INSERTION);
  BLR_def_property_ui_text(prop, "Constraints", "Constraints that act on this pose channel");
  BLR_def_property_override_funcs(
      prop, nullptr, nullptr, "rna_PoseChannel_constraints_override_apply");

  rna_def_pose_channel_constraints(brna, prop);

  /* Name + Selection Status */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_PoseChannel_name_set");
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_PoseChannel_name_update");

  /* Baked Bone Path cache data */
  rna_def_motionpath_common(srna);

  /* Relationships to other bones */
  prop = BLR_def_property(srna, "bone", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "Bone");
  BLR_def_property_pointer_funcs(prop, "rna_PoseChannel_bone_get", nullptr, nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Bone", "Bone associated with this PoseBone");

  prop = BLR_def_property(srna, "parent", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Parent", "Parent of this pose bone");

  prop = BLR_def_property(srna, "child", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Child", "Child of this pose bone");

  /* Transformation settings */
  prop = BLR_def_property(srna, "location", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "loc");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_array_func(prop, "rna_PoseChannel_location_editable");
  BLR_def_property_ui_text(prop, "Location", "");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_array_func(prop, "rna_PoseChannel_scale_editable");
  BLR_def_property_ui_text(prop, "Scale", "");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "rotation_quaternion", PROP_FLOAT, PROP_QUATERNION);
  BLR_def_property_float_sdna(prop, nullptr, "quat");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_array_func(prop, "rna_PoseChannel_rotation_4d_editable");
  BLR_def_property_ui_text(prop, "Quaternion Rotation", "Rotation in Quaternions");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* XXX: for axis-angle, it would have been nice to have 2 separate fields for UI purposes, but
   * having a single one is better for Keyframing and other property-management situations...
   */
  prop = BLR_def_property(srna, "rotation_axis_angle", PROP_FLOAT, PROP_AXISANGLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_array(prop, 4);
  BLR_def_property_float_funcs(prop,
                               "rna_PoseChannel_rotation_axis_angle_get",
                               "rna_PoseChannel_rotation_axis_angle_set",
                               nullptr);
  BLR_def_property_editable_array_func(prop, "rna_PoseChannel_rotation_4d_editable");
  BLR_def_property_float_array_default(prop, rna_default_axis_angle);
  BLR_def_property_ui_text(
      prop, "Axis-Angle Rotation", "Angle of Rotation for Axis-Angle rotation representation");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "rotation_euler", PROP_FLOAT, PROP_EULER);
  BLR_def_property_float_sdna(prop, nullptr, "eul");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_array_func(prop, "rna_PoseChannel_rotation_euler_editable");
  BLR_def_property_ui_text(prop, "Euler Rotation", "Rotation in Eulers");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "rotation_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "rotmode");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_enum_items(prop, rna_enum_object_rotation_mode_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_PoseChannel_rotation_mode_set", nullptr);
  /* XXX... disabled, since proxy-locked layers are currently
   * used for ensuring proxy-syncing too */
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_ui_text(
      prop,
      "Rotation Mode",
      /* This description is shared by other "rotation_mode" properties. */
      "The kind of rotation to apply, values from other rotation modes are not used");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  FunctionRNA *func = BLR_def_function(
      srna, "convert_rotation_mode", "rna_PoseChannel_convert_rotation_mode");
  BLR_def_function_ui_description(func,
                                  "Changes the rotation mode and converts all actions used by "
                                  "that bone to match that new mode");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_SELF_ID);
  PropertyRNA *parm = BLR_def_enum(func,
                                   "rotation_mode",
                                   rna_enum_object_rotation_mode_items,
                                   ROT_MODE_XYZ,
                                   "Rotation Mode",
                                   "The rotation mode to change to");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_boolean(func,
                         "bake",
                         false,
                         "Bake",
                         "Insert a key on every frame to ensure interpolation is preserved");

  /* Curved bones settings - Applied on top of rest-pose values. */
  rna_def_bone_curved_common(srna, true, false);

  /* Custom BBone next/prev sources */
  prop = BLR_def_property(srna, "bbone_custom_handle_start", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "bbone_prev");
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(
      prop, "B-Bone Start Handle", "Bone that serves as the start handle for the B-Bone curve");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_dependency_update");

  prop = BLR_def_property(srna, "bbone_custom_handle_end", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "bbone_next");
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(
      prop, "B-Bone End Handle", "Bone that serves as the end handle for the B-Bone curve");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_dependency_update");

  /* transform matrices - should be read-only since these are set directly by AnimSys evaluation */
  prop = BLR_def_property(srna, "matrix_channel", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_float_sdna(prop, nullptr, "chan_mat");
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Channel Matrix",
                           "4" BLI_STR_UTF8_MULTIPLICATION_SIGN
                           "4 matrix of the bone's location/rotation/scale channels (including "
                           "animation and drivers) and the effect of bone constraints");

  /* writable because it touches loc/scale/rot directly */
  prop = BLR_def_property(srna, "matrix_basis", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(
      prop,
      "Basis Matrix",
      "Alternative access to location/scale/rotation relative to the parent and own rest bone");
  BLR_def_property_float_funcs(
      prop, "rna_PoseChannel_matrix_basis_get", "rna_PoseChannel_matrix_basis_set", nullptr);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* final matrix */
  prop = BLR_def_property(srna, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_float_sdna(prop, nullptr, "pose_mat");
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_float_funcs(prop, nullptr, "rna_PoseChannel_matrix_set", nullptr);
  BLR_def_property_ui_text(prop,
                           "Pose Matrix",
                           "Final 4" BLI_STR_UTF8_MULTIPLICATION_SIGN
                           "4 matrix after constraints and drivers are applied, in "
                           "the armature object space");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* Head/Tail Coordinates (in Pose Space) - Automatically calculated... */
  prop = BLR_def_property(srna, "head", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "pose_head");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Pose Head Position", "Location of head of the channel's bone");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);

  prop = BLR_def_property(srna, "tail", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_sdna(prop, nullptr, "pose_tail");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Pose Tail Position", "Location of tail of the channel's bone");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);

  prop = BLR_def_property(srna, "length", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_funcs(prop, "rna_PoseChannel_length_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Length", "Length of the bone");

  /* IK Settings */
  prop = BLR_def_property(srna, "is_in_ik_chain", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_PoseChannel_has_ik_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop, "Has IK", "Is part of an IK chain");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "lock_ik_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_NO_XDOF);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, true);
  BLR_def_property_ui_text(prop, "IK X Lock", "Disallow movement around the X axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "lock_ik_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_NO_YDOF);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, true);
  BLR_def_property_ui_text(prop, "IK Y Lock", "Disallow movement around the Y axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "lock_ik_z", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_NO_ZDOF);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, true);
  BLR_def_property_ui_text(prop, "IK Z Lock", "Disallow movement around the Z axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "use_ik_limit_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_XLIMIT);
  BLR_def_property_ui_text(prop, "IK X Limit", "Limit movement around the X axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "use_ik_limit_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_YLIMIT);
  BLR_def_property_ui_text(prop, "IK Y Limit", "Limit movement around the Y axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "use_ik_limit_z", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_ZLIMIT);
  BLR_def_property_ui_text(prop, "IK Z Limit", "Limit movement around the Z axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "use_ik_rotation_control", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_ROTCTL);
  BLR_def_property_ui_text(prop, "IK Rotation Control", "Apply channel rotation as IK constraint");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "use_ik_linear_control", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ikflag", BONE_IK_LINCTL);
  BLR_def_property_ui_text(
      prop, "IK Linear Control", "Apply channel size as IK constraint if stretching is enabled");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_min_x", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmin[0]");
  BLR_def_property_range(prop, -M_PI, 0.0f);
  BLR_def_property_float_default(prop, -M_PI);
  BLR_def_property_ui_text(prop, "IK X Minimum", "Minimum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_max_x", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmax[0]");
  BLR_def_property_range(prop, 0.0f, M_PI);
  BLR_def_property_float_default(prop, M_PI);
  BLR_def_property_ui_text(prop, "IK X Maximum", "Maximum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_min_y", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmin[1]");
  BLR_def_property_range(prop, -M_PI, 0.0f);
  BLR_def_property_float_default(prop, -M_PI);
  BLR_def_property_ui_text(prop, "IK Y Minimum", "Minimum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_max_y", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmax[1]");
  BLR_def_property_range(prop, 0.0f, M_PI);
  BLR_def_property_float_default(prop, M_PI);
  BLR_def_property_ui_text(prop, "IK Y Maximum", "Maximum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_min_z", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmin[2]");
  BLR_def_property_range(prop, -M_PI, 0.0f);
  BLR_def_property_float_default(prop, -M_PI);
  BLR_def_property_ui_text(prop, "IK Z Minimum", "Minimum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_max_z", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "limitmax[2]");
  BLR_def_property_range(prop, 0.0f, M_PI);
  BLR_def_property_float_default(prop, M_PI);
  BLR_def_property_ui_text(prop, "IK Z Maximum", "Maximum angles for IK Limit");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_stiffness_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "stiffness[0]");
  BLR_def_property_range(prop, 0.0f, 0.99f);
  BLR_def_property_ui_text(prop, "IK X Stiffness", "IK stiffness around the X axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_stiffness_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "stiffness[1]");
  BLR_def_property_range(prop, 0.0f, 0.99f);
  BLR_def_property_ui_text(prop, "IK Y Stiffness", "IK stiffness around the Y axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_stiffness_z", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "stiffness[2]");
  BLR_def_property_range(prop, 0.0f, 0.99f);
  BLR_def_property_ui_text(prop, "IK Z Stiffness", "IK stiffness around the Z axis");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_stretch", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "ikstretch");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "IK Stretch", "Allow scaling of the bone for IK");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_IK_update");

  prop = BLR_def_property(srna, "ik_rotation_weight", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "ikrotweight");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "IK Rotation Weight", "Weight of rotation constraint for IK");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "ik_linear_weight", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "iklinweight");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "IK Lin Weight", "Weight of scale constraint for IK");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* custom bone shapes */
  prop = BLR_def_property(srna, "custom_shape", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "custom");
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_REFCOUNT);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(
      prop, "Custom Object", "Object that defines custom display shape for this bone");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_pointer_funcs(
      prop, nullptr, "rna_Pose_custom_shape_set", nullptr, "rna_Pose_custom_shape_object_poll");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_dependency_update");

  prop = BLR_def_property(srna, "custom_shape_scale_xyz", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "custom_scale_xyz");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(prop, "Custom Shape Scale", "Adjust the size of the custom shape");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "custom_shape_translation", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "custom_translation");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(
      prop, "Custom Shape Translation", "Adjust the location of the custom shape");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "custom_shape_rotation_euler", PROP_FLOAT, PROP_EULER);
  BLR_def_property_float_sdna(prop, nullptr, "custom_rotation_euler");
  BLR_def_property_ui_text(
      prop, "Custom Shape Rotation", "Adjust the rotation of the custom shape");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "use_transform_at_custom_shape", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_TRANSFORM_AT_CUSTOM_TX);
  BLR_def_property_ui_text(
      prop,
      "Affect Gizmo",
      "The location and orientation of the Custom Shape Transform bone will be used for transform "
      "gizmos and for other transform operators in the 3D Viewport. When disabled, the 3D "
      "Viewport will still use the actual bone transform for these, even when the custom bone "
      "shape transform is overridden.");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "use_transform_around_custom_shape", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_TRANSFORM_AROUND_CUSTOM_TX);
  BLR_def_property_ui_text(
      prop,
      "Use As Pivot",
      "Transform the bone as if it was a child of the Custom Shape Transform bone. This can be "
      "useful when combining shape-key and armature deformations.");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "use_custom_shape_bone_size", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "drawflag", PCHAN_DRAW_NO_CUSTOM_BONE_SIZE);
  BLR_def_property_ui_text(
      prop, "Scale to Bone Length", "Scale the custom object by the bone length");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_boolean_sdna(prop, nullptr, "drawflag", PCHAN_DRAW_HIDDEN);
  BLR_def_property_ui_text(prop, "Hide", "Bone is not visible except for Edit Mode");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_OFF, -1);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_PoseBone_visibility_update");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_SELECTED);
  BLR_def_property_ui_text(prop, "Select", "Bone is selected in Pose Mode");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_OFF, -1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_update(prop, 0, "rna_Pose_select_update");

  prop = BLR_def_property(srna, "custom_shape_transform", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "custom_tx");
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop,
                           "Custom Shape Transform",
                           "Bone that defines the display transform of this custom shape");
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_pointer_funcs(
      prop, nullptr, "rna_PoseChannel_custom_shape_transform_set", nullptr, nullptr);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "custom_shape_wire_width", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "custom_shape_wire_width");
  BLR_def_property_ui_text(prop, "Wire Width", "Adjust the line thickness of custom shapes");
  /* When changing the upper limit of the range, also adjust the WIRE_WIDTH_COMPRESSION in
   * overlay_shader_shared.hh */
  BLR_def_property_range(prop, 1.0f, 16.0f);
  BLR_def_property_ui_range(prop, 1.0f, 10.0f, 1, 2);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "color", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoneColor");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  /* transform locks */
  prop = BLR_def_property(srna, "lock_location", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_bitset_array_sdna(prop, nullptr, "protectflag", OB_LOCK_LOCX, 3);
  BLR_def_property_ui_text(prop, "Lock Location", "Lock editing of location when transforming");
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "lock_rotation", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_bitset_array_sdna(prop, nullptr, "protectflag", OB_LOCK_ROTX, 3);
  BLR_def_property_ui_text(prop, "Lock Rotation", "Lock editing of rotation when transforming");
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* XXX this is sub-optimal - it really should be included above, but due to technical reasons
   *     we can't do this! */
  prop = BLR_def_property(srna, "lock_rotation_w", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "protectflag", OB_LOCK_ROTW);
  BLR_def_property_ui_text(
      prop,
      "Lock Rotation (4D Angle)",
      "Lock editing of 'angle' component of four-component rotations when transforming");
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  /* XXX this needs a better name */
  prop = BLR_def_property(srna, "lock_rotations_4d", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "protectflag", OB_LOCK_ROT4D);
  BLR_def_property_ui_text(
      prop,
      "Lock Rotations (4D)",
      "Lock editing of four component rotations by components (instead of as Eulers)");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  prop = BLR_def_property(srna, "lock_scale", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_bitset_array_sdna(prop, nullptr, "protectflag", OB_LOCK_SCALEX, 3);
  BLR_def_property_ui_text(prop, "Lock Scale", "Lock editing of scale when transforming");
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_editable_func(prop, "rna_PoseChannel_proxy_editable");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_update");

  BLR_api_pose_channel(srna);
}

static void rna_def_pose_itasc(BlenderRNA *brna)
{
  static const EnumPropertyItem prop_itasc_mode_items[] = {
      {0,
       "ANIMATION",
       0,
       "Animation",
       "Stateless solver computing pose starting from current action and non-IK constraints"},
      {ITASC_SIMULATION,
       "SIMULATION",
       0,
       "Simulation",
       "State-full solver running in real-time context and ignoring actions "
       "and non-IK constraints"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem prop_itasc_reiteration_items[] = {
      {0,
       "NEVER",
       0,
       "Never",
       "The solver does not reiterate, not even on first frame (starts from rest pose)"},
      {ITASC_INITIAL_REITERATION,
       "INITIAL",
       0,
       "Initial",
       "The solver reiterates (converges) on the first frame but not on "
       "subsequent frame"},
      {ITASC_INITIAL_REITERATION | ITASC_REITERATION,
       "ALWAYS",
       0,
       "Always",
       "The solver reiterates (converges) on all frames"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Itasc", "IKParam");
  BLR_def_struct_sdna(srna, "bItasc");
  BLR_def_struct_ui_text(srna, "bItasc", "Parameters for the iTaSC IK solver");

  prop = BLR_def_property(srna, "precision", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "precision");
  BLR_def_property_range(prop, 0.0f, 0.1f);
  BLR_def_property_ui_text(prop, "Precision", "Precision of convergence in case of reiteration");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "iterations", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "numiter");
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop, "Iterations", "Maximum number of iterations for convergence in case of reiteration");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "step_count", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "numstep");
  BLR_def_property_range(prop, 1.0f, 50.0f);
  BLR_def_property_ui_text(prop, "Num Steps", "Divide the frame interval into this many steps");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "translate_root_bones", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ITASC_TRANSLATE_ROOT_BONES);
  BLR_def_property_ui_text(
      prop, "Translate Roots", "Translate root (i.e. parentless) bones to the armature origin");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, prop_itasc_mode_items);
  BLR_def_property_ui_text(prop, "Mode", nullptr);
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update_rebuild");

  prop = BLR_def_property(srna, "reiteration_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, prop_itasc_reiteration_items);
  BLR_def_property_ui_text(prop,
                           "Reiteration",
                           "Defines if the solver is allowed to reiterate (converge until "
                           "precision is met) on none, first or all frames");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "use_auto_step", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ITASC_AUTO_STEP);
  BLR_def_property_ui_text(prop,
                           "Auto Step",
                           "Automatically determine the optimal number of steps for best "
                           "performance/accuracy trade off");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "step_min", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "minstep");
  BLR_def_property_range(prop, 0.0f, 0.1f);
  BLR_def_property_ui_text(
      prop, "Min Step", "Lower bound for timestep in second in case of automatic substeps");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "step_max", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "maxstep");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Max Step", "Higher bound for timestep in second in case of automatic substeps");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "feedback", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "feedback");
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(
      prop,
      "Feedback",
      "Feedback coefficient for error correction, average response time is 1/feedback");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "velocity_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "maxvel");
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Max Velocity", "Maximum joint velocity in radians/second");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "solver", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "solver");
  BLR_def_property_enum_items(prop, prop_solver_items);
  BLR_def_property_ui_text(
      prop, "Solver", "Solving method selection: automatic damping or manual damping");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update_rebuild");

  prop = BLR_def_property(srna, "damping_max", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "dampmax");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop,
                           "Damp",
                           "Maximum damping coefficient when singular value is nearly 0 "
                           "(higher values produce results with more stability, less reactivity)");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");

  prop = BLR_def_property(srna, "damping_epsilon", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "dampeps");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop,
                           "Epsilon",
                           "Singular value under which damping is progressively applied "
                           "(higher values produce results with more stability, less reactivity)");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Itasc_update");
}

static void rna_def_pose_ikparam(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "IKParam", nullptr);
  BLR_def_struct_sdna(srna, "bIKParam");
  BLR_def_struct_ui_text(srna, "IKParam", "Base type for IK solver parameters");
  BLR_def_struct_refine_func(srna, "rna_IKParam_refine");

  prop = BLR_def_property(srna, "ik_solver", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "iksolver");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_items(prop, prop_iksolver_items);
  BLR_def_property_ui_text(prop, "IK Solver", "IK solver for which these parameters are defined");
}

static void rna_def_pose(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* struct definition */
  srna = BLR_def_struct(brna, "Pose", nullptr);
  BLR_def_struct_sdna(srna, "bPose");
  BLR_def_struct_ui_text(
      srna, "Pose", "A collection of pose channels, including settings for animating bones");

  /* pose channels */
  prop = BLR_def_property(srna, "bones", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "chanbase", nullptr);
  BLR_def_property_struct_type(prop, "PoseBone");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Pose Bones", "Individual pose bones for the armature");
  /* can be removed, only for fast lookup */
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_PoseBones_lookup_string",
                                    nullptr);

  /* ik solvers */
  prop = BLR_def_property(srna, "ik_solver", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "iksolver");
  BLR_def_property_enum_funcs(prop, nullptr, "rna_Pose_ik_solver_set", nullptr);
  BLR_def_property_enum_items(prop, prop_iksolver_items);
  BLR_def_property_ui_text(prop, "IK Solver", "Selection of IK solver for IK chain");
  BLR_def_property_update(prop, NC_OBJECT | ND_POSE, "rna_Pose_ik_solver_update");

  prop = BLR_def_property(srna, "ik_param", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "IKParam");
  BLR_def_property_pointer_funcs(
      prop, "rna_Pose_ikparam_get", nullptr, "rna_Pose_ikparam_typef", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "IK Param", "Parameters for IK solver");

  BLR_define_lib_overridable(true);

  /* pose edit options */
  prop = BLR_def_property(srna, "use_mirror_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_MIRROR_EDIT);
  BLR_def_property_ui_text(
      prop, "X-Axis Mirror", "Apply changes to matching bone on opposite side of X-Axis");
  BLR_def_struct_path_func(srna, "rna_Pose_path");
  BLR_def_property_update(prop, 0, "rna_Pose_update");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);

  prop = BLR_def_property(srna, "use_mirror_relative", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_MIRROR_RELATIVE);
  BLR_def_property_ui_text(
      prop,
      "Relative Mirror",
      "Apply relative transformations in X-mirror mode (not supported with Auto IK)");
  BLR_def_struct_path_func(srna, "rna_Pose_path");
  BLR_def_property_update(prop, 0, "rna_Pose_update");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);

  prop = BLR_def_property(srna, "use_auto_ik", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", POSE_AUTO_IK);
  BLR_def_property_ui_text(
      prop, "Auto IK", "Add temporary IK constraints while grabbing bones in Pose Mode");
  BLR_def_struct_path_func(srna, "rna_Pose_path");
  BLR_def_property_update(prop, 0, "rna_Pose_update");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);

  BLR_define_lib_overridable(false);

  /* animviz */
  rna_def_animviz_common(srna);

  BLR_api_pose(srna);
}

void BLR_def_pose(BlenderRNA *brna)
{
  rna_def_pose(brna);
  rna_def_pose_channel(brna);
  rna_def_pose_ikparam(brna);
  rna_def_pose_itasc(brna);
}

}  // namespace blinder

#endif

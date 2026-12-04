/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>
#include <ctime>

#include "BLR_define.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include <cstddef>

#  include "BLD_armature_types.h"

#  include "BLI_math_matrix_c.hh"
#  include "BLI_math_vector_c.hh"

#  include "BLK_armature.hh"
#  include "BLK_report.hh"

#  include "ED_armature.hh"

#  include "ANIM_bone_collections.hh"

#  include "WM_api.hh"

namespace blinder {

static void rna_EditBone_align_roll(EditBone *ebo, const float no[3])
{
  ebo->roll = ED_armature_ebone_roll_to_vector(ebo, no, false);
  WM_main_add_notifier(NC_GEOM | ND_DATA, nullptr);
}

static float rna_Bone_do_envelope(Bone *bone, const float vec[3])
{
  float scale = (bone->flag & BONE_MULT_VG_ENV) == BONE_MULT_VG_ENV ? bone->weight : 1.0f;
  return distfactor_to_bone(vec,
                            bone->arm_head,
                            bone->arm_tail,
                            bone->rad_head * scale,
                            bone->rad_tail * scale,
                            bone->dist * scale);
}

static void rna_Bone_convert_local_to_pose(Bone *bone,
                                           float r_matrix[16],
                                           const float matrix[16],
                                           const float matrix_local[16],
                                           const float parent_matrix[16],
                                           const float parent_matrix_local[16],
                                           bool invert)
{
  BoneParentTransform bpt;
  float offs_bone[4][4];
  float (*bone_arm_mat)[4] = reinterpret_cast<float (*)[4]>(const_cast<float *>(matrix_local));
  float (*parent_pose_mat)[4] = reinterpret_cast<float (*)[4]>(const_cast<float *>(parent_matrix));
  float (*parent_arm_mat)[4] = reinterpret_cast<float (*)[4]>(
      const_cast<float *>(parent_matrix_local));

  if (is_zero_m4(parent_pose_mat) || is_zero_m4(parent_arm_mat)) {
    /* No parent case. */
    BLK_bone_parent_transform_calc_from_matrices(
        bone->flag, bone->inherit_scale_mode, bone_arm_mat, nullptr, nullptr, &bpt);
  }
  else {
    invert_m4_m4(offs_bone, parent_arm_mat);
    mul_m4_m4m4(offs_bone, offs_bone, bone_arm_mat);

    BLK_bone_parent_transform_calc_from_matrices(
        bone->flag, bone->inherit_scale_mode, offs_bone, parent_arm_mat, parent_pose_mat, &bpt);
  }

  if (invert) {
    BLK_bone_parent_transform_invert(&bpt);
  }

  BLK_bone_parent_transform_apply(&bpt,
                                  reinterpret_cast<float (*)[4]>(const_cast<float *>(matrix)),
                                  reinterpret_cast<float (*)[4]>(r_matrix));
}

static void rna_Bone_MatrixFromAxisRoll(const float axis[3], float roll, float r_matrix[9])
{
  vec_roll_to_mat3(axis, roll, reinterpret_cast<float (*)[3]>(r_matrix));
}

static void rna_Bone_AxisRollFromMatrix(const float matrix[9],
                                        const float axis_override[3],
                                        float r_axis[3],
                                        float *r_roll)
{
  float mat[3][3];

  normalize_m3_m3(mat, reinterpret_cast<float (*)[3]>(const_cast<float *>(matrix)));

  if (normalize_v3_v3(r_axis, axis_override) != 0.0f) {
    mat3_vec_to_roll(mat, r_axis, r_roll);
  }
  else {
    mat3_to_vec_roll(mat, r_axis, r_roll);
  }
}

using bonecoll_assign_func_bone = bool (*)(BoneCollection *, Bone *);
using bonecoll_assign_func_ebone = bool (*)(BoneCollection *, EditBone *);

static bool rna_BoneCollection_assign_abstract(BoneCollection *bcoll,
                                               bContext *C,
                                               ReportList *reports,
                                               PointerRNA *bone_ptr,
                                               bonecoll_assign_func_bone assign_bone,
                                               bonecoll_assign_func_ebone assign_ebone)

{
  if (!*bone_ptr) {
    return false;
  }

  if (BLR_struct_is_a(bone_ptr->type, BLR_PoseBone)) {
    Object *ob = id_cast<Object *>(bone_ptr->owner_id);
    bPoseChannel *pchan = static_cast<bPoseChannel *>(bone_ptr->data);
    const bool made_any_change = assign_bone(bcoll, pchan->bone_get(*ob));
    if (made_any_change) {
      WM_event_add_notifier(C, NC_OBJECT | ND_BONE_COLLECTION, nullptr);
    }
    return made_any_change;
  }

  if (BLR_struct_is_a(bone_ptr->type, BLR_Bone)) {
    Bone *bone = static_cast<Bone *>(bone_ptr->data);
    const bool made_any_change = assign_bone(bcoll, bone);
    if (made_any_change) {
      WM_event_add_notifier(C, NC_OBJECT | ND_BONE_COLLECTION, nullptr);
    }
    return made_any_change;
  }

  if (BLR_struct_is_a(bone_ptr->type, BLR_EditBone)) {
    EditBone *ebone = static_cast<EditBone *>(bone_ptr->data);
    const bool made_any_change = assign_ebone(bcoll, ebone);
    if (made_any_change) {
      WM_event_add_notifier(C, NC_OBJECT | ND_BONE_COLLECTION, nullptr);
    }
    return made_any_change;
  }
  BLK_reportf(reports,
              RPT_ERROR,
              "%s is not supported, pass a Bone, PoseBone, or EditBone",
              BLR_struct_identifier(bone_ptr->type));
  return false;
}

static bool rna_BoneCollection_assign(BoneCollection *bcoll,
                                      bContext *C,
                                      ReportList *reports,
                                      PointerRNA *bone_ptr)
{
  return rna_BoneCollection_assign_abstract(bcoll,
                                            C,
                                            reports,
                                            bone_ptr,
                                            ANIM_armature_bonecoll_assign,
                                            ANIM_armature_bonecoll_assign_editbone);
}

static bool rna_BoneCollection_unassign(BoneCollection *bcoll,
                                        bContext *C,
                                        ReportList *reports,
                                        PointerRNA *bone_ptr)
{
  return rna_BoneCollection_assign_abstract(bcoll,
                                            C,
                                            reports,
                                            bone_ptr,
                                            ANIM_armature_bonecoll_unassign,
                                            ANIM_armature_bonecoll_unassign_editbone);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_armature_edit_bone(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "align_roll", "rna_EditBone_align_roll");
  BLR_def_function_ui_description(func,
                                  "Align the bone to a local-space roll so the Z axis "
                                  "points in the direction of the vector given");
  parm = BLR_def_float_vector(
      func, "vector", 3, nullptr, -FLT_MAX, FLT_MAX, "Vector", "", -FLT_MAX, FLT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_api_bone(StructRNA *srna)
{
  PropertyRNA *parm;
  FunctionRNA *func;

  func = BLR_def_function(srna, "evaluate_envelope", "rna_Bone_do_envelope");
  BLR_def_function_ui_description(func, "Calculate bone envelope at given point");
  parm = BLR_def_float_vector_xyz(func,
                                  "point",
                                  3,
                                  nullptr,
                                  -FLT_MAX,
                                  FLT_MAX,
                                  "Point",
                                  "Position in 3d space to evaluate",
                                  -FLT_MAX,
                                  FLT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return value */
  parm = BLR_def_float(
      func, "factor", 0, -FLT_MAX, FLT_MAX, "Factor", "Envelope factor", -FLT_MAX, FLT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "convert_local_to_pose", "rna_Bone_convert_local_to_pose");
  BLR_def_function_ui_description(func,
                                  "Transform a matrix from Local to Pose space (or back), taking "
                                  "into account options like Inherit Scale and Local Location. "
                                  "Unlike Object.convert_space, this uses custom rest and pose "
                                  "matrices provided by the caller. If the parent matrices are "
                                  "omitted, the bone is assumed to have no parent.");
  parm = BLR_def_property(func, "matrix_return", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The transformed matrix");
  BLR_def_function_output(func, parm);
  parm = BLR_def_property(func, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The matrix to transform");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "matrix_local", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The custom rest matrix of this bone (Bone.matrix_local)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "parent_matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(
      parm, "", "The custom pose matrix of the parent bone (PoseBone.matrix)");
  parm = BLR_def_property(func, "parent_matrix_local", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(
      parm, "", "The custom rest matrix of the parent bone (Bone.matrix_local)");
  BLR_def_boolean(func, "invert", false, "", "Convert from Pose to Local space");

  /* Conversions between Matrix and Axis + Roll representations. */
  func = BLR_def_function(srna, "MatrixFromAxisRoll", "rna_Bone_MatrixFromAxisRoll");
  BLR_def_function_ui_description(func, "Convert the axis + roll representation to a matrix");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  parm = BLR_def_property(func, "axis", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_array(parm, 3);
  BLR_def_property_ui_text(parm, "", "The main axis of the bone (tail - head)");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_property(func, "roll", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(parm, "", "The roll of the bone");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "result_matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_3x3);
  BLR_def_property_ui_text(parm, "", "The resulting orientation matrix");
  BLR_def_function_output(func, parm);

  func = BLR_def_function(srna, "AxisRollFromMatrix", "rna_Bone_AxisRollFromMatrix");
  BLR_def_function_ui_description(func,
                                  "Convert a rotational matrix to the axis + roll representation. "
                                  "Note that the resulting value of the roll may not be as "
                                  "expected if the matrix has shear or negative determinant.");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  parm = BLR_def_property(func, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_3x3);
  BLR_def_property_ui_text(parm, "", "The orientation matrix of the bone");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_property(func, "axis", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_array(parm, 3);
  BLR_def_property_ui_text(
      parm, "", "The optional override for the axis (finds closest approximation for the matrix)");
  parm = BLR_def_property(func, "result_axis", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_array(parm, 3);
  BLR_def_property_ui_text(parm, "", "The main axis of the bone");
  BLR_def_function_output(func, parm);
  parm = BLR_def_property(func, "result_roll", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(parm, "", "The roll of the bone");
  BLR_def_function_output(func, parm);
}

void BLR_api_bonecollection(StructRNA *srna)
{
  PropertyRNA *parm;
  FunctionRNA *func;

  func = BLR_def_function(srna, "assign", "rna_BoneCollection_assign");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Assign the given bone to this collection");
  parm = BLR_def_pointer(
      func, "bone", "AnyType", "", "Bone, PoseBone, or EditBone to assign to this collection");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  /* return value */
  parm = BLR_def_boolean(func,
                         "assigned",
                         false,
                         "Assigned",
                         "Whether the bone was actually assigned; will be false if the bone was "
                         "already member of the collection");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "unassign", "rna_BoneCollection_unassign");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove the given bone from this collection");
  parm = BLR_def_pointer(
      func, "bone", "AnyType", "", "Bone, PoseBone, or EditBone to remove from this collection");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  /* return value */
  parm = BLR_def_boolean(func,
                         "assigned",
                         false,
                         "Unassigned",
                         "Whether the bone was actually removed; will be false if the bone was "
                         "not a member of the collection to begin with");
  BLR_def_function_return(func, parm);
}

}  // namespace blinder

#endif

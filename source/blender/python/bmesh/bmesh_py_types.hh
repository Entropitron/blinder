/* SPDX-FileCopyrightText: 2012 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pybmesh
 */

#pragma once

#include <Python.h>

#include "bmesh.hh"

namespace blinder {

struct BMesh;
struct BMEdge;
struct BMElem;
struct BMFace;
struct BMLoop;
struct BMVert;

extern PyTypeObject BLPy_BMesh_Type;
extern PyTypeObject BLPy_BMVert_Type;
extern PyTypeObject BLPy_BMEdge_Type;
extern PyTypeObject BLPy_BMFace_Type;
extern PyTypeObject BLPy_BMLoop_Type;

extern PyTypeObject BLPy_BMElemSeq_Type;
extern PyTypeObject BLPy_BMVertSeq_Type;
extern PyTypeObject BLPy_BMEdgeSeq_Type;
extern PyTypeObject BLPy_BMFaceSeq_Type;
extern PyTypeObject BLPy_BMLoopSeq_Type;

extern PyTypeObject BLPy_BMIter_Type;

#define BLPy_BMesh_Check(v) (Py_TYPE(v) == &BLPy_BMesh_Type)
#define BLPy_BMVert_Check(v) (Py_TYPE(v) == &BLPy_BMVert_Type)
#define BLPy_BMEdge_Check(v) (Py_TYPE(v) == &BLPy_BMEdge_Type)
#define BLPy_BMFace_Check(v) (Py_TYPE(v) == &BLPy_BMFace_Type)
#define BLPy_BMLoop_Check(v) (Py_TYPE(v) == &BLPy_BMLoop_Type)
#define BLPy_BMElemSeq_Check(v) (Py_TYPE(v) == &BLPy_BMElemSeq_Type)
#define BLPy_BMVertSeq_Check(v) (Py_TYPE(v) == &BLPy_BMVertSeq_Type)
#define BLPy_BMEdgeSeq_Check(v) (Py_TYPE(v) == &BLPy_BMEdgeSeq_Type)
#define BLPy_BMFaceSeq_Check(v) (Py_TYPE(v) == &BLPy_BMFaceSeq_Type)
#define BLPy_BMLoopSeq_Check(v) (Py_TYPE(v) == &BLPy_BMLoopSeq_Type)
#define BLPy_BMIter_Check(v) (Py_TYPE(v) == &BLPy_BMIter_Type)
/* trick since we know they share a hash function */
#define BLPy_BMElem_Check(v) (Py_TYPE(v)->tp_hash == BLPy_BMVert_Type.tp_hash)

/* cast from _any_ bmesh type - they all have BMesh first */
struct BLPy_BMGeneric {
  PyObject_HEAD
  BMesh *bm; /* keep first */
};

/* BLPy_BMVert/BLPy_BMEdge/BLPy_BMFace/BLPy_BMLoop can cast to this */
struct BLPy_BMElem {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMElem *ele;
};

struct BLPy_BMesh {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  int flag;
};

/* element types */
struct BLPy_BMVert {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMVert *v;
};

struct BLPy_BMEdge {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMEdge *e;
};

struct BLPy_BMFace {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMFace *f;
};

struct BLPy_BMLoop {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMLoop *l;
};

/* iterators */

/* used for ...
 * - BLPy_BMElemSeq_Type
 * - BLPy_BMVertSeq_Type
 * - BLPy_BMEdgeSeq_Type
 * - BLPy_BMFaceSeq_Type
 * - BLPy_BMLoopSeq_Type
 */
struct BLPy_BMElemSeq {
  PyObject_HEAD
  BMesh *bm; /* keep first */

  /* if this is a sequence on an existing element,
   * loops of faces for eg.
   * If this variable is set, it will be used */

  /* we hold a reference to this.
   * check in case the owner becomes invalid on access */
  /* TODO: make this a GC'd object!, will function OK without this though. */
  BLPy_BMElem *py_ele;

  /* iterator type */
  short itype;
};

struct BLPy_BMIter {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMIter iter;
};

void BLPy_BM_init_types();

[[nodiscard]] PyObject *BPyInit_bmesh_types();

enum {
  BPY_BMFLAG_NOP = 0,        /* do nothing */
  BPY_BMFLAG_IS_WRAPPED = 1, /* the mesh is owned by editmode */
};

[[nodiscard]] PyObject *BLPy_BMesh_CreatePyObject(BMesh *bm, int flag);
[[nodiscard]] PyObject *BLPy_BMVert_CreatePyObject(BMesh *bm, BMVert *v);
[[nodiscard]] PyObject *BLPy_BMEdge_CreatePyObject(BMesh *bm, BMEdge *e);
[[nodiscard]] PyObject *BLPy_BMFace_CreatePyObject(BMesh *bm, BMFace *f);
[[nodiscard]] PyObject *BLPy_BMLoop_CreatePyObject(BMesh *bm, BMLoop *l);
[[nodiscard]] PyObject *BLPy_BMElemSeq_CreatePyObject(BMesh *bm, BLPy_BMElem *py_ele, char itype);
[[nodiscard]] PyObject *BLPy_BMVertSeq_CreatePyObject(BMesh *bm);
[[nodiscard]] PyObject *BLPy_BMEdgeSeq_CreatePyObject(BMesh *bm);
[[nodiscard]] PyObject *BLPy_BMFaceSeq_CreatePyObject(BMesh *bm);
[[nodiscard]] PyObject *BLPy_BMLoopSeq_CreatePyObject(BMesh *bm);
[[nodiscard]] PyObject *BLPy_BMIter_CreatePyObject(BMesh *bm);

/** Just checks type and creates vert/edge/face/loop. */
[[nodiscard]] PyObject *BLPy_BMElem_CreatePyObject(BMesh *bm, BMHeader *ele);

/**
 * Generic python seq as BMVert/Edge/Face array,
 * return value must be freed with PyMem_FREE(...);
 *
 * The 'bm_r' value is assigned when empty, and used when set.
 */
[[nodiscard]] void *BLPy_BMElem_PySeq_As_Array_FAST(BMesh **r_bm,
                                                   PyObject *seq_fast,
                                                   Py_ssize_t min,
                                                   Py_ssize_t max,
                                                   Py_ssize_t *r_seq_num,
                                                   char htype,
                                                   bool do_unique_check,
                                                   bool do_bm_check,
                                                   const char *error_prefix);
[[nodiscard]] void *BLPy_BMElem_PySeq_As_Array(BMesh **r_bm,
                                              PyObject *seq,
                                              Py_ssize_t min,
                                              Py_ssize_t max,
                                              Py_ssize_t *r_seq_num,
                                              char htype,
                                              bool do_unique_check,
                                              bool do_bm_check,
                                              const char *error_prefix);

[[nodiscard]] BMVert **BLPy_BMVert_PySeq_As_Array(BMesh **r_bm,
                                                 PyObject *seq,
                                                 Py_ssize_t min,
                                                 Py_ssize_t max,
                                                 Py_ssize_t *r_seq_num,
                                                 bool do_unique_check,
                                                 bool do_bm_check,
                                                 const char *error_prefix);
[[nodiscard]] BMEdge **BLPy_BMEdge_PySeq_As_Array(BMesh **r_bm,
                                                 PyObject *seq,
                                                 Py_ssize_t min,
                                                 Py_ssize_t max,
                                                 Py_ssize_t *r_seq_num,
                                                 bool do_unique_check,
                                                 bool do_bm_check,
                                                 const char *error_prefix);
[[nodiscard]] BMFace **BLPy_BMFace_PySeq_As_Array(BMesh **r_bm,
                                                 PyObject *seq,
                                                 Py_ssize_t min,
                                                 Py_ssize_t max,
                                                 Py_ssize_t *r_seq_num,
                                                 bool do_unique_check,
                                                 bool do_bm_check,
                                                 const char *error_prefix);
[[nodiscard]] BMLoop **BLPy_BMLoop_PySeq_As_Array(BMesh **r_bm,
                                                 PyObject *seq,
                                                 Py_ssize_t min,
                                                 Py_ssize_t max,
                                                 Py_ssize_t *r_seq_num,
                                                 bool do_unique_check,
                                                 bool do_bm_check,
                                                 const char *error_prefix);

[[nodiscard]] PyObject *BLPy_BMElem_Array_As_Tuple(BMesh *bm, BMHeader **elem, Py_ssize_t elem_num);
[[nodiscard]] PyObject *BLPy_BMVert_Array_As_Tuple(BMesh *bm, BMVert **elem, Py_ssize_t elem_num);
[[nodiscard]] PyObject *BLPy_BMEdge_Array_As_Tuple(BMesh *bm, BMEdge **elem, Py_ssize_t elem_num);
[[nodiscard]] PyObject *BLPy_BMFace_Array_As_Tuple(BMesh *bm, BMFace **elem, Py_ssize_t elem_num);
[[nodiscard]] PyObject *BLPy_BMLoop_Array_As_Tuple(BMesh *bm,
                                                  BMLoop *const *elem,
                                                  Py_ssize_t elem_num);

[[nodiscard]] int BLPy_BMElem_CheckHType(PyTypeObject *type, char htype);
/**
 * Use for error strings only, not thread safe,
 *
 * \return a string like '(BMVert/BMEdge/BMFace/BMLoop)'
 */
[[nodiscard]] char *BLPy_BMElem_StringFromHType_ex(char htype, char ret[32]);
[[nodiscard]] char *BLPy_BMElem_StringFromHType(char htype);

// void bpy_bm_generic_invalidate(BLPy_BMGeneric *self);
[[nodiscard]] int bpy_bm_generic_valid_check(BLPy_BMGeneric *self);
[[nodiscard]] int bpy_bm_generic_valid_check_source(BMesh *bm_source,
                                                    const char *error_prefix,
                                                    void **args,
                                                    uint args_tot) ATTR_NONNULL(1, 2);
[[nodiscard]] int bpy_bm_check_uv_select_sync_valid(BMesh *bm, const char *error_prefix);
[[nodiscard]] int bpy_bm_uv_layer_offset_or_error(BMesh *bm, const char *error_prefix);
[[nodiscard]] int bpy_bm_check_bm_match_or_error(BMesh *bm_a,
                                                 BMesh *bm_b,
                                                 const char *error_prefix);

#define BPY_BM_CHECK_OBJ(obj) \
  if (bpy_bm_generic_valid_check((BLPy_BMGeneric *)obj) == -1) [[unlikely]] { \
    return NULL; \
  } \
  (void)0
#define BPY_BM_CHECK_INT(obj) \
  if (bpy_bm_generic_valid_check((BLPy_BMGeneric *)obj) == -1) [[unlikely]] { \
    return -1; \
  } \
  (void)0

/**
 * Macros like `BPY_BM_CHECK_OBJ/BPY_BM_CHECK_INT` that ensure we're from the right #BMesh.
 */
#define BPY_BM_CHECK_SOURCE_OBJ(bm, errmsg, ...) \
  { \
    void *_args[] = {__VA_ARGS__}; \
    if (bpy_bm_generic_valid_check_source(bm, errmsg, _args, ARRAY_SIZE(_args)) == -1) \
        [[unlikely]] \
    { \
      return NULL; \
    } \
  } \
  (void)0
#define BPY_BM_CHECK_SOURCE_INT(bm, errmsg, ...) \
  { \
    void *_args[] = {__VA_ARGS__}; \
    if (bpy_bm_generic_valid_check_source(bm, errmsg, _args, ARRAY_SIZE(_args)) == -1) \
        [[unlikely]] \
    { \
      return -1; \
    } \
  } \
  (void)0

#define BPY_BM_IS_VALID(obj) (LIKELY((obj)->bm != NULL))

#define BM_ITER_BPY_BM_SEQ(ele, iter, bpy_bmelemseq) \
  for (BM_CHECK_TYPE_ELEM_ASSIGN(ele) = BM_iter_new( \
           iter, \
           (bpy_bmelemseq)->bm, \
           (bpy_bmelemseq)->itype, \
           (bpy_bmelemseq)->py_ele ? ((BLPy_BMElem *)(bpy_bmelemseq)->py_ele)->ele : NULL); \
       ele; \
       BM_CHECK_TYPE_ELEM_ASSIGN(ele) = BM_iter_step(iter))

}  // namespace blinder

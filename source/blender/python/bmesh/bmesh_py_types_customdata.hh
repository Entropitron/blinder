/* SPDX-FileCopyrightText: 2012 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pybmesh
 */

#pragma once

#include <Python.h>

#include "bmesh_py_types.hh"

namespace blinder {

struct BMesh;

/* All use #BLPy_BMLayerAccess struct. */

extern PyTypeObject BLPy_BMLayerAccessVert_Type;
extern PyTypeObject BLPy_BMLayerAccessEdge_Type;
extern PyTypeObject BLPy_BMLayerAccessFace_Type;
extern PyTypeObject BLPy_BMLayerAccessLoop_Type;

extern PyTypeObject BLPy_BMLayerCollection_Type;
extern PyTypeObject BLPy_BMLayerItem_Type;

#define BLPy_BMLayerAccess_Check(v) (Py_TYPE(v) == &BLPy_BMLayerAccess_Type)
#define BLPy_BMLayerCollection_Check(v) (Py_TYPE(v) == &BLPy_BMLayerCollection_Type)
#define BLPy_BMLayerItem_Check(v) (Py_TYPE(v) == &BLPy_BMLayerItem_Type)

/** All layers for vert/edge/face/loop. */
struct BLPy_BMLayerAccess {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  char htype;
};

/** Access different layer types deform/uv/vertex-color. */
struct BLPy_BMLayerCollection {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  char htype;
  int type; /* customdata type - CD_XXX */
};

/** Access a specific layer directly. */
struct BLPy_BMLayerItem {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  char htype;
  int type;  /* customdata type - CD_XXX */
  int index; /* index of this layer type */
};

[[nodiscard]] PyObject *BLPy_BMLayerAccess_CreatePyObject(BMesh *bm, char htype);
[[nodiscard]] PyObject *BLPy_BMLayerCollection_CreatePyObject(BMesh *bm, char htype, int type);
[[nodiscard]] PyObject *BLPy_BMLayerItem_CreatePyObject(BMesh *bm, char htype, int type, int index);

void BLPy_BM_init_types_customdata();

/**
 * \brief `BMElem.__getitem__() / __setitem__()`
 *
 * Assume all error checks are done, eg: `uv = vert[uv_layer]`
 */
[[nodiscard]] PyObject *BLPy_BMLayerItem_GetItem(BLPy_BMElem *py_ele, BLPy_BMLayerItem *py_layer);
[[nodiscard]] int BLPy_BMLayerItem_SetItem(BLPy_BMElem *py_ele,
                                          BLPy_BMLayerItem *py_layer,
                                          PyObject *value);

}  // namespace blinder

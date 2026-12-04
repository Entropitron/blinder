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

extern PyTypeObject BLPy_BMLoopUV_Type;
extern PyTypeObject BLPy_BMVertSkin_Type;
extern PyTypeObject BLPy_BMDeformVert_Type;

#define BLPy_BMLoopUV_Check(v) (Py_TYPE(v) == &BLPy_BMLoopUV_Type)

struct BLPy_BMGenericMeshData {
  PyObject_HEAD
  void *data;
};

struct MDeformVert;
struct MLoopCol;
struct BMesh;

[[nodiscard]] int BLPy_BMLoopUV_AssignPyObject(struct BMesh *bm, BMLoop *loop, PyObject *value);
[[nodiscard]] PyObject *BLPy_BMLoopUV_CreatePyObject(struct BMesh *bm, BMLoop *loop, int layer);

[[nodiscard]] int BLPy_BMVertSkin_AssignPyObject(struct BMesh *bm, BMVert *vert, PyObject *value);
[[nodiscard]] PyObject *BLPy_BMVertSkin_CreatePyObject(struct BMesh *bm, BMVert *vert);

[[nodiscard]] int BLPy_BMLoopColor_AssignPyObject(struct MLoopCol *mloopcol, PyObject *value);
[[nodiscard]] PyObject *BLPy_BMLoopColor_CreatePyObject(struct MLoopCol *mloopcol);

[[nodiscard]] int BLPy_BMDeformVert_AssignPyObject(struct MDeformVert *dvert, PyObject *value);
[[nodiscard]] PyObject *BLPy_BMDeformVert_CreatePyObject(struct MDeformVert *dvert);

/* call to init all types */
void BLPy_BM_init_types_meshdata();

}  // namespace blinder

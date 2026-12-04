/* SPDX-FileCopyrightText: 2012 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pybmesh
 */

#pragma once

#include <Python.h>

#include "bmesh.hh"

struct BBMesh;

namespace blinder {

struct BMEditSelection;
struct BLPy_BMesh;

extern PyTypeObject BLPy_BMEditSelSeq_Type;
extern PyTypeObject BLPy_BMEditSelIter_Type;

#define BLPy_BMSelectHistory_Check(v) (Py_TYPE(v) == &BLPy_BMEditSelSeq_Type)
#define BLPy_BMSelectHistoryIter_Check(v) (Py_TYPE(v) == &BLPy_BMEditSelIter_Type)

struct BLPy_BMEditSelSeq {
  PyObject_HEAD
  BMesh *bm; /* keep first */
};

struct BLPy_BMEditSelIter {
  PyObject_HEAD
  BMesh *bm; /* keep first */
  BMEditSelection *ese;
};

void BLPy_BM_init_types_select();

[[nodiscard]] PyObject *BLPy_BMEditSel_CreatePyObject(BMesh *bm);
[[nodiscard]] PyObject *BLPy_BMEditSelIter_CreatePyObject(BMesh *bm);
/**
 * \note doesn't actually check selection.
 */
[[nodiscard]] int BLPy_BMEditSel_Assign(BLPy_BMesh *self, PyObject *value);

}  // namespace blinder

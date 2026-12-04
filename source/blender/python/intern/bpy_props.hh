/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

#include <Python.h>

namespace blinder {

struct StructRNA;

[[nodiscard]] PyObject *BPY_rna_props();
/**
 * Run this on exit, clearing all Python callback users and disable the RNA callback,
 * as it would be called after Python has already finished.
 */
void BPY_rna_props_clear_all();

[[nodiscard]] PyObject *BLPy_PointerProperty(PyObject *self, PyObject *args, PyObject *kw);
[[nodiscard]] PyObject *BLPy_CollectionProperty(PyObject *self, PyObject *args, PyObject *kw);
[[nodiscard]] StructRNA *pointer_type_from_py(PyObject *value, const char *error_prefix);

struct BLPy_PropDeferred {
  PyObject_HEAD
  /**
   * Internally a #PyCFunctionObject type.
   * \note This isn't GC tracked, it's a function from `blinder.props` so it's not going away.
   */
  void *fn;
  PyObject *kw;
};

extern PyTypeObject bpy_prop_deferred_Type;
#define BLPy_PropDeferred_CheckTypeExact(v) (Py_TYPE(v) == &bpy_prop_deferred_Type)

#define PYRNA_STACK_ARRAY BLR_STACK_ARRAY

}  // namespace blinder

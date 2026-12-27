/* SPDX-FileCopyrightText: 2016 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#include "BLD_utildefines.hh"
#include <Python.h>

#include "../generic/python_compat.hh" /* IWYU pragma: keep. */

#include "bpy_app_alembic.hh"

#include "../generic/py_capi_utils.hh"


namespace blinder {

static PyTypeObject BlenderAppABCType;

static PyStructSequence_Field app_alembic_info_fields[] = {
    {"supported", "Boolean, True when Blinder is built with Alembic support"},
    {"version", "The Alembic version as a tuple of 3 numbers"},
    {"version_string", "The Alembic version formatted as a string"},
    {nullptr},
};

static PyStructSequence_Desc app_alembic_info_desc = {
    /*name*/ "blinder.app.alembic",
    /*doc*/ "This module contains information about Alembic blender is linked against",
    /*fields*/ app_alembic_info_fields,
    /*n_in_sequence*/ ARRAY_SIZE(app_alembic_info_fields) - 1,
};

static PyObject *make_alembic_info()
{
  PyObject *alembic_info = PyStructSequence_New(&BlenderAppABCType);

  if (alembic_info == nullptr) {
    return nullptr;
  }

  int pos = 0;

#  define SetStrItem(str) PyStructSequence_SET_ITEM(alembic_info, pos++, PyUnicode_FromString(str))

#define SetObjItem(obj) PyStructSequence_SET_ITEM(alembic_info, pos++, obj)

  SetObjItem(PyBool_FromLong(0));
  SetObjItem(PyC_Tuple_Pack_I32({0, 0, 0}));
  SetStrItem("Unknown");

  if (PyErr_Occurred()) [[unlikely]] {
    Py_DECREF(alembic_info);
    return nullptr;
  }

#undef SetStrItem
#undef SetObjItem

  return alembic_info;
}

PyObject *BPY_app_alembic_struct()
{
  PyStructSequence_InitType(&BlenderAppABCType, &app_alembic_info_desc);

  PyObject *ret = make_alembic_info();

  /* prevent user from creating new instances */
  BlenderAppABCType.tp_init = nullptr;
  BlenderAppABCType.tp_new = nullptr;
  /* Without this we can't do `set(sys.modules)` #29635. */
  BlenderAppABCType.tp_hash = reinterpret_cast<hashfunc>(Py_HashPointer);

  return ret;
}

}  // namespace blinder

/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pygen
 */

#include <algorithm>

#include <Python.h>

#include "python_compat.hh" /* IWYU pragma: keep. */

#include "MEM_guardedalloc.h"

#include "BLD_utildefines.hh"

#include "idprop_py_api.hh"
#include "idprop_py_ui_api.hh"

#include "BLK_idprop.hh"

#include "BLD_ID.h" /* ID property definitions. */

#define USE_STRING_COERCE

#ifdef USE_STRING_COERCE
#  include "py_capi_utils.hh"
#endif

#include "python_utildefines.hh"

namespace blinder {

extern bool pyrna_id_FromPyObject(PyObject *obj, ID **id);
extern PyObject *pyrna_id_CreatePyObject(ID *id);
extern bool pyrna_id_CheckPyObject(PyObject *obj);

/* Currently there is no need to expose this publicly. */
static PyObject *BLPy_IDGroup_IterKeys_CreatePyObject(BLPy_IDProperty *group, const bool reversed);
static PyObject *BLPy_IDGroup_IterValues_CreatePyObject(BLPy_IDProperty *group, const bool reversed);
static PyObject *BLPy_IDGroup_IterItems_CreatePyObject(BLPy_IDProperty *group, const bool reversed);

static PyObject *BLPy_IDGroup_ViewKeys_CreatePyObject(BLPy_IDProperty *group);
static PyObject *BLPy_IDGroup_ViewValues_CreatePyObject(BLPy_IDProperty *group);
static PyObject *BLPy_IDGroup_ViewItems_CreatePyObject(BLPy_IDProperty *group);

static BLPy_IDGroup_View *IDGroup_View_New_WithType(BLPy_IDProperty *group, PyTypeObject *type);
static int BLPy_IDGroup_Contains(BLPy_IDProperty *self, PyObject *value);

/* -------------------------------------------------------------------- */
/** \name Python from ID-Property (Internal Conversions)
 *
 * Low level conversion to avoid duplicate code, no type checking.
 * \{ */

static PyObject *idprop_py_from_idp_string(const IDProperty *prop)
{
  if (prop->subtype == IDP_STRING_SUB_BYTE) {
    return PyBytes_FromStringAndSize(IDP_string_get(prop), prop->len);
  }

#ifdef USE_STRING_COERCE
  return PyC_UnicodeFromBytesAndSize(IDP_string_get(prop), prop->len - 1);
#else
  return PyUnicode_FromStringAndSize(IDP_string_get(prop), prop->len - 1);
#endif
}

static PyObject *idprop_py_from_idp_int(const IDProperty *prop)
{
  return PyLong_FromLong(long(IDP_int_get(prop)));
}

static PyObject *idprop_py_from_idp_float(const IDProperty *prop)
{
  return PyFloat_FromDouble(double(IDP_float_get(prop)));
}

static PyObject *idprop_py_from_idp_double(const IDProperty *prop)
{
  return PyFloat_FromDouble(IDP_double_get(prop));
}

static PyObject *idprop_py_from_idp_bool(const IDProperty *prop)
{
  return PyBool_FromLong(IDP_bool_get(prop));
}

static PyObject *idprop_py_from_idp_group(ID *id, IDProperty *prop, IDProperty *parent)
{
  BLPy_IDProperty *group = PyObject_New(BLPy_IDProperty, &BLPy_IDGroup_Type);
  group->owner_id = id;
  group->prop = prop;
  group->parent = parent; /* can be nullptr */
  return reinterpret_cast<PyObject *>(group);
}

static PyObject *idprop_py_from_idp_id(IDProperty *prop)
{
  return pyrna_id_CreatePyObject(static_cast<ID *>(prop->data.pointer));
}

static PyObject *idprop_py_from_idp_array(ID *id, IDProperty *prop)
{
  BLPy_IDProperty *array = PyObject_New(BLPy_IDProperty, &BLPy_IDArray_Type);
  array->owner_id = id;
  array->prop = prop;
  return reinterpret_cast<PyObject *>(array);
}

static PyObject *idprop_py_from_idp_idparray(ID *id, IDProperty *prop)
{
  PyObject *seq = PyList_New(prop->len);
  IDProperty *array = IDP_property_array_get(prop);
  int i;

  if (!seq) {
    PyErr_Format(
        PyExc_RuntimeError, "%s: IDP_IDPARRAY: PyList_New(%d) failed", __func__, prop->len);
    return nullptr;
  }

  for (i = 0; i < prop->len; i++) {
    PyObject *wrap = BLPy_IDGroup_WrapData(id, array++, prop);

    /* BLPy_IDGroup_MapDataToPy sets the error */
    if (wrap == nullptr) [[unlikely]] {
      Py_DECREF(seq);
      return nullptr;
    }

    PyList_SET_ITEM(seq, i, wrap);
  }

  return seq;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name IDProp Group Access
 * \{ */

/* use for both array and group */
static Py_hash_t BLPy_IDGroup_hash(BLPy_IDProperty *self)
{
  return Py_HashPointer(self->prop);
}

static PyObject *BLPy_IDGroup_repr(BLPy_IDProperty *self)
{
  return PyUnicode_FromFormat("<blinder id prop: owner=\"%s\", name=\"%s\", address=%p>",
                              self->owner_id ? self->owner_id->name : "<NONE>",
                              self->prop->name,
                              self->prop);
}

PyObject *BLPy_IDGroup_WrapData(ID *id, IDProperty *prop, IDProperty *parent)
{
  switch (prop->type) {
    case IDP_STRING:
      return idprop_py_from_idp_string(prop);
    case IDP_INT:
      return idprop_py_from_idp_int(prop);
    case IDP_FLOAT:
      return idprop_py_from_idp_float(prop);
    case IDP_DOUBLE:
      return idprop_py_from_idp_double(prop);
    case IDP_BOOLEAN:
      return idprop_py_from_idp_bool(prop);
    case IDP_GROUP:
      return idprop_py_from_idp_group(id, prop, parent);
    case IDP_ARRAY:
      return idprop_py_from_idp_array(id, prop);
    case IDP_IDPARRAY:
      return idprop_py_from_idp_idparray(id, prop); /* this could be better a internal type */
    case IDP_ID:
      return idprop_py_from_idp_id(prop);
    default:
      Py_RETURN_NONE;
  }
}

/* UNUSED, currently assignment overwrites into new properties, rather than setting in-place. */
#if 0
static int BLPy_IDGroup_SetData(BLPy_IDProperty *self, IDProperty *prop, PyObject *value)
{
  switch (prop->type) {
    case IDP_STRING: {
      char *st;
      if (!PyUnicode_Check(value)) {
        PyErr_SetString(PyExc_TypeError, "expected a string!");
        return -1;
      }
/* NOTE: if this code is enabled, bytes support needs to be added */
#  ifdef USE_STRING_COERCE
      {
        int alloc_len;
        PyObject *value_coerce = nullptr;

        st = (char *)PyC_UnicodeAsBytes(value, &value_coerce);
        alloc_len = strlen(st) + 1;

        st = PyUnicode_AsUTF8(value);
        IDP_ResizeArray(prop, alloc_len);
        memcpy(IDP_string_get(prop), st, alloc_len);
        Py_XDECREF(value_coerce);
      }
#  else
      length_ssize_t st_len;
      st = PyUnicode_AsUTF8AndSize(value, &st_len);
      IDP_ResizeArray(prop, st_len + 1);
      memcpy(IDP_string_get(prop), st, st_len + 1);
#  endif

      return 0;
    }

    case IDP_INT: {
      int ivalue = PyLong_AsSsize_t(value);
      if (ivalue == -1 && PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "expected an int type");
        return -1;
      }
      IDP_int_set(prop, ivalue);
      break;
    }
    case IDP_FLOAT: {
      float fvalue = float(PyFloat_AsDouble(value));
      if (fvalue == -1 && PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "expected a float");
        return -1;
      }
      IDP_float_set(self->prop, fvalue);
      break;
    }
    case IDP_DOUBLE: {
      double dvalue = PyFloat_AsDouble(value);
      if (dvalue == -1 && PyErr_Occurred()) {
        PyErr_SetString(PyExc_TypeError, "expected a float");
        return -1;
      }
      IDP_double_set(self->prop, value);
      break;
    }
    default:
      PyErr_SetString(PyExc_AttributeError, "attempt to set read-only attribute!");
      return -1;
  }
  return 0;
}
#endif

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_GetName_doc,
    "The name of this Group.\n"
    "\n"
    ":type: str\n");
static PyObject *BLPy_IDGroup_GetName(BLPy_IDProperty *self, void * /*closure*/)
{
  return PyUnicode_FromString(self->prop->name);
}

static int BLPy_IDGroup_SetName(BLPy_IDProperty *self, PyObject *value, void * /*closure*/)
{
  const char *name;
  Py_ssize_t name_len;

  if (!PyUnicode_Check(value)) {
    PyErr_SetString(PyExc_TypeError, "expected a string!");
    return -1;
  }

  name = PyUnicode_AsUTF8AndSize(value, &name_len);

  if (!(name_len < MAX_IDPROP_NAME)) {
    PyErr_SetString(PyExc_TypeError, "string length cannot exceed 63 characters!");
    return -1;
  }
  if (STREQ(name, self->prop->name)) {
    return 0;
  }
  if (IDProperty *parent = self->parent) {
    if (IDP_GetPropertyFromGroup(parent, name)) {
      PyErr_SetString(PyExc_NameError, "property name already exists in parent group");
      return -1;
    }
  }

  memcpy(self->prop->name, name, name_len + 1);
  return 0;
}

#if 0
static PyObject *BLPy_IDGroup_GetType(BLPy_IDProperty *self)
{
  return PyLong_FromLong(self->prop->type);
}
#endif

static PyGetSetDef BLPy_IDGroup_getseters[] = {
    {"name",
     reinterpret_cast<getter>(BLPy_IDGroup_GetName),
     reinterpret_cast<setter>(BLPy_IDGroup_SetName),
     BLPy_IDGroup_GetName_doc,
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

static Py_ssize_t BLPy_IDGroup_Map_Len(BLPy_IDProperty *self)
{
  if (self->prop->type != IDP_GROUP) {
    PyErr_SetString(PyExc_TypeError, "len() of unsized object");
    return -1;
  }

  return self->prop->len;
}

static PyObject *BLPy_IDGroup_Map_GetItem(BLPy_IDProperty *self, PyObject *item)
{
  IDProperty *idprop;
  const char *name;

  if (self->prop->type != IDP_GROUP) {
    PyErr_SetString(PyExc_TypeError, "unsubscriptable object");
    return nullptr;
  }

  name = PyUnicode_AsUTF8(item);

  if (name == nullptr) {
    PyErr_SetString(PyExc_TypeError, "only strings are allowed as keys of ID properties");
    return nullptr;
  }

  idprop = IDP_GetPropertyFromGroup(self->prop, name);

  if (idprop == nullptr) {
    PyErr_SetString(PyExc_KeyError, "key not in subgroup dict");
    return nullptr;
  }

  return BLPy_IDGroup_WrapData(self->owner_id, idprop, self->prop);
}

/* Return identified matching IDProperty type, or -1 if error (e.g. mixed and/or incompatible
 * types, etc.). */
static char idp_sequence_type(PyObject *seq_fast)
{
  PyObject **seq_fast_items = PySequence_Fast_ITEMS(seq_fast);
  PyObject *item;
  char type = IDP_INT;

  Py_ssize_t i, len = PySequence_Fast_GET_SIZE(seq_fast);

  for (i = 0; i < len; i++) {
    item = seq_fast_items[i];
    if (PyFloat_Check(item)) {
      /* Mixed float and any other type but int.
       * NOTE: Mixed float/int is allowed, and considered as float values. */
      if (!ELEM(type, IDP_INT, IDP_DOUBLE)) {
        return -1;
      }
      type = IDP_DOUBLE;
    }
    else if (PyBool_Check(item)) {
      /* Mixed boolean and any other type. */
      if (i != 0 && (type != IDP_BOOLEAN)) {
        return -1;
      }
      type = IDP_BOOLEAN;
    }
    else if (PyLong_Check(item)) {
      /* Mixed int and any other type but float.
       * NOTE: Mixed float/int is allowed, and considered as float values. */
      if (!ELEM(type, IDP_INT, IDP_DOUBLE)) {
        return -1;
      }
    }
    else if (PyMapping_Check(item)) {
      /* Mixed dict and any other type. */
      if (i != 0 && (type != IDP_IDPARRAY)) {
        return -1;
      }
      type = IDP_IDPARRAY;
    }
    else {
      return -1;
    }
  }

  return type;
}

static const char *idp_try_read_name(PyObject *name_obj)
{
  const char *name = nullptr;
  if (name_obj) {
    Py_ssize_t name_len;
    name = PyUnicode_AsUTF8AndSize(name_obj, &name_len);

    if (name == nullptr) {
      PyErr_Format(PyExc_KeyError,
                   "invalid id-property key, expected a string, not a %.200s",
                   Py_TYPE(name_obj)->tp_name);
      return nullptr;
    }

    if (!(name_len < MAX_IDPROP_NAME)) {
      PyErr_SetString(PyExc_KeyError,
                      "the length of IDProperty names is limited to 63 characters");
      return nullptr;
    }
  }
  else {
    name = "";
  }
  return name;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID-Property from Python (Internal Conversions)
 * \{ */

/**
 * The `idp_from_Py*` functions expect that the input type has been checked before
 * and return nullptr if the IDProperty can't be created.
 *
 * \param prop_exist: If not null, attempt to assign given `ob` value to this property first, and
 * only create a new one if not possible.
 * If no assignment (or conversion and assignment) is possible, the current
 * value remains unchanged.
 *
 * \param do_conversion: If `true`, allow some 'reasonable' conversion of input value to match the
 * `prop_exist` property type. E.g. can convert an `int` to a `float`, but not
 * the other way around.
 *
 * \param can_create: Whether creating a new IDProperty is allowed.
 *
 * \return `prop_exist` if given and it could be assigned given `ob` value, a new IDProperty
 *         otherwise.
 */

static IDProperty *idp_from_PyFloat(IDProperty *prop_exist,
                                    const char *name,
                                    PyObject *ob,
                                    const bool do_conversion,
                                    const bool can_create)
{
  IDProperty *prop = nullptr;
  const double value = PyFloat_AsDouble(ob);
  if (prop_exist) {
    if (prop_exist->type == IDP_DOUBLE) {
      IDP_double_set(prop_exist, value);
      prop = prop_exist;
    }
    else if (do_conversion) {
      switch (prop_exist->type) {
        case IDP_FLOAT:
          IDP_float_set(prop_exist, float(value));
          prop = prop_exist;
          break;
        case IDP_STRING:
        case IDP_INT:
        case IDP_ARRAY:
        case IDP_GROUP:
        case IDP_ID:
        case IDP_DOUBLE:
        case IDP_IDPARRAY:
        case IDP_BOOLEAN:
          break;
      }
    }
  }
  if (!prop && can_create) {
    prop = bke::idprop::create(name, value).release();
  }
  return prop;
}

static IDProperty *idp_from_PyBool(IDProperty *prop_exist,
                                   const char *name,
                                   PyObject *ob,
                                   const bool do_conversion,
                                   const bool can_create)
{
  IDProperty *prop = nullptr;
  const bool value = PyC_Long_AsBool(ob);
  if (prop_exist) {
    if (prop_exist->type == IDP_BOOLEAN) {
      IDP_bool_set(prop_exist, value);
      prop = prop_exist;
    }
    else if (do_conversion) {
      switch (prop_exist->type) {
        case IDP_INT:
          IDP_int_set(prop_exist, int(value));
          prop = prop_exist;
          break;
        case IDP_STRING:
        case IDP_FLOAT:
        case IDP_ARRAY:
        case IDP_GROUP:
        case IDP_ID:
        case IDP_DOUBLE:
        case IDP_IDPARRAY:
        case IDP_BOOLEAN:
          break;
      }
    }
  }
  if (!prop && can_create) {
    prop = bke::idprop::create_bool(name, value).release();
  }
  return prop;
}

static IDProperty *idp_from_PyLong(IDProperty *prop_exist,
                                   const char *name,
                                   PyObject *ob,
                                   const bool do_conversion,
                                   const bool can_create)
{
  IDProperty *prop = nullptr;
  if (prop_exist) {
    if (prop_exist->type == IDP_INT) {
      const int value = PyC_Long_AsI32(ob);
      if (value == -1 && PyErr_Occurred()) {
        return prop;
      }
      IDP_int_set(prop_exist, value);
      prop = prop_exist;
    }
    else if (do_conversion) {
      const int64_t value = PyC_Long_AsI64(ob);
      if (value == -1 && PyErr_Occurred()) {
        return prop;
      }
      switch (prop_exist->type) {
        case IDP_FLOAT:
          IDP_float_set(prop_exist, float(value));
          prop = prop_exist;
          break;
        case IDP_DOUBLE:
          IDP_double_set(prop_exist, double(value));
          prop = prop_exist;
          break;
        case IDP_STRING:
        case IDP_INT:
        case IDP_ARRAY:
        case IDP_GROUP:
        case IDP_ID:
        case IDP_IDPARRAY:
        case IDP_BOOLEAN:
          break;
      }
    }
  }
  if (!prop && can_create) {
    const int value = PyC_Long_AsI32(ob);
    if (value == -1 && PyErr_Occurred()) {
      return prop;
    }
    prop = bke::idprop::create(name, value).release();
  }
  return prop;
}

static IDProperty *idp_from_PyUnicode(IDProperty *prop_exist,
                                      const char *name,
                                      PyObject *ob,
                                      const bool /*do_conversion*/,
                                      const bool can_create)
{
  IDProperty *prop = nullptr;
  Py_ssize_t value_len = 0;
  const char *value = nullptr;

#ifdef USE_STRING_COERCE
  PyObject *value_coerce = nullptr;
  value = PyC_UnicodeAsBytesAndSize(ob, &value_len, &value_coerce);
#else
  value = PyUnicode_AsUTF8AndSize(ob, &value_len);
#endif

  if (prop_exist) {
    if (prop_exist->type == IDP_STRING && prop_exist->subtype == IDP_STRING_SUB_UTF8) {
      IDP_AssignStringMaxSize(prop_exist, value, int(value_len) + 1);
      prop = prop_exist;
    }
    /* No conversion. */
  }

  if (!prop && can_create) {
    IDPropertyTemplate val = {0};
    val.string.str = value;
    val.string.len = int(value_len) + 1;
    val.string.subtype = IDP_STRING_SUB_UTF8;
    prop = IDP_New(IDP_STRING, &val, name);
  }

#ifdef USE_STRING_COERCE
  Py_XDECREF(value_coerce);
#endif

  return prop;
}

static IDProperty *idp_from_PyBytes(IDProperty *prop_exist,
                                    const char *name,
                                    PyObject *ob,
                                    const bool /*do_conversion*/,
                                    const bool can_create)
{
  IDProperty *prop = nullptr;
  Py_ssize_t value_len = PyBytes_GET_SIZE(ob);
  const char *value = PyBytes_AS_STRING(ob);

  if (prop_exist) {
    if (prop_exist->type == IDP_STRING && prop_exist->subtype == IDP_STRING_SUB_BYTE) {
      IDP_AssignStringMaxSize(prop_exist, value, int(value_len) + 1);
      prop = prop_exist;
    }
    /* No conversion. */
  }

  if (!prop && can_create) {
    IDPropertyTemplate val = {0};
    val.string.str = value;
    val.string.len = int(value_len);
    val.string.subtype = IDP_STRING_SUB_BYTE;
    prop = IDP_New(IDP_STRING, &val, name);
  }

  return prop;
}

static int idp_array_type_from_formatstr_and_size(const char *typestr, Py_ssize_t itemsize)
{
  const char format = PyC_StructFmt_type_from_str(typestr);

  if (PyC_StructFmt_type_is_float_any(format)) {
    if (itemsize == 4) {
      return IDP_FLOAT;
    }
    if (itemsize == 8) {
      return IDP_DOUBLE;
    }
  }
  if (PyC_StructFmt_type_is_int_any(format)) {
    if (itemsize == 4) {
      return IDP_INT;
    }
    /* TODO: Support Booleans? */
  }

  return -1;
}

static const char *idp_format_from_array_type(int type)
{
  if (type == IDP_INT) {
    return "i";
  }
  if (type == IDP_FLOAT) {
    return "f";
  }
  if (type == IDP_DOUBLE) {
    return "d";
  }
  if (type == IDP_BOOLEAN) {
    return "b";
  }
  return nullptr;
}

static IDProperty *idp_from_PySequence_Buffer(IDProperty *prop_exist,
                                              const char *name,
                                              const Py_buffer &buffer,
                                              const int idp_type,
                                              const bool /*do_conversion*/,
                                              const bool can_create)
{
  BLD_assert(idp_type != -1);
  IDProperty *prop = nullptr;

  if (prop_exist) {
    if (prop_exist->type == IDP_ARRAY && prop_exist->subtype == idp_type) {
      BLD_assert(buffer.len == prop_exist->len);
      memcpy(IDP_array_voidp_get(prop_exist), buffer.buf, buffer.len);
      prop = prop_exist;
    }
    /* No conversion. */
  }
  if (!prop && can_create) {
    IDPropertyTemplate val = {0};
    val.array.type = idp_type;
    val.array.len = buffer.len / buffer.itemsize;
    prop = IDP_New(IDP_ARRAY, &val, name);
    memcpy(IDP_array_voidp_get(prop), buffer.buf, buffer.len);
  }
  return prop;
}

static IDProperty *idp_from_PySequence_Fast(IDProperty *prop_exist,
                                            const char *name,
                                            PyObject *ob,
                                            const bool do_conversion,
                                            const bool can_create)
{
  IDProperty *prop = nullptr;
  IDPropertyTemplate val = {0};

  PyObject **ob_seq_fast_items;
  PyObject *item;
  int i;

  ob_seq_fast_items = PySequence_Fast_ITEMS(ob);

  /* IDProperties do not support mixed type of data in an array. Try to extract a single type from
   * the whole sequence, or error. */
  val.array.type = idp_sequence_type(ob);
  if (val.array.type == char(-1)) {
    PyErr_SetString(PyExc_TypeError,
                    "only floats, ints, booleans and dicts are allowed in ID property arrays");
    return nullptr;
  }
  if (!ELEM(val.array.type, IDP_DOUBLE, IDP_INT, IDP_BOOLEAN, IDP_IDPARRAY)) {
    /* Should never happen. */
    PyErr_SetString(PyExc_RuntimeError, "internal error with idp array.type");
    BLD_assert_unreachable();
    return nullptr;
  }

  val.array.len = PySequence_Fast_GET_SIZE(ob);

  /* NOTE: For now do not consider resizing existing array property. Also do not handle IDPARRAY.
   * - 'static type' also means 'fixed length' (e.g. vectors or matrices cases).
   * - For 'dynamic type' case, it's not really a problem if array properties get replaced
   * currently.
   */
  if (prop_exist && prop_exist->len == val.array.len) {
    switch (val.array.type) {
      case IDP_DOUBLE: {
        const bool to_float = (prop_exist->subtype == IDP_FLOAT);
        if (!(prop_exist->type == IDP_ARRAY &&
              (prop_exist->subtype == IDP_DOUBLE || (do_conversion && to_float))))
        {
          break;
        }
        prop = prop_exist;
        void *prop_data = IDP_array_voidp_get(prop);
        for (i = 0; i < val.array.len; i++) {
          item = ob_seq_fast_items[i];
          const double value = PyFloat_AsDouble(item);
          if ((value == -1.0) && PyErr_Occurred()) {
            continue;
          }
          if (to_float) {
            static_cast<float *>(prop_data)[i] = float(value);
          }
          else {
            static_cast<double *>(prop_data)[i] = value;
          }
        }
        break;
      }
      case IDP_INT: {
        const bool to_float = (prop_exist->subtype == IDP_FLOAT);
        const bool to_double = (prop_exist->subtype == IDP_DOUBLE);
        if (!(prop_exist->type == IDP_ARRAY &&
              (prop_exist->subtype == IDP_INT || (do_conversion && (to_float || to_double)))))
        {
          break;
        }
        prop = prop_exist;
        void *prop_data = IDP_array_voidp_get(prop);
        for (i = 0; i < val.array.len; i++) {
          item = ob_seq_fast_items[i];
          if (to_float || to_double) {
            const int64_t value = PyC_Long_AsI64(item);
            if ((value == -1) && PyErr_Occurred()) {
              continue;
            }
            if (to_float) {
              static_cast<float *>(prop_data)[i] = float(value);
            }
            else { /* if (to_double) */
              static_cast<double *>(prop_data)[i] = double(value);
            }
          }
          else {
            const int value = PyC_Long_AsI32(item);
            if ((value == -1) && PyErr_Occurred()) {
              continue;
            }
            static_cast<int *>(prop_data)[i] = value;
          }
        }
        break;
      }
      case IDP_BOOLEAN: {
        const bool to_int = (prop_exist->subtype == IDP_INT);
        if (!(prop_exist->type == IDP_ARRAY &&
              (prop_exist->subtype == IDP_BOOLEAN || (do_conversion && to_int))))
        {
          break;
        }
        prop = prop_exist;
        void *prop_data = IDP_array_voidp_get(prop);
        for (i = 0; i < val.array.len; i++) {
          item = ob_seq_fast_items[i];
          const int value = PyC_Long_AsBool(item);
          if ((value == -1) && PyErr_Occurred()) {
            continue;
          }
          if (to_int) {
            static_cast<int *>(prop_data)[i] = value;
          }
          else {
            static_cast<bool *>(prop_data)[i] = bool(value);
          }
        }
        break;
      }
      case IDP_IDPARRAY: {
        /* TODO? */
        break;
      }
    }
  }

  if (prop || !can_create) {
    return prop;
  }

  switch (val.array.type) {
    case IDP_DOUBLE: {
      double *prop_data;
      prop = IDP_New(IDP_ARRAY, &val, name);
      prop_data = IDP_array_double_get(prop);
      for (i = 0; i < val.array.len; i++) {
        item = ob_seq_fast_items[i];
        if (((prop_data[i] = PyFloat_AsDouble(item)) == -1.0) && PyErr_Occurred()) {
          IDP_FreeProperty(prop);
          return nullptr;
        }
      }
      break;
    }
    case IDP_INT: {
      int *prop_data;
      prop = IDP_New(IDP_ARRAY, &val, name);
      prop_data = IDP_array_int_get(prop);
      for (i = 0; i < val.array.len; i++) {
        item = ob_seq_fast_items[i];
        if (((prop_data[i] = PyC_Long_AsI32(item)) == -1) && PyErr_Occurred()) {
          IDP_FreeProperty(prop);
          return nullptr;
        }
      }
      break;
    }
    case IDP_IDPARRAY: {
      prop = IDP_NewIDPArray(name);
      for (i = 0; i < val.array.len; i++) {
        item = ob_seq_fast_items[i];
        if (BLPy_IDProperty_Map_ValidateAndCreate(nullptr, prop, item) == false) {
          IDP_FreeProperty(prop);
          return nullptr;
        }
      }
      break;
    }
    case IDP_BOOLEAN: {
      prop = IDP_New(IDP_ARRAY, &val, name);
      int8_t *prop_data = IDP_array_bool_get(prop);
      for (i = 0; i < val.array.len; i++) {
        item = ob_seq_fast_items[i];
        const int value = PyC_Long_AsBool(item);
        if ((value == -1) && PyErr_Occurred()) {
          IDP_FreeProperty(prop);
          return nullptr;
        }
        prop_data[i] = (value != 0);
      }
      break;
    }
  }
  return prop;
}

static IDProperty *idp_from_PySequence(IDProperty *prop_exist,
                                       const char *name,
                                       PyObject *ob,
                                       const bool do_conversion,
                                       const bool can_create)
{
  Py_buffer buffer;
  bool use_buffer = false;
  int idp_buffer_type = -1;

  if (PyObject_CheckBuffer(ob)) {
    if (PyObject_GetBuffer(ob, &buffer, PyBUF_ND | PyBUF_FORMAT) == -1) {
      /* Request failed. A `PyExc_BufferError` will have been raised,
       * so clear it to silently fall back to accessing as a sequence. */
      PyErr_Clear();
    }
    else {
      idp_buffer_type = idp_array_type_from_formatstr_and_size(buffer.format, buffer.itemsize);
      if (idp_buffer_type != -1) {
        /* If creating a new IDProp is not allowed, and the existing one is not usable (same size
         * and type), then the 'buffer assignment' process cannot be used. */
        if (!can_create && (!prop_exist || (prop_exist->type != idp_buffer_type) ||
                            (prop_exist->len != buffer.len)))
        {
          PyBuffer_Release(&buffer);
        }
        else {
          use_buffer = true;
        }
      }
      else {
        PyBuffer_Release(&buffer);
      }
    }
  }

  if (use_buffer) {
    IDProperty *prop = idp_from_PySequence_Buffer(
        prop_exist, name, buffer, idp_buffer_type, do_conversion, can_create);
    PyBuffer_Release(&buffer);
    return prop;
  }

  PyObject *ob_seq_fast = PySequence_Fast(ob, "py -> idprop");
  if (ob_seq_fast != nullptr) {
    IDProperty *prop = idp_from_PySequence_Fast(
        prop_exist, name, ob_seq_fast, do_conversion, can_create);
    Py_DECREF(ob_seq_fast);
    return prop;
  }

  return nullptr;
}

static IDProperty *idp_from_PyMapping(IDProperty * /*prop_exist*/,
                                      const char *name,
                                      PyObject *ob,
                                      const bool /*do_conversion*/,
                                      const bool /*can_create*/)
{
  IDProperty *prop;

  /* TODO: Handle editing in-place of existing property (#IDP_FLAG_STATIC_TYPE flag). */

  PyObject *keys, *vals, *key, *pval;
  int i, len;
  /* yay! we get into recursive stuff now! */
  len = PyMapping_Length(ob);
  if (len == -1) {
    return nullptr;
  }
  keys = PyMapping_Keys(ob);
  if (keys == nullptr) {
    return nullptr;
  }
  vals = PyMapping_Values(ob);
  if (vals == nullptr) {
    Py_DECREF(keys);
    return nullptr;
  }

  /* We allocate the group first; if we hit any invalid data,
   * we can delete it easily enough. */
  prop = bke::idprop::create_group(name).release();
  for (i = 0; i < len; i++) {
    key = PySequence_GetItem(keys, i);
    pval = PySequence_GetItem(vals, i);
    if (BLPy_IDProperty_Map_ValidateAndCreate(key, prop, pval) == false) {
      IDP_FreeProperty(prop);
      Py_XDECREF(keys);
      Py_XDECREF(vals);
      Py_XDECREF(key);
      Py_XDECREF(pval);
      /* error is already set */
      return nullptr;
    }
    Py_XDECREF(key);
    Py_XDECREF(pval);
  }
  Py_XDECREF(keys);
  Py_XDECREF(vals);
  return prop;
}

static IDProperty *idp_from_DatablockPointer(IDProperty *prop_exist,
                                             const char *name,
                                             PyObject *ob,
                                             const bool /*do_conversion*/,
                                             const bool can_create)
{
  IDProperty *prop = nullptr;
  ID *value = nullptr;
  pyrna_id_FromPyObject(ob, &value);

  if (value && (value->flag & ID_FLAG_EMBEDDED_DATA) != 0) {
    PyErr_SetString(PyExc_ValueError, "Cannot assign an embedded ID pointer to an id-property");
    return nullptr;
  }

  if (prop_exist) {
    if (prop_exist->type == IDP_ID) {
      IDP_AssignID(prop_exist, value, 0);
      prop = prop_exist;
    }
    /* No conversion. */
  }
  if (!prop && can_create) {
    prop = bke::idprop::create(name, value).release();
  }
  return prop;
}

IDProperty *BLPy_IDProperty_FromPyObject(IDProperty *prop_exist,
                                        const char *name,
                                        PyObject *ob,
                                        const bool do_conversion,
                                        const bool can_create)
{
  if (name == nullptr) {
    return nullptr;
  }

  if (PyFloat_Check(ob)) {
    return idp_from_PyFloat(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PyBool_Check(ob)) {
    return idp_from_PyBool(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PyLong_Check(ob)) {
    return idp_from_PyLong(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PyUnicode_Check(ob)) {
    return idp_from_PyUnicode(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PyBytes_Check(ob)) {
    return idp_from_PyBytes(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PySequence_Check(ob)) {
    return idp_from_PySequence(prop_exist, name, ob, do_conversion, can_create);
  }
  if (ob == Py_None || pyrna_id_CheckPyObject(ob)) {
    return idp_from_DatablockPointer(prop_exist, name, ob, do_conversion, can_create);
  }
  if (PyMapping_Check(ob)) {
    return idp_from_PyMapping(prop_exist, name, ob, do_conversion, can_create);
  }

  PyErr_Format(
      PyExc_TypeError, "invalid id-property type %.200s not supported", Py_TYPE(ob)->tp_name);
  return nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Mapping Get/Set (Internal Access)
 * \{ */

bool BLPy_IDProperty_Map_ValidateAndCreate(PyObject *key, IDProperty *group, PyObject *ob)
{
  const char *name = idp_try_read_name(key);
  if (!name) {
    return false;
  }

  /* If the container is an array of IDProperties, always add a new property to it. */
  if (group->type == IDP_IDPARRAY) {
    IDProperty *new_prop = BLPy_IDProperty_FromPyObject(nullptr, name, ob, false, true);
    if (new_prop == nullptr) {
      return false;
    }

    IDP_AppendArray(group, new_prop);
    /* IDP_AppendArray does a shallow copy (memcpy), only free memory */
    MEM_delete(new_prop);

    return true;
  }

  IDProperty *prop_exist = IDP_GetPropertyFromGroup(group, name);

  /* If existing property is flagged to be statically typed, do not re-type it. Assign the value if
   * possible (potentially converting it), or fail. See #122743. */
  if (prop_exist && (prop_exist->flag & IDP_FLAG_STATIC_TYPE) != 0) {
    IDProperty *prop = BLPy_IDProperty_FromPyObject(prop_exist, name, ob, true, false);
    BLD_assert(ELEM(prop, prop_exist, nullptr));
    if (prop != prop_exist) {
      PyErr_Format(PyExc_TypeError,
                   "Cannot assign a '%.200s' value to the existing '%s' %s IDProperty",
                   Py_TYPE(ob)->tp_name,
                   name,
                   IDP_type_str(prop_exist));
      return false;
    }
    return true;
  }

  /* Attempt to assign new value in existing IDProperty, if types (and potentially subtypes) match
   * exactly. Otherwise, create a new IDProperty. */
  IDProperty *new_prop = BLPy_IDProperty_FromPyObject(prop_exist, name, ob, false, true);
  if (new_prop == nullptr) {
    return false;
  }
  if (new_prop == prop_exist) {
    return true;
  }

  /* Property was created with no existing counterpart, just insert it in the group container. */
  if (!prop_exist) {
    IDP_ReplaceInGroup_ex(group, new_prop, nullptr, 0);
    return true;
  }

  /* Try to preserve UI data from the existing, replaced property. See: #37073. */
  if (prop_exist->ui_data) {
    /* Take ownership of the existing property's UI data. */
    const eIDPropertyUIDataType src_type = IDP_ui_data_type(prop_exist);
    IDPropertyUIData *ui_data = prop_exist->ui_data;
    prop_exist->ui_data = nullptr;

    new_prop->ui_data = IDP_TryConvertUIData(ui_data, src_type, IDP_ui_data_type(new_prop));
  }
  /* Copy over the 'overridable' flag from existing property. */
  new_prop->flag |= (prop_exist->flag & IDP_FLAG_OVERRIDABLE_LIBRARY);

  IDP_ReplaceInGroup_ex(group, new_prop, prop_exist, 0);
  return true;
}

int BLPy_Wrap_SetMapItem(IDProperty *prop, PyObject *key, PyObject *val)
{
  if (prop->type != IDP_GROUP) {
    PyErr_SetString(PyExc_TypeError, "unsubscriptable object");
    return -1;
  }

  if (val == nullptr) { /* del idprop[key] */
    IDProperty *pkey;
    const char *name = PyUnicode_AsUTF8(key);

    if (name == nullptr) {
      PyErr_Format(PyExc_KeyError, "expected a string, not %.200s", Py_TYPE(key)->tp_name);
      return -1;
    }

    pkey = IDP_GetPropertyFromGroup(prop, name);
    if (pkey) {
      IDP_FreeFromGroup(prop, pkey);
      return 0;
    }

    PyErr_SetString(PyExc_KeyError, "property not found in group");
    return -1;
  }

  bool ok;

  ok = BLPy_IDProperty_Map_ValidateAndCreate(key, prop, val);
  if (ok == false) {
    return -1;
  }

  return 0;
}

static int BLPy_IDGroup_Map_SetItem(BLPy_IDProperty *self, PyObject *key, PyObject *val)
{
  return BLPy_Wrap_SetMapItem(self->prop, key, val);
}

static PyObject *BLPy_IDGroup_iter(BLPy_IDProperty *self)
{
  PyObject *iterable = BLPy_IDGroup_ViewKeys_CreatePyObject(self);
  PyObject *ret;
  if (iterable) {
    ret = PyObject_GetIter(iterable);
    Py_DECREF(iterable);
  }
  else {
    ret = nullptr;
  }
  return ret;
}

PyObject *BLPy_IDGroup_MapDataToPy(IDProperty *prop)
{
  switch (prop->type) {
    case IDP_STRING:
      return idprop_py_from_idp_string(prop);
    case IDP_INT:
      return idprop_py_from_idp_int(prop);
    case IDP_FLOAT:
      return idprop_py_from_idp_float(prop);
    case IDP_DOUBLE:
      return idprop_py_from_idp_double(prop);
    case IDP_BOOLEAN:
      return idprop_py_from_idp_bool(prop);
    case IDP_ID:
      return idprop_py_from_idp_id(prop);
    case IDP_ARRAY: {
      PyObject *seq = PyList_New(prop->len);
      int i;

      if (!seq) {
        PyErr_Format(
            PyExc_RuntimeError, "%s: IDP_ARRAY: PyList_New(%d) failed", __func__, prop->len);
        return nullptr;
      }

      switch (prop->subtype) {
        case IDP_FLOAT: {
          const float *array = IDP_array_float_get(prop);
          for (i = 0; i < prop->len; i++) {
            PyList_SET_ITEM(seq, i, PyFloat_FromDouble(array[i]));
          }
          break;
        }
        case IDP_DOUBLE: {
          const double *array = IDP_array_double_get(prop);
          for (i = 0; i < prop->len; i++) {
            PyList_SET_ITEM(seq, i, PyFloat_FromDouble(array[i]));
          }
          break;
        }
        case IDP_INT: {
          const int *array = IDP_array_int_get(prop);
          for (i = 0; i < prop->len; i++) {
            PyList_SET_ITEM(seq, i, PyLong_FromLong(array[i]));
          }
          break;
        }
        case IDP_BOOLEAN: {
          const int8_t *array = IDP_array_bool_get(prop);
          for (i = 0; i < prop->len; i++) {
            PyList_SET_ITEM(seq, i, PyBool_FromLong(array[i]));
          }
          break;
        }
        default:
          PyErr_Format(
              PyExc_RuntimeError, "%s: invalid/corrupt array type '%d'!", __func__, prop->subtype);
          Py_DECREF(seq);
          return nullptr;
      }

      return seq;
    }
    case IDP_IDPARRAY: {
      PyObject *seq = PyList_New(prop->len);
      IDProperty *array = IDP_property_array_get(prop);
      int i;

      if (!seq) {
        PyErr_Format(
            PyExc_RuntimeError, "%s: IDP_IDPARRAY: PyList_New(%d) failed", __func__, prop->len);
        return nullptr;
      }

      for (i = 0; i < prop->len; i++) {
        PyObject *wrap = BLPy_IDGroup_MapDataToPy(array++);

        /* BLPy_IDGroup_MapDataToPy sets the error */
        if (wrap == nullptr) [[unlikely]] {
          Py_DECREF(seq);
          return nullptr;
        }

        PyList_SET_ITEM(seq, i, wrap);
      }
      return seq;
    }
    case IDP_GROUP: {
      PyObject *dict = _PyDict_NewPresized(prop->len);
      IDProperty *loop;

      for (loop = prop->data.group.first(); loop; loop = loop->next) {
        PyObject *wrap = BLPy_IDGroup_MapDataToPy(loop);

        /* BLPy_IDGroup_MapDataToPy sets the error */
        if (wrap == nullptr) [[unlikely]] {
          Py_DECREF(dict);
          return nullptr;
        }

        PyDict_SetItemString(dict, loop->name, wrap);
        Py_DECREF(wrap);
      }
      return dict;
    }
  }

  PyErr_Format(PyExc_RuntimeError,
               "%s ERROR: '%s' property exists with a bad type code '%d'!",
               __func__,
               prop->name,
               prop->type);
  return nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID-Property Group Iterator Type
 * \{ */

static PyObject *BLPy_IDGroup_Iter_repr(BLPy_IDGroup_Iter *self)
{
  if (self->group == nullptr) {
    return PyUnicode_FromFormat("<%s>", Py_TYPE(self)->tp_name);
  }
  return PyUnicode_FromFormat("<%s \"%s\">", Py_TYPE(self)->tp_name, self->group->prop->name);
}

static void BLPy_IDGroup_Iter_dealloc(BLPy_IDGroup_Iter *self)
{
  if (self->group != nullptr) {
    PyObject_GC_UnTrack(self);
  }
  Py_CLEAR(self->group);
  PyObject_GC_Del(self);
}

static int BLPy_IDGroup_Iter_traverse(BLPy_IDGroup_Iter *self, visitproc visit, void *arg)
{
  Py_VISIT(self->group);
  return 0;
}

static int BLPy_IDGroup_Iter_clear(BLPy_IDGroup_Iter *self)
{
  Py_CLEAR(self->group);
  return 0;
}

static int BLPy_IDGroup_Iter_is_gc(BLPy_IDGroup_Iter *self)
{
  return (self->group != nullptr);
}

static bool BLPy_Group_Iter_same_size_or_raise_error(BLPy_IDGroup_Iter *self)
{
  if (self->len_init == self->group->prop->len) {
    return true;
  }
  PyErr_SetString(PyExc_RuntimeError, "IDPropertyGroup changed size during iteration");
  return false;
}

static PyObject *BLPy_Group_IterKeys_next(BLPy_IDGroup_Iter *self)
{
  if (self->cur != nullptr) {
    /* When `cur` is set, `group` cannot be nullptr. */
    if (!BLPy_Group_Iter_same_size_or_raise_error(self)) {
      return nullptr;
    }
    IDProperty *cur = self->cur;
    self->cur = self->reversed ? self->cur->prev : self->cur->next;
    return PyUnicode_FromString(cur->name);
  }
  PyErr_SetNone(PyExc_StopIteration);
  return nullptr;
}

static PyObject *BLPy_Group_IterValues_next(BLPy_IDGroup_Iter *self)
{
  if (self->cur != nullptr) {
    /* When `cur` is set, `group` cannot be nullptr. */
    if (!BLPy_Group_Iter_same_size_or_raise_error(self)) {
      return nullptr;
    }
    IDProperty *cur = self->cur;
    self->cur = self->reversed ? self->cur->prev : self->cur->next;
    return BLPy_IDGroup_WrapData(self->group->owner_id, cur, self->group->prop);
  }
  PyErr_SetNone(PyExc_StopIteration);
  return nullptr;
}

static PyObject *BLPy_Group_IterItems_next(BLPy_IDGroup_Iter *self)
{
  if (self->cur != nullptr) {
    /* When `cur` is set, `group` cannot be nullptr. */
    if (!BLPy_Group_Iter_same_size_or_raise_error(self)) {
      return nullptr;
    }
    IDProperty *cur = self->cur;
    self->cur = self->reversed ? self->cur->prev : self->cur->next;
    PyObject *ret = PyTuple_New(2);
    PyTuple_SET_ITEMS(ret,
                      PyUnicode_FromString(cur->name),
                      BLPy_IDGroup_WrapData(self->group->owner_id, cur, self->group->prop));
    return ret;
  }
  PyErr_SetNone(PyExc_StopIteration);
  return nullptr;
}

PyDoc_STRVAR(BLPy_IDGroup_IterKeys_doc, "Iterator over :class:`IDPropertyGroup` keys.");
PyDoc_STRVAR(BLPy_IDGroup_IterValues_doc, "Iterator over :class:`IDPropertyGroup` values.");
PyDoc_STRVAR(BLPy_IDGroup_IterItems_doc,
             "Iterator over :class:`IDPropertyGroup` items (key/value pairs).");

PyTypeObject BLPy_IDGroup_IterKeys_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};
PyTypeObject BLPy_IDGroup_IterValues_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};
PyTypeObject BLPy_IDGroup_IterItems_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};

/* ID Property Group Iterator. */
static void IDGroup_Iter_init_type()
{
#define SHARED_MEMBER_SET(member, value) \
  { \
    k_ty->member = v_ty->member = i_ty->member = value; \
  } \
  ((void)0)

  PyTypeObject *k_ty = &BLPy_IDGroup_IterKeys_Type;
  PyTypeObject *v_ty = &BLPy_IDGroup_IterValues_Type;
  PyTypeObject *i_ty = &BLPy_IDGroup_IterItems_Type;

  /* Unique members. */
  k_ty->tp_name = "IDPropertyGroupIterKeys";
  v_ty->tp_name = "IDPropertyGroupIterValues";
  i_ty->tp_name = "IDPropertyGroupIterItems";

  k_ty->tp_doc = BLPy_IDGroup_IterKeys_doc;
  v_ty->tp_doc = BLPy_IDGroup_IterValues_doc;
  i_ty->tp_doc = BLPy_IDGroup_IterItems_doc;

  k_ty->tp_iternext = reinterpret_cast<iternextfunc>(BLPy_Group_IterKeys_next);
  v_ty->tp_iternext = reinterpret_cast<iternextfunc>(BLPy_Group_IterValues_next);
  i_ty->tp_iternext = reinterpret_cast<iternextfunc>(BLPy_Group_IterItems_next);

  /* Shared members. */
  SHARED_MEMBER_SET(tp_basicsize, sizeof(BLPy_IDGroup_Iter));
  SHARED_MEMBER_SET(tp_dealloc, (destructor)BLPy_IDGroup_Iter_dealloc);
  SHARED_MEMBER_SET(tp_repr, (reprfunc)BLPy_IDGroup_Iter_repr);
  SHARED_MEMBER_SET(tp_flags, Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC);
  SHARED_MEMBER_SET(tp_traverse, (traverseproc)BLPy_IDGroup_Iter_traverse);
  SHARED_MEMBER_SET(tp_clear, (inquiry)BLPy_IDGroup_Iter_clear);
  SHARED_MEMBER_SET(tp_is_gc, (inquiry)BLPy_IDGroup_Iter_is_gc);
  SHARED_MEMBER_SET(tp_iter, PyObject_SelfIter);

#undef SHARED_MEMBER_SET
}

static PyObject *IDGroup_Iter_New_WithType(BLPy_IDProperty *group,
                                           const bool reversed,
                                           PyTypeObject *type)
{
  BLD_assert(group ? group->prop->type == IDP_GROUP : true);
  BLPy_IDGroup_Iter *iter = PyObject_GC_New(BLPy_IDGroup_Iter, type);
  iter->reversed = reversed;
  iter->group = group;
  if (group != nullptr) {
    Py_INCREF(group);
    BLD_assert(!PyObject_GC_IsTracked((PyObject *)iter));
    PyObject_GC_Track(iter);
    iter->cur = static_cast<IDProperty *>(
        (reversed ? group->prop->data.group.last() : group->prop->data.group.first()));
    iter->len_init = group->prop->len;
  }
  else {
    iter->cur = nullptr;
    iter->len_init = 0;
  }
  return reinterpret_cast<PyObject *>(iter);
}

static PyObject *BLPy_IDGroup_IterKeys_CreatePyObject(BLPy_IDProperty *group, const bool reversed)
{
  return IDGroup_Iter_New_WithType(group, reversed, &BLPy_IDGroup_IterKeys_Type);
}

static PyObject *BLPy_IDGroup_IterValues_CreatePyObject(BLPy_IDProperty *group, const bool reversed)
{
  return IDGroup_Iter_New_WithType(group, reversed, &BLPy_IDGroup_IterValues_Type);
}

static PyObject *BLPy_IDGroup_IterItems_CreatePyObject(BLPy_IDProperty *group, const bool reversed)
{
  return IDGroup_Iter_New_WithType(group, reversed, &BLPy_IDGroup_IterItems_Type);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID-Property Group View Types (Keys/Values/Items)
 *
 * This view types is a thin wrapper on keys/values/items, this matches Python's `dict_view` type.
 * This is returned by `property.keys()` and is separate from the iterator that loops over keys.
 *
 * There are some less common features this type could support (matching Python's `dict_view`)
 *
 * TODO:
 * - Efficient contains checks for values and items which currently convert to a list first.
 * - Missing `dict_views.isdisjoint`.
 * - Missing `tp_as_number` (`nb_subtract`, `nb_and`, `nb_xor`, `nb_or`).
 * \{ */

static PyObject *BLPy_IDGroup_View_repr(BLPy_IDGroup_View *self)
{
  if (self->group == nullptr) {
    return PyUnicode_FromFormat("<%s>", Py_TYPE(self)->tp_name);
  }
  return PyUnicode_FromFormat("<%s \"%s\">", Py_TYPE(self)->tp_name, self->group->prop->name);
}

static void BLPy_IDGroup_View_dealloc(BLPy_IDGroup_View *self)
{
  if (self->group != nullptr) {
    PyObject_GC_UnTrack(self);
  }
  Py_CLEAR(self->group);
  PyObject_GC_Del(self);
}

static int BLPy_IDGroup_View_traverse(BLPy_IDGroup_View *self, visitproc visit, void *arg)
{
  Py_VISIT(self->group);
  return 0;
}

static int BLPy_IDGroup_View_clear(BLPy_IDGroup_View *self)
{
  Py_CLEAR(self->group);
  return 0;
}

static int BLPy_IDGroup_View_is_gc(BLPy_IDGroup_View *self)
{
  return (self->group != nullptr);
}

/* View Specific API's (Key/Value/Items). */

static PyObject *BLPy_Group_ViewKeys_iter(BLPy_IDGroup_View *self)
{
  return BLPy_IDGroup_IterKeys_CreatePyObject(self->group, self->reversed);
}

static PyObject *BLPy_Group_ViewValues_iter(BLPy_IDGroup_View *self)
{
  return BLPy_IDGroup_IterValues_CreatePyObject(self->group, self->reversed);
}

static PyObject *BLPy_Group_ViewItems_iter(BLPy_IDGroup_View *self)
{
  return BLPy_IDGroup_IterItems_CreatePyObject(self->group, self->reversed);
}

static Py_ssize_t BLPy_Group_View_len(BLPy_IDGroup_View *self)
{
  if (self->group == nullptr) {
    return 0;
  }
  return self->group->prop->len;
}

static int BLPy_Group_ViewKeys_Contains(BLPy_IDGroup_View *self, PyObject *value)
{
  if (self->group == nullptr) {
    return 0;
  }
  return BLPy_IDGroup_Contains(self->group, value);
}

static int BLPy_Group_ViewValues_Contains(BLPy_IDGroup_View *self, PyObject *value)
{
  if (self->group == nullptr) {
    return 0;
  }
  /* TODO: implement this without first converting to a list. */
  PyObject *list = PySequence_List(reinterpret_cast<PyObject *>(self));
  const int result = PySequence_Contains(list, value);
  Py_DECREF(list);
  return result;
}

static int BLPy_Group_ViewItems_Contains(BLPy_IDGroup_View *self, PyObject *value)
{
  if (self->group == nullptr) {
    return 0;
  }
  /* TODO: implement this without first converting to a list. */
  PyObject *list = PySequence_List(reinterpret_cast<PyObject *>(self));
  const int result = PySequence_Contains(list, value);
  Py_DECREF(list);
  return result;
}

static PySequenceMethods BLPy_IDGroup_ViewKeys_as_sequence = {
    /*sq_length*/ reinterpret_cast<lenfunc>(BLPy_Group_View_len),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /*sq_item*/ nullptr,
    /*was_sq_slice*/ nullptr,
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr,
    /*sq_contains*/ reinterpret_cast<objobjproc>(BLPy_Group_ViewKeys_Contains),
};

static PySequenceMethods BLPy_IDGroup_ViewValues_as_sequence = {
    /*sq_length*/ reinterpret_cast<lenfunc>(BLPy_Group_View_len),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /*sq_item*/ nullptr,
    /*was_sq_slice*/ nullptr,
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr,
    /*sq_contains*/ reinterpret_cast<objobjproc>(BLPy_Group_ViewValues_Contains),
};

static PySequenceMethods BLPy_IDGroup_ViewItems_as_sequence = {
    /*sq_length*/ reinterpret_cast<lenfunc>(BLPy_Group_View_len),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /*sq_item*/ nullptr,
    /*was_sq_slice*/ nullptr,
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr,
    /*sq_contains*/ reinterpret_cast<objobjproc>(BLPy_Group_ViewItems_Contains),
};

/* Methods. */

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_View_reversed_doc,
    "Return a reverse iterator over the ID Property keys values or items.");
static PyObject *BLPy_IDGroup_View_reversed(BLPy_IDGroup_View *self, PyObject * /*ignored*/)
{
  BLPy_IDGroup_View *result = IDGroup_View_New_WithType(self->group, Py_TYPE(self));
  result->reversed = !self->reversed;
  return reinterpret_cast<PyObject *>(result);
}

static PyMethodDef BLPy_IDGroup_View_methods[] = {
    {"__reversed__",
     (PyCFunction)(void (*)())BLPy_IDGroup_View_reversed,
     METH_NOARGS,
     BLPy_IDGroup_View_reversed_doc},
    {nullptr, nullptr},
};

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_ViewKeys_doc,
    "A view of :class:`IDPropertyGroup` keys "
    "(supports ``len()``, ``in``, iteration, and ``reversed()``).");
PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_ViewValues_doc,
    "A view of :class:`IDPropertyGroup` values "
    "(supports ``len()``, ``in``, iteration, and ``reversed()``).");
PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_ViewItems_doc,
    "A view of :class:`IDPropertyGroup` items as key/value pairs "
    "(supports ``len()``, ``in``, iteration, and ``reversed()``).");

PyTypeObject BLPy_IDGroup_ViewKeys_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};
PyTypeObject BLPy_IDGroup_ViewValues_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};
PyTypeObject BLPy_IDGroup_ViewItems_Type = {PyVarObject_HEAD_INIT(nullptr, 0)};

/* ID Property Group View. */
static void IDGroup_View_init_type()
{
  PyTypeObject *k_ty = &BLPy_IDGroup_ViewKeys_Type;
  PyTypeObject *v_ty = &BLPy_IDGroup_ViewValues_Type;
  PyTypeObject *i_ty = &BLPy_IDGroup_ViewItems_Type;

  /* Unique members. */
  k_ty->tp_name = "IDPropertyGroupViewKeys";
  v_ty->tp_name = "IDPropertyGroupViewValues";
  i_ty->tp_name = "IDPropertyGroupViewItems";

  k_ty->tp_doc = BLPy_IDGroup_ViewKeys_doc;
  v_ty->tp_doc = BLPy_IDGroup_ViewValues_doc;
  i_ty->tp_doc = BLPy_IDGroup_ViewItems_doc;

  k_ty->tp_iter = reinterpret_cast<getiterfunc>(BLPy_Group_ViewKeys_iter);
  v_ty->tp_iter = reinterpret_cast<getiterfunc>(BLPy_Group_ViewValues_iter);
  i_ty->tp_iter = reinterpret_cast<getiterfunc>(BLPy_Group_ViewItems_iter);

  k_ty->tp_as_sequence = &BLPy_IDGroup_ViewKeys_as_sequence;
  v_ty->tp_as_sequence = &BLPy_IDGroup_ViewValues_as_sequence;
  i_ty->tp_as_sequence = &BLPy_IDGroup_ViewItems_as_sequence;

/* Shared members. */
#define SHARED_MEMBER_SET(member, value) \
  { \
    k_ty->member = v_ty->member = i_ty->member = value; \
  } \
  ((void)0)

  SHARED_MEMBER_SET(tp_basicsize, sizeof(BLPy_IDGroup_View));
  SHARED_MEMBER_SET(tp_dealloc, (destructor)BLPy_IDGroup_View_dealloc);
  SHARED_MEMBER_SET(tp_repr, (reprfunc)BLPy_IDGroup_View_repr);
  SHARED_MEMBER_SET(tp_flags, Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC);
  SHARED_MEMBER_SET(tp_traverse, (traverseproc)BLPy_IDGroup_View_traverse);
  SHARED_MEMBER_SET(tp_clear, (inquiry)BLPy_IDGroup_View_clear);
  SHARED_MEMBER_SET(tp_is_gc, (inquiry)BLPy_IDGroup_View_is_gc);
  SHARED_MEMBER_SET(tp_methods, BLPy_IDGroup_View_methods);

#undef SHARED_MEMBER_SET
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID-Property Group Methods
 * \{ */

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_pop_doc,
    ".. method:: pop(key, default)\n"
    "\n"
    "   Remove an item from the group, returning a Python representation.\n"
    "\n"
    "   :raises KeyError: When the item doesn't exist and no *default* is given.\n"
    "\n"
    "   :param key: Name of item to remove.\n"
    "   :type key: str\n"
    "   :param default: Value to return when *key* isn't found "
    "(optional, a :exc:`KeyError` is raised when omitted and the key is not found).\n"
    "   :type default: Any\n"
    "   :return: A Python representation of the removed item, or *default*.\n"
    "   :rtype: Any\n");
static PyObject *BLPy_IDGroup_pop(BLPy_IDProperty *self, PyObject *args)
{
  IDProperty *idprop;
  PyObject *pyform;

  char *key;
  PyObject *def = nullptr;

  if (!PyArg_ParseTuple(args,
                        "s" /* `key` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":pop",
                        &key,
                        &def))
  {
    return nullptr;
  }

  idprop = IDP_GetPropertyFromGroup(self->prop, key);
  if (idprop == nullptr) {
    if (def == nullptr) {
      PyErr_SetString(PyExc_KeyError, "item not in group");
      return nullptr;
    }
    return Py_NewRef(def);
  }

  pyform = BLPy_IDGroup_MapDataToPy(idprop);
  if (pyform == nullptr) {
    /* Ok something bad happened with the #PyObject, so don't remove the prop from the group.
     * if `pyform` is nullptr, then it already should have raised an exception. */
    return nullptr;
  }

  IDP_FreeFromGroup(self->prop, idprop);
  return pyform;
}

/* utility function */
static void BLPy_IDGroup_CorrectListLen(IDProperty *prop, PyObject *seq, int len, const char *func)
{
  int j;

  printf("%s: ID Property Error found and corrected!\n", func);

  /* fill rest of list with valid references to None */
  for (j = len; j < prop->len; j++) {
    PyList_SET_ITEM(seq, j, Py_NewRef(Py_None));
  }

  /* Set correct group length. */
  prop->len = len;
}

PyObject *BLPy_Wrap_GetKeys(IDProperty *prop)
{
  PyObject *list = PyList_New(prop->len);
  IDProperty *loop;
  int i;

  for (i = 0, loop = prop->data.group.first(); loop && (i < prop->len); loop = loop->next, i++) {
    PyList_SET_ITEM(list, i, PyUnicode_FromString(loop->name));
  }

  /* if the id prop is corrupt, count the remaining */
  for (; loop; loop = loop->next, i++) {
    /* pass */
  }

  if (i != prop->len) { /* if the loop didn't finish, we know the length is wrong */
    BLPy_IDGroup_CorrectListLen(prop, list, i, __func__);
    Py_DECREF(list); /* Free the list. */
    /* Call self again. */
    return BLPy_Wrap_GetKeys(prop);
  }

  return list;
}

PyObject *BLPy_Wrap_GetValues(ID *id, IDProperty *prop)
{
  PyObject *list = PyList_New(prop->len);
  IDProperty *loop;
  int i;

  for (i = 0, loop = prop->data.group.first(); loop; loop = loop->next, i++) {
    PyList_SET_ITEM(list, i, BLPy_IDGroup_WrapData(id, loop, prop));
  }

  if (i != prop->len) {
    BLPy_IDGroup_CorrectListLen(prop, list, i, __func__);
    Py_DECREF(list); /* Free the list. */
    /* Call self again. */
    return BLPy_Wrap_GetValues(id, prop);
  }

  return list;
}

PyObject *BLPy_Wrap_GetItems(ID *id, IDProperty *prop)
{
  PyObject *seq = PyList_New(prop->len);
  IDProperty *loop;
  int i;

  for (i = 0, loop = prop->data.group.first(); loop; loop = loop->next, i++) {
    PyObject *item = PyTuple_New(2);
    PyTuple_SET_ITEMS(
        item, PyUnicode_FromString(loop->name), BLPy_IDGroup_WrapData(id, loop, prop));
    PyList_SET_ITEM(seq, i, item);
  }

  if (i != prop->len) {
    BLPy_IDGroup_CorrectListLen(prop, seq, i, __func__);
    Py_DECREF(seq); /* Free the list. */
    /* Call self again. */
    return BLPy_Wrap_GetItems(id, prop);
  }

  return seq;
}

PyObject *BLPy_Wrap_GetKeys_View_WithID(ID *id, IDProperty *prop)
{
  PyObject *self = prop ? idprop_py_from_idp_group(id, prop, nullptr) : nullptr;
  PyObject *ret = BLPy_IDGroup_ViewKeys_CreatePyObject(reinterpret_cast<BLPy_IDProperty *>(self));
  Py_XDECREF(self); /* Owned by `ret`. */
  return ret;
}

PyObject *BLPy_Wrap_GetValues_View_WithID(ID *id, IDProperty *prop)
{
  PyObject *self = prop ? idprop_py_from_idp_group(id, prop, nullptr) : nullptr;
  PyObject *ret = BLPy_IDGroup_ViewValues_CreatePyObject(reinterpret_cast<BLPy_IDProperty *>(self));
  Py_XDECREF(self); /* Owned by `ret`. */
  return ret;
}

PyObject *BLPy_Wrap_GetItems_View_WithID(ID *id, IDProperty *prop)
{
  PyObject *self = prop ? idprop_py_from_idp_group(id, prop, nullptr) : nullptr;
  PyObject *ret = BLPy_IDGroup_ViewItems_CreatePyObject(reinterpret_cast<BLPy_IDProperty *>(self));
  Py_XDECREF(self); /* Owned by `ret`. */
  return ret;
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_keys_doc,
    ".. method:: keys()\n"
    "\n"
    "   Return a view of the keys in the group.\n"
    "\n"
    "   :return: A view of the keys.\n"
    "   :rtype: :class:`IDPropertyGroupViewKeys`\n");
static PyObject *BLPy_IDGroup_keys(BLPy_IDProperty *self)
{
  return BLPy_IDGroup_ViewKeys_CreatePyObject(self);
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_values_doc,
    ".. method:: values()\n"
    "\n"
    "   Return the values associated with this group.\n"
    "\n"
    "   :return: A view of the values.\n"
    "   :rtype: :class:`IDPropertyGroupViewValues`\n");
static PyObject *BLPy_IDGroup_values(BLPy_IDProperty *self)
{
  return BLPy_IDGroup_ViewValues_CreatePyObject(self);
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_items_doc,
    ".. method:: items()\n"
    "\n"
    "   Return a view of the items in the group, behaves like dictionary method items.\n"
    "\n"
    "   :return: A view of the items.\n"
    "   :rtype: :class:`IDPropertyGroupViewItems`\n");
static PyObject *BLPy_IDGroup_items(BLPy_IDProperty *self)
{
  return BLPy_IDGroup_ViewItems_CreatePyObject(self);
}

static int BLPy_IDGroup_Contains(BLPy_IDProperty *self, PyObject *value)
{
  const char *name = PyUnicode_AsUTF8(value);

  if (!name) {
    PyErr_Format(PyExc_TypeError, "expected a string, not a %.200s", Py_TYPE(value)->tp_name);
    return -1;
  }

  return IDP_GetPropertyFromGroup(self->prop, name) ? 1 : 0;
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_update_doc,
    ".. method:: update(other)\n"
    "\n"
    "   Update key-value pairs from *other*, overwriting existing keys.\n"
    "\n"
    "   .. note::\n"
    "\n"
    "      Unlike :meth:`dict.update`, keyword arguments are not supported.\n"
    "\n"
    "   :param other: Updates the values in the group with this.\n"
    /* TODO: replace `Any` with an alias for all types an ID property can use. */
    "   :type other: :class:`IDPropertyGroup` | dict[str, Any]\n");
static PyObject *BLPy_IDGroup_update(BLPy_IDProperty *self, PyObject *value)
{
  PyObject *pkey, *pval;
  Py_ssize_t i = 0;

  if (BLPy_IDGroup_Check(value)) {
    BLPy_IDProperty *other = reinterpret_cast<BLPy_IDProperty *>(value);
    if (self->prop == other->prop) [[unlikely]] {
      Py_RETURN_NONE;
    }

    /* XXX, possible one is inside the other */
    IDP_MergeGroup(self->prop, other->prop, true);
  }
  else if (PyDict_Check(value)) {
    while (PyDict_Next(value, &i, &pkey, &pval)) {
      BLPy_IDGroup_Map_SetItem(self, pkey, pval);
      if (PyErr_Occurred()) {
        return nullptr;
      }
    }
  }
  else {
    PyErr_Format(PyExc_TypeError,
                 "expected a dict or an IDPropertyGroup type, not a %.200s",
                 Py_TYPE(value)->tp_name);
    return nullptr;
  }

  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_to_dict_doc,
    ".. method:: to_dict()\n"
    "\n"
    "   Return a purely Python version of the group.\n"
    "\n"
    "   :return: A dictionary representation of the group.\n"
    "   :rtype: dict[str, Any]\n");
static PyObject *BLPy_IDGroup_to_dict(BLPy_IDProperty *self)
{
  return BLPy_IDGroup_MapDataToPy(self->prop);
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_clear_doc,
    ".. method:: clear()\n"
    "\n"
    "   Clear all members from this group.\n");
static PyObject *BLPy_IDGroup_clear(BLPy_IDProperty *self)
{
  IDP_ClearProperty(self->prop);
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_get_doc,
    ".. method:: get(key, default=None)\n"
    "\n"
    "   Return the value for key, if it exists, else default.\n"
    "\n"
    "   :param key: The key to look up.\n"
    "   :type key: str\n"
    "   :param default: Value to return if *key* is not found.\n"
    "   :type default: Any\n"
    "   :return: The value for the key, or *default* if not found.\n"
    "   :rtype: Any\n");
static PyObject *BLPy_IDGroup_get(BLPy_IDProperty *self, PyObject *args)
{
  IDProperty *idprop;
  const char *key;
  PyObject *def = Py_None;

  if (!PyArg_ParseTuple(args,
                        "s" /* `key` */
                        "|" /* Optional arguments. */
                        "O" /* `default` */
                        ":get",
                        &key,
                        &def))
  {
    return nullptr;
  }

  idprop = IDP_GetPropertyFromGroup(self->prop, key);
  if (idprop) {
    PyObject *pyobj = BLPy_IDGroup_WrapData(self->owner_id, idprop, self->prop);
    if (pyobj) {
      return pyobj;
    }
  }

  Py_INCREF(def);
  return def;
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef BLPy_IDGroup_methods[] = {
    {"pop", reinterpret_cast<PyCFunction>(BLPy_IDGroup_pop), METH_VARARGS, BLPy_IDGroup_pop_doc},
    {"keys", reinterpret_cast<PyCFunction>(BLPy_IDGroup_keys), METH_NOARGS, BLPy_IDGroup_keys_doc},
    {"values",
     reinterpret_cast<PyCFunction>(BLPy_IDGroup_values),
     METH_NOARGS,
     BLPy_IDGroup_values_doc},
    {"items",
     reinterpret_cast<PyCFunction>(BLPy_IDGroup_items),
     METH_NOARGS,
     BLPy_IDGroup_items_doc},
    {"update", reinterpret_cast<PyCFunction>(BLPy_IDGroup_update), METH_O, BLPy_IDGroup_update_doc},
    {"get", reinterpret_cast<PyCFunction>(BLPy_IDGroup_get), METH_VARARGS, BLPy_IDGroup_get_doc},
    {"to_dict",
     reinterpret_cast<PyCFunction>(BLPy_IDGroup_to_dict),
     METH_NOARGS,
     BLPy_IDGroup_to_dict_doc},
    {"clear",
     reinterpret_cast<PyCFunction>(BLPy_IDGroup_clear),
     METH_NOARGS,
     BLPy_IDGroup_clear_doc},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID-Property Group Type
 * \{ */

static PySequenceMethods BLPy_IDGroup_Seq = {
    /*sq_length*/ reinterpret_cast<lenfunc>(BLPy_IDGroup_Map_Len),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /* TODO: setting this will allow `PySequence_Check()` to return True. */
    /*sq_item*/ nullptr,
    /*was_sq_slice*/ nullptr, /* DEPRECATED. */
    /*sq_ass_item*/ nullptr,
    /*was_sq_ass_slice*/ nullptr, /* DEPRECATED. */
    /*sq_contains*/ reinterpret_cast<objobjproc>(BLPy_IDGroup_Contains),
    /*sq_inplace_concat*/ nullptr,
    /*sq_inplace_repeat*/ nullptr,
};

static PyMappingMethods BLPy_IDGroup_Mapping = {
    /*mp_length*/ reinterpret_cast<lenfunc>(BLPy_IDGroup_Map_Len),
    /*mp_subscript*/ reinterpret_cast<binaryfunc>(BLPy_IDGroup_Map_GetItem),
    /*mp_ass_subscript*/ reinterpret_cast<objobjargproc>(BLPy_IDGroup_Map_SetItem),
};

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDGroup_Type_doc,
    "A dictionary-like group of ID properties, "
    "supporting key access, iteration, and membership testing.\n"
    "\n"
    ".. note::\n"
    "\n"
    "   Only supports a maximum of 1024 levels of nesting.");

PyTypeObject BLPy_IDGroup_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /* For printing, in format `<module>.<name>`. */
    /*tp_name*/ "IDPropertyGroup",
    /*tp_basicsize*/ sizeof(BLPy_IDProperty),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(BLPy_IDGroup_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ &BLPy_IDGroup_Seq,
    /*tp_as_mapping*/ &BLPy_IDGroup_Mapping,
    /*tp_hash*/ reinterpret_cast<hashfunc>(BLPy_IDGroup_hash),
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT,
    /*tp_doc*/ BLPy_IDGroup_Type_doc,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
    /*tp_weaklistoffset*/ 0,
    /*tp_iter*/ reinterpret_cast<getiterfunc>(BLPy_IDGroup_iter),
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ BLPy_IDGroup_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ BLPy_IDGroup_getseters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID Array Methods
 * \{ */

static PyTypeObject *idp_array_py_type(BLPy_IDArray *self, size_t *elem_size)
{
  switch (self->prop->subtype) {
    case IDP_FLOAT:
      *elem_size = sizeof(float);
      return &PyFloat_Type;
    case IDP_DOUBLE:
      *elem_size = sizeof(double);
      return &PyFloat_Type;
    case IDP_BOOLEAN:
      *elem_size = sizeof(int8_t);
      return &PyBool_Type;
    case IDP_INT:
      *elem_size = sizeof(int);
      return &PyLong_Type;
    default:
      *elem_size = 0;
      return nullptr;
  }
}

static PyObject *BLPy_IDArray_repr(BLPy_IDArray *self)
{
  return PyUnicode_FromFormat("<blinder id property array [%d]>", self->prop->len);
}

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDArray_get_typecode_doc,
    "The type of the data in the array "
    "{'f': float (32-bit), 'd': double (64-bit), 'i': int, 'b': bool}. "
    "Both 'f' and 'd' use Python's :class:`float` type but differ in storage precision.\n"
    "\n"
    ":type: Literal['f', 'd', 'i', 'b']\n");
static PyObject *BLPy_IDArray_get_typecode(BLPy_IDArray *self, void * /*closure*/)
{
  const char *typecode;
  switch (self->prop->subtype) {
    case IDP_FLOAT:
      typecode = "f";
      break;
    case IDP_DOUBLE:
      typecode = "d";
      break;
    case IDP_INT:
      typecode = "i";
      break;
    case IDP_BOOLEAN:
      typecode = "b";
      break;
    default: {
      PyErr_Format(PyExc_RuntimeError,
                   "%s: invalid/corrupt array type '%d'!",
                   __func__,
                   self->prop->subtype);

      return nullptr;
    }
  }
  return PyUnicode_FromString(typecode);
}

static PyGetSetDef BLPy_IDArray_getseters[] = {
    /* matches pythons array.typecode */
    {"typecode",
     reinterpret_cast<getter>(BLPy_IDArray_get_typecode),
     static_cast<setter>(nullptr),
     BLPy_IDArray_get_typecode_doc,
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDArray_to_list_doc,
    ".. method:: to_list()\n"
    "\n"
    "   Return the array as a list.\n"
    "\n"
    "   :return: The array as a list.\n"
    "   :rtype: list[int] | list[float] | list[bool]\n");
static PyObject *BLPy_IDArray_to_list(BLPy_IDArray *self)
{
  return BLPy_IDGroup_MapDataToPy(self->prop);
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef BLPy_IDArray_methods[] = {
    {"to_list",
     reinterpret_cast<PyCFunction>(BLPy_IDArray_to_list),
     METH_NOARGS,
     BLPy_IDArray_to_list_doc},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static Py_ssize_t BLPy_IDArray_Len(BLPy_IDArray *self)
{
  return self->prop->len;
}

static PyObject *BLPy_IDArray_GetItem(BLPy_IDArray *self, Py_ssize_t index)
{
  if (index < 0 || index >= self->prop->len) {
    PyErr_SetString(PyExc_IndexError, "index out of range!");
    return nullptr;
  }

  switch (self->prop->subtype) {
    case IDP_FLOAT:
      return PyFloat_FromDouble(IDP_array_float_get(self->prop)[index]);
    case IDP_DOUBLE:
      return PyFloat_FromDouble(IDP_array_double_get(self->prop)[index]);
    case IDP_INT:
      return PyLong_FromLong(long(IDP_array_int_get(self->prop)[index]));
    case IDP_BOOLEAN:
      return PyBool_FromLong(long(IDP_array_bool_get(self->prop)[index]));
  }

  PyErr_Format(
      PyExc_RuntimeError, "%s: invalid/corrupt array type '%d'!", __func__, self->prop->subtype);

  return nullptr;
}

static int BLPy_IDArray_SetItem(BLPy_IDArray *self, Py_ssize_t index, PyObject *value)
{
  if (index < 0 || index >= self->prop->len) {
    PyErr_SetString(PyExc_RuntimeError, "index out of range!");
    return -1;
  }

  switch (self->prop->subtype) {
    case IDP_FLOAT: {
      const float f = float(PyFloat_AsDouble(value));
      if (f == -1 && PyErr_Occurred()) {
        return -1;
      }
      IDP_array_float_get(self->prop)[index] = f;
      break;
    }
    case IDP_DOUBLE: {
      const double d = PyFloat_AsDouble(value);
      if (d == -1 && PyErr_Occurred()) {
        return -1;
      }
      IDP_array_double_get(self->prop)[index] = d;
      break;
    }
    case IDP_INT: {
      const int i = PyC_Long_AsI32(value);
      if (i == -1 && PyErr_Occurred()) {
        return -1;
      }

      IDP_array_int_get(self->prop)[index] = i;
      break;
    }
    case IDP_BOOLEAN: {
      const int i = PyC_Long_AsBool(value);
      if (i == -1 && PyErr_Occurred()) {
        return -1;
      }

      IDP_array_bool_get(self->prop)[index] = i;
      break;
    }
  }
  return 0;
}

static PySequenceMethods BLPy_IDArray_Seq = {
    /*sq_length*/ reinterpret_cast<lenfunc>(BLPy_IDArray_Len),
    /*sq_concat*/ nullptr,
    /*sq_repeat*/ nullptr,
    /*sq_item*/ reinterpret_cast<ssizeargfunc>(BLPy_IDArray_GetItem),
    /*was_sq_slice*/ nullptr, /* DEPRECATED. */
    /*sq_ass_item*/ reinterpret_cast<ssizeobjargproc>(BLPy_IDArray_SetItem),
    /*was_sq_ass_slice*/ nullptr, /* DEPRECATED. */
    /*sq_contains*/ nullptr,
    /*sq_inplace_concat*/ nullptr,
    /*sq_inplace_repeat*/ nullptr,
};

/* sequence slice (get): idparr[a:b] */
static PyObject *BLPy_IDArray_slice(BLPy_IDArray *self, int begin, int end)
{
  IDProperty *prop = self->prop;
  PyObject *tuple;
  int count;

  CLAMP(begin, 0, prop->len);
  if (end < 0) {
    end = prop->len + end + 1;
  }
  CLAMP(end, 0, prop->len);
  begin = std::min(begin, end);

  tuple = PyTuple_New(end - begin);

  switch (prop->subtype) {
    case IDP_FLOAT: {
      const float *array = IDP_array_float_get(prop);
      for (count = begin; count < end; count++) {
        PyTuple_SET_ITEM(tuple, count - begin, PyFloat_FromDouble(array[count]));
      }
      break;
    }
    case IDP_DOUBLE: {
      const double *array = IDP_array_double_get(prop);
      for (count = begin; count < end; count++) {
        PyTuple_SET_ITEM(tuple, count - begin, PyFloat_FromDouble(array[count]));
      }
      break;
    }
    case IDP_INT: {
      const int *array = IDP_array_int_get(prop);
      for (count = begin; count < end; count++) {
        PyTuple_SET_ITEM(tuple, count - begin, PyLong_FromLong(array[count]));
      }
      break;
    }
    case IDP_BOOLEAN: {
      const int8_t *array = IDP_array_bool_get(prop);
      for (count = begin; count < end; count++) {
        PyTuple_SET_ITEM(tuple, count - begin, PyBool_FromLong(long(array[count])));
      }
      break;
    }
  }

  return tuple;
}
/* sequence slice (set): idparr[a:b] = value */
static int BLPy_IDArray_ass_slice(BLPy_IDArray *self, int begin, int end, PyObject *seq)
{
  IDProperty *prop = self->prop;
  size_t elem_size;
  const PyTypeObject *py_type = idp_array_py_type(self, &elem_size);
  size_t alloc_len;
  size_t size;
  void *vec;

  CLAMP(begin, 0, prop->len);
  CLAMP(end, 0, prop->len);
  begin = std::min(begin, end);

  size = (end - begin);
  alloc_len = size * elem_size;

  /* NOTE: we count on int/float being the same size here */
  vec = MEM_new_uninitialized(alloc_len, "array assignment");

  if (PyC_AsArray(vec, elem_size, seq, size, py_type, "slice assignment: ") == -1) {
    MEM_delete_void(vec);
    return -1;
  }

  memcpy(
      static_cast<void *>((static_cast<char *> IDP_array_voidp_get(prop)) + (begin * elem_size)),
      vec,
      alloc_len);

  MEM_delete_void(vec);
  return 0;
}

static PyObject *BLPy_IDArray_subscript(BLPy_IDArray *self, PyObject *item)
{
  if (PyIndex_Check(item)) {
    Py_ssize_t i;
    i = PyNumber_AsSsize_t(item, PyExc_IndexError);
    if (i == -1 && PyErr_Occurred()) {
      return nullptr;
    }
    if (i < 0) {
      i += self->prop->len;
    }
    return BLPy_IDArray_GetItem(self, i);
  }
  if (PySlice_Check(item)) {
    Py_ssize_t start, stop, step, slicelength;

    if (PySlice_GetIndicesEx(item, self->prop->len, &start, &stop, &step, &slicelength) < 0) {
      return nullptr;
    }

    if (slicelength <= 0) {
      return PyTuple_New(0);
    }
    if (step == 1) {
      return BLPy_IDArray_slice(self, start, stop);
    }

    PyErr_SetString(PyExc_TypeError, "slice steps not supported with vectors");
    return nullptr;
  }

  PyErr_Format(PyExc_TypeError,
               "vector indices must be integers, not %.200s",
               __func__,
               Py_TYPE(item)->tp_name);
  return nullptr;
}

static int BLPy_IDArray_ass_subscript(BLPy_IDArray *self, PyObject *item, PyObject *value)
{
  if (PyIndex_Check(item)) {
    Py_ssize_t i = PyNumber_AsSsize_t(item, PyExc_IndexError);
    if (i == -1 && PyErr_Occurred()) {
      return -1;
    }
    if (i < 0) {
      i += self->prop->len;
    }
    return BLPy_IDArray_SetItem(self, i, value);
  }
  if (PySlice_Check(item)) {
    Py_ssize_t start, stop, step, slicelength;

    if (PySlice_GetIndicesEx(item, self->prop->len, &start, &stop, &step, &slicelength) < 0) {
      return -1;
    }

    if (step == 1) {
      return BLPy_IDArray_ass_slice(self, start, stop, value);
    }

    PyErr_SetString(PyExc_TypeError, "slice steps not supported with vectors");
    return -1;
  }

  PyErr_Format(
      PyExc_TypeError, "vector indices must be integers, not %.200s", Py_TYPE(item)->tp_name);
  return -1;
}

static PyMappingMethods BLPy_IDArray_AsMapping = {
    /*mp_length*/ reinterpret_cast<lenfunc>(BLPy_IDArray_Len),
    /*mp_subscript*/ reinterpret_cast<binaryfunc>(BLPy_IDArray_subscript),
    /*mp_ass_subscript*/ reinterpret_cast<objobjargproc>(BLPy_IDArray_ass_subscript),
};

static int itemsize_by_idarray_type(int array_type)
{
  if (array_type == IDP_INT) {
    return sizeof(int);
  }
  if (array_type == IDP_FLOAT) {
    return sizeof(float);
  }
  if (array_type == IDP_DOUBLE) {
    return sizeof(double);
  }
  if (array_type == IDP_BOOLEAN) {
    return sizeof(bool);
  }
  return -1; /* should never happen */
}

static int BLPy_IDArray_getbuffer(BLPy_IDArray *self, Py_buffer *view, int flags)
{
  IDProperty *prop = self->prop;
  const int itemsize = itemsize_by_idarray_type(prop->subtype);
  const int length = itemsize * prop->len;

  if (PyBuffer_FillInfo(view,
                        reinterpret_cast<PyObject *>(self),
                        IDP_array_voidp_get(prop),
                        length,
                        false,
                        flags) == -1)
  {
    return -1;
  }

  view->itemsize = itemsize;
  view->format = const_cast<char *>(idp_format_from_array_type(prop->subtype));

  Py_ssize_t *shape = MEM_new_uninitialized<Py_ssize_t>(__func__);
  shape[0] = prop->len;
  view->shape = shape;

  return 0;
}

static void BLPy_IDArray_releasebuffer(BLPy_IDArray * /*self*/, Py_buffer *view)
{
  MEM_delete(view->shape);
}

static PyBufferProcs BLPy_IDArray_Buffer = {
    /*bf_getbuffer*/ reinterpret_cast<getbufferproc>(BLPy_IDArray_getbuffer),
    /*bf_releasebuffer*/ reinterpret_cast<releasebufferproc>(BLPy_IDArray_releasebuffer),
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name ID Array Type
 * \{ */

PyDoc_STRVAR(
    /* Wrap. */
    BLPy_IDArray_Type_doc,
    "An array of values with a fixed type, "
    "supporting indexing and slicing.");

PyTypeObject BLPy_IDArray_Type = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /* For printing, in format `<module>.<name>`. */
    /*tp_name*/ "IDPropertyArray",
    /*tp_basicsize*/ sizeof(BLPy_IDArray),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ nullptr,
    /*tp_vectorcall_offset*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(BLPy_IDArray_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ &BLPy_IDArray_Seq,
    /*tp_as_mapping*/ &BLPy_IDArray_AsMapping,
    /*tp_hash*/ nullptr,
    /*tp_call*/ nullptr,
    /*tp_str*/ nullptr,
    /*tp_getattro*/ nullptr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ &BLPy_IDArray_Buffer,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT,
    /*tp_doc*/ BLPy_IDArray_Type_doc,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
    /*tp_weaklistoffset*/ 0,
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ BLPy_IDArray_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ BLPy_IDArray_getseters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Initialize Types
 * \{ */

void IDProp_Init_Types()
{
  IDGroup_Iter_init_type();
  IDGroup_View_init_type();

  PyType_Ready(&BLPy_IDGroup_Type);
  PyType_Ready(&BLPy_IDArray_Type);

  PyType_Ready(&BLPy_IDGroup_IterKeys_Type);
  PyType_Ready(&BLPy_IDGroup_IterValues_Type);
  PyType_Ready(&BLPy_IDGroup_IterItems_Type);

  PyType_Ready(&BLPy_IDGroup_ViewKeys_Type);
  PyType_Ready(&BLPy_IDGroup_ViewValues_Type);
  PyType_Ready(&BLPy_IDGroup_ViewItems_Type);
}

/**
 * \note `group` may be nullptr, unlike most other uses of this argument.
 * This is supported so RNA keys/values/items methods returns an iterator with the expected type:
 * - Without having ID-properties.
 * - Without supporting #BLPy_IDProperty.prop being nullptr, which would incur many more checks.
 * Python's own dictionary-views also works this way too.
 */
static BLPy_IDGroup_View *IDGroup_View_New_WithType(BLPy_IDProperty *group, PyTypeObject *type)
{
  BLD_assert(group ? group->prop->type == IDP_GROUP : true);
  BLPy_IDGroup_View *iter = PyObject_GC_New(BLPy_IDGroup_View, type);
  iter->reversed = false;
  iter->group = group;
  if (group != nullptr) {
    Py_INCREF(group);
    BLD_assert(!PyObject_GC_IsTracked((PyObject *)iter));
    PyObject_GC_Track(iter);
  }
  return iter;
}

static PyObject *BLPy_IDGroup_ViewKeys_CreatePyObject(BLPy_IDProperty *group)
{
  return reinterpret_cast<PyObject *>(
      IDGroup_View_New_WithType(group, &BLPy_IDGroup_ViewKeys_Type));
}

static PyObject *BLPy_IDGroup_ViewValues_CreatePyObject(BLPy_IDProperty *group)
{
  return reinterpret_cast<PyObject *>(
      IDGroup_View_New_WithType(group, &BLPy_IDGroup_ViewValues_Type));
}

static PyObject *BLPy_IDGroup_ViewItems_CreatePyObject(BLPy_IDProperty *group)
{
  return reinterpret_cast<PyObject *>(
      IDGroup_View_New_WithType(group, &BLPy_IDGroup_ViewItems_Type));
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Public Module 'idprop.types'
 * \{ */

static PyModuleDef IDProp_types_module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "idprop.types",
    /*m_doc*/ nullptr,
    /*m_size*/ 0,
    /*m_methods*/ nullptr,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

static PyObject *BPyInit_idprop_types()
{
  PyObject *submodule;

  submodule = PyModule_Create(&IDProp_types_module_def);

  IDProp_Init_Types();
  IDPropertyUIData_Init_Types();

  /* `bmesh_py_types.cc` */
  PyModule_AddType(submodule, &BLPy_IDGroup_Type);

  PyModule_AddType(submodule, &BLPy_IDGroup_ViewKeys_Type);
  PyModule_AddType(submodule, &BLPy_IDGroup_ViewValues_Type);
  PyModule_AddType(submodule, &BLPy_IDGroup_ViewItems_Type);

  PyModule_AddType(submodule, &BLPy_IDGroup_IterKeys_Type);
  PyModule_AddType(submodule, &BLPy_IDGroup_IterValues_Type);
  PyModule_AddType(submodule, &BLPy_IDGroup_IterItems_Type);

  PyModule_AddType(submodule, &BLPy_IDArray_Type);

  PyModule_AddType(submodule, &BLPy_IDPropertyUIManager_Type);

  return submodule;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Public Module 'idprop'
 * \{ */

static PyMethodDef IDProp_methods[] = {
    {nullptr, nullptr, 0, nullptr},
};

PyDoc_STRVAR(
    /* Wrap. */
    IDProp_module_doc,
    "This module provides access to ID property types, used for\n"
    "custom properties on data-blocks, accessed via ``[\"key\"]`` syntax.\n"
    "\n"
    "- See :ref:`info_quickstart-custom_properties` for example usage.\n"
    "- See :ref:`bpy_types-custom_properties` for types that support custom properties.\n");
static PyModuleDef IDProp_module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "idprop",
    /*m_doc*/ IDProp_module_doc,
    /*m_size*/ 0,
    /*m_methods*/ IDProp_methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

PyObject *BPyInit_idprop()
{
  PyObject *mod;
  PyObject *submodule;
  PyObject *sys_modules = PyImport_GetModuleDict();

  mod = PyModule_Create(&IDProp_module_def);

  /* idprop.types */
  PyModule_AddObject(mod, "types", (submodule = BPyInit_idprop_types()));
  PyC_Module_AddToSysModules(sys_modules, submodule);

  return mod;
}

/** \} */

}  // namespace blinder

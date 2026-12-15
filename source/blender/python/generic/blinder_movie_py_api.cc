/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup pygen
 *
 * `_blinder_movie` calls the imbuf movie writer. It does not spawn ffmpeg.
 */

#include <Python.h>

#include "MEM_guardedalloc.h"

#include "MOV_direct.hh"

#include "blinder_movie_py_api.hh"

namespace blinder {

static const char *capsule_name = "blinder.MovieEncode";

/** Capsule payload. PyCapsule_SetPointer rejects null, so close clears this pointer instead. */
struct MovieEncodeSlot {
  MovieEncode *encode = nullptr;
};

static MovieEncodeSlot *slot_from_capsule(PyObject *capsule)
{
  if (!PyCapsule_IsValid(capsule, capsule_name)) {
    PyErr_SetString(PyExc_TypeError, "expected a blinder movie writer");
    return nullptr;
  }
  return static_cast<MovieEncodeSlot *>(PyCapsule_GetPointer(capsule, capsule_name));
}

static void capsule_destructor(PyObject *capsule)
{
  if (!PyCapsule_IsValid(capsule, capsule_name)) {
    return;
  }
  MovieEncodeSlot *slot = static_cast<MovieEncodeSlot *>(PyCapsule_GetPointer(capsule, capsule_name));
  if (slot == nullptr) {
    return;
  }
  if (slot->encode != nullptr) {
    MOV_direct_close(slot->encode, nullptr, 0);
    slot->encode = nullptr;
  }
  MEM_delete(slot);
}

static MovieEncode *encode_from_capsule(PyObject *capsule)
{
  MovieEncodeSlot *slot = slot_from_capsule(capsule);
  if (slot == nullptr) {
    return nullptr;
  }
  if (slot->encode == nullptr) {
    PyErr_SetString(PyExc_ValueError, "movie writer is closed");
    return nullptr;
  }
  return slot->encode;
}

static void dict_set_bool(PyObject *dict, const char *key, bool value)
{
  PyDict_SetItemString(dict, key, value ? Py_True : Py_False);
}

static void dict_set_int(PyObject *dict, const char *key, int value)
{
  PyObject *item = PyLong_FromLong(value);
  PyDict_SetItemString(dict, key, item);
  Py_DECREF(item);
}

static void dict_set_float(PyObject *dict, const char *key, double value)
{
  PyObject *item = PyFloat_FromDouble(value);
  PyDict_SetItemString(dict, key, item);
  Py_DECREF(item);
}

static void dict_set_str(PyObject *dict, const char *key, const char *value)
{
  PyObject *item = PyUnicode_FromString(value != nullptr ? value : "");
  PyDict_SetItemString(dict, key, item);
  Py_DECREF(item);
}

PyDoc_STRVAR(
    py_open_doc,
    "open(filepath, width, height, fps, format='mp4', colorspace=None) -> (writer, format)\n"
    "\n"
    "   Open a movie writer. format is 'mp4', 'mov', or 'apng'. Without FFmpeg,\n"
    "   mp4 and mov are written as APNG. Returns the writer and the format used.\n");
static PyObject *py_open(PyObject * /*self*/, PyObject *args, PyObject *kw)
{
  const char *filepath = nullptr;
  int width = 0;
  int height = 0;
  double fps = 0.0;
  const char *format = nullptr;
  const char *colorspace = nullptr;
  static const char *keywords[] = {
      "filepath", "width", "height", "fps", "format", "colorspace", nullptr};
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kw,
                                   "siid|zz:open",
                                   const_cast<char **>(keywords),
                                   &filepath,
                                   &width,
                                   &height,
                                   &fps,
                                   &format,
                                   &colorspace))
  {
    return nullptr;
  }

  char actual[16];
  char error[512];
  MovieEncode *encode = MOV_direct_open(
      filepath, width, height, fps, format, colorspace, actual, sizeof(actual), error, sizeof(error));
  if (encode == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, error[0] != '\0' ? error : "failed to open the movie");
    return nullptr;
  }

  MovieEncodeSlot *slot = MEM_new<MovieEncodeSlot>(__func__);
  slot->encode = encode;
  PyObject *capsule = PyCapsule_New(slot, capsule_name, capsule_destructor);
  if (capsule == nullptr) {
    MEM_delete(slot);
    MOV_direct_close(encode, nullptr, 0);
    return nullptr;
  }
  PyObject *format_py = PyUnicode_FromString(actual);
  if (format_py == nullptr) {
    Py_DECREF(capsule);
    return nullptr;
  }
  return Py_BuildValue("NN", capsule, format_py);
}

PyDoc_STRVAR(py_write_doc,
             "write(writer, frame)\n"
             "\n"
             "   Write one top-down packed RGB or RGBA frame.\n");
static PyObject *py_write(PyObject * /*self*/, PyObject *args)
{
  PyObject *capsule = nullptr;
  PyObject *buffer = nullptr;
  if (!PyArg_ParseTuple(args, "OO:write", &capsule, &buffer)) {
    return nullptr;
  }
  MovieEncode *encode = encode_from_capsule(capsule);
  if (encode == nullptr) {
    return nullptr;
  }

  Py_buffer view;
  if (PyObject_GetBuffer(buffer, &view, PyBUF_SIMPLE) < 0) {
    return nullptr;
  }
  const bool ok = MOV_direct_write(
      encode, static_cast<const uint8_t *>(view.buf), size_t(view.len));
  PyBuffer_Release(&view);
  if (!ok) {
    PyErr_SetString(PyExc_RuntimeError, MOV_direct_last_error(encode));
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(py_close_doc, "close(writer)\n\n   Finish the file and release the writer.\n");
static PyObject *py_close(PyObject * /*self*/, PyObject *args)
{
  PyObject *capsule = nullptr;
  if (!PyArg_ParseTuple(args, "O:close", &capsule)) {
    return nullptr;
  }
  MovieEncodeSlot *slot = slot_from_capsule(capsule);
  if (slot == nullptr) {
    return nullptr;
  }
  MovieEncode *encode = slot->encode;
  if (encode == nullptr) {
    Py_RETURN_NONE;
  }
  slot->encode = nullptr;
  char error[512];
  const bool ok = MOV_direct_close(encode, error, sizeof(error));
  if (!ok) {
    PyErr_SetString(PyExc_RuntimeError, error[0] != '\0' ? error : "failed to close the movie");
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(py_probe_doc,
             "probe(filepath) -> dict\n"
             "\n"
             "   Read duration, frame count, size, codec, and color tags from a movie\n"
             "   or APNG written by this module.\n");
static PyObject *py_probe(PyObject * /*self*/, PyObject *args)
{
  const char *filepath = nullptr;
  if (!PyArg_ParseTuple(args, "s:probe", &filepath)) {
    return nullptr;
  }
  MovieProbe probe;
  MOV_direct_probe(filepath, &probe);
  PyObject *dict = PyDict_New();
  dict_set_bool(dict, "ok", probe.ok);
  dict_set_int(dict, "width", probe.width);
  dict_set_int(dict, "height", probe.height);
  dict_set_int(dict, "frame_count", probe.frame_count);
  dict_set_float(dict, "duration", probe.duration);
  dict_set_float(dict, "fps", probe.fps);
  dict_set_str(dict, "format", probe.format);
  dict_set_str(dict, "codec", probe.codec);
  dict_set_str(dict, "color_primaries", probe.color_primaries);
  dict_set_str(dict, "color_transfer", probe.color_transfer);
  dict_set_str(dict, "color_matrix", probe.color_matrix);
  dict_set_str(dict, "error", probe.error);
  return dict;
}

PyDoc_STRVAR(py_ffmpeg_available_doc, "ffmpeg_available() -> bool\n");
static PyObject *py_ffmpeg_available(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(MOV_direct_ffmpeg_available());
}

static PyMethodDef methods[] = {
    {"open", reinterpret_cast<PyCFunction>(py_open), METH_VARARGS | METH_KEYWORDS, py_open_doc},
    {"write", py_write, METH_VARARGS, py_write_doc},
    {"close", py_close, METH_VARARGS, py_close_doc},
    {"probe", py_probe, METH_VARARGS, py_probe_doc},
    {"ffmpeg_available", py_ffmpeg_available, METH_NOARGS, py_ffmpeg_available_doc},
    {nullptr, nullptr, 0, nullptr},
};

PyDoc_STRVAR(module_doc,
             "Direct movie writer and probe used by blinder.movie. "
             "MP4 encoding calls the linked FFmpeg movie writer.");

static PyModuleDef module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "_blinder_movie",
    /*m_doc*/ module_doc,
    /*m_size*/ 0,
    /*m_methods*/ methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

PyMODINIT_FUNC BPyInit__blinder_movie()
{
  return PyModule_Create(&module_def);
}

}  // namespace blinder

/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup pygen
 *
 * `_blinder_movie` calls the imbuf movie writer. It does not spawn ffmpeg.
 */

#include <Python.h>

#include <cstring>
#include <vector>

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
  dict_set_bool(dict, "has_audio", probe.has_audio);
  dict_set_str(dict, "audio_codec", probe.audio_codec);
  dict_set_int(dict, "audio_sample_rate", probe.audio_sample_rate);
  dict_set_int(dict, "audio_channels", probe.audio_channels);
  dict_set_float(dict, "audio_duration", probe.audio_duration);
  dict_set_str(dict, "error", probe.error);
  return dict;
}

static bool dict_number(PyObject *dict, const char *key, double fallback, double *r_value)
{
  PyObject *item = PyDict_GetItemString(dict, key);
  if (item == nullptr || item == Py_None) {
    *r_value = fallback;
    return true;
  }
  const double value = PyFloat_AsDouble(item);
  if (PyErr_Occurred()) {
    return false;
  }
  *r_value = value;
  return true;
}

static bool parse_tracks(PyObject *tracks_obj, std::vector<MovieAudioTrack> *tracks)
{
  if (!PyList_Check(tracks_obj) && !PyTuple_Check(tracks_obj)) {
    PyErr_SetString(PyExc_TypeError, "audio tracks must be a list");
    return false;
  }
  const Py_ssize_t count = PySequence_Size(tracks_obj);
  tracks->clear();
  tracks->reserve(size_t(count));
  for (Py_ssize_t index = 0; index < count; index++) {
    PyObject *item = PySequence_GetItem(tracks_obj, index);
    if (item == nullptr) {
      return false;
    }
    if (!PyDict_Check(item)) {
      Py_DECREF(item);
      PyErr_SetString(PyExc_TypeError, "each audio track must be a dict");
      return false;
    }
    PyObject *path_obj = PyDict_GetItemString(item, "path");
    if (path_obj == nullptr || !PyUnicode_Check(path_obj)) {
      Py_DECREF(item);
      PyErr_SetString(PyExc_ValueError, "audio track path must be a string");
      return false;
    }
    const char *path = PyUnicode_AsUTF8(path_obj);
    MovieAudioTrack track;
    if (path == nullptr || strlen(path) >= sizeof(track.path)) {
      Py_DECREF(item);
      PyErr_SetString(PyExc_ValueError, "audio track path is invalid");
      return false;
    }
    strncpy(track.path, path, sizeof(track.path) - 1);
    double start_s = 0.0;
    double source_start_s = 0.0;
    double duration_s = 0.0;
    double volume = 1.0;
    double gain_db = 0.0;
    double fade_in_s = 0.0;
    double fade_out_s = 0.0;
    const bool numbers_ok = dict_number(item, "start_s", 0.0, &start_s) &&
                            dict_number(item, "source_start_s", 0.0, &source_start_s) &&
                            dict_number(item, "duration_s", 0.0, &duration_s) &&
                            dict_number(item, "volume", 1.0, &volume) &&
                            dict_number(item, "gain_db", 0.0, &gain_db) &&
                            dict_number(item, "fade_in_s", 0.0, &fade_in_s) &&
                            dict_number(item, "fade_out_s", 0.0, &fade_out_s);
    PyObject *loop_obj = PyDict_GetItemString(item, "loop");
    track.loop = loop_obj != nullptr && PyObject_IsTrue(loop_obj);
    Py_DECREF(item);
    if (!numbers_ok) {
      return false;
    }
    track.start_s = start_s;
    track.source_start_s = source_start_s;
    track.duration_s = duration_s;
    track.volume = volume;
    track.gain_db = gain_db;
    track.fade_in_s = fade_in_s;
    track.fade_out_s = fade_out_s;
    tracks->push_back(track);
  }
  return true;
}

PyDoc_STRVAR(py_mux_audio_doc,
             "mux_audio(video_path, output_path, tracks, keep_existing_audio=False)\n"
             "\n"
             "   Stream-copy video and mux mixed AAC audio. tracks is a list of dicts.\n");
static PyObject *py_mux_audio(PyObject * /*self*/, PyObject *args, PyObject *kw)
{
  const char *video_path = nullptr;
  const char *output_path = nullptr;
  PyObject *tracks_obj = nullptr;
  int keep_existing_audio = 0;
  static const char *keywords[] = {
      "video_path", "output_path", "tracks", "keep_existing_audio", nullptr};
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kw,
                                   "ssO|p:mux_audio",
                                   const_cast<char **>(keywords),
                                   &video_path,
                                   &output_path,
                                   &tracks_obj,
                                   &keep_existing_audio))
  {
    return nullptr;
  }
  std::vector<MovieAudioTrack> tracks;
  if (!parse_tracks(tracks_obj, &tracks)) {
    return nullptr;
  }
  char error[512];
  const bool ok = MOV_direct_mux_audio(video_path,
                                       output_path,
                                       tracks.empty() ? nullptr : tracks.data(),
                                       int(tracks.size()),
                                       keep_existing_audio != 0,
                                       error,
                                       sizeof(error));
  if (!ok) {
    PyErr_SetString(PyExc_ValueError, error[0] != '\0' ? error : "failed to mux audio");
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(py_extract_audio_doc,
             "extract_audio(source_path, wav_path)\n"
             "\n"
             "   Decode the first audio stream to 48 kHz stereo PCM 16-bit WAV.\n");
static PyObject *py_extract_audio(PyObject * /*self*/, PyObject *args, PyObject *kw)
{
  const char *source_path = nullptr;
  const char *wav_path = nullptr;
  static const char *keywords[] = {"source_path", "wav_path", nullptr};
  if (!PyArg_ParseTupleAndKeywords(
          args, kw, "ss:extract_audio", const_cast<char **>(keywords), &source_path, &wav_path))
  {
    return nullptr;
  }
  char error[512];
  if (!MOV_direct_extract_audio(source_path, wav_path, error, sizeof(error))) {
    PyErr_SetString(PyExc_ValueError, error[0] != '\0' ? error : "failed to extract audio");
    return nullptr;
  }
  Py_RETURN_NONE;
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
    {"mux_audio",
     reinterpret_cast<PyCFunction>(py_mux_audio),
     METH_VARARGS | METH_KEYWORDS,
     py_mux_audio_doc},
    {"extract_audio",
     reinterpret_cast<PyCFunction>(py_extract_audio),
     METH_VARARGS | METH_KEYWORDS,
     py_extract_audio_doc},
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

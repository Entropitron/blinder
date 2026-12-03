/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#include <Python.h>

#include <atomic>
#include <mutex>
#include <new>
#include <string>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"

#include "BKE_context.hh"
#include "BKE_report.hh"

#include "bpy_capi_utils.hh"
#include "bpy_report_capture.hh"

namespace blinder {

namespace {

constexpr size_t kMaxCapturedReports = 4096;

struct CapturedReport {
  std::string type;
  std::string message;
  std::string source;
  int session_uid = 0;
};

std::atomic<bool> g_capture_enabled{false};
std::mutex g_capture_mutex;
std::vector<CapturedReport> g_captured_reports;
bool g_capture_truncated = false;

const char *report_type_to_string(const short type)
{
  switch (eReportType(type)) {
    case RPT_DEBUG:
      return "DEBUG";
    case RPT_INFO:
      return "INFO";
    case RPT_OPERATOR:
      return "OPERATOR";
    case RPT_PROPERTY:
      return "PROPERTY";
    case RPT_WARNING:
      return "WARNING";
    case RPT_ERROR:
      return "ERROR";
    case RPT_ERROR_INVALID_INPUT:
      return "ERROR_INVALID_INPUT";
    case RPT_ERROR_INVALID_CONTEXT:
      return "ERROR_INVALID_CONTEXT";
    case RPT_ERROR_OUT_OF_MEMORY:
      return "ERROR_OUT_OF_MEMORY";
    default:
      return "UNKNOWN";
  }
}

/**
 * Copy all reports from `reports` under `reports->lock` only (never holding `g_capture_mutex`).
 * When `clear_source` is true, also frees and clears `reports->list` inside the same lock
 * so concurrent job threads cannot lose reports between copy and clear.
 */
std::vector<CapturedReport> copy_reports_from_list(ReportList *reports,
                                                   const char *source,
                                                   const bool clear_source)
{
  std::vector<CapturedReport> batch;
  if (reports == nullptr) {
    return batch;
  }

  std::unique_lock<std::mutex> report_lock;
  if (reports->lock != nullptr) {
    report_lock = std::unique_lock<std::mutex>(*reports->lock);
  }

  const char *src = source ? source : "";
  for (const Report &report : reports->list) {
    if (batch.size() >= kMaxCapturedReports) {
      break;
    }
    CapturedReport entry;
    entry.type = report_type_to_string(report.type);
    entry.message = report.message ? report.message : "";
    entry.source = src;
    entry.session_uid = report.session_uid;
    batch.push_back(std::move(entry));
  }

  if (clear_source) {
    Report *report = reports->list.first();
    while (report != nullptr) {
      Report *report_next = report->next;
      MEM_delete(report->message);
      MEM_delete(report);
      report = report_next;
    }
    reports->list.clear_no_delete();
  }

  return batch;
}

void append_batch_to_buffer(std::vector<CapturedReport> &&batch)
{
  if (batch.empty()) {
    return;
  }
  std::scoped_lock lock(g_capture_mutex);
  if (!g_capture_enabled.load(std::memory_order_acquire)) {
    return;
  }
  for (CapturedReport &entry : batch) {
    if (g_captured_reports.size() >= kMaxCapturedReports) {
      g_capture_truncated = true;
      break;
    }
    g_captured_reports.push_back(std::move(entry));
  }
}

PyObject *bpy_report_capture_set(PyObject * /*self*/, PyObject *args)
{
  int enabled = 0;
  if (!PyArg_ParseTuple(args, "p:_blinder_report_capture_set", &enabled)) {
    return nullptr;
  }

  const bool prev = g_capture_enabled.exchange(enabled != 0, std::memory_order_acq_rel);
  if (!enabled) {
    std::scoped_lock lock(g_capture_mutex);
    g_captured_reports.clear();
    g_capture_truncated = false;
  }
  return PyBool_FromLong(prev ? 1 : 0);
}

PyObject *bpy_report_capture_drain(PyObject * /*self*/, PyObject * /*args*/)
{
  /* Atomically copy & clear WM reports first (under `wm_reports->lock` only, no nested locks). */
  std::vector<CapturedReport> wm_batch;
  if (bContext *C = BPY_context_get()) {
    if (ReportList *wm_reports = CTX_wm_reports(C)) {
      wm_batch = copy_reports_from_list(wm_reports, "wm", true);
    }
  }

  std::vector<CapturedReport> drained;
  bool was_truncated = false;
  {
    std::scoped_lock lock(g_capture_mutex);
    drained.swap(g_captured_reports);
    was_truncated = g_capture_truncated;
    g_capture_truncated = false;
  }

  for (CapturedReport &entry : wm_batch) {
    if (drained.size() >= kMaxCapturedReports) {
      was_truncated = true;
      break;
    }
    drained.push_back(std::move(entry));
  }

  if (was_truncated) {
    CapturedReport notice;
    notice.type = "WARNING";
    notice.message = "Blinder report capture buffer limit reached; additional reports omitted.";
    notice.source = "blinder.report_capture";
    notice.session_uid = 0;
    drained.push_back(std::move(notice));
  }

  PyObject *py_list = PyList_New(Py_ssize_t(drained.size()));
  if (py_list == nullptr) {
    return nullptr;
  }

  for (size_t i = 0; i < drained.size(); i++) {
    const CapturedReport &entry = drained[i];
    PyObject *item = Py_BuildValue(
        "{s:s,s:s,s:s,s:i}",
        "type",
        entry.type.c_str(),
        "message",
        entry.message.c_str(),
        "source",
        entry.source.c_str(),
        "session_uid",
        entry.session_uid);
    if (item == nullptr) {
      Py_DECREF(py_list);
      return nullptr;
    }
    PyList_SET_ITEM(py_list, Py_ssize_t(i), item);
  }
  return py_list;
}

}  // namespace

void BPY_report_capture_record(const ReportList *reports, const char *source)
{
  if (!g_capture_enabled.load(std::memory_order_acquire) || reports == nullptr) {
    return;
  }
  try {
    /* `copy_reports_from_list` does not mutate `reports` when `clear_source == false`. */
    std::vector<CapturedReport> batch = copy_reports_from_list(
        const_cast<ReportList *>(reports), source, false);
    append_batch_to_buffer(std::move(batch));
  }
  catch (const std::bad_alloc &) {
    std::scoped_lock lock(g_capture_mutex);
    g_capture_truncated = true;
  }
}

PyMethodDef BPY_report_capture_set_def = {
    "_blinder_report_capture_set",
    bpy_report_capture_set,
    METH_VARARGS,
    "Enable or disable Blinder structured ReportList capture.",
};

PyMethodDef BPY_report_capture_drain_def = {
    "_blinder_report_capture_drain",
    bpy_report_capture_drain,
    METH_NOARGS,
    "Drain and clear all captured operator and window-manager reports as a list of dicts.",
};

}  // namespace blinder

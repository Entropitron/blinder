/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Lightweight thread-safe ReportList capture for Blinder's persistent headless worker.
 */

#pragma once

#include <Python.h>

namespace blender {

struct ReportList;

/**
 * Record all reports currently in `reports` into Blinder's capture buffer when capture is active.
 * Fast no-op (single relaxed atomic load) when capture is disabled.
 */
void BPY_report_capture_record(const ReportList *reports, const char *source);

extern PyMethodDef BPY_report_capture_set_def;
extern PyMethodDef BPY_report_capture_drain_def;

}  // namespace blender

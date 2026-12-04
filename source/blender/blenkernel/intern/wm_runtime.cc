/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLK_report.hh"
#include "BLK_undo_system.hh"
#include "BLK_wm_runtime.hh"

#include "BLD_ghash.hh"
#include "BLD_listbase.hh"

#include "WM_api.hh"

#include "WM_message.hh"

namespace blinder::bke {

WindowManagerRuntime::WindowManagerRuntime()
{
  BLK_reports_init(&this->reports, RPT_STORE);
}

WindowManagerRuntime::~WindowManagerRuntime()
{
  BLK_reports_free(&this->reports);

  this->notifier_queue.free_no_destruct();

  while (wmOperator *op = static_cast<wmOperator *>(BLD_pophead(&this->operators))) {
    WM_operator_free(op);
  }

  this->paintcursors.free_no_destruct();

  /* NOTE(@ideasman42): typically timers are associated with windows and timers will have been
   * freed when the windows are removed. However timers can be created which don't have windows
   * and in this case it's necessary to free them on exit, see: #109953. */
  while (wmTimer *timer = static_cast<wmTimer *>(BLD_pophead(&this->timers))) {
    WM_event_timer_free_data(timer);
    MEM_delete(timer);
  }

  while (wmKeyConfig *keyconf = static_cast<wmKeyConfig *>(BLD_pophead(&this->keyconfigs))) {
    WM_keyconfig_free(keyconf);
  }

  WM_drag_free_list(&this->drags);

  if (this->undo_stack) {
    BLK_undosys_stack_destroy(this->undo_stack);
  }

  if (this->message_bus != nullptr) {
    WM_msgbus_destroy(this->message_bus);
  }
}

WindowRuntime::~WindowRuntime()
{
#ifdef WITH_INPUT_IME
  /* May be null. */
  MEM_delete(this->ime_data);
#endif
  /** The event_queue should be freed when the window is freed. */
  BLD_assert(this->event_queue.is_empty());
}

}  // namespace blinder::bke

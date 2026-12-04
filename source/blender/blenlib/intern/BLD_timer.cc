/* SPDX-FileCopyrightText: 2018 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#include "BLD_timer.hh"
#include "BLD_listbase.hh"
#include "BLD_time.hh"

#include "MEM_guardedalloc.h"

namespace blinder {

#define GET_TIME() BLD_time_now_seconds()

struct TimedFunction {
  TimedFunction *next, *prev;
  BLD_timer_func func;
  BLD_timer_data_free user_data_free;
  void *user_data;
  double next_time;
  uintptr_t uuid;
  bool tag_removal;
  bool persistent;
};

struct TimerContainer {
  ListBaseT<TimedFunction> funcs;
};

static TimerContainer GlobalTimer = {{nullptr}};

void BLD_timer_register(uintptr_t uuid,
                        BLD_timer_func func,
                        void *user_data,
                        BLD_timer_data_free user_data_free,
                        double first_interval,
                        bool persistent)
{
  TimedFunction *timed_func = MEM_new_zeroed<TimedFunction>(__func__);
  timed_func->func = func;
  timed_func->user_data_free = user_data_free;
  timed_func->user_data = user_data;
  timed_func->next_time = GET_TIME() + first_interval;
  timed_func->tag_removal = false;
  timed_func->persistent = persistent;
  timed_func->uuid = uuid;

  BLD_addtail(&GlobalTimer.funcs, timed_func);
}

static void clear_user_data(TimedFunction *timed_func)
{
  if (timed_func->user_data_free) {
    timed_func->user_data_free(timed_func->uuid, timed_func->user_data);
    timed_func->user_data_free = nullptr;
  }
}

bool BLD_timer_unregister(uintptr_t uuid)
{
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (timed_func.uuid == uuid && !timed_func.tag_removal) {
      timed_func.tag_removal = true;
      clear_user_data(&timed_func);
      return true;
    }
  }
  return false;
}

bool BLD_timer_is_registered(uintptr_t uuid)
{
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (timed_func.uuid == uuid && !timed_func.tag_removal) {
      return true;
    }
  }
  return false;
}

static void execute_functions_if_necessary()
{
  double current_time = GET_TIME();

  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (timed_func.tag_removal) {
      continue;
    }
    if (timed_func.next_time > current_time) {
      continue;
    }

    double ret = timed_func.func(timed_func.uuid, timed_func.user_data);

    if (ret < 0) {
      timed_func.tag_removal = true;
    }
    else {
      timed_func.next_time = current_time + ret;
    }
  }
}

static void remove_tagged_functions()
{
  for (TimedFunction *timed_func = GlobalTimer.funcs.first(); timed_func;) {
    TimedFunction *next = timed_func->next;
    if (timed_func->tag_removal) {
      clear_user_data(timed_func);
      BLD_freelinkN(&GlobalTimer.funcs, timed_func);
    }
    timed_func = next;
  }
}

void BLD_timer_execute()
{
  execute_functions_if_necessary();
  remove_tagged_functions();
}

void BLD_timer_free()
{
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    timed_func.tag_removal = true;
  }

  remove_tagged_functions();
}

static void remove_non_persistent_functions()
{
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (!timed_func.persistent) {
      timed_func.tag_removal = true;
    }
  }
}

void BLD_timer_on_file_load()
{
  remove_non_persistent_functions();
}

}  // namespace blinder

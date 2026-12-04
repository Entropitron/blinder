/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLI_listbase.hh"

#include "BLK_callbacks.hh"

#include "MEM_guardedalloc.h"

#include "BLR_access.hh"
#include "BLR_prototypes.hh"

namespace blinder {

static ListBaseT<bCallbackFuncStore> callback_slots[BLK_CB_EVT_TOT] = {{nullptr}};

static bool callbacks_initialized = false;

#define ASSERT_CALLBACKS_INITIALIZED() \
  BLI_assert_msg(callbacks_initialized, \
                 "Callbacks should be initialized with BLK_callback_global_init() before using " \
                 "the callback system.")

void BLK_callback_exec(Main *bmain, PointerRNA **pointers, const int pointers_num, eCbEvent evt)
{
  ASSERT_CALLBACKS_INITIALIZED();

  /* Use mutable iteration so handlers are able to remove themselves. */
  ListBaseT<bCallbackFuncStore> *lb = &callback_slots[evt];
  for (bCallbackFuncStore &funcstore : lb->items_mutable()) {
    funcstore.func(bmain, pointers, pointers_num, funcstore.arg);
  }
}

void BLK_callback_exec_null(Main *bmain, eCbEvent evt)
{
  BLK_callback_exec(bmain, nullptr, 0, evt);
}

void BLK_callback_exec_id(Main *bmain, ID *id, eCbEvent evt)
{
  PointerRNA id_ptr = BLR_id_pointer_create(id);

  PointerRNA *pointers[1] = {&id_ptr};

  BLK_callback_exec(bmain, pointers, ARRAY_SIZE(pointers), evt);
}

void BLK_callback_exec_id_depsgraph(Main *bmain, ID *id, Depsgraph *depsgraph, eCbEvent evt)
{
  PointerRNA id_ptr = BLR_id_pointer_create(id);

  PointerRNA depsgraph_ptr = BLR_pointer_create_discrete(nullptr, BLR_Depsgraph, depsgraph);

  PointerRNA *pointers[2] = {&id_ptr, &depsgraph_ptr};

  BLK_callback_exec(bmain, pointers, ARRAY_SIZE(pointers), evt);
}

void BLK_callback_exec_boolean(Main *bmain, bool value, eCbEvent evt)
{
  PrimitiveBooleanRNA data = {};
  data.value = value;
  PointerRNA boolean_ptr = BLR_pointer_create_discrete(nullptr, BLR_PrimitiveBoolean, &data);

  PointerRNA *pointers[1] = {&boolean_ptr};

  BLK_callback_exec(bmain, pointers, ARRAY_SIZE(pointers), evt);
}

void BLK_callback_exec_string(Main *bmain, const char *str, eCbEvent evt)
{
  PrimitiveStringRNA data = {nullptr};
  data.value = str;
  PointerRNA str_ptr = BLR_pointer_create_discrete(nullptr, BLR_PrimitiveString, &data);

  PointerRNA *pointers[1] = {&str_ptr};

  BLK_callback_exec(bmain, pointers, ARRAY_SIZE(pointers), evt);
}

void BLK_callback_add(bCallbackFuncStore *funcstore, eCbEvent evt)
{
  ASSERT_CALLBACKS_INITIALIZED();
  ListBaseT<bCallbackFuncStore> *lb = &callback_slots[evt];
  BLI_addtail(lb, funcstore);
}

void BLK_callback_remove(bCallbackFuncStore *funcstore, eCbEvent evt)
{
  /* The callback may have already been removed by BLK_callback_global_finalize(), for
   * example when removing callbacks in response to a BLK_blender_atexit_register callback
   * function. `BLK_blender_atexit()` runs after `BLK_callback_global_finalize()`. */
  if (!callbacks_initialized) {
    return;
  }

  ListBaseT<bCallbackFuncStore> *lb = &callback_slots[evt];

  /* Be noisy about potential programming errors. */
  BLI_assert_msg(BLI_findindex(lb, funcstore) != -1, "To-be-removed callback not found");

  BLI_remlink(lb, funcstore);

  if (funcstore->alloc) {
    MEM_delete(funcstore);
  }
}

void BLK_callback_global_init()
{
  callbacks_initialized = true;
}

void BLK_callback_global_finalize()
{
  for (int evt_i = 0; evt_i < BLK_CB_EVT_TOT; evt_i++) {
    const eCbEvent evt = eCbEvent(evt_i);
    ListBaseT<bCallbackFuncStore> *lb = &callback_slots[evt];
    bCallbackFuncStore *funcstore;
    bCallbackFuncStore *funcstore_next;
    for (funcstore = lb->first(); funcstore; funcstore = funcstore_next) {
      funcstore_next = funcstore->next;
      BLK_callback_remove(funcstore, evt);
    }
  }

  callbacks_initialized = false;
}

}  // namespace blinder

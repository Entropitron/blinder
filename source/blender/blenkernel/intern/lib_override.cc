/* SPDX-FileCopyrightText: 2016 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Library override create/resync/update is unused in headless Blinder.
 * ID copy/free/clear and blend read/write of override structs stay intact.
 */

#include <optional>

#include "MEM_guardedalloc.h"

#include "BLD_ID.h"

#include "BLD_listbase.hh"
#include "BLD_map.hh"
#include "BLD_string.hh"
#include "BLD_utildefines.hh"

#include "BLK_idtype.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_override.hh"

#include "BLR_access.hh"
#include "BLR_path.hh"

namespace blinder {

struct IDOverrideLibraryRuntime {
  std::optional<Map<StringRefNull, IDOverrideLibraryProperty *>> rna_path_to_override_properties =
      std::nullopt;
  IDOverrideLibraryTag tag = IDOverrideLibraryTag(0);
};

namespace bke::liboverride {

bool is_auto_resync_enabled()
{
  return false;
}

}  // namespace bke::liboverride

static void lib_override_library_property_operation_copy(
    IDOverrideLibraryPropertyOperation *opop_dst, IDOverrideLibraryPropertyOperation *opop_src)
{
  if (opop_src->subitem_reference_name) {
    opop_dst->subitem_reference_name = BLD_strdup(opop_src->subitem_reference_name);
  }
  if (opop_src->subitem_local_name) {
    opop_dst->subitem_local_name = BLD_strdup(opop_src->subitem_local_name);
  }
  if (opop_src->label) {
    opop_dst->label = BLD_strdup(opop_src->label);
  }
  if (opop_src->tooltip) {
    opop_dst->tooltip = BLD_strdup(opop_src->tooltip);
  }
}

static void lib_override_library_property_operation_clear(IDOverrideLibraryPropertyOperation *opop)
{
  MEM_SAFE_DELETE(opop->subitem_reference_name);
  MEM_SAFE_DELETE(opop->subitem_local_name);
  MEM_SAFE_DELETE(opop->label);
  MEM_SAFE_DELETE(opop->tooltip);
}

static void lib_override_library_property_copy(IDOverrideLibraryProperty *op_dst,
                                               IDOverrideLibraryProperty *op_src)
{
  op_dst->rna_path = BLD_strdup(op_src->rna_path);
  BLD_duplicatelist(&op_dst->operations, &op_src->operations);
  for (IDOverrideLibraryPropertyOperation *opop_dst = op_dst->operations.first(),
                                          *opop_src = op_src->operations.first();
       opop_dst;
       opop_dst = opop_dst->next, opop_src = opop_src->next)
  {
    lib_override_library_property_operation_copy(opop_dst, opop_src);
  }
}

static void lib_override_library_property_clear(IDOverrideLibraryProperty *op)
{
  MEM_SAFE_DELETE(op->rna_path);
  for (IDOverrideLibraryPropertyOperation &opop : op->operations) {
    lib_override_library_property_operation_clear(&opop);
  }
  op->operations.free_no_destruct();
}

BLD_INLINE const IDOverrideLibrary *BLK_lib_override_library_get(const Main * /*bmain*/,
                                                                 const ID *id,
                                                                 const ID * /*owner_id_hint*/,
                                                                 const ID **r_owner_id)
{
  if (id->flag & ID_FLAG_EMBEDDED_DATA_LIB_OVERRIDE) {
    const ID *owner_id = BLK_id_owner_get(const_cast<ID *>(id));
    if (r_owner_id != nullptr) {
      *r_owner_id = owner_id;
    }
    return owner_id ? owner_id->override_library : nullptr;
  }
  if (r_owner_id != nullptr) {
    *r_owner_id = id;
  }
  return id->override_library;
}

IDOverrideLibrary *BLK_lib_override_library_get(Main *bmain,
                                                ID *id,
                                                ID *owner_id_hint,
                                                ID **r_owner_id)
{
  return const_cast<IDOverrideLibrary *>(
      BLK_lib_override_library_get(const_cast<const Main *>(bmain),
                                   const_cast<const ID *>(id),
                                   const_cast<const ID *>(owner_id_hint),
                                   const_cast<const ID **>(r_owner_id)));
}

IDOverrideLibrary *BLK_lib_override_library_init(ID *local_id, ID *reference_id)
{
  local_id->override_library = MEM_new<IDOverrideLibrary>(__func__);
  local_id->override_library->reference = reference_id;
  if (reference_id) {
    id_us_plus(local_id->override_library->reference);
  }
  local_id->tag &= ~ID_TAG_LIBOVERRIDE_REFOK;
  local_id->override_library->flag |= LIBOVERRIDE_FLAG_SYSTEM_DEFINED;
  return local_id->override_library;
}

void BLK_lib_override_library_copy(ID *dst_id, const ID *src_id, const bool do_full_copy)
{
  if (dst_id->override_library != nullptr) {
    if (src_id->override_library == nullptr) {
      BLK_lib_override_library_free(&dst_id->override_library, true);
      return;
    }
    BLK_lib_override_library_clear(dst_id->override_library, true);
  }
  else if (src_id->override_library == nullptr) {
    return;
  }
  else {
    BLK_lib_override_library_init(dst_id, nullptr);
  }

  dst_id->override_library->reference = src_id->override_library->reference;
  id_us_plus(dst_id->override_library->reference);
  dst_id->override_library->hierarchy_root = src_id->override_library->hierarchy_root;
  dst_id->override_library->flag = src_id->override_library->flag;

  if (do_full_copy) {
    BLD_duplicatelist(&dst_id->override_library->properties, &src_id->override_library->properties);
    for (IDOverrideLibraryProperty *op_dst = dst_id->override_library->properties.first(),
                                   *op_src = src_id->override_library->properties.first();
         op_dst;
         op_dst = op_dst->next, op_src = op_src->next)
    {
      lib_override_library_property_copy(op_dst, op_src);
    }
  }
  dst_id->tag &= ~ID_TAG_LIBOVERRIDE_REFOK;
}

void BLK_lib_override_library_clear(IDOverrideLibrary *liboverride, const bool do_id_user)
{
  if (liboverride->runtime && liboverride->runtime->rna_path_to_override_properties) {
    liboverride->runtime->rna_path_to_override_properties->clear();
  }
  for (IDOverrideLibraryProperty &op : liboverride->properties) {
    lib_override_library_property_clear(&op);
  }
  liboverride->properties.free_no_destruct();
  if (do_id_user) {
    id_us_min(liboverride->reference);
  }
}

void BLK_lib_override_library_free(IDOverrideLibrary **liboverride, const bool do_id_user)
{
  if ((*liboverride)->runtime != nullptr) {
    MEM_SAFE_DELETE((*liboverride)->runtime);
  }
  BLK_lib_override_library_clear(*liboverride, do_id_user);
  MEM_delete(*liboverride);
  *liboverride = nullptr;
}

void BLK_lib_override_library_tag_set(IDOverrideLibrary &liboverride,
                                      const IDOverrideLibraryTag tag,
                                      const bool value)
{
  if (liboverride.runtime == nullptr) {
    liboverride.runtime = MEM_new<IDOverrideLibraryRuntime>(__func__);
  }
  if (value) {
    liboverride.runtime->tag |= tag;
  }
  else {
    liboverride.runtime->tag &= ~tag;
  }
}

bool BLK_lib_override_library_is_user_edited(const ID * /*id*/) { return false; }

bool BLK_lib_override_library_is_system_defined(const Main *bmain, const ID *id)
{
  const IDOverrideLibrary *liboverride = BLK_lib_override_library_get(
      bmain, const_cast<ID *>(id), nullptr, nullptr);
  return liboverride && (liboverride->flag & LIBOVERRIDE_FLAG_SYSTEM_DEFINED);
}

bool BLK_lib_override_library_property_is_animated(const ID * /*id*/,
                                                   const IDOverrideLibraryProperty * /*liboverride_prop*/,
                                                   const PropertyRNA * /*override_rna_prop*/,
                                                   const int /*rnaprop_index*/)
{
  return false;
}

bool BLK_lib_override_library_is_hierarchy_leaf(Main * /*bmain*/, ID * /*id*/) { return true; }

void BLK_lib_override_id_tag_on_deg_tag_from_user(ID * /*id*/) {}

ID *BLK_lib_override_library_create_from_id(Main * /*bmain*/,
                                            ID * /*reference_id*/,
                                            bool /*do_tagged_remap*/)
{
  return nullptr;
}

bool BLK_lib_override_library_create_from_tag(Main * /*bmain*/,
                                              Library * /*owner_library*/,
                                              const ID * /*id_root_reference*/,
                                              ID * /*id_hierarchy_root*/,
                                              const ID * /*id_hierarchy_root_reference*/,
                                              bool /*do_no_main*/,
                                              const bool /*do_fully_editable*/)
{
  return false;
}

bool BLK_lib_override_library_create(Main * /*bmain*/,
                                     Scene * /*scene*/,
                                     ViewLayer * /*view_layer*/,
                                     Library * /*owner_library*/,
                                     ID * /*id_root_reference*/,
                                     ID * /*id_hierarchy_root_reference*/,
                                     ID * /*id_instance_hint*/,
                                     ID **r_id_root_override,
                                     const bool /*do_fully_editable*/)
{
  if (r_id_root_override) {
    *r_id_root_override = nullptr;
  }
  return false;
}

void BLK_lib_override_library_main_hierarchy_root_ensure(
    Main * /*bmain*/,
    LibOverride_HierarchyRoot_ValidateOptions /*options*/,
    ReportList * /*reports*/)
{
}

bool BLK_lib_override_library_resync(Main * /*bmain*/,
                                     Scene * /*scene*/,
                                     ViewLayer * /*view_layer*/,
                                     ID * /*id_root*/,
                                     Collection * /*override_resync_residual_storage*/,
                                     bool /*do_hierarchy_enforce*/,
                                     BlendFileReadReport * /*reports*/)
{
  return false;
}

void BLK_lib_override_library_main_resync(Main * /*bmain*/,
                                          const Map<Library *, Library *> * /*new_to_old_libraries_map*/,
                                          Scene * /*scene*/,
                                          ViewLayer * /*view_layer*/,
                                          BlendFileReadReport * /*reports*/)
{
}

void BLK_lib_override_library_delete(Main * /*bmain*/, ID * /*id_root*/) {}

void BLK_lib_override_flag_subdata_local(ID & /*id*/) {}

void BLK_lib_override_library_make_local(Main * /*bmain*/, ID *id)
{
  if (id->override_library) {
    BLK_lib_override_library_free(&id->override_library, true);
  }
}

IDOverrideLibraryProperty *BLK_lib_override_library_property_find(IDOverrideLibrary *liboverride,
                                                                  const char *rna_path)
{
  if (!liboverride || !rna_path) {
    return nullptr;
  }
  for (IDOverrideLibraryProperty &prop : liboverride->properties) {
    if (prop.rna_path && STREQ(prop.rna_path, rna_path)) {
      return &prop;
    }
  }
  return nullptr;
}

IDOverrideLibraryProperty *BLK_lib_override_library_property_get(IDOverrideLibrary *liboverride,
                                                                 const char *rna_path,
                                                                 bool *r_created)
{
  if (r_created) {
    *r_created = false;
  }
  if (IDOverrideLibraryProperty *found = BLK_lib_override_library_property_find(liboverride,
                                                                                rna_path))
  {
    return found;
  }
  IDOverrideLibraryProperty *prop = MEM_new<IDOverrideLibraryProperty>(__func__);
  prop->rna_path = BLD_strdup(rna_path);
  BLD_addtail(&liboverride->properties, prop);
  if (r_created) {
    *r_created = true;
  }
  return prop;
}

void BLK_lib_override_library_property_delete(IDOverrideLibrary *liboverride,
                                              IDOverrideLibraryProperty *liboverride_property)
{
  lib_override_library_property_clear(liboverride_property);
  BLD_freelinkN(&liboverride->properties, liboverride_property);
}

bool BLK_lib_override_library_property_search_and_delete(IDOverrideLibrary *liboverride,
                                                         const char *rna_path)
{
  IDOverrideLibraryProperty *prop = BLK_lib_override_library_property_find(liboverride, rna_path);
  if (!prop) {
    return false;
  }
  BLK_lib_override_library_property_delete(liboverride, prop);
  return true;
}

bool BLK_lib_override_library_property_rna_path_change(IDOverrideLibrary *liboverride,
                                                       const char *old_rna_path,
                                                       const char *new_rna_path)
{
  IDOverrideLibraryProperty *prop = BLK_lib_override_library_property_find(liboverride,
                                                                           old_rna_path);
  if (!prop) {
    return false;
  }
  MEM_SAFE_DELETE(prop->rna_path);
  prop->rna_path = BLD_strdup(new_rna_path);
  return true;
}

bool BLK_lib_override_rna_property_find(PointerRNA *idpoin,
                                        const IDOverrideLibraryProperty *library_prop,
                                        PointerRNA *r_override_poin,
                                        PropertyRNA **r_override_prop,
                                        int *r_index)
{
  return BLR_path_resolve_property_full(
      idpoin, library_prop->rna_path, r_override_poin, r_override_prop, r_index);
}

IDOverrideLibraryPropertyOperation *BLK_lib_override_library_property_operation_find(
    IDOverrideLibraryProperty * /*liboverride_property*/,
    const char * /*subitem_refname*/,
    const char * /*subitem_locname*/,
    const std::optional<const ID *> & /*subitem_refid*/,
    const std::optional<const ID *> & /*subitem_locid*/,
    int /*subitem_refindex*/,
    int /*subitem_locindex*/,
    bool /*strict*/,
    bool *r_strict)
{
  if (r_strict) {
    *r_strict = true;
  }
  return nullptr;
}

IDOverrideLibraryPropertyOperation *BLK_lib_override_library_property_operation_get(
    IDOverrideLibraryProperty *liboverride_property,
    eID_OverrideLib_Op operation,
    const char * /*subitem_refname*/,
    const char * /*subitem_locname*/,
    const std::optional<ID *> & /*subitem_refid*/,
    const std::optional<ID *> & /*subitem_locid*/,
    int /*subitem_refindex*/,
    int /*subitem_locindex*/,
    bool /*strict*/,
    bool *r_strict,
    bool *r_created)
{
  if (r_strict) {
    *r_strict = true;
  }
  IDOverrideLibraryPropertyOperation *op = MEM_new<IDOverrideLibraryPropertyOperation>(__func__);
  op->operation = operation;
  BLD_addtail(&liboverride_property->operations, op);
  if (r_created) {
    *r_created = true;
  }
  return op;
}

void BLK_lib_override_library_property_operation_delete(
    IDOverrideLibraryProperty *liboverride_property,
    IDOverrideLibraryPropertyOperation *liboverride_property_operation)
{
  lib_override_library_property_operation_clear(liboverride_property_operation);
  BLD_freelinkN(&liboverride_property->operations, liboverride_property_operation);
}

bool BLK_lib_override_library_property_operation_operands_validate(
    IDOverrideLibraryPropertyOperation * /*liboverride_property_operation*/,
    PointerRNA * /*ptr_dst*/,
    PointerRNA * /*ptr_src*/,
    PointerRNA * /*ptr_storage*/,
    PropertyRNA * /*prop_dst*/,
    PropertyRNA * /*prop_src*/,
    PropertyRNA * /*prop_storage*/)
{
  return true;
}

void BLK_lib_override_library_property_operation_ui_info_set(
    IDOverrideLibraryPropertyOperation &liboverride_property_operation,
    StringRefNull label,
    StringRefNull tooltip)
{
  MEM_SAFE_DELETE(liboverride_property_operation.label);
  liboverride_property_operation.label = BLD_strdup(label.c_str());
  MEM_SAFE_DELETE(liboverride_property_operation.tooltip);
  liboverride_property_operation.tooltip = BLD_strdup(tooltip.c_str());
}

bool IDOverrideLibraryPropertyOperation::operator==(
    const IDOverrideLibraryPropertyOperation &b) const
{
  return (this->operation == b.operation) && (this->flag == b.flag) &&
         (this->subitem_reference_id == b.subitem_reference_id) &&
         (this->subitem_local_id == b.subitem_local_id) &&
         (this->subitem_reference_index == b.subitem_reference_index) &&
         (this->subitem_local_index == b.subitem_local_index);
}

void BLK_lib_override_library_validate(Main * /*bmain*/, ID * /*id*/, ReportList * /*reports*/) {}
void BLK_lib_override_library_main_validate(Main * /*bmain*/, ReportList * /*reports*/) {}

bool BLK_lib_override_library_status_check_local(Main * /*bmain*/, ID * /*local*/) { return true; }
bool BLK_lib_override_library_status_check_reference(Main * /*bmain*/, ID * /*local*/)
{
  return true;
}

void BLK_lib_override_library_operations_create(Main * /*bmain*/,
                                                ID * /*local*/,
                                                int * /*r_report_flags*/)
{
}
void BLK_lib_override_library_main_operations_create(Main * /*bmain*/,
                                                     bool /*force_auto*/,
                                                     int * /*r_report_flags*/)
{
}
void BLK_lib_override_library_operations_restore(Main * /*bmain*/,
                                                 ID * /*local*/,
                                                 int * /*r_report_flags*/)
{
}
void BLK_lib_override_library_main_operations_restore(Main * /*bmain*/, int * /*r_report_flags*/) {}

void BLK_lib_override_library_id_reset(Main * /*bmain*/,
                                       ID * /*id_root*/,
                                       bool /*do_reset_system_override*/)
{
}
void BLK_lib_override_library_id_hierarchy_reset(Main * /*bmain*/,
                                                 ID * /*id_root*/,
                                                 bool /*do_reset_system_override*/)
{
}

void BLK_lib_override_library_operations_tag(IDOverrideLibraryProperty * /*liboverride_property*/,
                                             eID_OverrideLib_PropTag /*tag*/,
                                             bool /*do_set*/)
{
}
void BLK_lib_override_library_properties_tag(IDOverrideLibrary * /*liboverride*/,
                                             eID_OverrideLib_PropTag /*tag*/,
                                             bool /*do_set*/)
{
}
void BLK_lib_override_library_main_tag(Main * /*bmain*/,
                                       eID_OverrideLib_PropTag /*tag*/,
                                       bool /*do_set*/)
{
}

void BLK_lib_override_library_id_unused_cleanup(ID * /*local*/) {}
void BLK_lib_override_library_main_unused_cleanup(Main * /*bmain*/) {}

void BLK_lib_override_library_update(Main * /*bmain*/, ID * /*local*/) {}
void BLK_lib_override_library_main_update(Main * /*bmain*/) {}

bool BLK_lib_override_library_id_is_user_deletable(Main * /*bmain*/, ID * /*id*/) { return true; }

StringRefNull BLK_lib_override_operation_as_string(const eID_OverrideLib_Op operation)
{
  switch (operation) {
    case LIBOVERRIDE_OP_NOOP:
      return "NoOp";
    case LIBOVERRIDE_OP_REPLACE:
      return "Replace";
    case LIBOVERRIDE_OP_ADD:
      return "Add";
    case LIBOVERRIDE_OP_SUBTRACT:
      return "Subtract";
    case LIBOVERRIDE_OP_MULTIPLY:
      return "Multiply";
    case LIBOVERRIDE_OP_INSERT_AFTER:
      return "Insert After";
    case LIBOVERRIDE_OP_INSERT_BEFORE:
      return "Insert Before";
    case LIBOVERRIDE_OP_CUSTOM:
      return "Custom";
  }
  return "Unknown";
}

void BLK_lib_override_debug_print(IDOverrideLibrary * /*liboverride*/, const char * /*intro_txt*/) {}

}  // namespace blinder

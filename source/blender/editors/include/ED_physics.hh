/* SPDX-FileCopyrightText: 2007 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editors
 */

#pragma once

namespace blinder {

struct Main;
struct Object;
struct ReportList;
struct Scene;

enum eRigidBodyCon_Type : short;
enum eRigidBodyOb_Type : short;

bool ED_rigidbody_object_add(
    Main *bmain, Scene *scene, Object *ob, eRigidBodyOb_Type type, ReportList *reports);
void ED_rigidbody_object_remove(Main *bmain, Scene *scene, Object *ob);

bool ED_rigidbody_constraint_add(
    Main *bmain, Scene *scene, Object *ob, eRigidBodyCon_Type type, ReportList *reports);
void ED_rigidbody_constraint_remove(Main *bmain, Scene *scene, Object *ob);

void ED_operatortypes_rigidbody();
void ED_operatortypes_fluid();

}  // namespace blinder

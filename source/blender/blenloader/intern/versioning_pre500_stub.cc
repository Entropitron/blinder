/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blenloader
 *
 * File upgrades from before 5.0 are not applied. Current files still run the
 * 5.0 and later passes.
 */

#include "readfile.hh"

namespace blinder {

void blo_do_versions_pre250(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_250(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_260(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_270(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_280(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_290(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_300(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_400(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_401(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_402(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_403(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_404(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}
void blo_do_versions_405(FileData * /*fd*/, Library * /*lib*/, Main * /*bmain*/) {}

void do_versions_after_linking_250(Main * /*bmain*/) {}
void do_versions_after_linking_260(Main * /*bmain*/) {}
void do_versions_after_linking_270(Main * /*bmain*/) {}
void do_versions_after_linking_280(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_290(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_300(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_400(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_401(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_402(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_403(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_404(FileData * /*fd*/, Main * /*bmain*/) {}
void do_versions_after_linking_405(FileData * /*fd*/, Main * /*bmain*/) {}

}  // namespace blinder

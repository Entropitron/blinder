/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "description.hh"

#include "BLD_utildefines.hh"

namespace blinder::ocio {

std::string cleanup_description(const StringRef description)
{
  if (description.is_empty()) {
    return "";
  }

  std::string result = description.trim("\r\n");

  for (char &ch : result) {
    if (ELEM(ch, '\r', '\n')) {
      ch = ' ';
    }
  }

  return result;
}

}  // namespace blinder::ocio

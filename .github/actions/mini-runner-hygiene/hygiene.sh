#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Self-hosted mini runner hygiene that must run before actions/checkout.
# Drops a leftover partial or sparse checkout, optionally removes a leftover
# lib/macos_arm64 clone, and clears unscoped http.extraheader left by a
# cancelled LFS pull.
#
# Usage: hygiene.sh WORKSPACE [REMOVE_MACOS_LIBS]
# REMOVE_MACOS_LIBS is "true" or "false" (default false).

set -euo pipefail

ws="${1:-}"
remove_macos_libs="${2:-false}"
action_path="$(cd "$(dirname "$0")" && pwd)"

if [ "${RUNNER_ENVIRONMENT:-}" = "self-hosted" ]; then
  bash "${action_path}/reset_partial_checkout.sh" "${ws}"
fi

if [ "${remove_macos_libs}" = "true" ]; then
  rm -rf "${ws}/lib/macos_arm64"
fi

if [ "${RUNNER_ENVIRONMENT:-}" = "self-hosted" ]; then
  if [ -d "${ws}/.git" ]; then
    git -C "${ws}" config --local --unset-all http.extraheader || true
    git -C "${ws}" config --local --unset-all http.https://github.com/.extraheader || true
  fi
fi

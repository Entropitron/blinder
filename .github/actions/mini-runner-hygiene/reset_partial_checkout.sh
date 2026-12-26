#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Drop a self-hosted runner workspace that actions/checkout cannot reuse.
# A partial clone, a sparse checkout, or a corrupt leftover promisor clone
# makes `git lfs fetch` fail with "Could not scan for Git LFS files".
# A normal or shallow clone is left in place so the next checkout can fetch
# into it. The workspace directory itself is never removed.
#
# Usage: reset_partial_checkout.sh WORKSPACE
# Prints "kept" or "reset: REASON". Refuses "/", a home directory, and any
# path that is not at least two levels below the filesystem root.

set -euo pipefail

ws="${1:-}"

keep() {
  printf 'kept\n'
  exit 0
}

if [ -z "${ws}" ] || [ "${ws}" = "/" ] || [ ! -d "${ws}" ]; then
  keep
fi
if [ -n "${HOME:-}" ] && [ "${ws}" = "${HOME}" ]; then
  keep
fi
trimmed="${ws%/}"
case "${trimmed}" in
  /*/*) ;;
  *) keep ;;
esac

git_entry="${ws}/.git"
if [ ! -e "${git_entry}" ]; then
  keep
fi

reason=""
git_dir=""

if [ -L "${git_entry}" ]; then
  reason="symlink git dir"
elif [ -d "${git_entry}" ]; then
  git_dir="${git_entry}"
elif [ -f "${git_entry}" ]; then
  line="$(head -n 1 "${git_entry}" || true)"
  case "${line}" in
    "gitdir:"*)
      git_dir="${line#gitdir:}"
      git_dir="${git_dir#"${git_dir%%[![:space:]]*}"}"
      case "${git_dir}" in
        /*) ;;
        *) git_dir="${ws}/${git_dir}" ;;
      esac
      if [ ! -d "${git_dir}" ]; then
        reason="dangling gitdir"
      fi
      ;;
    *)
      reason="corrupt gitfile"
      ;;
  esac
else
  reason="corrupt git entry"
fi

config=""
if [ -z "${reason}" ]; then
  if [ ! -f "${git_dir}/HEAD" ] || [ ! -f "${git_dir}/config" ]; then
    reason="corrupt git dir"
  else
    config="$(tr '[:upper:]' '[:lower:]' < "${git_dir}/config" || true)"
  fi
fi

if [ -z "${reason}" ]; then
  if [ -e "${git_dir}/info/sparse-checkout" ]; then
    reason="sparse checkout"
  elif [[ "${config}" =~ sparsecheckout[[:space:]]*=[[:space:]]*true ]] \
    || [[ "${config}" =~ sparsecheckoutcone[[:space:]]*=[[:space:]]*true ]]; then
    reason="sparse checkout"
  elif [[ "${config}" =~ partialclone ]] \
    || [[ "${config}" =~ promisor[[:space:]]*=[[:space:]]*true ]] \
    || [[ "${config}" =~ partialclonefilter ]]; then
    reason="partial clone"
  else
    pack="${git_dir}/objects/pack"
    if [ -d "${pack}" ]; then
      for promisor in "${pack}"/*.promisor; do
        if [ -e "${promisor}" ]; then
          reason="promisor pack"
          break
        fi
      done
    fi
  fi
fi

if [ -z "${reason}" ]; then
  keep
fi

find "${ws}" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
printf 'reset: %s\n' "${reason}"

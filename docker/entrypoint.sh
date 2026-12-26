#!/bin/sh
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Headless OCI entrypoint. With no arguments, smoke-check the packaged binary:
#   blinder --help
#   smoke_test.py when that driver was staged beside the install
# Extra arguments are forwarded to the blinder binary.

set -eu

BIN="${BLINDER_BIN:-/opt/blinder/blinder}"
SMOKE="${BLINDER_SMOKE_TEST:-/opt/blinder/share/blinder-smoke/smoke_test.py}"

if [ ! -x "$BIN" ]; then
  echo "blinder binary is not present at ${BIN}" >&2
  echo "rebuild the image from a relocatable tarball or a local install tree" >&2
  exit 1
fi

if [ "$#" -eq 0 ]; then
  "$BIN" --help >/tmp/blinder-help.txt
  if ! grep -q "Usage: blender\|Usage: blinder\|Blinder" /tmp/blinder-help.txt; then
    echo "blinder --help did not print a usage banner" >&2
    cat /tmp/blinder-help.txt >&2
    exit 1
  fi
  echo "smoke: blinder --help ok"
  if [ -f "$SMOKE" ]; then
    python3 "$SMOKE" "$BIN"
    echo "smoke: smoke_test.py ok"
  else
    echo "smoke: smoke_test.py not staged; --help was the available check"
  fi
  exit 0
fi

exec "$BIN" "$@"

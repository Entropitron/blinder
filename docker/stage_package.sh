#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Stage a relocatable Blinder package for an OCI image build.
# Accepts a release tarball or an already-installed tree. Does not compile
# Blinder.
#
# Usage:
#   docker/stage_package.sh --tarball dist/blinder-VERSION-linux-x64.tar.gz
#   docker/stage_package.sh --install-dir ./install_agent
#   docker/stage_package.sh --tarball PATH --out docker/stage --checksum PATH.sha256

set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUT="${ROOT}/docker/stage"
TARBALL=""
INSTALL_DIR=""
CHECKSUM=""

usage() {
  cat <<'EOF'
Stage a relocatable Blinder tree for Docker/OCI builds.

  --tarball PATH       Relocatable .tar.gz produced by package_release.py
  --install-dir PATH   Local ninja install or unpacked relocatable tree
  --checksum PATH      Optional SHA-256 file (sha256sum format)
  --out DIR            Staging directory (default: docker/stage)
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --tarball)
      TARBALL="${2:-}"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="${2:-}"
      shift 2
      ;;
    --checksum)
      CHECKSUM="${2:-}"
      shift 2
      ;;
    --out)
      OUT="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -n "$TARBALL" ] && [ -n "$INSTALL_DIR" ]; then
  echo "pass only one of --tarball or --install-dir" >&2
  exit 2
fi
if [ -z "$TARBALL" ] && [ -z "$INSTALL_DIR" ]; then
  echo "need --tarball or --install-dir (image builds consume a package, not a source compile)" >&2
  exit 2
fi

sha256_check() {
  local archive="$1"
  local sumfile="$2"
  local expected actual
  expected="$(awk 'NF { print $1; exit }' "$sumfile")"
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$archive" | awk '{ print $1 }')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$archive" | awk '{ print $1 }')"
  else
    echo "sha256sum or shasum is required to verify $sumfile" >&2
    exit 1
  fi
  if [ "$actual" != "$expected" ]; then
    echo "SHA-256 mismatch for ${archive}" >&2
    exit 1
  fi
}

rm -rf "$OUT"
mkdir -p "$OUT"

if [ -n "$TARBALL" ]; then
  if [ ! -f "$TARBALL" ]; then
    echo "relocatable package tarball not found: $TARBALL" >&2
    echo "Build or download blinder-<version>-<platform>.tar.gz first." >&2
    exit 1
  fi
  if [ -z "$CHECKSUM" ] && [ -f "${TARBALL}.sha256" ]; then
    CHECKSUM="${TARBALL}.sha256"
  fi
  if [ -n "$CHECKSUM" ]; then
    if [ ! -f "$CHECKSUM" ]; then
      echo "checksum file not found: $CHECKSUM" >&2
      exit 1
    fi
    sha256_check "$TARBALL" "$CHECKSUM"
  fi
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  tar -xzf "$TARBALL" -C "$tmp"
  # Tarball layout is blinder-<version>-<platform>/blinder
  mapfile -t tops < <(find "$tmp" -mindepth 1 -maxdepth 1 -type d)
  if [ "${#tops[@]}" -eq 1 ] && [ -x "${tops[0]}/blinder" ]; then
    cp -a "${tops[0]}/." "$OUT/"
  elif [ -x "$tmp/blinder" ]; then
    cp -a "$tmp/." "$OUT/"
  else
    echo "tarball does not contain a relocatable blinder binary: $TARBALL" >&2
    exit 1
  fi
else
  if [ ! -x "${INSTALL_DIR}/blinder" ]; then
    echo "install dir is missing an executable blinder binary: ${INSTALL_DIR}/blinder" >&2
    exit 1
  fi
  cp -a "${INSTALL_DIR}/." "$OUT/"
fi

if [ ! -x "${OUT}/blinder" ]; then
  echo "staged tree is missing ${OUT}/blinder" >&2
  exit 1
fi

# Keep the image smoke honest: copy the repo smoke driver when it is present.
if [ -f "${ROOT}/tests/blinder/smoke_test.py" ]; then
  mkdir -p "${OUT}/share/blinder-smoke"
  cp "${ROOT}/tests/blinder/smoke_test.py" "${OUT}/share/blinder-smoke/smoke_test.py"
fi

echo "staged relocatable Blinder at ${OUT}"

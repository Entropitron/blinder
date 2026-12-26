#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Install a relocatable Blinder package for linux-x64, linux-arm64, or
# macos-arm64. Verifies SHA-256 when a checksum file is provided.
#
# This script does not assume a particular version is published for every
# platform. linux-arm64 artifacts exist only after that target is released.
#
# Environment:
#   BLINDER_RELEASE_BASE   Directory or URL that contains v<version>/ archives.
#                          Default: https://github.com/Entropitron/blinder/releases/download
#   BLINDER_VERSION        Release version without the leading v (required unless --from)
#   BLINDER_PREFIX         Install prefix (default: $HOME/.local/blinder)
#   BLINDER_PLATFORM       Override detected slug
#
# Examples:
#   BLINDER_VERSION=2.1.0 ./scripts/install_blinder.sh
#   ./scripts/install_blinder.sh --from ./blinder-2.1.0-linux-x64.tar.gz --prefix ./opt/blinder
#   BLINDER_RELEASE_BASE=file:///mnt/releases BLINDER_VERSION=2.1.0 ./scripts/install_blinder.sh

set -euo pipefail

PREFIX="${BLINDER_PREFIX:-${HOME}/.local/blinder}"
VERSION="${BLINDER_VERSION:-}"
FROM_PATH=""
CHECKSUM=""
PLATFORM_SLUG="${BLINDER_PLATFORM:-}"
RELEASE_BASE="${BLINDER_RELEASE_BASE:-https://github.com/Entropitron/blinder/releases/download}"
REQUIRE_CHECKSUM=1

usage() {
  cat <<'EOF'
Install a relocatable Blinder package.

  --prefix DIR         Install destination (default: $HOME/.local/blinder)
  --version VER        Release version without leading v
  --from PATH          Local tarball or unpacked relocatable directory
  --checksum PATH      SHA-256 file (sha256sum format)
  --platform SLUG      linux-x64, linux-arm64, or macos-arm64
  --release-base URL   Override BLINDER_RELEASE_BASE
  --allow-missing-checksum
                       Permit a local --from install with no checksum file.
                       Remote downloads still require a checksum.

The download URL pattern is:
  ${BLINDER_RELEASE_BASE}/v${VERSION}/blinder-${VERSION}-${PLATFORM}.tar.gz
EOF
}

detect_platform() {
  local sys arch
  sys="$(uname -s | tr '[:upper:]' '[:lower:]')"
  arch="$(uname -m | tr '[:upper:]' '[:lower:]')"
  case "$arch" in
    x86_64|amd64) arch="x64" ;;
    aarch64|arm64) arch="arm64" ;;
  esac
  case "$sys" in
    linux) echo "linux-${arch}" ;;
    darwin) echo "macos-${arch}" ;;
    *)
      echo "unsupported operating system: ${sys}" >&2
      exit 1
      ;;
  esac
}

normalize_platform() {
  case "$1" in
    linux-x64|linux-x86_64|linux-amd64) echo "linux-x64" ;;
    linux-arm64|linux-aarch64) echo "linux-arm64" ;;
    macos-arm64|macos-aarch64|darwin-arm64) echo "macos-arm64" ;;
    *)
      echo "unsupported platform slug: $1 (expected linux-x64, linux-arm64, macos-arm64)" >&2
      exit 1
      ;;
  esac
}

sha256_check() {
  local archive="$1"
  local sumfile="$2"
  local expected actual
  if [ ! -f "$sumfile" ]; then
    echo "checksum file not found: $sumfile" >&2
    exit 1
  fi
  expected="$(awk 'NF { print $1; exit }' "$sumfile")"
  if [ -z "$expected" ]; then
    echo "checksum file is empty: $sumfile" >&2
    exit 1
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$archive" | awk '{ print $1 }')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$archive" | awk '{ print $1 }')"
  else
    echo "sha256sum or shasum is required to verify ${sumfile}" >&2
    exit 1
  fi
  if [ "$actual" != "$expected" ]; then
    echo "SHA-256 mismatch for ${archive}" >&2
    echo "expected ${expected}" >&2
    echo "actual   ${actual}" >&2
    exit 1
  fi
  echo "SHA-256 ok ${archive}"
}

download() {
  local url="$1"
  local dest="$2"
  if [[ "$url" == file://* ]]; then
    local src="${url#file://}"
    if [ ! -f "$src" ]; then
      echo "release artifact is missing: ${src}" >&2
      echo "linux-arm64 packages are published only after a linux-arm64 release produces that tarball." >&2
      echo "Set BLINDER_RELEASE_BASE to a directory that actually contains the archive, or pass --from PATH." >&2
      exit 1
    fi
    cp "$src" "$dest"
    return
  fi
  if command -v curl >/dev/null 2>&1; then
    if ! curl -fsSL --retry 3 --retry-delay 2 -o "$dest" "$url"; then
      echo "release artifact is missing or unreachable: ${url}" >&2
      echo "No published tarball was found for this version/platform." >&2
      echo "linux-arm64 is a packaging target, but a download succeeds only after that artifact is released." >&2
      echo "Set BLINDER_RELEASE_BASE or pass --from PATH to a local relocatable package." >&2
      exit 1
    fi
  elif command -v wget >/dev/null 2>&1; then
    if ! wget -q -O "$dest" "$url"; then
      echo "release artifact is missing or unreachable: ${url}" >&2
      exit 1
    fi
  else
    echo "curl or wget is required to download ${url}" >&2
    exit 1
  fi
}

install_tree() {
  local src="$1"
  mkdir -p "$PREFIX"
  # Replace a previous install at this prefix.
  find "$PREFIX" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  cp -a "${src}/." "$PREFIX/"
  if [ ! -x "${PREFIX}/blinder" ]; then
    echo "installed tree is missing ${PREFIX}/blinder" >&2
    exit 1
  fi
  echo "installed Blinder at ${PREFIX}/blinder"
  "${PREFIX}/blinder" --version
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="${2:-}"; shift 2 ;;
    --version) VERSION="${2:-}"; shift 2 ;;
    --from) FROM_PATH="${2:-}"; shift 2 ;;
    --checksum) CHECKSUM="${2:-}"; shift 2 ;;
    --platform) PLATFORM_SLUG="${2:-}"; shift 2 ;;
    --release-base) RELEASE_BASE="${2:-}"; shift 2 ;;
    --allow-missing-checksum) REQUIRE_CHECKSUM=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -z "$PLATFORM_SLUG" ]; then
  PLATFORM_SLUG="$(detect_platform)"
fi
PLATFORM_SLUG="$(normalize_platform "$PLATFORM_SLUG")"

case "$PLATFORM_SLUG" in
  linux-x64|linux-arm64|macos-arm64) ;;
  *)
    echo "this installer supports linux-x64, linux-arm64, and macos-arm64; got ${PLATFORM_SLUG}" >&2
    exit 1
    ;;
esac

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

if [ -n "$FROM_PATH" ]; then
  if [ -d "$FROM_PATH" ]; then
    if [ ! -x "${FROM_PATH}/blinder" ]; then
      echo "unpacked tree is missing ${FROM_PATH}/blinder" >&2
      exit 1
    fi
    install_tree "$FROM_PATH"
    exit 0
  fi
  if [ ! -f "$FROM_PATH" ]; then
    echo "local package not found: $FROM_PATH" >&2
    exit 1
  fi
  ARCHIVE="$FROM_PATH"
  if [ -z "$CHECKSUM" ] && [ -f "${FROM_PATH}.sha256" ]; then
    CHECKSUM="${FROM_PATH}.sha256"
  fi
  if [ -n "$CHECKSUM" ]; then
    sha256_check "$ARCHIVE" "$CHECKSUM"
  elif [ "$REQUIRE_CHECKSUM" -eq 1 ]; then
    echo "SHA-256 checksum file is required for ${ARCHIVE}" >&2
    echo "Place ${ARCHIVE}.sha256 beside the tarball, pass --checksum, or use --allow-missing-checksum for a local tree." >&2
    exit 1
  fi
else
  if [ -z "$VERSION" ]; then
    echo "BLINDER_VERSION or --version is required when downloading a release artifact" >&2
    exit 2
  fi
  VERSION="${VERSION#v}"
  NAME="blinder-${VERSION}-${PLATFORM_SLUG}.tar.gz"
  BASE="${RELEASE_BASE%/}"
  URL="${BASE}/v${VERSION}/${NAME}"
  SUM_URL="${URL}.sha256"
  ARCHIVE="${WORKDIR}/${NAME}"
  SUMFILE="${WORKDIR}/${NAME}.sha256"
  echo "downloading ${URL}"
  download "$URL" "$ARCHIVE"
  if [ -n "$CHECKSUM" ]; then
    cp "$CHECKSUM" "$SUMFILE"
  else
    echo "downloading ${SUM_URL}"
    download "$SUM_URL" "$SUMFILE"
  fi
  sha256_check "$ARCHIVE" "$SUMFILE"
fi

tar -xzf "$ARCHIVE" -C "$WORKDIR"
mapfile -t tops < <(find "$WORKDIR" -mindepth 1 -maxdepth 1 -type d ! -name '.*')
SRC=""
if [ "${#tops[@]}" -eq 1 ] && [ -x "${tops[0]}/blinder" ]; then
  SRC="${tops[0]}"
elif [ -x "${WORKDIR}/blinder" ]; then
  SRC="$WORKDIR"
else
  echo "archive does not contain a relocatable blinder binary" >&2
  exit 1
fi
install_tree "$SRC"

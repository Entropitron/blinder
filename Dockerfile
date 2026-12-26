# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Official headless CPU image. Consumes a relocatable package staged by
# docker/stage_package.sh (tarball or local install). Does not compile Blinder.
#
#   docker/stage_package.sh --tarball dist/blinder-<version>-linux-x64.tar.gz
#   docker build -t blinder:cpu -f Dockerfile .
#
# linux-arm64 uses the same recipe on an arm64 builder with the matching tarball.

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    BLINDER_BIN=/opt/blinder/blinder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libegl1 \
        libgl1 \
        libopengl0 \
        libx11-6 \
        libxt6t64 \
        python3 \
    && rm -rf /var/lib/apt/lists/*

COPY docker/stage/ /opt/blinder/
COPY docker/entrypoint.sh /usr/local/bin/blinder-entrypoint

RUN chmod 755 /usr/local/bin/blinder-entrypoint \
    && test -x /opt/blinder/blinder

WORKDIR /work
ENTRYPOINT ["/usr/local/bin/blinder-entrypoint"]

# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Same CPU image as the repository-root Dockerfile. Build from the repo root
# so COPY paths resolve:
#   docker build -t blinder:cpu -f docker/Dockerfile .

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

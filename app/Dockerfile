# syntax=docker/dockerfile:1.7
# SPDX-License-Identifier: Apache-2.0
# Multi-arch (amd64/arm64) image for the Sensable app. Build context: repository root.

ARG PYTHON_IMAGE=python:3.13-slim
ARG NODE_IMAGE=node:22-alpine

# ---- frontend -------------------------------------------------------------
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
# Optional extra CA for builds behind TLS-inspecting proxies: --secret id=build_ca,src=ca.pem
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi; \
    npm ci --no-audit --no-fund
COPY web/ ./
# Declared here, below npm ci, so the ref changing every commit does not invalidate the install
# layer's cache. Vite exposes VITE_-prefixed env to import.meta.env; stamps the UI (VersionStamp.svelte).
ARG SENSABLE_BUILD_REF=unknown
RUN VITE_BUILD_REF="$SENSABLE_BUILD_REF" npm run build

# ---- python wheel ---------------------------------------------------------
FROM ${PYTHON_IMAGE} AS build
WORKDIR /src
COPY app/pyproject.toml ./
COPY app/src ./src
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip wheel --no-cache-dir --wheel-dir /wheels .

# ---- runtime --------------------------------------------------------------
FROM ${PYTHON_IMAGE}
ARG VERSION=0.0.0
ARG REVISION=unknown
ARG SOURCE=https://github.com/
LABEL org.opencontainers.image.title="sensable" \
      org.opencontainers.image.description="Self-hosted Zigbee2MQTT monitoring, alerting and PWA dashboard" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# Debian's updates since the base image was built. The three InRelease files are never read:
# they are the upgrade layer's cache key, so it reruns when Debian publishes (trixie at point
# releases, the other two more often) rather than reusing an older upgrade. When the base image
# moves to a new Debian release, change the suite names in these three lines to the Suites in
# its /etc/apt/sources.list.d/debian.sources. Over https, so nobody on the path can freeze the
# key on an old file; the daemon fetches these with the trust it pulls images with, not build_ca.
ADD https://deb.debian.org/debian/dists/trixie/InRelease /tmp/apt-release/trixie
ADD https://deb.debian.org/debian/dists/trixie-updates/InRelease /tmp/apt-release/trixie-updates
ADD https://deb.debian.org/debian-security/dists/trixie-security/InRelease /tmp/apt-release/trixie-security
RUN apt-get update && apt-get full-upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* /tmp/apt-release
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir --no-index --find-links /wheels sensable
COPY --from=web /web/dist /app/web
COPY LICENSE NOTICE /usr/share/doc/sensable/
RUN useradd --system --uid 10001 --no-create-home sensable && mkdir -p /data && chown 10001 /data
USER 10001
WORKDIR /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["sensable", "healthcheck"]
ENTRYPOINT ["sensable"]
CMD ["serve"]

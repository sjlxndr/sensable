# syntax=docker/dockerfile:1.7
# SPDX-License-Identifier: Apache-2.0
# Multi-arch (amd64/arm64) image for the zbui app. Build context: repository root.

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
RUN npm run build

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
LABEL org.opencontainers.image.title="zbui" \
      org.opencontainers.image.description="Self-hosted Zigbee2MQTT monitoring, alerting and PWA dashboard" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# The base image lags Debian's security fixes; take them at build time.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir --no-index --find-links /wheels zbui
COPY --from=web /web/dist /app/web
RUN useradd --system --uid 10001 --no-create-home zbui && mkdir -p /data && chown 10001 /data
USER 10001
WORKDIR /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["zbui", "healthcheck"]
ENTRYPOINT ["zbui"]
CMD ["serve"]

# syntax=docker/dockerfile:1.7
# SPDX-License-Identifier: Apache-2.0
# Development-only Zigbee2MQTT traffic simulator (compose profile "dev").
ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="sensable_sim" \
      org.opencontainers.image.description="Zigbee2MQTT traffic simulator for Sensable development" \
      org.opencontainers.image.licenses="Apache-2.0"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml /src/
COPY src /src/src
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir /src && rm -rf /src
RUN useradd --system --uid 10001 --no-create-home sensable_sim
USER 10001
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import sensable_sim"]
ENTRYPOINT ["sensable_sim"]
CMD ["run"]

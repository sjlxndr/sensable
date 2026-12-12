# syntax=docker/dockerfile:1.7@sha256:a57df69d0ea827fb7266491f2813635de6f17269be881f696fbfdf2d83dda33e
# SPDX-License-Identifier: Apache-2.0
# Development-only Zigbee2MQTT traffic simulator (compose profile "dev").
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
LABEL org.opencontainers.image.title="sensable_sim" \
      org.opencontainers.image.description="Zigbee2MQTT traffic simulator for Sensable development" \
      org.opencontainers.image.licenses="Apache-2.0"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml requirements.txt /src/
COPY src /src/src
# As app/Dockerfile's build stage: only the lock's wheels, by hash, then this package from them.
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip wheel --no-cache-dir --require-hashes --only-binary=:all: --wheel-dir /wheels \
      -r /src/requirements.txt \
    && pip wheel --no-cache-dir --no-deps --no-index --find-links /wheels --wheel-dir /wheels /src \
    && pip install --no-cache-dir --no-index --find-links /wheels /wheels/sensable_sim-*.whl \
    && rm -rf /src /wheels
RUN useradd --system --uid 10001 --no-create-home sensable_sim
USER 10001
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import sensable_sim"]
ENTRYPOINT ["sensable_sim"]
CMD ["run"]

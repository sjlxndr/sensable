# SPDX-License-Identifier: Apache-2.0
# TEST-ONLY: the Playwright browser server tests/e2e/test_e2e.py drives (compose.e2e.yaml,
# service `browser`). A Playwright client and its server must be the same version, so run.sh
# builds this with the version installed in the checkout's .venv.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
ARG PLAYWRIGHT_VERSION
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Optional extra CA for builds behind TLS-inspecting proxies: --secret id=build_ca,src=ca.pem
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then \
      export PIP_CERT=/run/secrets/build_ca NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; \
    fi; \
    apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 libnss3-tools \
    && pip install --no-cache-dir "playwright==${PLAYWRIGHT_VERSION}" \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY browser-server /usr/local/bin/browser-server
ENTRYPOINT ["browser-server"]

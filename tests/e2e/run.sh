#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# End-to-end test: full stack + TEST-ONLY mock IdP + Playwright (Chromium).
# Uses its own throwaway copy of the repo so your .env, config and data are untouched.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
chmod 755 "$WORK"  # containers run as ZBUI_UID and must be able to enter it
trap 'cd "$WORK" && docker compose -p zbui-e2e -f compose.yaml -f tests/e2e/compose.e2e.yaml down -v >/dev/null 2>&1; rm -rf "$WORK"' EXIT

# Copy only tracked files: no local .env, config, secrets or data leak into the test.
git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -cf - --) | tar -xf - -C "$WORK"
cd "$WORK"
cat > .env <<ENV
COMPOSE_PROFILES=dev
ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=local
ZBUI_IDP_PROVIDER=oidc
ZBUI_IDP_CLIENT_ID=zbui
ZBUI_IDP_CLIENT_SECRET=e2e-not-a-secret
ZBUI_IDP_PROVIDER_URL=https://idp.zbui.localhost:9443
ZBUI_LOCAL_CERT_EXTRA_NAMES=idp.zbui.localhost
ZBSIM_SPEED=60
ENV
cp config/zbui.example.yaml config/zbui.yaml
export COMPOSE_PROJECT_NAME=zbui-e2e
./zbui setup
docker compose -f compose.yaml -f tests/e2e/compose.e2e.yaml up -d --wait app pomerium mosquitto simulator mock-idp

# Trust the throwaway CA for Chromium (NSS) for the duration of the run.
NSS="$WORK/nssdb"; mkdir -p "$NSS"; certutil -d "sql:$NSS" -N --empty-password
certutil -d "sql:$NSS" -A -t "C,," -n zbui-e2e -i data/certs/ca.crt
export HOME="$WORK" && mkdir -p "$HOME/.pki" && ln -s "$NSS" "$HOME/.pki/nssdb"
export NO_PROXY="localhost,.localhost,127.0.0.1" no_proxy="localhost,.localhost,127.0.0.1"
"$ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/e2e/test_e2e.py

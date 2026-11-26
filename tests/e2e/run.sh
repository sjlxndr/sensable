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
# Same uid/gid the ./zbui wrapper uses, so containers can read the files setup writes.
uid="${SUDO_UID:-$(id -u)}"; gid="${SUDO_GID:-$(id -g)}"
if [[ "$uid" == 0 ]]; then uid="${ZBUI_UID:-1000}"; gid="${ZBUI_GID:-1000}"; fi
export ZBUI_UID="$uid" ZBUI_GID="$gid"
./zbui setup
dc() { docker compose -f compose.yaml -f tests/e2e/compose.e2e.yaml "$@"; }
if ! dc up -d --wait app pomerium mosquitto simulator mock-idp; then
  dc ps -a; dc logs --tail=50; exit 1
fi

# Trust the throwaway CA for Chromium (NSS) for the duration of the run.
NSS="$WORK/nssdb"; mkdir -p "$NSS"; certutil -d "sql:$NSS" -N --empty-password
certutil -d "sql:$NSS" -A -t "C,," -n zbui-e2e -i data/certs/ca.crt
# Playwright finds its browsers under $HOME by default; keep that location before moving HOME.
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
export HOME="$WORK" && mkdir -p "$HOME/.pki" && ln -s "$NSS" "$HOME/.pki/nssdb"
export NO_PROXY="localhost,.localhost,127.0.0.1" no_proxy="localhost,.localhost,127.0.0.1"
"$ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/e2e/test_e2e.py || {
  dc logs --tail=100; exit 1; }

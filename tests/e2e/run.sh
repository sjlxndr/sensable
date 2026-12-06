#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# End-to-end test: full stack + TEST-ONLY mock IdPs + Playwright (Chromium, in the stack's
# `browser` container), then checks that a running Pomerium applies a reissued leaf and an IdP
# change in place.
# Uses its own throwaway copy of the repo so your .env, config and data are untouched.
set -euo pipefail
# One e2e run at a time for this user, across checkouts (#135): every run builds zbsim:local, a
# by-hand run zbui:e2e, and run.sh zbui-e2e-browser, and each runner has a fixed compose project.
# The local suite takes the same lock around its own build of zbsim:local.
exec 9>"$XDG_RUNTIME_DIR/zbui-e2e.lock"
flock -n 9 || { echo "e2e: waiting for another e2e run to finish" >&2; flock 9; }
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
chmod 755 "$WORK"  # containers run as ZBUI_UID and must be able to enter it
export COMPOSE_PROJECT_NAME=zbui-e2e
# A tag of its own unless one is given (the local suite gives `suite-<sha>`), so a run neither
# tests nor replaces the operator's `zbui:local`.
export ZBUI_VERSION="${ZBUI_VERSION:-e2e}"
unset COMPOSE_FILE  # .env names the files, as ./zbui requires
cleanup() {
  (cd "$WORK" && COMPOSE_PROFILES=dev,e2e-reload,e2e-check,e2e-browser docker compose down -v \
    >/dev/null 2>&1) || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# Copy only tracked files: no local .env, config, secrets or data leak into the test.
git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -cf - --) | tar -xf - -C "$WORK"
cd "$WORK"
cat > .env <<ENV
COMPOSE_PROFILES=dev,e2e-reload
COMPOSE_FILE=compose.yaml:tests/e2e/compose.e2e.yaml
ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=local
ZBUI_IDP_PROVIDER=oidc
ZBUI_IDP_CLIENT_ID=zbui
ZBUI_IDP_CLIENT_SECRET=e2e-not-a-secret
ZBUI_IDP_PROVIDER_URL=https://idp.zbui.localhost:9443
ZBUI_LOCAL_CERT_EXTRA_NAMES=idp.zbui.localhost,idp2.zbui.localhost
ZBSIM_SPEED=60
ENV
# The browser image runs .venv's Playwright version: a client and its server must match.
ZBUI_E2E_PLAYWRIGHT="$("$ROOT/.venv/bin/python" -c \
  'import importlib.metadata as m; print(m.version("playwright"))')"
export ZBUI_E2E_PLAYWRIGHT
cp config/zbui.example.yaml config/zbui.yaml
# Pairing on, for the adoption test (device-adoption.md), and control on, for the command
# test (command-tracking.md).
sed -i 's/^  pairing: false/  pairing: true /' config/zbui.yaml
sed -i 's/^  control: false/  control: true /' config/zbui.yaml
# A viewer who never saves a preference, for the site defaults test (site-settings.md).
sed -i 's/^    # - email: family@example.com/    - email: family@example.com/' config/zbui.yaml
sed -i 's/^    #   roles: \[viewer\]/      roles: [viewer]/' config/zbui.yaml
# Same uid/gid the ./zbui wrapper uses, so containers can read the files setup writes.
uid="${SUDO_UID:-$(id -u)}"; gid="${SUDO_GID:-$(id -g)}"
if [[ "$uid" == 0 ]]; then uid="${ZBUI_UID:-1000}"; gid="${ZBUI_GID:-1000}"; fi
export ZBUI_UID="$uid" ZBUI_GID="$gid"
dc() { docker compose "$@"; }
# Every run builds its images from this copy: `./zbui setup` and `dc up` build only a missing tag,
# so an earlier run's image would otherwise be tested in place of the working tree. The browser's
# tag names only the Playwright version.
dc build -q app simulator browser
./zbui setup
if ! dc up -d --wait app pomerium pomerium-render mosquitto simulator mock-idp mock-idp2 \
  browser; then
  dc ps -a; dc logs --tail=50; exit 1
fi
tests/e2e/loopback-only "$COMPOSE_PROJECT_NAME" || { dc ps -a; exit 1; }
# The loopback port Docker gave the browser server (tests/e2e/compose.e2e.yaml), for test_e2e.py.
ZBUI_E2E_BROWSER_PORT="$(dc port browser 3000 | sed 's/.*://')"
export ZBUI_E2E_BROWSER_PORT
export NO_PROXY="localhost,.localhost,127.0.0.1" no_proxy="localhost,.localhost,127.0.0.1"
"$ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider tests/e2e/test_e2e.py || {
  dc logs --tail=100; exit 1; }

# A running Pomerium applies a reissued leaf and an IdP change in place, without being recreated
# (docs/specs/config-reload.md, criteria 8 and 9).
fail() { echo "FAIL: $*" >&2; dc ps -a; dc logs --tail=80 pomerium; exit 1; }
# Docker restarts a crashed container under the same id, so its start time is part of the identity.
pomerium() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' "$(dc ps -q pomerium)"; }
pom="$(pomerium)"
leaf="$(sha256sum < data/certs/server.crt)"
sed -i 's/^ZBUI_LOCAL_CERT_EXTRA_NAMES=.*/&,reissued.zbui.localhost/' .env
./zbui up >/dev/null || fail "./zbui up failed"
[[ "$(sha256sum < data/certs/server.crt)" != "$leaf" ]] || fail "setup did not reissue the leaf"
dc run --rm reload-check cert || fail "Pomerium still serves the old leaf"
[[ "$(pomerium)" == "$pom" ]] || fail "Pomerium was recreated to serve the new leaf"

dc run --rm reload-check idp idp.zbui.localhost || fail "sign-in did not start at the first IdP"
sed -i 's|^ZBUI_IDP_PROVIDER_URL=.*|ZBUI_IDP_PROVIDER_URL=https://idp2.zbui.localhost:9443|' .env
./zbui up >/dev/null || fail "./zbui up failed"
dc run --rm reload-check idp idp2.zbui.localhost || fail "Pomerium still uses the old IdP"
[[ "$(pomerium)" == "$pom" ]] || fail "Pomerium was recreated to use the new IdP"
echo "e2e: Pomerium applied a reissued leaf and an IdP change in place"

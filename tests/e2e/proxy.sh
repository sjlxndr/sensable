#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# End-to-end test of ZBUI_TLS=proxy: full stack behind a TEST-ONLY TLS-terminating nginx, signed
# in through the TEST-ONLY mock IdP, probed with curl from a container on the shared network.
# Publishes no host port. Uses its own throwaway copy of the repo, like run.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
chmod 755 "$WORK"  # containers run as ZBUI_UID and must be able to enter it
NET="zbui-e2e-proxy-$$"
export COMPOSE_PROJECT_NAME=zbui-e2e-proxy
unset COMPOSE_FILE  # .env names the files, as ./zbui requires
cleanup() {
  (cd "$WORK" && COMPOSE_PROFILES=dev,e2e-check docker compose down -v >/dev/null) || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -cf - --) | tar -xf - -C "$WORK"
cd "$WORK"
cat > .env <<ENV
COMPOSE_PROFILES=dev
COMPOSE_FILE=compose.yaml:compose.proxy.yaml:tests/e2e/compose.e2e.yaml:tests/e2e/compose.proxy-e2e.yaml
ZBUI_PROXY_NETWORK=$NET
ZBUI_DOMAIN=zbui.localhost
ZBUI_TLS=proxy
ZBUI_IDP_PROVIDER=oidc
ZBUI_IDP_CLIENT_ID=zbui
ZBUI_IDP_CLIENT_SECRET=e2e-not-a-secret
ZBUI_IDP_PROVIDER_URL=https://idp.zbui.localhost:9443
ZBUI_LOCAL_CERT_EXTRA_NAMES=idp.zbui.localhost
ZBSIM_SPEED=60
ENV
cp config/zbui.example.yaml config/zbui.yaml
uid="${SUDO_UID:-$(id -u)}"; gid="${SUDO_GID:-$(id -g)}"
if [[ "$uid" == 0 ]]; then uid="${ZBUI_UID:-1000}"; gid="${ZBUI_GID:-1000}"; fi
export ZBUI_UID="$uid" ZBUI_GID="$gid"
dc() { docker compose "$@"; }
fail() { echo "FAIL: $*" >&2; dc ps -a; dc logs --tail=80; exit 1; }

docker network create "$NET" >/dev/null
./zbui setup
# Proxy mode renders no certificates; the test nginx and mock IdP use the local CA's.
docker run --rm --user "$ZBUI_UID:$ZBUI_GID" -v "$PWD:/work" --entrypoint python \
  "${ZBUI_IMAGE:-zbui}:${ZBUI_VERSION:-local}" -c \
  'from pathlib import Path; from zbui.setup import build_plan, render_local_ca
render_local_ca(build_plan(Path("/work")))'

# Refusals 1 and 2, on the shipped files alone: no host port, nothing but Pomerium on the network.
docker compose -f compose.yaml -f compose.proxy.yaml config --format json | python3 -I -c '
import json, sys
c = json.load(sys.stdin)
on_proxy = sorted(n for n, s in c["services"].items() if "proxy" in (s.get("networks") or {}))
assert not c["services"]["pomerium"].get("ports"), c["services"]["pomerium"].get("ports")
assert on_proxy == ["pomerium"], on_proxy
' || fail "compose.proxy.yaml publishes a port or puts more than Pomerium on the proxy network"
echo "ok: overlay publishes no port; only pomerium is on the proxy network"

# Refusal 3: a shell COMPOSE_FILE must not drop the overlay. If it did, Pomerium would publish
# 80/443 and the test nginx, defined only in an overlay, would not exist.
COMPOSE_FILE=compose.yaml ./zbui up >/dev/null || fail "./zbui up failed"
[[ -n "$(dc ps -q proxy-nginx)" ]] || fail "./zbui up used the shell COMPOSE_FILE, not .env's"
[[ -z "$(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
  --format '{{.Ports}}' | grep -- '->' || true)" ]] || fail "a container publishes a host port"
echo "ok: ./zbui ignored the shell COMPOSE_FILE; no host port is published"
dc up -d --wait app pomerium mosquitto simulator || fail "stack did not become healthy"

dc run --rm checker || fail "proxy checks failed"

dc stop app pomerium mosquitto simulator >/dev/null
dc restart proxy-nginx >/dev/null
dc run --rm checker down || fail "nginx did not serve with zbui stopped"
echo "proxy e2e: all checks passed"

#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# End-to-end test of SENSABLE_TLS=proxy: full stack behind a TEST-ONLY TLS-terminating nginx, signed
# in through the TEST-ONLY mock IdP, probed with curl from a container on the shared network.
# Publishes no host port. Uses its own throwaway copy of the repo, like run.sh.
set -euo pipefail
# One e2e run at a time for this user, across checkouts (#135): every run builds sensable-sim:local, a
# by-hand run sensable:e2e, and run.sh sensable-e2e-browser, and each runner has a fixed compose project.
# The local suite takes the same lock around its own build of sensable-sim:local.
exec 9>"$XDG_RUNTIME_DIR/sensable-e2e.lock"
flock -n 9 || { echo "e2e: waiting for another e2e run to finish" >&2; flock 9; }
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
chmod 755 "$WORK"  # containers run as SENSABLE_UID and must be able to enter it
NET="sensable-e2e-proxy-$$"
export COMPOSE_PROJECT_NAME=sensable-e2e-proxy
# A tag of its own unless one is given, as in run.sh.
export SENSABLE_VERSION="${SENSABLE_VERSION:-e2e}"
unset COMPOSE_FILE  # .env names the files, as ./sensable requires
cleanup() {
  (cd "$WORK" && COMPOSE_PROFILES=dev,blue,e2e-check docker compose down -v >/dev/null) || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -cf - --) | tar -xf - -C "$WORK"
cd "$WORK"
cat > .env <<ENV
COMPOSE_PROFILES=dev,blue
COMPOSE_FILE=compose.yaml:compose.proxy.yaml:tests/e2e/compose.e2e.yaml:tests/e2e/compose.proxy-e2e.yaml
SENSABLE_PROXY_NETWORK=$NET
SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=proxy
SENSABLE_IDP_PROVIDER=oidc
SENSABLE_IDP_CLIENT_ID=sensable
SENSABLE_IDP_CLIENT_SECRET=e2e-not-a-secret
SENSABLE_IDP_PROVIDER_URL=https://idp.sensable.localhost:9443
SENSABLE_LOCAL_CERT_EXTRA_NAMES=idp.sensable.localhost
SENSABLE_SIM_SPEED=60
SENSABLE_TRANSPORTS=zigbee2mqtt,generic
ENV
cp config/sensable.example.yaml config/sensable.yaml
uid="${SUDO_UID:-$(id -u)}"; gid="${SUDO_GID:-$(id -g)}"
if [[ "$uid" == 0 ]]; then uid="${SENSABLE_UID:-1000}"; gid="${SENSABLE_GID:-1000}"; fi
export SENSABLE_UID="$uid" SENSABLE_GID="$gid"
dc() { docker compose "$@"; }
fail() { echo "FAIL: $*" >&2; dc ps -a; dc logs --tail=80; exit 1; }

docker network create "$NET" >/dev/null
# Every run builds its images from this copy, as run.sh does.
dc build -q app-blue simulator
./sensable setup
# Proxy mode renders no certificates; the test nginx and mock IdP use the local CA's.
docker run --rm --user "$SENSABLE_UID:$SENSABLE_GID" -v "$PWD:/work" --entrypoint python \
  "${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}" -c \
  'from pathlib import Path; from sensable.setup import build_plan, render_local_ca
from sensable.transports import installed
render_local_ca(build_plan(Path("/work"), installed()))'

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
COMPOSE_FILE=compose.yaml ./sensable up >/dev/null || fail "./sensable up failed"
[[ -n "$(dc ps -q proxy-nginx)" ]] || fail "./sensable up used the shell COMPOSE_FILE, not .env's"
[[ -z "$(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
  --format '{{.Ports}}' | grep -- '->' || true)" ]] || fail "a container publishes a host port"
echo "ok: ./sensable ignored the shell COMPOSE_FILE; no host port is published"
dc up -d --wait app-blue pomerium pomerium-render mosquitto simulator ||
  fail "stack did not become healthy"

dc run --rm checker || fail "proxy checks failed"

# Config changes reach the running stack through ./sensable up (docs/specs/config-reload.md). Each
# change is checked on its own, so one stale service doesn't hide another.
bad=0
miss() { echo "FAIL: $*" >&2; bad=1; }
ids() { docker ps -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" | sort; }
up_healthy() {
  ./sensable up >/dev/null || fail "./sensable up failed"
  local _
  for _ in $(seq 30); do
    [[ "$(dc ps --format '{{.Health}}' app-blue pomerium mosquitto | grep -cx healthy)" == 3 ]] &&
      return 0
    sleep 2
  done
  fail "app, pomerium and mosquitto not healthy 60 s after ./sensable up"
}
sim_pub() {
  dc exec -T mosquitto mosquitto_pub -h 127.0.0.1 -u simulator \
    -P "$(cat secrets/mqtt_simulator.txt)" -t sensable-sim/e2e -m 1 2>&1
}

dc run --rm checker z2m 404 || fail "z2m route served before it was turned on"
pom="$(dc ps -q pomerium)"
echo SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE=true >> .env
up_healthy
dc run --rm checker z2m 302 || miss "Pomerium did not load the z2m route"
dc run --rm checker z2m-ws || miss "a WebSocket did not cross the proxy on the z2m route"
[[ "$(dc ps -q pomerium)" == "$pom" ]] || miss "Pomerium was recreated to load its config"

sed 's/^  name: My Garden /  name: Reloaded Site /' config/sensable.yaml > config/sensable.yaml.new
mv config/sensable.yaml.new config/sensable.yaml
up_healthy
dc run --rm checker site "Reloaded Site" || miss "the app still serves the old config/sensable.yaml"

sim_pub >/dev/null || fail "the simulator could not publish before dev was removed"
sed -i 's/^COMPOSE_PROFILES=dev,blue$/COMPOSE_PROFILES=blue/' .env
up_healthy
out="$(sim_pub)" && miss "Mosquitto still accepts the simulator after dev was removed"
[[ "$out" == *"not authori"* ]] || miss "Mosquitto: want a not-authorized refusal, got: $out"

before="$(ids)"
up_healthy
[[ "$(ids)" == "$before" ]] || miss "./sensable up with nothing changed recreated a container"

[[ "$bad" == 0 ]] || fail "config changes did not all reach the running stack"
echo "ok: ./sensable up applied each config change to the running stack"

dc stop app-blue pomerium mosquitto simulator >/dev/null
dc restart proxy-nginx >/dev/null
dc run --rm checker down || fail "nginx did not serve with Sensable stopped"
echo "proxy e2e: all checks passed"

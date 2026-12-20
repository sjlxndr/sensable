#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# TEST-ONLY: runs in the checker container on the proxy network (tests/e2e/proxy.sh).
# Usage: proxy_check.sh [down | z2m <status> | z2m-ws | site <name>]
#   down           only that nginx answers with Sensable stopped
#   z2m <status>   Pomerium answers Host z2m.sensable.localhost with <status> within 30 s
#   z2m-ws         through the test nginx, a WebSocket upgrade on the z2m route is refused
#                  without a session and reaches the Zigbee2MQTT stand-in with one
#   site <name>    signed in, GET /api/v1/site reports site.name <name>
# $C below is split into words on purpose (POSIX sh has no arrays).
# shellcheck disable=SC2086
set -eu
B=https://sensable.localhost
# Reach the Sensable names through the test nginx, as a browser would through the operator's proxy.
# curl answers *.localhost with loopback itself, so every name is routed with --connect-to.
C="-sS --cacert /certs/ca.crt --connect-to sensable.localhost:443:proxy-nginx:443
   --connect-to auth.sensable.localhost:443:proxy-nginx:443
   --connect-to z2m.sensable.localhost:443:proxy-nginx:443
   --connect-to idp.sensable.localhost:9443:mock-idp:9443"
fail() { echo "FAIL: $*" >&2; exit 1; }
ok() { echo "ok: $*"; }

jar=/tmp/jar
sign_in() {
  curl $C -o /dev/null "https://idp.sensable.localhost:9443/_test/set-email?email=you@example.com"
  code=$(curl $C -L -c "$jar" -b "$jar" -o /dev/null -w '%{http_code}' "$B/")
  [ "$code" = 200 ] || fail "sign-in flow ended with $code"
}

case "${1:-}" in
  down)
    code=$(curl $C -o /dev/null -w '%{http_code}' "$B/" || true)
    [ "$code" = 502 ] || fail "nginx with Sensable stopped: want 502, got $code"
    ok "nginx serves (502) while Sensable is stopped"
    exit 0 ;;
  z2m)
    i=0
    while :; do
      code=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Host: z2m.sensable.localhost' \
        http://sensable-pomerium:80/ || true)
      [ "$code" = "$2" ] && break
      i=$((i + 1)); [ "$i" -lt 15 ] || fail "Host z2m.sensable.localhost: want $2, got $code after 30 s"
      sleep 2
    done
    ok "Host z2m.sensable.localhost answers $2"
    exit 0 ;;
  z2m-ws)
    Z=z2m.sensable.localhost
    # Refused without a session: Pomerium redirects to sign-in rather than upgrading.
    code=$(curl $C --max-time 10 -o /dev/null -w '%{http_code}' "wss://$Z/api" || true)
    [ "$code" = 302 ] || fail "WebSocket upgrade without a session: want 302, got $code"
    ok "WebSocket upgrade on $Z without a session is redirected to sign-in"
    sign_in
    # Pomerium signs in each route's host on its own; following the redirects sets its cookie.
    code=$(curl $C -L -c "$jar" -b "$jar" -o /dev/null -w '%{http_code}' "https://$Z/")
    [ "$code" = 200 ] || fail "signed-in GET https://$Z/: want 200, got $code"
    # The pinned curl sent the jar's Secure session cookie with the https GET above but not with
    # a wss request, which then got 302, so the cookie goes in the header itself. A frame that
    # never arrives leaves /tmp/ws empty, which the grep below reports.
    cookie=$(awk -v z="$Z" '$6 == "_sensable" { h = $1; sub(/^#HttpOnly_/, "", h); sub(/^\./, "", h)
      if (h == z) c = $7 } END { print c }' "$jar")
    [ -n "$cookie" ] || fail "no _sensable cookie for $Z after signing in: $(cat "$jar")"
    code=$(curl $C -H "Cookie: _sensable=$cookie" --max-time 10 -o /tmp/ws -w '%{http_code}' \
      "wss://$Z/api" || true)
    [ "$code" = 101 ] || fail "signed-in WebSocket upgrade on $Z: want 101, got $code"
    grep -q 'zigbee2mqtt stand-in' /tmp/ws || fail "no frame from the stand-in: $(head -c 200 /tmp/ws)"
    ok "signed-in WebSocket upgrade on $Z crosses the proxy and Pomerium"
    exit 0 ;;
  site)
    sign_in
    out=$(curl $C -b "$jar" "$B/api/v1/site")
    case "$out" in
      *"\"name\":\"$2\""*) ok "GET /api/v1/site reports name $2" ;;
      *) fail "GET /api/v1/site: want name $2, got $out" ;;
    esac
    exit 0 ;;
esac

# Refusal 4: an authenticated route without a session redirects to sign-in, over https.
loc=$(curl $C -o /dev/null -w '%{redirect_url}' "$B/api/v1/devices")
case "$loc" in
  https://auth.sensable.localhost/*) ok "unauthenticated request redirects to $loc" ;;
  *) fail "unauthenticated /api/v1/devices: want redirect to https://auth.sensable.localhost/, got '$loc'" ;;
esac

# Sign in through the mock IdP; the session cookie must be Secure.
sign_in
awk '$6 == "_sensable" { found = 1; if ($4 != "TRUE") bad = 1 } END { exit found ? bad : 1 }' "$jar" \
  || fail "session cookie _sensable missing or not Secure: $(cat "$jar")"
ok "signed in; _sensable cookie is Secure"

out=$(curl $C -b "$jar" -w '\n%{http_code} %{content_type}' "$B/api/v1/devices")
case "$out" in
  *'"items"'*'200 application/json'*) ok "GET /api/v1/devices returns JSON" ;;
  *) fail "GET /api/v1/devices: $out" ;;
esac

# The event stream must arrive unbuffered: the first bytes (an event or the 15 s keepalive)
# within 20 s. curl exits 28 when --max-time ends the stream, which is expected here.
sse=$(curl $C -b "$jar" -N --max-time 20 -o /tmp/sse -w '%{http_code} %{content_type}' \
  "$B/api/v1/events") || [ $? = 28 ] || fail "event stream request failed"
case "$sse" in
  "200 text/event-stream"*) ;;
  *) fail "event stream: want 200 text/event-stream, got '$sse'" ;;
esac
[ -s /tmp/sse ] || fail "event stream sent nothing in 20 s"
ok "event stream delivers"

# The CSRF check compares Origin with SENSABLE_PUBLIC_URL, so this proves the public URL is right.
code=$(curl $C -b "$jar" -X PUT -o /dev/null -w '%{http_code}' \
  -H "Origin: $B" -H 'X-Requested-With: sensable' -H 'Content-Type: application/json' \
  --data '{"units": "celsius"}' "$B/api/v1/me/preferences")
[ "$code" = 200 ] || fail "PUT /api/v1/me/preferences with Origin $B: $code"
ok "state-changing request with the public Origin is accepted"

# Refusal 4, other half: the PWA files stay public, so installing works without a session.
for path in /manifest.webmanifest /favicon.ico; do
  code=$(curl $C -o /dev/null -w '%{http_code}' "$B$path")
  [ "$code" = 200 ] || fail "public $path without a session: want 200, got $code"
done
ok "public PWA files are served without a session"

# Refusal 5: a Host that matches no route gets no app content.
code=$(curl -sS -o /tmp/body -w '%{http_code}' http://sensable-pomerium:80/api/v1/devices)
[ "$code" = 404 ] || fail "Host sensable-pomerium: want 404, got $code: $(head -c 300 /tmp/body)"
ok "unknown Host gets 404"

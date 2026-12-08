# SPDX-License-Identifier: Apache-2.0
"""TEST-ONLY: runs in the reload-check container on the edge network (tests/e2e/run.sh).

Usage: reload_check.py cert | idp <host>
  cert        Pomerium serves data/certs/server.crt for sensable.localhost within 30 s
  idp <host>  sign-in from https://sensable.localhost/ redirects to <host> within 30 s
"""

import hashlib
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

CA = "/certs/ca.crt"
CTX = ssl.create_default_context(cafile=CA)
OURS = ("sensable.localhost", "auth.sensable.localhost")


def served_leaf() -> bytes:
    with (
        socket.create_connection(("sensable.localhost", 443), 5) as s,
        CTX.wrap_socket(s, server_hostname="sensable.localhost") as t,
    ):
        der = t.getpeercert(True)
    assert der
    return der


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def idp_host() -> str:
    """Follows Pomerium's sign-in redirects and returns the first host outside Sensable's names."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=CTX))
    url = "https://sensable.localhost/"
    for _ in range(5):
        try:
            with opener.open(url, timeout=5) as r:
                return f"no redirect ({r.status})"
        except urllib.error.HTTPError as e:
            if "location" not in e.headers:
                return f"no redirect ({e.code})"
            url = urllib.parse.urljoin(url, e.headers["location"])
        host = urllib.parse.urlsplit(url).hostname or ""
        if host not in OURS:
            return host
    return f"redirect loop ending at {url}"


def wait(what: str, get: Callable[[], object], want: object) -> None:
    got: object = None
    for _ in range(15):
        try:
            got = get()
        except OSError as e:  # Pomerium may refuse or reset connections while it reloads
            got = e
        if got == want:
            print(f"ok: {what}")
            return
        time.sleep(2)
    sys.exit(f"FAIL: {what}: still {got!r} after 30 s")


if sys.argv[1:] == ["cert"]:
    pem = Path("/certs/server.crt").read_text()
    want = ssl.PEM_cert_to_DER_cert(pem)
    short = hashlib.sha256(want).hexdigest()[:12]
    wait(
        f"Pomerium serves data/certs/server.crt ({short})",
        lambda: hashlib.sha256(served_leaf()).hexdigest()[:12],
        short,
    )
elif len(sys.argv) == 3 and sys.argv[1] == "idp":
    wait(f"sign-in redirects to {sys.argv[2]}", idp_host, sys.argv[2])
else:
    sys.exit(__doc__)

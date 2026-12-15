# SPDX-License-Identifier: Apache-2.0
"""The Pomerium image compose.yaml pins, given the config setup renders for jwt-header, passes
every request but /metrics to the app with the proxy's token header intact
(docs/specs/jwt-header-pomerium.md, acceptance criterion 4).

A stand-in answers as the ingress: http.server on the app image's Python base, aliased `ingress`
on port 8000, which echoes the path and headers it receives. Pomerium is published on a free
loopback port only.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
import uuid
from pathlib import Path

from images import python_base
from setup_root import JWT_HEADER, setup_root
from test_lan_only_pomerium import TMPFS, _pinned_image

DOMAIN = "sensable.localhost"
ECHO = """
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("PATH " + self.path + "\\n" + str(self.headers)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
http.server.HTTPServer(("", 8000), H).serve_forever()
"""
REFUSED = [
    "/metrics",
    "/metrics/",
    "/metrics;x",
    "//metrics",
    "/%6Detrics",
    "/./metrics",
    "/x/../metrics",
]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _docker(*args: str) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    assert r.returncode == 0, f"docker {args[0]} failed: {r.stderr}"
    return r.stdout


def _curl(port: int, path: str, *headers: str, host: str = DOMAIN) -> tuple[int, str]:
    """Status and body, the path sent as written."""
    h = [arg for header in headers for arg in ("-H", header)]
    r = subprocess.run(
        [
            "curl", "-sk", "--path-as-is", "--max-time", "5", "-o", "-", "-w", "\n%{http_code}",
            "--resolve", f"{host}:{port}:127.0.0.1", *h, f"https://{host}:{port}{path}",
        ],
        capture_output=True,
        text=True,
    )  # fmt: skip
    body, _, status = r.stdout.rpartition("\n")
    return int(status or 0), body


def test_pinned_pomerium_passes_the_proxys_header_and_refuses_metrics(tmp_path: Path) -> None:
    root = setup_root(tmp_path / "root", JWT_HEADER)
    conf, certs, sec = root / "data/pomerium", tmp_path / "certs", root / "secrets"
    certs.mkdir(mode=0o755)
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-days", "1", "-subj", f"/CN={DOMAIN}",
            "-addext", f"subjectAltName=DNS:{DOMAIN}",
            "-keyout", str(certs / "server.key"), "-out", str(certs / "server.crt"),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    for f in (certs / "server.key", certs / "server.crt"):
        f.chmod(0o644)  # the image runs as a non-root user
    secrets: list[str] = []
    for name, var in (
        ("pomerium_shared_secret", "SHARED_SECRET_FILE"),
        ("pomerium_cookie_secret", "COOKIE_SECRET_FILE"),
        ("pomerium_idp_client_secret", "IDP_CLIENT_SECRET_FILE"),
    ):
        secrets += [
            "-v",
            f"{sec / name}:/run/secrets/{name}:ro",
            "-e",
            f"{var}=/run/secrets/{name}",
        ]

    tag = uuid.uuid4().hex[:8]
    net, ingress, proxy = f"jwthdr-{tag}", f"jwthdr-ingress-{tag}", f"jwthdr-pom-{tag}"
    https = _free_port()
    _docker("network", "create", net)
    try:
        _docker(
            "run", "-d", "--rm", "--name", ingress, "--network", net, "--network-alias", "ingress",
            python_base(), "python", "-c", ECHO,
        )  # fmt: skip
        _docker(
            "run", "-d", "--rm", "--name", proxy, "--network", net,
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", f"{os.getuid()}:{os.getgid()}",  # as compose.yaml runs it
            "--tmpfs", TMPFS, "-e", "HOME=/tmp", *secrets,
            "-p", f"127.0.0.1:{https}:443",
            "-v", f"{conf}:/pomerium:ro", "-v", f"{certs}:/certs:ro",
            _pinned_image(),
        )  # fmt: skip
        deadline = time.monotonic() + 60
        status, body = 0, ""
        while time.monotonic() < deadline:
            status, body = _curl(https, "/", "Cf-Access-Jwt-Assertion: aaa.bbb.ccc")
            if status == 200:
                break
            time.sleep(1)
        logs = subprocess.run(["docker", "logs", proxy], capture_output=True, text=True)
        assert status == 200, (status, body, logs.stdout + logs.stderr)
        assert (
            body.startswith("PATH /\n") and "cf-access-jwt-assertion: aaa.bbb.ccc" in body.lower()
        )

        status, body = _curl(https, "/", "X-Pomerium-Jwt-Assertion: ddd.eee.fff")
        assert status == 200 and "ddd.eee.fff" not in body

        for path in REFUSED:
            status, body = _curl(https, path)
            assert status == 403 and not body.startswith("PATH"), (path, status, body)

        status, _ = _curl(https, "/", host=f"z2m.{DOMAIN}")
        assert status == 404
    finally:
        subprocess.run(["docker", "rm", "-f", proxy, ingress], capture_output=True)
        subprocess.run(["docker", "network", "rm", net], capture_output=True)

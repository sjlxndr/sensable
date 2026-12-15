# SPDX-License-Identifier: Apache-2.0
"""The Pomerium image compose.yaml pins, given the config setup renders for lan-only, serves the
app with no sign-in (docs/specs/lan-only-stack.md, acceptance criterion 6), reading the secret
files setup writes as Compose mounts them (docs/specs/secrets-as-files.md, criterion 8).

An nginx-free stand-in answers as the ingress: http.server on the app image's Python base,
aliased `ingress` on port 8000. Pomerium is published on a free loopback port only.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import time
import uuid
from pathlib import Path

from images import python_base
from setup_root import LAN_ONLY, setup_root

from sensable import pomerium

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "sensable.localhost"
TMPFS = "/tmp:rw,exec,size=256m"  # noqa: S108 (Pomerium's own tmpfs, as compose.yaml mounts it)


def _pinned_image() -> str:
    m = re.search(
        r"^\s*image:\s*(pomerium/pomerium:\S+)", (ROOT / "compose.yaml").read_text(), re.M
    )
    assert m, "compose.yaml pins no Pomerium image"
    return m.group(1)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _docker(*args: str) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    assert r.returncode == 0, f"docker {args[0]} failed: {r.stderr}"
    return r.stdout


def _curl(port: int, path: str, scheme: str = "https") -> tuple[int, str, str]:
    """Status, headers and body for a cookieless request to the app's name on ``port``."""
    r = subprocess.run(
        [
            "curl", "-sk", "-D", "/dev/stderr", "--max-time", "5",
            "--resolve", f"{DOMAIN}:{port}:127.0.0.1",
            f"{scheme}://{DOMAIN}:{port}{path}",
        ],
        capture_output=True,
        text=True,
    )  # fmt: skip
    head = r.stderr
    status = int(head.split()[1]) if head.startswith("HTTP/") else 0
    return status, head.lower(), r.stdout


def test_pinned_pomerium_serves_lan_only_without_sign_in(tmp_path: Path) -> None:
    conf = tmp_path / "pomerium"
    certs = tmp_path / "certs"
    for d in (conf, certs):
        d.mkdir(mode=0o755)
    base = {"verifier": "lan-only", "domain": DOMAIN, "tls": "local", "routes": []}
    (conf / "config.yaml").write_text(pomerium.config_text(base, None))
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
    for f in (conf / "config.yaml", certs / "server.key", certs / "server.crt"):
        f.chmod(0o644)  # the image runs as a non-root user
    sec = setup_root(tmp_path / "root", LAN_ONLY) / "secrets"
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
    net, ingress, proxy = f"lanonly-{tag}", f"lanonly-ingress-{tag}", f"lanonly-pom-{tag}"
    https, http = _free_port(), _free_port()
    _docker("network", "create", net)
    try:
        _docker(
            "run", "-d", "--rm", "--name", ingress, "--network", net, "--network-alias", "ingress",
            python_base(), "sh", "-c",
            "mkdir -p /s/api/v1 && echo from-ingress > /s/index.html"
            " && echo events > /s/api/v1/events && cd /s && exec python -m http.server 8000",
        )  # fmt: skip
        _docker(
            "run", "-d", "--rm", "--name", proxy, "--network", net,
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", f"{os.getuid()}:{os.getgid()}",  # as compose.yaml runs it
            "--tmpfs", TMPFS, "-e", "HOME=/tmp", *secrets,
            "-p", f"127.0.0.1:{https}:443", "-p", f"127.0.0.1:{http}:80",
            "-v", f"{conf}:/pomerium:ro", "-v", f"{certs}:/certs:ro",
            _pinned_image(),
        )  # fmt: skip
        deadline = time.monotonic() + 60
        status, head, body = 0, "", ""
        while time.monotonic() < deadline:
            status, head, body = _curl(https, "/")
            if status == 200:
                break
            time.sleep(1)
        logs = subprocess.run(["docker", "logs", proxy], capture_output=True, text=True)
        assert status == 200, (status, head, logs.stdout + logs.stderr)
        assert body.strip() == "from-ingress"  # only the stand-in ingress serves this

        status, _, body = _curl(https, "/api/v1/events")
        assert (status, body.strip()) == (200, "events")

        status, head, _ = _curl(http, "/", scheme="http")
        assert status in (301, 302, 308) and f"location: https://{DOMAIN}" in head
    finally:
        subprocess.run(["docker", "rm", "-f", proxy, ingress], capture_output=True)
        subprocess.run(["docker", "network", "rm", net], capture_output=True)

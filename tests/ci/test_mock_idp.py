# SPDX-License-Identifier: Apache-2.0
"""The e2e mock IdP refuses a token request without the client secret it is given, by either
method its discovery document offers, so an e2e sign-in shows Pomerium read its secret file.
Spec: docs/specs/secrets-as-files.md, Behavior 7 and criterion 10."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def token_url(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    d = tmp_path_factory.mktemp("idp")
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-days", "1", "-subj", "/CN=localhost",
            "-keyout", str(d / "key"), "-out", str(d / "crt"),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {
        **os.environ,
        "MOCK_IDP_ISSUER": f"https://localhost:{port}",
        "MOCK_IDP_CLIENT_SECRET": "right",
        "PORT": str(port),
        "TLS_CERT": str(d / "crt"),
        "TLS_KEY": str(d / "key"),
    }
    proc = subprocess.Popen([sys.executable, str(ROOT / "tests/e2e/mock_idp.py")], env=env)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        yield f"https://localhost:{port}/token"
    finally:
        proc.terminate()
        proc.wait(10)


def _status(token_url, form: dict[str, str], basic: str | None = None) -> int:  # type: ignore[no-untyped-def]
    url = token_url
    args = ["curl", "-sSk", "-o", "/dev/null", "-w", "%{http_code}"]  # TLS is not under test
    args += ["-d", "grant_type=authorization_code", "-d", "code=x"]
    for k, v in form.items():
        args += ["-d", f"{k}={v}"]
    if basic is not None:
        args += ["-u", basic]
    r = subprocess.run([*args, url], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return int(r.stdout)


@pytest.mark.parametrize(
    ("form", "basic", "status"),
    [
        ({"client_secret": "wrong"}, None, 401),
        ({}, "sensable:wrong", 401),
        ({}, None, 401),
        # The right secret passes the check; the made-up code then fails as an unknown grant.
        ({"client_secret": "right"}, None, 400),
        ({}, "sensable:right", 400),
    ],
    ids=["form-wrong", "basic-wrong", "none", "form-right", "basic-right"],
)
def test_the_token_endpoint_checks_the_client_secret(token_url, form, basic, status) -> None:  # type: ignore[no-untyped-def]
    assert _status(token_url, form, basic) == status

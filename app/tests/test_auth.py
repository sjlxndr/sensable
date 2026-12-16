# SPDX-License-Identifier: Apache-2.0
"""JWT assertion verification against a real JWKS endpoint."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm

from sensable.api.app import create_app
from sensable.auth import JwtHeaderVerifier, build_verifier
from sensable.config import Settings, Verifier

from .conftest import site_config
from .transports import TRANSPORTS

KEY = ec.generate_private_key(ec.SECP256R1())
OTHER = ec.generate_private_key(ec.SECP256R1())
HOST = "sensable.test"


@pytest.fixture(scope="module")
def jwks_url() -> Iterator[str]:
    jwk = json.loads(ECAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="k1", use="sig", alg="ES256")
    body = json.dumps({"keys": [jwk]}).encode()

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: Any) -> None:
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/.well-known/pomerium/jwks.json"
    srv.shutdown()


def token(key: Any = KEY, **over: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": HOST,
        "aud": HOST,
        "sub": "u1",
        "email": "Viewer@Example.com",
        "iat": now,
        "exp": now + 300,
        "jti": "x",
        "groups": [],
    }
    claims.update(over)
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k1"})


@pytest.fixture
def client(settings: Settings, jwks_url: str) -> Iterator[TestClient]:
    v = JwtHeaderVerifier(
        header="X-Pomerium-Jwt-Assertion",
        jwks_url=jwks_url,
        audience=HOST,
        issuer=HOST,
        algorithms=["ES256"],
    )
    app = create_app(settings, site_config(), verifier=v, background=False, transports=TRANSPORTS)
    with TestClient(app, base_url=f"https://{HOST}") as c:
        yield c


def me(c: TestClient, tok: str | None) -> Any:
    h = {"X-Pomerium-Jwt-Assertion": tok} if tok else {}
    return c.get("/api/v1/me", headers=h)


def test_valid_assertion(client: TestClient) -> None:
    r = me(client, token())
    assert r.status_code == 200
    assert r.json()["email"] == "viewer@example.com" and r.json()["roles"] == ["viewer"]


@pytest.mark.parametrize(
    "tok,status",
    [
        (None, 401),
        ("garbage", 401),
        (token(OTHER), 401),  # wrong signing key
        (token(aud="evil.test"), 401),  # wrong audience
        (token(iss="evil.test"), 401),  # wrong issuer
        (token(exp=int(time.time()) - 120), 401),  # expired (beyond leeway)
        (token(email="intruder@example.com"), 403),  # valid but not on allowlist
    ],
)
def test_rejections(client: TestClient, tok: str | None, status: int) -> None:
    r = me(client, tok)
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/problem+json")


def test_hs256_alg_confusion_rejected(client: TestClient) -> None:
    now = int(time.time())
    forged = jwt.encode(
        {"iss": HOST, "aud": HOST, "email": "admin@example.com", "iat": now, "exp": now + 60},
        "secret",
        algorithm="HS256",
        headers={"kid": "k1"},
    )
    assert me(client, forged).status_code == 401


@pytest.mark.parametrize(
    "header,tok,status",
    [
        ("Cf-Access-Jwt-Assertion", token(), 200),
        (None, None, 401),
        ("Cf-Access-Jwt-Assertion", token(OTHER), 401),  # forged: another key signed it
        ("X-Pomerium-Jwt-Assertion", token(), 401),  # valid, but not in the proxy's header
    ],
)
def test_jwt_header_reads_only_the_proxys_header(
    settings: Settings, jwks_url: str, header: str | None, tok: str | None, status: int
) -> None:
    """docs/specs/jwt-header-pomerium.md, criterion 6, through the verifier setup's settings build."""
    s = settings.model_copy(
        update={
            "auth_verifier": Verifier.jwt_header,
            "auth_jwks_url": jwks_url,
            "auth_audience": HOST,
            "auth_issuer": HOST,
            "auth_jwt_header": "Cf-Access-Jwt-Assertion",
            "auth_algorithms": ["ES256"],
        }
    )
    app = create_app(
        s, site_config(), verifier=build_verifier(s), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url=f"https://{HOST}") as c:
        r = c.get("/api/v1/me", headers={header: tok} if header and tok else {})
    assert r.status_code == status


def test_lan_only_rejects_public_clients() -> None:
    import asyncio

    from starlette.requests import Request

    from sensable.auth import AuthError, LanOnlyVerifier

    v = LanOnlyVerifier(["192.168.0.0/16"], "me@lan.invalid")

    def req(ip: str) -> Request:
        return Request(
            {
                "type": "http",
                "client": (ip, 1),
                "headers": [],
                "method": "GET",
                "path": "/",
                "query_string": b"",
            }
        )

    assert asyncio.run(v.verify(req("192.168.1.5"))).email == "me@lan.invalid"
    with pytest.raises(AuthError):
        asyncio.run(v.verify(req("8.8.8.8")))

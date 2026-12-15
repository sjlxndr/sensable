# SPDX-License-Identifier: Apache-2.0
"""TEST-ONLY mock OpenID Connect provider for end-to-end tests of the auth flow.

It auto-approves every login as the email in MOCK_IDP_EMAIL (or ?login_hint=). Never deploy it:
it exists so the e2e tests can exercise Pomerium + JWT verification + allowlist without real IdP
accounts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import ssl
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlencode, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

ISSUER = os.environ["MOCK_IDP_ISSUER"].rstrip("/")
EMAIL = os.environ.get("MOCK_IDP_EMAIL", "you@example.com")
# The token endpoint refuses any other client secret, as a real IdP does, so a sign-in shows that
# Pomerium read the one setup wrote (docs/specs/secrets-as-files.md, Behavior 7).
CLIENT_SECRET = os.environ["MOCK_IDP_CLIENT_SECRET"]
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWK = json.loads(RSAAlgorithm.to_jwk(KEY.public_key())) | {
    "kid": "mock",
    "use": "sig",
    "alg": "RS256",
}
CODES: dict[str, dict] = {}
TOKENS: dict[str, str] = {}


class H(BaseHTTPRequestHandler):
    def _json(self, obj: object, status: int = 200) -> None:
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        print("mock-idp:", fmt % args, flush=True)

    def do_GET(self) -> None:
        global EMAIL
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/.well-known/openid-configuration":
            return self._json(
                {
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "userinfo_endpoint": f"{ISSUER}/userinfo",
                    "jwks_uri": f"{ISSUER}/jwks",
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "scopes_supported": [
                        "openid",
                        "email",
                        "profile",
                        "offline_access",
                    ],
                    "token_endpoint_auth_methods_supported": [
                        "client_secret_basic",
                        "client_secret_post",
                    ],
                    "code_challenge_methods_supported": ["S256"],
                }
            )
        if u.path == "/_test/set-email":  # lets the e2e suite log in as different users
            EMAIL = q["email"]
            return self._json({"email": EMAIL})
        if u.path == "/jwks":
            return self._json({"keys": [JWK]})
        if u.path == "/authorize":
            email = q.get("login_hint") or EMAIL
            code = secrets.token_urlsafe(16)
            CODES[code] = {
                "email": email,
                "nonce": q.get("nonce"),
                "client_id": q["client_id"],
                "challenge": q.get("code_challenge"),
            }
            dest = q["redirect_uri"] + "?" + urlencode({"code": code, "state": q.get("state", "")})
            self.send_response(302)
            self.send_header("Location", dest)
            self.end_headers()
            return None
        if u.path == "/userinfo":
            tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            email = TOKENS.get(tok)
            if not email:
                return self._json({"error": "invalid_token"}, 401)
            return self._json({"sub": _sub(email), "email": email, "email_verified": True})
        return self._json({"error": "not_found"}, 404)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/token":
            return self._json({"error": "not_found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        if _client_secret(self.headers.get("Authorization") or "", form) != CLIENT_SECRET:
            return self._json({"error": "invalid_client"}, 401)
        if form.get("grant_type") == "refresh_token":
            email = TOKENS.get(form.get("refresh_token", ""))
            info = {"email": email, "nonce": None, "client_id": "sensable"} if email else None
        else:
            info = CODES.pop(form.get("code", ""), None)
            if info and info.get("challenge"):
                v = form.get("code_verifier", "").encode()
                calc = base64.urlsafe_b64encode(hashlib.sha256(v).digest()).rstrip(b"=").decode()
                if calc != info["challenge"]:
                    info = None
        if not info:
            return self._json({"error": "invalid_grant"}, 400)
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": _sub(info["email"]),
            "aud": info["client_id"],
            "email": info["email"],
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
        }
        if info.get("nonce"):
            claims["nonce"] = info["nonce"]
        id_token = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "mock"})
        access, refresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        TOKENS[access] = TOKENS[refresh] = info["email"]
        return self._json(
            {
                "access_token": access,
                "token_type": "Bearer",
                "expires_in": 3600,
                "refresh_token": refresh,
                "id_token": id_token,
            }
        )


def _client_secret(authorization: str, form: dict[str, str]) -> str | None:
    """The client secret a token request sends, by HTTP Basic or in the form (RFC 6749, 2.3.1)."""
    if authorization.startswith("Basic "):
        pair = base64.b64decode(authorization.removeprefix("Basic ")).decode()
        return unquote_plus(pair.partition(":")[2])
    return form.get("client_secret")


def _sub(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()[:24]


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "9443"))), H)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(os.environ["TLS_CERT"], os.environ["TLS_KEY"])
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"mock IdP (TEST ONLY) at {ISSUER}, logging in everyone as {EMAIL}", flush=True)
    srv.serve_forever()

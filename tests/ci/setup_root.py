# SPDX-License-Identifier: Apache-2.0
"""A throwaway install that setup has run in, for a test that needs the files setup writes."""

from __future__ import annotations

import shutil
from pathlib import Path

from sensable.setup import run

ROOT = Path(__file__).resolve().parents[2]

SIGN_IN = """SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_IDP_PROVIDER=oidc
SENSABLE_IDP_CLIENT_ID=sensable
SENSABLE_IDP_CLIENT_SECRET=idp-client-secret-value
SENSABLE_IDP_PROVIDER_URL=https://idp.sensable.localhost
"""
LAN_ONLY = """SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_AUTH_VERIFIER=lan-only
SENSABLE_HTTPS_BIND=127.0.0.1
SENSABLE_HTTP_BIND=127.0.0.1
"""
JWT_HEADER = """SENSABLE_DOMAIN=sensable.localhost
SENSABLE_TLS=local
SENSABLE_AUTH_VERIFIER=jwt-header
SENSABLE_AUTH_JWKS_URL=https://team.example.com/cdn-cgi/access/certs
SENSABLE_AUTH_AUDIENCE=aud-tag
SENSABLE_AUTH_JWT_HEADER=Cf-Access-Jwt-Assertion
"""


def setup_root(d: Path, env: str) -> Path:
    """``d`` as a checkout with ``env`` as its .env, after `./sensable setup` with no transport."""
    (d / "config").mkdir(parents=True)
    shutil.copy(ROOT / "config/sensable.example.yaml", d / "config/sensable.yaml")
    for rel in ("deploy/mosquitto/mosquitto.conf", "deploy/ingress/nginx.conf.template"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, d / rel)
    shutil.copy(ROOT / "compose.yaml", d / "compose.yaml")
    (d / ".env").write_text(env)
    assert run(d, transports=[]) == 0
    return d

# SPDX-License-Identifier: Apache-2.0
"""Identity from the proxy in front of the app (ADR-0005).

The app never runs a login flow itself. An ``IdentityVerifier`` turns each request into a
``Principal`` by verifying something the proxy added, then the app checks the email against
the same allowlist the proxy enforces (defense in depth: a proxy misconfiguration fails closed).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import ssl
from dataclasses import dataclass
from typing import Protocol

import jwt
from fastapi import Request

from ..config import ROLE_RANK, Role, Settings, Verifier

log = logging.getLogger(__name__)


class AuthError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Principal:
    email: str
    subject: str | None
    roles: frozenset[Role]

    def has(self, role: Role) -> bool:
        return any(ROLE_RANK[r] >= ROLE_RANK[role] for r in self.roles)


@dataclass(frozen=True, slots=True)
class Identity:
    """What a verifier proved: who the user is. Authorization happens afterwards."""

    email: str
    subject: str | None
    trusted_roles: frozenset[Role] | None = None  # set only by lan-only mode


class IdentityVerifier(Protocol):
    async def verify(self, request: Request) -> Identity: ...


class JwtHeaderVerifier:
    """Verify a signed JWT (RFC 7519) passed in a header, using the issuer's JWKS (RFC 7517).

    Works for Pomerium (``X-Pomerium-Jwt-Assertion``), Cloudflare Access
    (``Cf-Access-Jwt-Assertion``) and any proxy that forwards a signed assertion.
    """

    def __init__(
        self,
        *,
        header: str,
        jwks_url: str,
        audience: str | None,
        issuer: str | None,
        algorithms: list[str],
        email_claim: str = "email",
        ca_file: str | None = None,
    ) -> None:
        self.header = header
        self.audience = audience
        self.issuer = issuer
        self.algorithms = algorithms
        self.email_claim = email_claim
        ctx = ssl.create_default_context(cafile=ca_file) if ca_file else None
        # Keys are cached; an unknown "kid" triggers one refetch (handles key rotation).
        self.jwks = jwt.PyJWKClient(
            jwks_url, cache_keys=True, lifespan=3600, ssl_context=ctx, timeout=5
        )

    async def verify(self, request: Request) -> Identity:
        token = request.headers.get(self.header)
        if not token:
            raise AuthError(401, f"missing {self.header} header; is the auth proxy in front?")
        try:
            key = await asyncio.to_thread(self.jwks.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                options={
                    "require": ["exp", "iat"],
                    "verify_aud": self.audience is not None,
                    "verify_iss": self.issuer is not None,
                },
                leeway=30,
            )
        except jwt.PyJWKClientError as exc:
            log.error("cannot fetch JWKS", extra={"error": str(exc)})
            raise AuthError(503, "identity keys unavailable") from exc
        except jwt.InvalidTokenError as exc:
            log.warning("invalid identity assertion", extra={"error": str(exc)})
            raise AuthError(401, "invalid identity assertion") from exc
        email = claims.get(self.email_claim)
        if not isinstance(email, str) or "@" not in email:
            raise AuthError(401, "identity assertion has no email")
        return Identity(email=email.lower(), subject=claims.get("sub"))


class LanOnlyVerifier:
    """No proxy: a single trusted local user, only for requests from private networks."""

    def __init__(self, cidrs: list[str], email: str) -> None:
        self.nets = [ipaddress.ip_network(c) for c in cidrs]
        self.email = email

    async def verify(self, request: Request) -> Identity:
        host = request.client.host if request.client else None
        try:
            ip = ipaddress.ip_address(host or "")
        except ValueError as exc:
            raise AuthError(403, "unknown client address") from exc
        if not any(ip in n for n in self.nets):
            raise AuthError(403, "lan-only mode: request is not from an allowed network")
        return Identity(email=self.email, subject=None, trusted_roles=frozenset({Role.admin}))


def build_verifier(s: Settings) -> IdentityVerifier:
    if s.auth_verifier == Verifier.lan_only:
        log.warning("auth: lan-only mode, no login; never expose this instance publicly")
        return LanOnlyVerifier(s.auth_lan_cidrs, s.auth_lan_email)
    if s.auth_verifier == Verifier.pomerium:
        return JwtHeaderVerifier(
            header="X-Pomerium-Jwt-Assertion",
            jwks_url=s.auth_jwks_url or f"{s.public_origin}/.well-known/pomerium/jwks.json",
            audience=s.auth_audience or s.public_host,
            issuer=s.auth_issuer or s.public_host,
            algorithms=["ES256"],
            ca_file=str(s.auth_jwks_ca_file) if s.auth_jwks_ca_file else None,
        )
    if not s.auth_jwks_url:
        raise ValueError("SENSABLE_AUTH_JWKS_URL is required for auth_verifier=jwt-header")
    if not s.auth_audience:
        # Without it any token the proxy signs for another application would pass.
        raise ValueError("SENSABLE_AUTH_AUDIENCE is required for auth_verifier=jwt-header")
    return JwtHeaderVerifier(
        header=s.auth_jwt_header,
        jwks_url=s.auth_jwks_url,
        audience=s.auth_audience,
        issuer=s.auth_issuer,
        algorithms=s.auth_algorithms,
        email_claim=s.auth_email_claim,
        ca_file=str(s.auth_jwks_ca_file) if s.auth_jwks_ca_file else None,
    )


class UsersInForce(Protocol):
    def roles_of(self, email: str) -> frozenset[Role] | None: ...


def authorize(identity: Identity, users: UsersInForce) -> Principal:
    """Check the identity against the list in force (docs/specs/users-in-zbui.md)."""
    if identity.trusted_roles is not None:
        return Principal(identity.email, identity.subject, identity.trusted_roles)
    roles = users.roles_of(identity.email)
    if roles is None:
        log.warning("denied: not on allowlist", extra={"email": identity.email})
        raise AuthError(403, "your account is not on this site's allowlist")
    return Principal(identity.email, identity.subject, roles)

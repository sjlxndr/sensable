# SPDX-License-Identifier: Apache-2.0
"""Security headers (OWASP Secure Headers Project) and CSRF defense for the JSON API."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from .problems import problem

log = logging.getLogger("sensable.http")

_DIRECTIVES = {
    "default-src": "'self'",
    "script-src": "'self'",
    "style-src": "'self'",
    "img-src": "'self' data:",
    "font-src": "'self'",
    "connect-src": "'self'",
    "manifest-src": "'self'",
    "worker-src": "'self'",
    "object-src": "'none'",
    "base-uri": "'none'",
    "form-action": "'self'",
    "frame-ancestors": "'none'",
}


def _csp(override: dict[str, str] | None = None) -> str:
    d = {**_DIRECTIVES, **(override or {})}
    return "; ".join(f"{k} {v}" for k, v in d.items())


CSP = _csp()
# Development only (Settings.api_docs_enabled): FastAPI's Swagger UI page loads its assets
# from jsdelivr and starts them with an inline script. Pinned, with each file's SRI hash; to move
# the pin, take the new files' hashes with
# `curl -fsSL <url> | openssl dgst -sha384 -binary | openssl base64 -A`.
_SWAGGER = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
SWAGGER_JS = (
    f"{_SWAGGER}/swagger-ui-bundle.js",
    "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+",
)
SWAGGER_CSS = (
    f"{_SWAGGER}/swagger-ui.css",
    "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc",
)
DOCS_CSP = _csp(
    {
        "script-src": f"'self' 'unsafe-inline' {SWAGGER_JS[0]}",
        "style-src": f"'self' {SWAGGER_CSS[0]}",
    }
)

BASE_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(self), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_HEADER = "X-Requested-With"
# Health endpoints answer whatever the container's role: the ingress and readiness probes read
# them to decide when a standing-up color may take traffic (docs/specs/blue-green-standup.md).
_ROLE_OPEN = ("/healthz", "/readyz")


def _standby(path: str) -> Response:
    resp = problem(503, "this instance is not serving traffic", instance=path)
    resp.headers["Retry-After"] = "5"
    return resp


def _role_block(role: str, path: str) -> Response | None:
    """Only a settled-``active`` container serves app traffic. ``parked``, and the transitional
    ``starting`` and ``stopping``, all refuse every non-health route, ahead of the CSRF check, so no
    request reaches ``ensure_user`` or any writer except on an ``active`` container. That is the
    single-writer guarantee by construction (docs/specs/blue-green-standup.md)."""
    if role != "active" and path not in _ROLE_OPEN:
        return _standby(path)
    return None


class Inflight:
    """Counts requests inside a handler so a demotion can wait for the ones already past the role
    check to finish against open storage before it closes storage, rather than erroring them
    (docs/specs/blue-green-standup.md, acceptance criterion 4). SSE streams are not counted here;
    a demotion ends them through the bus."""

    def __init__(self) -> None:
        self._n = 0
        self._zero = asyncio.Event()
        self._zero.set()

    def enter(self) -> None:
        self._n += 1
        self._zero.clear()

    def leave(self) -> None:
        self._n -= 1
        if self._n <= 0:
            self._n = 0
            self._zero.set()

    async def drain(self, timeout_s: float) -> bool:
        """Wait until no request is in a handler, or ``timeout_s`` elapses. Returns whether it
        reached zero."""
        try:
            await asyncio.wait_for(self._zero.wait(), timeout_s)
            return True
        except TimeoutError:
            return False


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: object, public_origin: str, hsts: bool) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.public_origin = public_origin
        self.headers = dict(BASE_HEADERS)
        if hsts:
            self.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        path = request.url.path
        blocked = _role_block(getattr(request.app.state, "role", "active"), path)
        if blocked is not None:
            self._finish(blocked, rid)
            return blocked
        if path.startswith("/api/") and request.method in UNSAFE:
            # Session cookies are the proxy's and are sent automatically, so state-changing
            # requests need proof they came from our own JS: a custom header (which forces a
            # CORS preflight cross-origin) plus an Origin check when the browser sends one.
            origin = request.headers.get("Origin")
            if request.headers.get(CSRF_HEADER) != "sensable" or (
                origin is not None and origin != self.public_origin
            ):
                resp: Response = problem(403, "CSRF check failed", instance=path)
                self._finish(resp, rid)
                return resp
        # Count this request so a demotion can drain it before closing storage; the long-lived SSE
        # stream is excluded (a demotion ends it through the bus, not by waiting on it).
        gauge: Inflight | None = getattr(request.app.state, "inflight", None)
        counted = gauge if path != "/api/v1/events" else None
        if counted is not None:
            counted.enter()
        try:
            resp = await call_next(request)
        finally:
            if counted is not None:
                counted.leave()
        self._finish(resp, rid)
        if path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": path,
                "status": resp.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
                "request_id": rid,
            },
        )
        return resp

    def _finish(self, resp: Response, rid: str) -> None:
        for k, v in self.headers.items():
            resp.headers.setdefault(k, v)
        resp.headers["X-Request-Id"] = rid

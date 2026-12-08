# SPDX-License-Identifier: Apache-2.0
"""Route dependencies shared by core routes and kinds' routes."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, Request

from ..auth import Principal, authorize
from ..config import Role
from .problems import ApiError


def svc(request: Request) -> Any:
    return request.app.state.svc


async def principal(request: Request) -> Principal:
    s = request.app.state.svc
    ident = await s.verifier.verify(request)
    p = authorize(ident, s.users)
    user = await s.storage.ensure_user(p.email, p.subject)
    request.state.user = user
    return p


def require(role: Role) -> Any:
    async def dep(p: Annotated[Principal, Depends(principal)]) -> Principal:
        if not p.has(role):
            raise ApiError(403, f"requires role {role.value}")
        return p

    return dep


Viewer = Annotated[Principal, Depends(require(Role.viewer))]
Operator = Annotated[Principal, Depends(require(Role.operator))]
Admin = Annotated[Principal, Depends(require(Role.admin))]


def query_window(
    from_: datetime | None, to: datetime | None, now: datetime
) -> tuple[datetime, datetime]:
    """``[from, to)`` from query values: ``to`` defaults to now, ``from`` to 24 hours before it.

    Raises 422 for a timestamp without a UTC offset or a ``from`` not before ``to``.
    """
    end = to or now
    start = from_ or end - timedelta(hours=24)
    if start.tzinfo is None or end.tzinfo is None:
        raise ApiError(422, "timestamps must include a UTC offset (RFC 3339)")
    if start >= end:
        raise ApiError(422, "'from' must be before 'to'")
    return start, end

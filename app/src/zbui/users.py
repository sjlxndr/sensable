# SPDX-License-Identifier: Apache-2.0
"""Who may sign in (docs/specs/users-in-zbui.md).

Before the switch, ``auth.users`` in config/zbui.yaml. After it, the file's admins and the
viewers and operators added in zbui, whose list the app also writes for the Pomerium renderer.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.exc import IntegrityError

from .bus import Bus
from .config import Role, Settings, SiteConfig, Verifier
from .pomerium import LIST_FILE, write_atomic
from .storage.repo import Storage, utcnow
from .text import email_address

log = logging.getLogger(__name__)

MAX_USERS = 1000
ROLES = (Role.viewer, Role.operator)
SWITCH_FIRST = "users come from config/zbui.yaml; switch with POST /api/v1/users/import first"
LAN_ONLY = (
    "users are not checked under the LAN-only verifier, which treats every request as an admin"
)


class UsersError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Entry:
    email: str
    role: Role
    added_by: str | None = None
    added_at: datetime | None = None
    changed_by: str | None = None
    changed_at: datetime | None = None

    def out(self) -> dict[str, Any]:
        return {
            "email": self.email,
            "role": self.role.value,
            "added_by": self.added_by,
            "added_at": self.added_at,
            "changed_by": self.changed_by,
            "changed_at": self.changed_at,
        }


class Users:
    """The list in force. The switch and every change take ``lock``."""

    def __init__(self, cfg: SiteConfig, settings: Settings, storage: Storage, bus: Bus) -> None:
        self.cfg = cfg
        self.settings = settings
        self.storage = storage
        self.bus = bus
        self.lan_only = settings.auth_verifier == Verifier.lan_only
        self.database = False
        self.list_written = True
        self._stored: list[dict[str, Any]] = []
        self._entries: dict[str, Entry] = {}
        self.lock = asyncio.Lock()
        self._rebuild()

    @property
    def source(self) -> str | None:
        if self.lan_only:
            return None
        return "database" if self.database else "config"

    @property
    def emails(self) -> set[str]:
        return set(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def roles_of(self, email: str) -> frozenset[Role] | None:
        e = self._entries.get(email.lower())
        return None if e is None else frozenset({e.role})

    def listing(self) -> list[dict[str, Any]]:
        return [e.out() for e in self._entries.values()]

    def _file_admins(self) -> list[Entry]:
        return [
            Entry(u.email.lower(), Role.admin) for u in self.cfg.auth.users if Role.admin in u.roles
        ]

    def _file_others(self) -> list[Any]:
        return [u for u in self.cfg.auth.users if Role.admin not in u.roles]

    def _rebuild(self) -> None:
        if not self.database:
            entries = [Entry(u.email.lower(), u.top_role) for u in self.cfg.auth.users]
        else:
            entries = self._file_admins() + [
                Entry(
                    r["email"],
                    Role(r["role"]),
                    r["added_by"],
                    r["added_at"],
                    r["changed_by"],
                    r["changed_at"],
                )
                for r in self._stored
            ]
        out: dict[str, Entry] = {}
        for e in entries:
            out.setdefault(e.email, e)  # a file admin wins over a stored row
        self._entries = out

    @property
    def _list_path(self) -> Path:
        return self.settings.users_dir / LIST_FILE

    def _write_list(self) -> None:
        """Raises ``OSError``; ``list_written`` says whether the last write succeeded."""
        body = {"users": [{"email": r["email"], "role": r["role"]} for r in self._stored]}
        try:
            write_atomic(self._list_path, json.dumps(body, indent=1) + "\n")
        except OSError:
            self.list_written = False
            raise
        self.list_written = True

    async def start(self) -> None:
        if self.lan_only:
            return
        if not await self.storage.users_in_database():
            self._list_path.unlink(missing_ok=True)
            return
        self.database = True
        self._stored = await self.storage.load_user_roles()
        self._rebuild()
        ignored = self._file_others()
        if ignored:
            log.warning(
                "ignoring %d users without admin in config/zbui.yaml: viewers and operators "
                "are managed in zbui (docs/specs/users-in-zbui.md)",
                len(ignored),
            )
        try:
            self._write_list()
        except OSError as exc:
            log.error("cannot write %s: %s", self._list_path, exc)

    def _writable(self) -> None:
        if self.lan_only:
            raise UsersError(409, LAN_ONLY)
        if not self.database:
            raise UsersError(409, SWITCH_FIRST)

    def plan_import(self) -> dict[str, Any]:
        if self.lan_only:
            raise UsersError(409, LAN_ONLY)
        if self.database:
            raise UsersError(409, "users are already managed in zbui")
        others = self._file_others()
        if len(others) > MAX_USERS:
            raise UsersError(
                409,
                f"config/zbui.yaml holds {len(others)} users without admin; "
                f"zbui manages at most {MAX_USERS}",
            )
        users = [{"email": u.email.lower(), "role": u.top_role.value} for u in others]
        return {"users": users, "admins": len(self._file_admins())}

    async def import_(self, actor: str) -> dict[str, Any]:
        async with self.lock:
            plan = self.plan_import()
            now = utcnow()
            rows = [{**u, "added_by": actor, "added_at": now} for u in plan["users"]]
            await self.storage.import_user_roles(rows, actor, {"users": plan["users"]})
            self.database = True
            await self._changed()
            return plan

    async def add(self, actor: str, email: str, role: Role | str) -> dict[str, Any]:
        async with self.lock:
            self._writable()
            try:
                address = email_address(email)
            except ValueError as exc:
                raise UsersError(422, str(exc)) from None
            role = self._role(role)
            if address in self._entries:
                raise UsersError(409, f"{address} can already sign in")
            if len(self._stored) >= MAX_USERS:
                raise UsersError(409, f"zbui manages at most {MAX_USERS} users")
            row = {"email": address, "role": role.value, "added_by": actor, "added_at": utcnow()}
            try:
                await self.storage.add_user_role(row)
            except IntegrityError:
                raise UsersError(409, f"{address} can already sign in") from None
            await self._changed()
            return self._entries[address].out()

    async def update(self, actor: str, email: str, role: Role | str) -> dict[str, Any]:
        async with self.lock:
            self._writable()
            role = self._role(role)
            row = self._row(email)
            if row["role"] != role.value:
                await self.storage.change_user_role(
                    row["email"], row["role"], role.value, actor, utcnow()
                )
                await self._changed()
            return self._entries[row["email"]].out()

    async def remove(self, actor: str, email: str) -> None:
        async with self.lock:
            self._writable()
            row = self._row(email)
            await self.storage.remove_user_role(row["email"], row["role"], actor)
            await self._changed()

    @staticmethod
    def _role(role: Role | str) -> Role:
        if role not in {r.value for r in ROLES}:
            raise UsersError(422, "role must be viewer or operator")
        return Role(role)

    def _row(self, email: str) -> dict[str, Any]:
        e = email.lower()
        entry = self._entries.get(e)
        if entry is not None and entry.role == Role.admin:
            raise UsersError(409, "admins are added on the host, in config/zbui.yaml")
        row = next((r for r in self._stored if r["email"] == e), None)
        if row is None:
            raise UsersError(404, f"{e} is not a user added in zbui")
        return row

    async def _changed(self) -> None:
        """After a commit: the list in force, then the list file, then the site event."""
        self._stored = await self.storage.load_user_roles()
        self._rebuild()
        try:
            self._write_list()
        except OSError as exc:
            log.error("cannot write %s: %s", self._list_path, exc)
            self.bus.publish("site", {})
            raise UsersError(
                503, f"saved, but {self._list_path} could not be written: {exc}"
            ) from None
        self.bus.publish("site", {})

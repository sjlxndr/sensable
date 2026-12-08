# SPDX-License-Identifier: Apache-2.0
"""Viewers and operators managed in Sensable behind the `users` switch (docs/specs/users-in-zbui.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable import users as users_mod
from sensable.api.app import create_app
from sensable.config import Role, Settings, SiteConfig, Verifier
from sensable.push import generate_vapid_pem
from sensable.storage.tables import audit_log

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

H = {"X-Requested-With": "sensable"}
U = "/api/v1/users"
IMPORT = "/api/v1/users/import"
ADMIN = "admin@example.com"
VIEWER = "viewer@example.com"
OP = "op@example.com"
NEW = "new@example.com"
FILE_USERS = [
    {"email": ADMIN, "roles": ["admin"]},
    {"email": VIEWER, "roles": ["viewer"]},
    {"email": OP, "roles": ["operator"]},
]


def users_cfg(*extra: dict[str, Any]) -> SiteConfig:
    return site_config(auth={"users": [*FILE_USERS, *extra]})


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(settings, cfg or users_cfg(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": ADMIN})
        yield c


def who(email: str) -> dict[str, str]:
    return {**H, "X-Test-User": email}


def switch(c: TestClient) -> Any:
    return c.post(IMPORT, headers=H)


def add(c: TestClient, email: str, role: Any = "viewer", by: str = ADMIN) -> Any:
    return c.post(U, json={"email": email, "role": role}, headers=who(by))


def change(c: TestClient, email: str, role: Any, by: str = ADMIN) -> Any:
    return c.patch(U, params={"email": email}, json={"role": role}, headers=who(by))


def remove(c: TestClient, email: str, by: str = ADMIN) -> Any:
    return c.delete(U, params={"email": email}, headers=who(by))


def listing(c: TestClient) -> dict[str, Any]:
    r = c.get(U)
    assert r.status_code == 200, r.text
    return r.json()


def roles(c: TestClient) -> list[tuple[str, str]]:
    return [(u["email"], u["role"]) for u in listing(c)["users"]]


def list_file(settings: Settings) -> list[dict[str, str]] | None:
    f = settings.users_dir / "users.json"
    return json.loads(f.read_text())["users"] if f.exists() else None


def enters(c: TestClient, email: str) -> int:
    return c.get("/api/v1/site", headers={"X-Test-User": email}).status_code


def audits(c: TestClient) -> list[tuple[str, str, str | None, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def rows() -> list[tuple[str, str, str | None, Any]]:
        async with svc.storage.engine.connect() as conn:
            res = await conn.execute(
                select(audit_log).where(audit_log.c.action.like("user%")).order_by(audit_log.c.id)
            )
            return [(r.actor, r.action, r.target, r.detail) for r in res]

    return c.portal.call(rows)


def published(c: TestClient) -> list[str]:
    sent: list[str] = []
    bus = c.app.state.svc.bus  # type: ignore[attr-defined]
    real = bus.publish

    def spy(event: str, data: Any) -> None:
        sent.append(event)
        real(event, data)

    bus.publish = spy
    return sent


# ---------------------------------------------------------------- before the switch
def test_before_the_switch_the_file_decides(settings: Settings) -> None:
    with stack(settings) as c:
        assert c.get("/api/v1/site").json()["users_source"] == "config"
        body = listing(c)
        assert body["source"] == "config" and body["list_written"] is True
        assert roles(c) == [(ADMIN, "admin"), (VIEWER, "viewer"), (OP, "operator")]
        assert all(u["added_by"] is None for u in body["users"])
        assert list_file(settings) is None
        assert enters(c, ADMIN.upper()) == 200 and enters(c, NEW) == 403  # compared lowercased
        for r in (add(c, NEW), change(c, VIEWER, "operator"), remove(c, VIEWER)):
            assert r.status_code == 409 and "users/import" in r.json()["detail"], r.text
        assert audits(c) == [] and roles(c)[1] == (VIEWER, "viewer")


def test_a_list_file_left_before_the_switch_is_removed(settings: Settings) -> None:
    settings.users_dir.mkdir(parents=True, exist_ok=True)
    (settings.users_dir / "users.json").write_text('{"users": []}')
    with stack(settings):
        assert list_file(settings) is None


# ---------------------------------------------------------------- the switch
def test_preview_then_switch(settings: Settings) -> None:
    both = {"email": "both@example.com", "roles": ["viewer", "operator"]}
    with stack(settings, users_cfg(both)) as c:
        sent = published(c)
        copied = [
            {"email": VIEWER, "role": "viewer"},
            {"email": OP, "role": "operator"},
            {"email": "both@example.com", "role": "operator"},
        ]
        assert c.get(IMPORT).json() == {"users": copied, "admins": 1}
        assert audits(c) == [] and list_file(settings) is None
        me = {"X-Test-User": "both@example.com"}
        assert c.get("/api/v1/me", headers=me).json()["roles"] == [
            "operator",
            "viewer",
        ]  # the file's
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == {"users": copied, "admins": 1}
        assert c.get("/api/v1/site").json()["users_source"] == "database"
        assert list_file(settings) == sorted(copied, key=lambda u: u["email"])  # by email
        assert audits(c) == [(ADMIN, "users.import", None, {"users": copied})]
        assert "site" in sent
        assert c.get("/api/v1/me", headers=me).json()["roles"] == [
            "operator"
        ]  # one role in Sensable
        assert switch(c).status_code == 409
        assert c.get(IMPORT).status_code == 409
    with stack(settings, users_cfg(both)) as c:
        assert listing(c)["source"] == "database"
        assert enters(c, "both@example.com") == 200


def test_after_the_switch_a_file_non_admin_is_ignored(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with stack(settings) as c:
        switch(c)
    late = {"email": "late@example.com", "roles": ["viewer"]}
    with caplog.at_level(logging.WARNING), stack(settings, users_cfg(late)) as c:
        assert enters(c, "late@example.com") == 403
        assert enters(c, VIEWER) == 200  # copied by the switch
        assert ("late@example.com", "viewer") not in roles(c)
    assert any("3 users without admin" in m for m in caplog.messages), caplog.messages


def test_the_limit(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    assert users_mod.MAX_USERS == 1000
    monkeypatch.setattr(users_mod, "MAX_USERS", 1)
    with stack(settings) as c:
        r = switch(c)  # two users without admin in the file
        assert r.status_code == 409 and "1" in r.json()["detail"], r.text
        assert c.get("/api/v1/site").json()["users_source"] == "config"
        assert audits(c) == []
    monkeypatch.setattr(users_mod, "MAX_USERS", 3)
    with stack(settings) as c:
        assert switch(c).status_code == 200
        assert add(c, NEW).status_code == 201
        r = add(c, "fourth@example.com")
        assert r.status_code == 409, r.text
        assert enters(c, "fourth@example.com") == 403


# ---------------------------------------------------------------- changes
def test_add_change_remove(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        sent = published(c)
        assert enters(c, NEW) == 403

        r = add(c, NEW)
        assert r.status_code == 201, r.text
        assert r.json()["email"] == NEW and r.json()["role"] == "viewer"
        assert enters(c, NEW) == 200
        mine = next(u for u in listing(c)["users"] if u["email"] == NEW)
        assert mine["added_by"] == ADMIN and mine["added_at"] is not None
        assert mine["changed_by"] is None and mine["changed_at"] is None
        assert {"email": NEW, "role": "viewer"} in list_file(settings)  # type: ignore[operator]
        cmd = c.post(
            "/api/v1/devices/greenhouse_plug/commands",
            json={"state": "ON"},
            headers=who(NEW),
        )
        assert cmd.status_code == 403  # a viewer

        r = change(c, NEW, "operator")
        assert r.status_code == 200, r.text
        mine = next(u for u in listing(c)["users"] if u["email"] == NEW)
        assert mine["role"] == "operator" and mine["changed_by"] == ADMIN
        assert {"email": NEW, "role": "operator"} in list_file(settings)  # type: ignore[operator]

        assert remove(c, NEW).status_code == 204
        assert enters(c, NEW) == 403
        assert NEW not in [u["email"] for u in list_file(settings)]  # type: ignore[union-attr]
        assert NEW not in [u["email"] for u in listing(c)["users"]]
        assert audits(c)[1:] == [
            (ADMIN, "user.add", NEW, {"role": "viewer"}),
            (ADMIN, "user.update", NEW, {"from": "viewer", "to": "operator"}),
            (ADMIN, "user.remove", NEW, {"role": "operator"}),
        ]
        assert sent.count("site") == 3


def test_an_address_is_stored_lowercased(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, "Alice@Example.COM")
        assert r.status_code == 201 and r.json()["email"] == "alice@example.com", r.text
        assert enters(c, "ALICE@example.com") == 200
        assert change(c, "ALICE@EXAMPLE.COM", "operator").status_code == 200


def test_an_address_holding_a_slash(settings: Settings) -> None:
    odd = "a/b@example.com"
    with stack(settings) as c:
        switch(c)
        assert add(c, odd).status_code == 201
        assert change(c, odd, "operator").status_code == 200
        assert (odd, "operator") in roles(c)
        assert remove(c, odd).status_code == 204
        assert odd not in [e for e, _ in roles(c)]


def test_a_user_added_again_keeps_their_preferences(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, NEW)
        r = c.patch(
            "/api/v1/me/preferences", json={"display": {"range_hours": 168}}, headers=who(NEW)
        )
        assert r.status_code == 200, r.text
        remove(c, NEW)
        add(c, NEW)
        me = c.get("/api/v1/me", headers={"X-Test-User": NEW}).json()
        assert me["prefs"]["display"]["range_hours"] == 168


def test_a_failed_list_write(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        shutil.rmtree(settings.users_dir)
        settings.users_dir.write_text("not a directory")
        sent = published(c)
        r = add(c, NEW)
        assert r.status_code == 503 and "users.json" in r.json()["detail"], r.text
        assert enters(c, NEW) == 200  # in force at the app
        assert listing(c)["list_written"] is False
        assert sent == ["site"]
        settings.users_dir.unlink()
        settings.users_dir.mkdir()
        assert add(c, "second@example.com").status_code == 201
        emails = [u["email"] for u in list_file(settings)]  # type: ignore[union-attr]
        assert NEW in emails and "second@example.com" in emails
        assert listing(c)["list_written"] is True


def test_the_list_file_is_written_at_start(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, NEW)
    (settings.users_dir / "users.json").unlink()
    with stack(settings):
        assert {"email": NEW, "role": "viewer"} in list_file(settings)  # type: ignore[operator]


# ---------------------------------------------------------------- what the list feeds
def test_a_removed_users_event_stream_ends(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, NEW)
        with c.stream("GET", "/api/v1/events", headers={"X-Test-User": NEW}) as r:
            assert r.status_code == 200
            lines = r.iter_lines()
            assert next(lines) == "retry: 5000"
            assert remove(c, NEW).status_code == 204
            rest = [x for x in lines if x]
            assert rest == [], rest


def test_push_follows_the_list(settings: Settings) -> None:
    with stack(settings) as c:
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        switch(c)
        add(c, NEW)
        svc = c.app.state.svc  # type: ignore[attr-defined]
        n = svc.notifier
        n.private_pem = generate_vapid_pem()
        sent: list[str] = []

        async def fake_send(
            sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal"
        ) -> bool:
            sent.append(sub["endpoint"])
            return True

        n.send = fake_send
        for email in (NEW, VIEWER):
            user = c.portal.call(svc.storage.ensure_user, email, None)
            c.portal.call(
                svc.storage.add_push_subscription,
                user["id"],
                f"https://push.test/{email}",
                "p",
                "a",
                "UA",
            )
        remove(c, VIEWER)
        t0 = datetime(2026, 1, 1, tzinfo=UTC)
        c.portal.call(
            svc.transports.handle,
            "zigbee2mqtt/greenhouse_plug/availability",
            b'{"state":"offline"}',
            t0,
        )
        assert sent == [f"https://push.test/{NEW}"]


# ---------------------------------------------------------------- refusals
@pytest.mark.parametrize("by", [VIEWER, OP])
def test_only_an_admin(settings: Settings, by: str) -> None:
    with stack(settings) as c:
        assert c.get(U, headers=who(by)).status_code == 403
        assert c.get(IMPORT, headers=who(by)).status_code == 403
        assert c.post(IMPORT, headers=who(by)).status_code == 403
        assert c.get("/api/v1/site").json()["users_source"] == "config"
        switch(c)
        assert add(c, NEW, by=by).status_code == 403
        assert change(c, VIEWER, "operator", by=by).status_code == 403
        assert remove(c, VIEWER, by=by).status_code == 403
        assert roles(c)[1:] == [(OP, "operator"), (VIEWER, "viewer")]
        assert [a[1] for a in audits(c)] == ["users.import"]


@pytest.mark.parametrize("role", ["admin", "owner", None, 1])
def test_a_role_refused(settings: Settings, role: Any) -> None:
    with stack(settings) as c:
        switch(c)
        assert add(c, NEW, role).status_code == 422
        assert change(c, VIEWER, role).status_code == 422
        assert enters(c, NEW) == 403
        assert (VIEWER, "viewer") in roles(c)


@pytest.mark.parametrize(
    "email",
    [
        " new@example.com",
        "new @example.com",
        "new\x07@example.com",
        "n" * 243 + "@example.com",  # 255 characters
        "not-an-address",
        "Name <new@example.com>",
        "",
    ],
)
def test_an_email_refused(settings: Settings, email: str) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, email)
        assert r.status_code == 422, r.text
        assert [e for e, _ in roles(c)] == [ADMIN, OP, VIEWER]
        assert [a[1] for a in audits(c)] == ["users.import"]


def test_an_email_already_in_force(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for email in (ADMIN, "Admin@Example.com", VIEWER):
            r = add(c, email, "operator")
            assert r.status_code == 409, (email, r.text)
        assert roles(c) == [(ADMIN, "admin"), (OP, "operator"), (VIEWER, "viewer")]
        svc = c.app.state.svc  # type: ignore[attr-defined]

        async def both() -> list[Any]:
            return await asyncio.gather(
                svc.users.add(ADMIN, NEW, Role.viewer),
                svc.users.add(ADMIN, NEW, Role.viewer),
                return_exceptions=True,
            )

        got = c.portal.call(both)
        errors = [g for g in got if isinstance(g, users_mod.UsersError)]
        assert len(errors) == 1 and errors[0].status == 409, got
        assert [e for e, _ in roles(c)].count(NEW) == 1


def test_a_file_admin_or_an_unknown_user(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        assert change(c, ADMIN, "viewer").status_code == 409
        assert remove(c, ADMIN).status_code == 409
        assert change(c, NEW, "viewer").status_code == 404
        assert remove(c, NEW).status_code == 404
        assert roles(c)[0] == (ADMIN, "admin")
        assert [a[1] for a in audits(c)] == ["users.import"]


def test_a_write_without_the_csrf_header(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = c.post(U, json={"email": NEW, "role": "viewer"}, headers={"X-Test-User": ADMIN})
        assert r.status_code == 403
        assert enters(c, NEW) == 403


def test_lan_only(settings: Settings) -> None:
    lan = settings.model_copy(update={"auth_verifier": Verifier.lan_only})
    with stack(lan) as c:
        assert c.get("/api/v1/site").json()["users_source"] is None
        for r in (c.get(IMPORT), switch(c), add(c, NEW)):
            assert r.status_code == 409 and "LAN-only" in r.json()["detail"], r.text
        assert audits(c) == []


# ---------------------------------------------------------------- reading
def test_who_and_when(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, NEW)
        change(c, NEW, "operator")
        users = {u["email"]: u for u in listing(c)["users"]}
        assert users[ADMIN]["added_by"] is None and users[ADMIN]["role"] == "admin"
        assert users[VIEWER]["added_by"] == ADMIN  # copied by the switch
        assert users[NEW]["added_by"] == ADMIN and users[NEW]["changed_by"] == ADMIN
        assert datetime.fromisoformat(users[NEW]["changed_at"]) >= datetime.fromisoformat(
            users[NEW]["added_at"]
        )


def test_settings_place_the_list_under_data() -> None:
    assert Settings().users_dir == Path("/data/users")


def test_changes_one_at_a_time_leave_the_list_file_current(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock keeps each change's reload and list-file write together: without it, a change
    that reloaded first could write its older list last."""
    with stack(settings) as c:
        switch(c)
        svc = c.app.state.svc  # type: ignore[attr-defined]
        real = svc.storage.load_user_roles
        calls = 0

        async def slow_first() -> list[dict[str, Any]]:
            nonlocal calls
            calls += 1
            rows: list[dict[str, Any]] = await real()
            if calls == 1:
                await asyncio.sleep(0.2)  # the other change commits and writes meanwhile
            return rows

        monkeypatch.setattr(svc.storage, "load_user_roles", slow_first)

        async def both() -> list[Any]:
            return await asyncio.gather(
                svc.users.add(ADMIN, NEW, Role.viewer),
                svc.users.add(ADMIN, "second@example.com", Role.viewer),
            )

        c.portal.call(both)
        emails = [u["email"] for u in list_file(settings)]  # type: ignore[union-attr]
        assert NEW in emails and "second@example.com" in emails

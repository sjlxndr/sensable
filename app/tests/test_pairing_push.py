# SPDX-License-Identifier: Apache-2.0
"""The push to admins when a transport's join window opens (docs/specs/pairing-push.md), through
the throwaway ``bench`` transport's ``PairingOpened``."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.connections import DROPPED
from sensable.push import generate_vapid_pem

from .conftest import HeaderVerifier, site_config
from .transports import TRANSPORTS, send

USERS = [
    {"email": "admin@example.com", "roles": ["admin"]},
    {"email": "second@example.com", "roles": ["admin"]},
    {"email": "op@example.com", "roles": ["operator"]},
    {"email": "viewer@example.com", "roles": ["viewer"]},
]
MESSAGE = {
    "title": "Pairing opened",
    "body": "Bench is letting new devices join. If you did not open it, close it.",
    "url": "/devices",
}


class Stack:
    def __init__(self, c: TestClient) -> None:
        self.c = c
        self.svc = c.app.state.svc  # type: ignore[attr-defined]
        self.n = self.svc.notifier
        self.n.private_pem = generate_vapid_pem()
        self.sent: list[tuple[str, dict[str, Any], str]] = []

        async def fake_send(
            sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal"
        ) -> bool:
            self.sent.append((sub["endpoint"], msg, urgency))
            return True

        self.n.send = fake_send

    def user(self, email: str, subs: int = 1, prefs: dict[str, Any] | None = None) -> str:
        u = self.c.portal.call(self.svc.storage.ensure_user, email, None)
        if prefs is not None:
            self.c.portal.call(self.svc.storage.set_prefs, u["id"], prefs)
        for i in range(subs):
            self.c.portal.call(
                self.svc.storage.add_push_subscription,
                u["id"],
                f"https://push.example.net/{email}/{i}",
                "p",
                "a",
                "UA",
            )
        return str(u["id"])

    def open(self, opener: str | None = None) -> None:
        send(self.c, "bench/pairing", {} if opener is None else {"opener": opener})

    def to(self) -> list[str]:
        return [e.removeprefix("https://push.example.net/") for e, _, _ in self.sent]


def build(settings: Settings, features: dict[str, bool] | None = None) -> Any:
    return create_app(
        settings.model_copy(update={"transports": ["bench", "bench_other"]}),
        site_config(
            auth={"users": USERS},
            features={"control": False, "pairing": False, **(features or {})},
        ),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )


@pytest.fixture
def s(settings: Settings) -> Iterator[Stack]:
    with TestClient(build(settings), base_url="https://sensable.test") as c:
        yield Stack(c)


def test_every_subscribed_admin_but_the_opener_gets_the_push(s: Stack) -> None:
    s.user("admin@example.com", subs=2)
    s.user("second@example.com")
    s.open("Admin@Example.com")
    assert s.to() == ["second@example.com/0"]
    ((_, msg, urgency),) = s.sent
    assert msg == MESSAGE and urgency == "normal"


def test_with_no_opener_every_admin_gets_one_send_per_subscription(s: Stack) -> None:
    s.user("admin@example.com", subs=2)
    s.user("second@example.com")
    s.open()
    assert sorted(s.to()) == [
        "admin@example.com/0",
        "admin@example.com/1",
        "second@example.com/0",
    ]


def test_non_admins_and_admins_without_push_get_none(s: Stack) -> None:
    s.user("op@example.com")
    s.user("viewer@example.com")
    s.user("gone@example.com")  # a stored user no longer in the allowlist
    s.user("second@example.com", prefs={"push": {"enabled": False}})
    s.user("admin@example.com", subs=0)
    s.open()
    assert s.sent == []


def test_the_alert_filters_and_cap_do_not_stop_it_and_it_leaves_them(s: Stack) -> None:
    muted = {"push": {"min_severity": "critical", "muted_locations": ["greenhouse"]}}
    uid = s.user("admin@example.com", prefs=muted)
    full = [time.monotonic()] * s.n.conf.cap
    s.n._sent[uid].extend(full)
    s.open()
    assert s.to() == ["admin@example.com/0"]
    assert list(s.n._sent[uid]) == full
    assert s.n._suppressed.get(uid, 0) == 0


def test_it_is_sent_with_pairing_on(settings: Settings) -> None:
    with TestClient(build(settings, {"pairing": True}), base_url="https://sensable.test") as c:
        s = Stack(c)
        s.user("admin@example.com")
        s.open()
        assert s.to() == ["admin@example.com/0"]


def test_at_most_one_push_per_transport_a_minute(
    s: Stack, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s.user("admin@example.com")
    clock = [1000.0]
    monkeypatch.setattr("sensable.push.time.monotonic", lambda: clock[0])
    s.open()
    clock[0] += 59
    with caplog.at_level(logging.INFO, logger="sensable.push"):
        s.open()
    assert len(s.sent) == 1
    assert "pairing opened again within a minute" in caplog.text
    clock[0] += 2
    s.open()
    assert len(s.sent) == 2


def test_without_a_vapid_key_nothing_is_sent(s: Stack) -> None:
    s.user("admin@example.com")
    s.n.private_pem = None
    s.open()
    assert s.sent == []


def test_the_event_is_never_refused_or_counted_as_dropped(s: Stack) -> None:
    before = {
        tuple(sorted(m.labels.items())): m.value
        for metric in DROPPED.collect()
        for m in metric.samples
    }
    hooked: list[tuple[str, Any]] = []

    async def hook(title: str, ev: Any) -> None:
        hooked.append((title, ev.opener))

    s.svc.ingest.pairing = hook
    s.open("admin@example.com")
    assert hooked == [("Bench", "admin@example.com")]
    after = {
        tuple(sorted(m.labels.items())): m.value
        for metric in DROPPED.collect()
        for m in metric.samples
    }
    assert after == before


def test_an_opening_that_reached_nobody_does_not_hold_back_the_next(s: Stack) -> None:
    s.user("admin@example.com", subs=0)
    s.open()  # no admin has a subscribed browser yet
    assert s.sent == []
    s.user("admin@example.com")
    s.open()  # within the minute, by the same (unknown) opener
    assert s.to() == ["admin@example.com/0"]


def test_an_admins_own_opening_does_not_hold_back_another_openers(s: Stack) -> None:
    s.user("admin@example.com")
    s.user("second@example.com")
    s.open("admin@example.com")
    assert s.to() == ["second@example.com/0"]
    s.open()  # within the minute, but someone else opened it
    assert sorted(s.to()[1:]) == ["admin@example.com/0", "second@example.com/0"]

# SPDX-License-Identifier: Apache-2.0
"""Push subscriptions reach only the browser push services (docs/specs/push-endpoints.md)."""

import base64
import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from sensable import push
from sensable.api.app import create_app
from sensable.config import Settings
from sensable.push import generate_vapid_pem

from .conftest import HeaderVerifier, site_config
from .transports import TRANSPORTS

SUBS = "/api/v1/me/push-subscriptions"

ACCEPTED = [
    "https://fcm.googleapis.com/fcm/send/abc",
    "https://updates.push.services.mozilla.com/wpush/v2/abc",
    "https://web.push.apple.com/QGx3abc",
    "https://a.b.push.apple.com/QGx3abc",
    "https://wns2-par02p.notify.windows.com/w/?token=abc",
]

REFUSED = [
    "https://10.0.0.5/x",
    "https://127.0.0.1/x",
    "https://[::1]/x",
    "https://localhost/x",
    "https://mosquitto/x",
    "https://push.example.net/x",
    "https://fcm.googleapis.com.evil.test/x",
    "https://evilfcm.googleapis.com/x",
    "https://xnotify.windows.com/x",
    "https://notify.windows.com/x",
    "https://push.apple.com/x",
    "https://a..notify.windows.com/x",
    "https://push.apple.com.evil.test/x",
    "https://fcm.googleapis.com./x",
    "https://.notify.windows.com/x",
    "https://evil@fcm.googleapis.com/x",
    "https://evil:pw@fcm.googleapis.com/x",
    "https://:pw@fcm.googleapis.com/x",
    "http://fcm.googleapis.com/x",
    "https://fcm.googleapis.com:8443/x",
]


def keys() -> dict[str, str]:
    """A browser's subscription keys: a P-256 public point and a 16-byte auth secret."""
    point = (
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    )
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return {"p256dh": b64(point), "auth": b64(os.urandom(16))}


@pytest.fixture
def vapid(settings: Settings, tmp_path: Path) -> Iterator[TestClient]:
    pem = tmp_path / "vapid.pem"
    pem.write_bytes(generate_vapid_pem())
    s = settings.model_copy(update={"vapid_private_key_file": pem})
    app = create_app(
        s, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com", "X-Requested-With": "sensable"})
        yield c


def stored(c: TestClient) -> list[dict[str, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]
    return list(c.portal.call(svc.storage.list_push_subscriptions))  # type: ignore[union-attr]


@pytest.mark.parametrize("endpoint", ACCEPTED)
def test_registers_a_browser_push_service(vapid: TestClient, endpoint: str) -> None:
    r = vapid.post(SUBS, json={"endpoint": endpoint, "keys": keys()})
    assert r.status_code == 201, r.text
    assert [s["endpoint"] for s in stored(vapid)] == [endpoint]


@pytest.mark.parametrize("endpoint", REFUSED)
def test_refuses_any_other_endpoint(vapid: TestClient, endpoint: str) -> None:
    r = vapid.post(SUBS, json={"endpoint": endpoint, "keys": keys()})
    assert r.status_code == 422, r.text
    assert stored(vapid) == []


@pytest.mark.parametrize("endpoint", ACCEPTED)
def test_push_service_accepts(endpoint: str) -> None:
    assert push.push_service(endpoint)


@pytest.mark.parametrize("endpoint", REFUSED)
def test_push_service_refuses(endpoint: str) -> None:
    assert not push.push_service(endpoint)


def add(c: TestClient, email: str, endpoint: str) -> dict[str, Any]:
    svc = c.app.state.svc  # type: ignore[attr-defined]
    user = c.portal.call(svc.storage.ensure_user, email, None)  # type: ignore[union-attr]
    k = keys()
    return c.portal.call(  # type: ignore[union-attr]
        svc.storage.add_push_subscription, user["id"], endpoint, k["p256dh"], k["auth"], None
    )


def errors() -> float:
    return REGISTRY.get_sample_value("sensable_push_total", {"result": "error"}) or 0.0


def test_send_refuses_a_stored_endpoint_off_the_list(
    vapid: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(push, "webpush", lambda **kw: calls.append(kw))
    sub = add(vapid, "admin@example.com", "https://10.0.0.5/x")
    n = vapid.app.state.svc.notifier  # type: ignore[attr-defined]
    before = errors()
    with caplog.at_level("WARNING", logger="sensable.push"):
        assert vapid.portal.call(n.send, sub, {"title": "t"}) is False  # type: ignore[union-attr]
    assert calls == []
    assert stored(vapid) == []
    assert errors() == before + 1
    assert "not a browser push service" in caplog.text


class Redirecting(BaseHTTPRequestHandler):
    hits: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        type(self).hits.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/r":
            self.send_response(307)
            self.send_header("Location", "/target")
        else:
            self.send_response(201)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


def test_send_does_not_follow_a_redirect(
    vapid: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    Redirecting.hits = []
    closed: list[bool] = []
    real_session = push.push_session

    def tracked() -> Any:
        session = real_session()
        close = session.close

        def tracked_close() -> None:
            closed.append(True)
            close()

        session.close = tracked_close
        return session

    monkeypatch.setattr(push, "push_session", tracked)
    server = HTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(push, "push_service", lambda endpoint: True)
        sub = add(vapid, "admin@example.com", f"http://127.0.0.1:{server.server_port}/r")
        n = vapid.app.state.svc.notifier  # type: ignore[attr-defined]
        assert vapid.portal.call(n.send, sub, {"title": "t"}) is False  # type: ignore[union-attr]
    finally:
        server.shutdown()
        server.server_close()
    assert Redirecting.hits == ["/r"]
    assert closed == [True]
    assert [s["id"] for s in stored(vapid)] == [sub["id"]]


@pytest.mark.parametrize("step", [1, 0], ids=["ordered", "one-instant"])
def test_a_user_keeps_at_most_ten_subscriptions(
    vapid: TestClient, monkeypatch: pytest.MonkeyPatch, step: int
) -> None:
    from sensable.storage import repo

    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    tick = iter(range(100))
    monkeypatch.setattr(repo, "utcnow", lambda: t0 + timedelta(seconds=step * next(tick)))
    other = [add(vapid, "viewer@example.com", f"{ACCEPTED[0]}-v{i}")["id"] for i in range(2)]
    mine = [add(vapid, "admin@example.com", f"{ACCEPTED[0]}-{i}")["id"] for i in range(11)]
    left = {s["id"] for s in stored(vapid)}
    assert set(other) <= left
    assert mine[-1] in left
    assert len(left & set(mine)) == 10
    # Oldest first; among rows of one instant, the lowest id.
    assert (mine[0] if step else min(mine[:-1])) not in left

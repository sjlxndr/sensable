# SPDX-License-Identifier: Apache-2.0
"""Each enabled transport's own MQTT connection (docs/specs/transports.md, Connections; Phase 2a
criteria 16 and 18), against the throwaway transports and a test broker."""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import logging
import ssl
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, site_config
from .mqtt_broker import Broker
from .transports import BENCH, BENCH_OTHER

PASSWORD = "pw-Not-In-Any-Log-7f3e"


def wait_for(check: Callable[[], bool], timeout: float = 8.0) -> None:
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


@contextmanager
def broker(
    username: str = "sensable", tls: ssl.SSLContext | None = None
) -> Iterator[tuple[Broker, BlockingPortal]]:
    with start_blocking_portal() as portal:
        b = portal.call(lambda: Broker(username, PASSWORD, tls))
        portal.call(b.start)
        try:
            yield b, portal
        finally:
            portal.call(b.stop)


@contextmanager
def running(settings: Settings, *enabled: str) -> Iterator[TestClient]:
    s = settings.model_copy(update={"transports": list(enabled)})
    app = create_app(
        s,
        site_config(),
        verifier=HeaderVerifier(),
        background=True,
        transports=[BENCH, BENCH_OTHER],
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def point(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, prefix: str, url: str) -> None:
    secret = tmp_path / f"{prefix.lower()}-password"
    secret.write_text(PASSWORD + "\n")
    monkeypatch.setenv(f"SENSABLE_{prefix}_URL", url)
    monkeypatch.setenv(f"SENSABLE_{prefix}_USERNAME", "sensable")
    monkeypatch.setenv(f"SENSABLE_{prefix}_PASSWORD_FILE", str(secret))


def transports(c: TestClient) -> dict[str, dict[str, Any]]:
    r = c.get("/api/v1/site", headers={"X-Requested-With": "sensable"})
    return {t["kind"]: t for t in r.json()["transports"]}


def state(device_id: str, **values: Any) -> bytes:
    return json.dumps({"id": device_id, "values": values}).encode()


# ---------------------------------------------------------------- criterion 16


def test_each_transport_connects_with_its_own_client_and_subscriptions(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with broker() as (b, portal):
        point(monkeypatch, tmp_path, "BENCH_OTHER", f"mqtt://127.0.0.1:{b.port}")
        with running(settings, "bench_other") as c:
            wait_for(b.subscribed.is_set)
            assert b.connects == [("sensable-bench_other", "sensable", PASSWORD)]
            assert b.subscriptions == ["spare/#"]
            portal.call(b.send, "spare/state", state("spare:b1", temperature=4.0))
            svc = c.app.state.svc  # type: ignore[attr-defined]
            wait_for(lambda: svc.registry.get("spare:b1") is not None)
            assert transports(c)["bench_other"]["connected"] is True


def test_the_connection_hands_parse_each_messages_retain_flag(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # docs/specs/transports.md, "How Sensable reads each message": Connection.run reads the flag.
    with broker() as (b, portal):
        point(monkeypatch, tmp_path, "BENCH_OTHER", f"mqtt://127.0.0.1:{b.port}")
        with running(settings, "bench_other") as c:
            wait_for(b.subscribed.is_set)
            bench = c.app.state.svc.transports.running("bench_other")  # type: ignore[attr-defined]
            portal.call(lambda: b.send("spare/ignored", b"{}", retain=True))
            portal.call(b.send, "spare/ignored", b"{}")
            wait_for(lambda: len(bench.parsed) == 2)
            assert bench.parsed == [("spare/ignored", True), ("spare/ignored", False)]


def test_a_transport_whose_broker_is_down_shows_disconnected_while_another_reports(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with broker() as (b, portal):
        point(monkeypatch, tmp_path, "BENCH", "mqtt://127.0.0.1:1")  # nothing listens there
        point(monkeypatch, tmp_path, "BENCH_OTHER", f"mqtt://127.0.0.1:{b.port}")
        with running(settings, "bench", "bench_other") as c:
            svc = c.app.state.svc  # type: ignore[attr-defined]
            wait_for(b.subscribed.is_set)
            portal.call(b.send, "spare/state", state("spare:b1", temperature=4.0))
            wait_for(lambda: svc.registry.get("spare:b1") is not None)
            t = transports(c)
            assert t["bench"]["connected"] is False and t["bench_other"]["connected"] is True
            assert c.get("/readyz").status_code == 503


def test_losing_the_broker_publishes_the_transport_event(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with broker() as (b, portal):
        point(monkeypatch, tmp_path, "BENCH_OTHER", f"mqtt://127.0.0.1:{b.port}")
        with running(settings, "bench_other") as c:
            svc = c.app.state.svc  # type: ignore[attr-defined]
            wait_for(b.subscribed.is_set)
            events: list[dict[str, Any]] = []
            publish = svc.bus.publish

            def spy(event: str, data: dict[str, Any]) -> None:
                if event == "transport":
                    events.append(data)
                publish(event, data)

            svc.bus.publish = spy
            portal.call(b.stop)
            wait_for(lambda: any(not e["connected"] for e in events))
            assert events[-1]["kind"] == "bench_other"
            assert transports(c)["bench_other"]["connected"] is False


# ---------------------------------------------------------------- criterion 18


def test_no_log_line_carries_the_password(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with broker(username="someone-else") as (refusing, _):
        point(monkeypatch, tmp_path, "BENCH", f"mqtt://127.0.0.1:{refusing.port}")
        with broker() as (b, portal):
            point(monkeypatch, tmp_path, "BENCH_OTHER", f"mqtt://127.0.0.1:{b.port}")
            with running(settings, "bench", "bench_other"):
                wait_for(lambda: bool(refusing.connects))
                wait_for(b.subscribed.is_set)
                portal.call(b.send, "spare/state", b"not json")
                wait_for(lambda: "spare/state" in caplog.text)
    logged = [r.getMessage() + repr(r.__dict__) for r in caplog.records]
    assert any("bench" in line for line in logged)  # the failed connection was logged
    assert not any(PASSWORD in line for line in logged)


def _self_signed(tmp_path: Path) -> tuple[ssl.SSLContext, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test broker")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "broker.pem", tmp_path / "broker.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert_file, key_file)
    return ctx, cert_file


@pytest.mark.parametrize("trusted", [False, True])
def test_mqtts_verifies_the_brokers_certificate_against_the_system_trust_store(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, trusted: bool
) -> None:
    tls, cert = _self_signed(tmp_path)
    if trusted:
        monkeypatch.setenv("SSL_CERT_FILE", str(cert))  # what the system trust store holds
    else:
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "no-such-bundle.pem"))
    with broker(tls=tls) as (b, _):
        point(monkeypatch, tmp_path, "BENCH", f"mqtts://127.0.0.1:{b.port}")
        with running(settings, "bench") as c:
            if trusted:
                wait_for(b.subscribed.is_set)
                assert transports(c)["bench"]["connected"] is True
            else:
                time.sleep(1.5)
                assert b.connects == [] and transports(c)["bench"]["connected"] is False

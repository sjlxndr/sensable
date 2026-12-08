# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from sensable.push import format_value, generate_vapid_pem, vapid_public_key

from .conftest import bridge_devices, feed


def test_vapid_public_key_is_uncompressed_point() -> None:
    import base64

    key = vapid_public_key(generate_vapid_pem())
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    assert len(raw) == 65 and raw[0] == 4


def test_format_value_units() -> None:
    assert format_value(0.0, "°C", "fahrenheit") == "32.0 °F"
    assert format_value(21.04, "°C", "celsius") == "21.0 °C"
    assert format_value(12.5, "W", "celsius") == "12.5 W"


def test_notifier_fanout_and_rate_limit(client: TestClient, tmp_path: Any) -> None:
    feed(client, "zigbee2mqtt/bridge/devices", bridge_devices())
    svc = client.app.state.svc  # type: ignore[attr-defined]
    n = svc.notifier
    n.private_pem = generate_vapid_pem()
    sent: list[dict[str, Any]] = []

    async def fake_send(sub: dict[str, Any], msg: dict[str, Any], urgency: str = "normal") -> bool:
        sent.append({"sub": sub["id"], **msg, "urgency": urgency})
        return True

    n.send = fake_send
    n.cfg.alerts.max_notifications_per_hour = 2
    # admin subscribes; viewer exists but has no subscription
    client.get("/api/v1/me")
    user = client.portal.call(svc.storage.ensure_user, "admin@example.com", None)
    client.portal.call(
        svc.storage.add_push_subscription,
        user["id"],
        "https://push.example.net/abc",
        "p",
        "a",
        "UA",
    )
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    for _ in range(4):
        client.portal.call(
            svc.transports.handle,
            "zigbee2mqtt/greenhouse_plug/availability",
            b'{"state":"offline"}',
            t0,
        )
        client.portal.call(
            svc.transports.handle,
            "zigbee2mqtt/greenhouse_plug/availability",
            b'{"state":"online"}',
            t0,
        )
    assert len(sent) == 2  # capped per hour
    assert sent[0]["title"] == "Device offline"
    assert sent[0]["tag"] == "offline|zigbee:0x282c020000000003"

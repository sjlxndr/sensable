# SPDX-License-Identifier: Apache-2.0
"""Compose's side of the transports' setup, and the keys renamed by it. Spec:
docs/specs/transports.md, Phase 2c, criterion 44."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = re.compile(r"SENSABLE_(MQTT_|ZIGBEE_|Z2M_|SERIAL_GID)")
EXEMPT = (
    "docs/specs/",
    "docs/plans/",
    "docs/adr/",
    "CHANGELOG.md",
    "tests/ci/test_compose_transports.py",
)


def _config(tmp_path: Path, env: str) -> dict:
    shutil.copy2(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    for stub in ("secrets/pomerium.env", "data/app.env"):
        (tmp_path / stub).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / stub).touch()
    (tmp_path / ".env").write_text(env)
    out = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "dev",
            "--profile",
            "zigbee",
            "--profile",
            "blue",
            "--profile",
            "green",
            "config",
            "--format",
            "json",
        ],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)


def test_the_app_reads_the_transports_secrets_and_no_old_password(tmp_path: Path):
    conf = _config(tmp_path, "")
    assert "mqtt_sensable" not in conf.get("secrets", {})
    # The app runs as one of two colors (docs/specs/blue-green-standup.md); both share the anchor.
    for name in ("app-blue", "app-green"):
        app = conf["services"][name]
        assert "SENSABLE_MQTT_PASSWORD_FILE" not in app["environment"]
        assert "mqtt_sensable" not in [s["source"] for s in app.get("secrets", [])]
        mount = next(v for v in app["volumes"] if v["target"] == "/run/secrets/transports")
        assert mount["source"] == str(tmp_path / "secrets" / "transports")
        assert mount["read_only"] is True


def test_the_renamed_keys_reach_zigbee2mqtt_and_the_simulator(tmp_path: Path):
    conf = _config(
        tmp_path,
        "SENSABLE_ZIGBEE2MQTT_SERIAL_PORT=/dev/ttyUSB7\n"
        "SENSABLE_ZIGBEE2MQTT_SERIAL_GID=44\n"
        "SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND=192.0.2.5\n"
        "SENSABLE_ZIGBEE2MQTT_FRONTEND_PORT=18080\n"
        "SENSABLE_ZIGBEE2MQTT_BASE_TOPIC=zb\n"
        "SENSABLE_ZIGBEE2MQTT_CHANNEL=15\n",
    )
    z2m = conf["services"]["zigbee2mqtt"]
    assert [d["source"] for d in z2m["devices"]] == ["/dev/ttyUSB7"]
    assert z2m["group_add"] == ["44"]
    (port,) = z2m["ports"]
    assert (port["host_ip"], port["published"], port["target"]) == ("192.0.2.5", "18080", 8080)
    sim = conf["services"]["simulator"]["environment"]
    assert sim["MQTT_BASE_TOPIC"] == "zb" and sim["SENSABLE_SIM_CHANNEL"] == "15"


def test_no_file_names_an_old_key():
    """A textual property: the renamed keys are gone outside the records of why."""
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    named = [
        f
        for f in files
        if not f.startswith(EXEMPT)
        and (ROOT / f).is_file()
        and OLD.search((ROOT / f).read_text(errors="replace"))
    ]
    assert named == []

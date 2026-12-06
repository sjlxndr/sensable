# SPDX-License-Identifier: Apache-2.0
import os
from datetime import timedelta

import pytest
from pydantic import ValidationError

from zbui.config import (
    Settings,
    SiteConfig,
    load_site_config,
    parse_duration,
    site_config_schema,
)

from .conftest import REPO, site_config


def test_example_config_is_valid() -> None:
    cfg = load_site_config(REPO / "config" / "zbui.example.yaml")
    assert cfg.auth.users, "example should show at least one user"


def test_durations() -> None:
    assert parse_duration("90s") == timedelta(seconds=90)
    assert parse_duration("2h") == timedelta(hours=2)
    with pytest.raises(ValueError, match="invalid duration"):
        parse_duration("soon")


def test_rule_needs_one_bound() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        site_config(alerts={"rules": [{"name": "x", "property": "temperature"}]})


@pytest.mark.parametrize(
    "rule",
    [
        {"id": "offline", "name": "Gone"},
        {"id": "stale", "name": "Quiet"},
        {"name": "Battery low"},
    ],
)
def test_a_rule_may_not_take_a_built_in_rules_id(rule: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="reserved for the built-in rules"):
        site_config(alerts={"rules": [{**rule, "property": "battery", "below": 30}]})


def test_unknown_location_rejected() -> None:
    with pytest.raises(ValidationError, match="unknown location"):
        site_config(devices={"a": {"location": "nowhere"}})


def test_unknown_keys_rejected() -> None:
    with pytest.raises(ValidationError):
        SiteConfig.model_validate({"sight": {}})


def test_allowlist_case_insensitive() -> None:
    cfg = site_config()
    assert cfg.auth.find("ADMIN@example.com") is not None
    assert cfg.auth.find("intruder@example.com") is None


def test_json_schema_in_sync() -> None:
    """config/zbui.schema.json must match the model. Regenerate with `make schema`."""
    import json

    committed = json.loads((REPO / "config" / "zbui.schema.json").read_text())
    from zbui.designations.kind import installed as installed_types
    from zbui.panels.kind import installed as installed_kinds

    schema = site_config_schema(installed_kinds(), installed_types())
    assert schema == committed, "run `make schema`"


def test_timezone_must_be_iana() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        site_config(site={"name": "x", "timezone": "America/Chicagoo"})


# ---------------------------------------------------------------- Settings checks (docs/specs/env-passthrough.md)
@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("ZBUI_LOG_LEVEL", "verbose"),
        ("ZBUI_AUTH_LAN_CIDRS", '["8.8.8.0/24"]'),
        ("ZBUI_AUTH_LAN_CIDRS", '["0.0.0.0/0"]'),
        ("ZBUI_AUTH_LAN_CIDRS", '["10.0.0.0/33"]'),
        ("ZBUI_AUTH_LAN_CIDRS", "[]"),
        ("ZBUI_AUTH_ALGORITHMS", '["HS256"]'),
        ("ZBUI_AUTH_ALGORITHMS", '["none"]'),
        ("ZBUI_AUTH_ALGORITHMS", "[]"),
    ],
)
def test_the_app_refuses_a_bad_setting_at_start(
    monkeypatch: pytest.MonkeyPatch, var: str, value: str
) -> None:
    monkeypatch.setenv(var, value)
    with pytest.raises(ValidationError, match=var.removeprefix("ZBUI_").lower()):
        Settings()


def test_the_settings_defaults_pass_their_own_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in list(os.environ):
        if k.startswith("ZBUI_"):
            monkeypatch.delenv(k)
    # Defaults are not validated unless passed in, so pass them in.
    fields = Settings.model_fields
    names = ("log_level", "auth_lan_cidrs", "auth_algorithms")
    Settings(**{n: fields[n].default for n in names})
    assert Settings(log_level="warning").log_level == "warning"


def test_a_duration_too_long_to_hold_is_a_validation_error() -> None:
    with pytest.raises(ValidationError, match="invalid duration"):
        SiteConfig.model_validate({"retention": {"readings": "99999999999d"}})

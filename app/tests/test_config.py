# SPDX-License-Identifier: Apache-2.0
from datetime import timedelta

import pytest
from pydantic import ValidationError

from zbui.config import SiteConfig, load_site_config, parse_duration, site_config_schema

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

# SPDX-License-Identifier: Apache-2.0
"""Dew point and absolute humidity (docs/specs/derived-humidity.md): formula and properties."""

import math

import pytest

from sensable.catalog import ACCESS_STATE, PropertySpec
from sensable.derived import ABSOLUTE_HUMIDITY, DEW_POINT, compute, with_derived

TEMP = PropertySpec(property="temperature", type="numeric", name="temperature", unit="°C")
HUM = PropertySpec(property="humidity", type="numeric", name="humidity", unit="%")
BATT = PropertySpec(property="battery", type="numeric", name="battery", unit="%")
LQI = PropertySpec(property="linkquality", type="numeric", name="linkquality", unit="lqi")


def props(*specs: PropertySpec) -> dict[str, PropertySpec]:
    return {s.property: s for s in specs}


# ---------------------------------------------------------------- formula


def test_reference_values() -> None:
    assert compute(20, 50) == {DEW_POINT: 9.26, ABSOLUTE_HUMIDITY: 8.62}


def test_saturated_air_has_dew_point_at_temperature() -> None:
    assert compute(20, 100)[DEW_POINT] == 20.0
    assert compute(-10, 100)[DEW_POINT] == -10.0


def test_overshoot_up_to_105_is_saturation() -> None:
    assert compute(20, 103) == compute(20, 100)
    assert compute(20, 105) == compute(20, 100)


def test_range_edges_are_accepted() -> None:
    for t, rh in [(-45, 100), (60, 100), (60, 1), (20, 105)]:
        v = compute(t, rh)
        assert v[DEW_POINT] is not None and v[ABSOLUTE_HUMIDITY] is not None, (t, rh)


@pytest.mark.parametrize(
    ("t", "rh"),
    [
        (math.nan, 50),
        (20, math.nan),
        (math.inf, 50),
        (-math.inf, 50),
        (20, math.inf),
        (True, 50),
        (20, True),
        (20, False),
        (20, 0),
        (20, -5),
        (20, 105.01),
        (20, 150),
        (-45.01, 50),
        (60.01, 50),
    ],
)
def test_refused_inputs_give_neither(t: float, rh: float) -> None:
    assert compute(t, rh) == {DEW_POINT: None, ABSOLUTE_HUMIDITY: None}


def test_dew_point_below_range_is_refused_alone() -> None:
    v = compute(20, 0.1)
    assert v[DEW_POINT] is None
    assert v[ABSOLUTE_HUMIDITY] == 0.02


# ---------------------------------------------------------------- properties


def test_derived_properties_follow_humidity() -> None:
    out = with_derived(props(BATT, TEMP, HUM, LQI))
    assert list(out) == [
        "battery",
        "temperature",
        "humidity",
        DEW_POINT,
        ABSOLUTE_HUMIDITY,
        "linkquality",
    ]
    dp, ah = out[DEW_POINT], out[ABSOLUTE_HUMIDITY]
    assert (dp.type, dp.unit, dp.label, dp.access, dp.category, dp.derived) == (
        "numeric",
        "°C",
        "Dew point",
        ACCESS_STATE,
        None,
        True,
    )
    assert (ah.type, ah.unit, ah.label, ah.access, ah.category, ah.derived) == (
        "numeric",
        "g/m³",
        "Absolute humidity",
        ACCESS_STATE,
        None,
        True,
    )
    assert not out["temperature"].derived


def test_input_props_are_not_changed() -> None:
    p = props(TEMP, HUM)
    with_derived(p)
    assert list(p) == ["temperature", "humidity"]


def test_reported_dew_point_wins() -> None:
    own = PropertySpec(property=DEW_POINT, type="numeric", name=DEW_POINT, unit="°C")
    out = with_derived(props(TEMP, HUM, own))
    assert out[DEW_POINT] is own and not own.derived
    assert out[ABSOLUTE_HUMIDITY].derived


def test_reported_absolute_humidity_wins() -> None:
    own = PropertySpec(property=ABSOLUTE_HUMIDITY, type="numeric", name="ah", unit="g/m³")
    out = with_derived(props(TEMP, HUM, own))
    assert out[ABSOLUTE_HUMIDITY] is own
    assert out[DEW_POINT].derived


@pytest.mark.parametrize(
    "specs",
    [
        (PropertySpec(property="temperature", type="numeric", name="t", unit="°F"), HUM),
        (TEMP, PropertySpec(property="humidity", type="numeric", name="h", unit="g/m³")),
        (PropertySpec(property="temperature", type="text", name="t", unit="°C"), HUM),
        (TEMP,),
        (HUM,),
        (TEMP, PropertySpec(property="humidity", type="numeric", name="h")),
    ],
)
def test_no_derivation_without_both_inputs(specs: tuple[PropertySpec, ...]) -> None:
    out = with_derived(props(*specs))
    assert DEW_POINT not in out and ABSOLUTE_HUMIDITY not in out

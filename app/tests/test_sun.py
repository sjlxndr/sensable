# SPDX-License-Identifier: Apache-2.0
"""Sunrise and sunset, and when an output's events occur (docs/specs/scheduled-events.md,
criteria 1 and 2)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from sensable.schedule import Basis, Event, due, next_occurrence, occurrences
from sensable.sun import sun_time

CHICAGO = (41.85, -87.65, ZoneInfo("America/Chicago"))
SYDNEY = (-33.87, 151.21, ZoneInfo("Australia/Sydney"))
TROMSO = (69.65, 18.96, ZoneInfo("Europe/Oslo"))
OSLO = (59.91, 10.75, ZoneInfo("Europe/Oslo"))
ALL = frozenset({"mon", "tue", "wed", "thu", "fri", "sat", "sun"})


def local(tz: ZoneInfo, *args: int) -> datetime:
    return datetime(*args, tzinfo=tz)  # type: ignore[misc]


def basis(place: tuple[float, float, ZoneInfo] | None, zone: str = "America/Chicago") -> Basis:
    if place is None:
        return Basis(zone, None, None)
    lat, lon, tz = place
    return Basis(str(tz), lat, lon)


def ev(
    set: str = "on",
    at: str = "time",
    time: str | None = "19:00",
    offset: int = 0,
    days: frozenset[str] = ALL,
) -> Event:
    return Event(set=set, at=at, time=time if at == "time" else None, offset=offset, days=days)


# ---------------------------------------------------------------- criterion 1: the sun
# Published times (timeanddate.com, which follows NOAA's equations), local, to the minute.
@pytest.mark.parametrize(
    ("place", "day", "kind", "hh", "mm"),
    [
        (CHICAGO, date(2026, 6, 21), "sunrise", 5, 15),
        (CHICAGO, date(2026, 6, 21), "sunset", 20, 29),
        (CHICAGO, date(2026, 12, 21), "sunrise", 7, 14),
        (CHICAGO, date(2026, 12, 21), "sunset", 16, 22),
        # Sunrise in Sydney falls on the previous UTC date.
        (SYDNEY, date(2026, 6, 21), "sunrise", 6, 59),
        (SYDNEY, date(2026, 6, 21), "sunset", 16, 53),
    ],
)
def test_sunrise_and_sunset_are_within_two_minutes_of_published_times(
    place: tuple[float, float, ZoneInfo], day: date, kind: str, hh: int, mm: int
) -> None:
    lat, lon, tz = place
    got = sun_time(kind, day, lat, lon, tz)  # type: ignore[arg-type]
    assert got is not None
    assert got.tzinfo is not None
    assert got.astimezone(tz).date() == day
    want = local(tz, day.year, day.month, day.day, hh, mm)
    assert abs(got - want) <= timedelta(minutes=2), got.astimezone(tz)


def test_sydneys_sunrise_is_on_the_previous_utc_date() -> None:
    lat, lon, tz = SYDNEY
    got = sun_time("sunrise", date(2026, 6, 21), lat, lon, tz)
    assert got is not None and got.astimezone(UTC).date() == date(2026, 6, 20)


@pytest.mark.parametrize(
    ("lat", "lon", "day"),
    [
        (TROMSO[0], TROMSO[1], date(2026, 6, 21)),  # midnight sun
        (TROMSO[0], TROMSO[1], date(2026, 12, 21)),  # polar night
        (90.0, 0.0, date(2026, 6, 21)),
        (90.0, 0.0, date(2026, 12, 21)),
        (-90.0, 0.0, date(2026, 6, 21)),
        (-90.0, 180.0, date(2026, 12, 21)),
        (-90.0, -180.0, date(2026, 3, 20)),
    ],
)
def test_no_sunrise_or_sunset_where_the_sun_does_not_cross_the_horizon(
    lat: float, lon: float, day: date
) -> None:
    tz = ZoneInfo("UTC")
    for kind in ("sunrise", "sunset"):
        got = sun_time(kind, day, lat, lon, tz)  # type: ignore[arg-type]
        if lat in (90.0, -90.0) and day == date(2026, 3, 20):
            continue  # at an equinox the pole may or may not cross: it only must not raise
        assert got is None, (kind, got)


# ---------------------------------------------------------------- criterion 2: occurrences
def test_a_time_event_occurs_at_its_time_on_its_days_only() -> None:
    tz = CHICAGO[2]
    weekdays = frozenset({"mon", "tue", "wed", "thu", "fri"})
    # 2026-06-19 is a Friday, 2026-06-22 a Monday.
    got = occurrences(
        [ev("on", time="19:00", days=weekdays)],
        basis(CHICAGO),
        local(tz, 2026, 6, 19, 0, 0),
        local(tz, 2026, 6, 23, 0, 0),
    )
    assert [o.at for o in got] == [
        local(tz, 2026, 6, 19, 19, 0).astimezone(UTC),
        local(tz, 2026, 6, 22, 19, 0).astimezone(UTC),
    ]
    assert all(o.value == "on" and o.position == 0 for o in got)


def test_the_window_is_open_before_and_closed_after() -> None:
    tz = CHICAGO[2]
    at = local(tz, 2026, 6, 19, 19, 0)
    events = [ev(time="19:00")]
    assert occurrences(events, basis(CHICAGO), at, at + timedelta(minutes=1)) == []
    got = occurrences(events, basis(CHICAGO), at - timedelta(minutes=1), at)
    assert [o.at for o in got] == [at.astimezone(UTC)]


def test_a_sun_event_occurs_at_sunrise_or_sunset_plus_its_offset() -> None:
    lat, lon, tz = CHICAGO
    day = date(2026, 6, 21)
    sunset = sun_time("sunset", day, lat, lon, tz)
    sunrise = sun_time("sunrise", day, lat, lon, tz)
    assert sunset is not None and sunrise is not None
    got = occurrences(
        [ev("off", "sunset", offset=15), ev("on", "sunrise", offset=-30)],
        basis(CHICAGO),
        local(tz, 2026, 6, 21, 0, 0),
        local(tz, 2026, 6, 22, 0, 0),
    )
    assert [(o.at, o.value, o.position) for o in got] == [
        (sunrise - timedelta(minutes=30), "on", 1),
        (sunset + timedelta(minutes=15), "off", 0),
    ]


def test_a_sun_event_past_midnight_belongs_to_its_own_date() -> None:
    lat, lon, tz = OSLO
    # 2026-06-21 is a Sunday; three hours after its sunset is early on Monday.
    sunset = sun_time("sunset", date(2026, 6, 21), lat, lon, tz)
    assert sunset is not None
    want = sunset + timedelta(minutes=180)
    assert want.astimezone(tz).date() == date(2026, 6, 22)
    got = occurrences(
        [ev("off", "sunset", offset=180, days=frozenset({"sun"}))],
        basis(OSLO),
        local(tz, 2026, 6, 21, 0, 0),
        local(tz, 2026, 6, 24, 0, 0),
    )
    assert [o.at for o in got] == [want]


def test_a_skipped_local_time_occurs_after_the_shift() -> None:
    tz = CHICAGO[2]
    got = occurrences(
        [ev(time="02:30")],
        basis(CHICAGO),
        local(tz, 2026, 3, 8, 0, 0),
        local(tz, 2026, 3, 8, 12, 0),
    )
    assert [o.at for o in got] == [datetime(2026, 3, 8, 8, 30, tzinfo=UTC)]  # 03:30 CDT


def test_a_repeated_local_time_occurs_at_the_first() -> None:
    tz = CHICAGO[2]
    got = occurrences(
        [ev(time="01:30")],
        basis(CHICAGO),
        local(tz, 2026, 11, 1, 0, 0),
        local(tz, 2026, 11, 1, 12, 0),
    )
    assert [o.at for o in got] == [datetime(2026, 11, 1, 6, 30, tzinfo=UTC)]  # 01:30 CDT


def test_next_is_the_first_occurrence_after_now() -> None:
    tz = CHICAGO[2]
    now = local(tz, 2026, 6, 19, 20, 0)  # a Friday
    events = [ev("on", time="19:00"), ev("off", time="23:00", days=frozenset({"tue"}))]
    got = next_occurrence(events, basis(CHICAGO), now)
    assert got is not None
    assert (got.at, got.value) == (local(tz, 2026, 6, 20, 19, 0).astimezone(UTC), "on")
    only_tue = next_occurrence(events[1:], basis(CHICAGO), now)
    assert only_tue is not None
    assert only_tue.at == local(tz, 2026, 6, 23, 23, 0).astimezone(UTC)


def test_next_is_none_for_a_sun_event_without_a_location() -> None:
    now = datetime(2026, 6, 19, 12, 0, tzinfo=UTC)
    assert next_occurrence([ev("on", "sunset")], basis(None), now) is None
    assert occurrences([ev("on", "sunset")], basis(None), now, now + timedelta(days=3)) == []


def test_next_is_none_with_no_sunrise_for_eight_days() -> None:
    now = datetime(2026, 6, 19, 12, 0, tzinfo=UTC)
    assert next_occurrence([ev("on", "sunrise")], basis(TROMSO), now) is None


# ---------------------------------------------------------------- taking: the latest due
def test_due_is_the_latest_occurrence_then_the_later_position() -> None:
    tz = CHICAGO[2]
    now = local(tz, 2026, 6, 19, 23, 30)
    events = [ev("on", time="19:00"), ev("off", time="23:00"), ev("on", time="23:00")]
    got = due(events, basis(CHICAGO), local(tz, 2026, 6, 19, 18, 0), now)
    assert got is not None
    assert (got.at, got.value, got.position) == (
        local(tz, 2026, 6, 19, 23, 0).astimezone(UTC),
        "on",
        2,
    )
    assert due(events, basis(CHICAGO), now, now) is None


def test_due_looks_back_no_more_than_seven_days() -> None:
    tz = TROMSO[2]
    # The last sunrise in Tromsø before the midnight sun is weeks before the solstice.
    now = local(tz, 2026, 6, 21, 12, 0)
    events = [ev("on", "sunrise")]
    assert due(events, basis(TROMSO), local(tz, 2026, 4, 1, 0, 0), now) is None
    assert occurrences(events, basis(TROMSO), local(tz, 2026, 4, 1, 0, 0), now) != []

# SPDX-License-Identifier: Apache-2.0
"""When an output's events occur (docs/specs/scheduled-events.md, Terms and Behaviors 2 to 6).

An occurrence belongs to a local calendar date in the site's time zone that is one of its
event's days: the event's time on that date, or that date's sunrise or sunset plus its offset.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .sun import sun_time

LOOK_BACK = timedelta(days=7)
LOOK_AHEAD = timedelta(days=8)

OnOff = Literal["on", "off"]
At = Literal["time", "sunrise", "sunset"]
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAYS: tuple[Day, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Event:
    set: OnOff
    at: At
    time: str | None
    offset: int
    days: frozenset[str]
    id: int = 0

    def out(self) -> dict[str, object]:
        return {
            "id": self.id,
            "set": self.set,
            "at": self.at,
            "time": self.time,
            "offset": self.offset,
            "days": [d for d in DAYS if d in self.days],
        }


@dataclass(frozen=True)
class Basis:
    """The site's time zone and location: what occurrences are computed from."""

    timezone: str
    latitude: float | None
    longitude: float | None

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def out(self) -> dict[str, object]:
        return {"timezone": self.timezone, "latitude": self.latitude, "longitude": self.longitude}


@dataclass(frozen=True)
class Occurrence:
    at: datetime
    value: OnOff
    position: int

    def out(self) -> dict[str, str]:
        return {"value": self.value, "at": self.at.isoformat()}


def _on(event: Event, day: date, basis: Basis) -> datetime | None:
    if DAYS[day.weekday()] not in event.days:
        return None
    tz = basis.tz
    if event.at == "time":
        assert event.time is not None
        hh, mm = event.time.split(":")
        local = datetime.combine(day, time(int(hh), int(mm)), tzinfo=tz)  # fold=0
        return local.astimezone(UTC)
    if basis.latitude is None or basis.longitude is None:
        return None
    sun = sun_time(event.at, day, basis.latitude, basis.longitude, tz)
    return None if sun is None else sun + timedelta(minutes=event.offset)


def occurrences(
    events: list[Event], basis: Basis, after: datetime, through: datetime
) -> list[Occurrence]:
    """Every occurrence in (``after``, ``through``], by instant, then by event position."""
    if not events or through <= after:
        return []
    tz = basis.tz
    # An offset of up to three hours can move an occurrence across midnight.
    first = after.astimezone(tz).date() - timedelta(days=1)
    last = through.astimezone(tz).date() + timedelta(days=1)
    found: list[Occurrence] = []
    day = first
    while day <= last:
        for position, event in enumerate(events):
            at = _on(event, day, basis)
            if at is not None and after < at <= through:
                found.append(Occurrence(at, event.set, position))
        day += timedelta(days=1)
    found.sort(key=lambda o: (o.at, o.position))
    return found


def due(events: list[Event], basis: Basis, after: datetime, now: datetime) -> Occurrence | None:
    """The latest occurrence in (``after``, ``now``], looking back no more than 7 days."""
    found = occurrences(events, basis, max(after, now - LOOK_BACK), now)
    return found[-1] if found else None


def next_occurrence(events: list[Event], basis: Basis, now: datetime) -> Occurrence | None:
    found = occurrences(events, basis, now, now + LOOK_AHEAD)
    return found[0] if found else None

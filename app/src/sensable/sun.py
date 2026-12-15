# SPDX-License-Identifier: Apache-2.0
"""Sunrise and sunset from NOAA's solar position equations (docs/specs/scheduled-events.md,
Behavior 2).

Accurate to about a minute at the latitudes people live at. The sun rises or sets when its
center is 0.833° below the horizon, which allows for refraction and the sun's radius.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

Kind = Literal["sunrise", "sunset"]
ZENITH = 90.833


def _julian(t: datetime) -> float:
    return t.timestamp() / 86400.0 + 2440587.5


def _solar(t: datetime) -> tuple[float, float]:
    """The sun's declination (degrees) and the equation of time (minutes) at ``t``."""
    c = (_julian(t) - 2451545.0) / 36525.0
    l0 = (280.46646 + c * (36000.76983 + c * 0.0003032)) % 360.0
    m = 357.52911 + c * (35999.05029 - 0.0001537 * c)
    e = 0.016708634 - c * (0.000042037 + 0.0000001267 * c)
    mr = math.radians(m)
    center = (
        math.sin(mr) * (1.914602 - c * (0.004817 + 0.000014 * c))
        + math.sin(2 * mr) * (0.019993 - 0.000101 * c)
        + math.sin(3 * mr) * 0.000289
    )
    omega = math.radians(125.04 - 1934.136 * c)
    apparent = math.radians(l0 + center - 0.00569 - 0.00478 * math.sin(omega))
    mean_obliquity = (
        23.0 + (26.0 + (21.448 - c * (46.815 + c * (0.00059 - c * 0.001813))) / 60.0) / 60.0
    )
    obliquity = math.radians(mean_obliquity + 0.00256 * math.cos(omega))
    declination = math.degrees(math.asin(math.sin(obliquity) * math.sin(apparent)))
    y = math.tan(obliquity / 2) ** 2
    l0r = math.radians(l0)
    eq_time = 4.0 * math.degrees(
        y * math.sin(2 * l0r)
        - 2 * e * math.sin(mr)
        + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
        - 0.5 * y * y * math.sin(4 * l0r)
        - 1.25 * e * e * math.sin(2 * mr)
    )
    return declination, eq_time


def _event(kind: Kind, base: datetime, lat: float, lon: float) -> datetime | None:
    """The sunrise or sunset nearest the solar noon of the UTC day starting at ``base``."""
    t = base + timedelta(minutes=720.0 - 4.0 * lon)
    for _ in range(3):
        declination, eq_time = _solar(t)
        phi, d = math.radians(lat), math.radians(declination)
        cos_ha = math.cos(math.radians(ZENITH)) / (math.cos(phi) * math.cos(d)) - math.tan(
            phi
        ) * math.tan(d)
        if not -1.0 <= cos_ha <= 1.0:
            return None
        ha = math.degrees(math.acos(cos_ha))
        noon = 720.0 - 4.0 * lon - eq_time
        minutes = noon - 4.0 * ha if kind == "sunrise" else noon + 4.0 * ha
        t = base + timedelta(minutes=minutes)
    return t.replace(microsecond=0)


def sun_time(kind: Kind, day: date, lat: float, lon: float, tz: ZoneInfo) -> datetime | None:
    """The sunrise or sunset on the local date ``day`` in ``tz``, in UTC, or None on a date
    the sun does not cross the horizon there."""
    for shift in (0, -1, 1):
        d = day + timedelta(days=shift)
        got = _event(kind, datetime(d.year, d.month, d.day, tzinfo=UTC), lat, lon)
        if got is not None and got.astimezone(tz).date() == day:
            return got
    return None

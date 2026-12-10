# SPDX-License-Identifier: Apache-2.0
"""Blue/green role resolution (docs/specs/blue-green-standup.md).

A container's role is derived, not stored: it is *active* when its immutable ``SENSABLE_COLOR``
equals the color named in ``data/deploy/active_color``, and not-active otherwise. A missing, empty
or unrecognized value in that file leaves nobody active, which is the safe failure. The settled
*parked* and *active* roles and the transitional *starting* and *stopping* phases live in the app's
lifespan, not here; this module only answers which color the file asks for and whether a given color
is the active one.
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

VALID_COLORS = ("blue", "green")


def desired_active(active_color_text: str | None) -> str | None:
    """The color the file asks to be active, or None when it is missing, empty or unrecognized."""
    if active_color_text is None:
        return None
    value = active_color_text.strip()
    return value if value in VALID_COLORS else None


def is_active(my_color: str, active_color_text: str | None) -> bool:
    """Whether a container of ``my_color`` is the active one for the given file contents."""
    return my_color in VALID_COLORS and desired_active(active_color_text) == my_color


def read_active_color(path: Path) -> str | None:
    """The raw contents of the active-color file, or None when it is absent or unreadable."""
    try:
        return path.read_text()
    except (FileNotFoundError, OSError):
        return None


def blue_green_enabled(color: str | None) -> bool:
    """Whether this container takes part in blue/green. With no color set, it is always active."""
    return color is not None


def is_color_active(my_color: str | None, path: Path) -> bool:
    """Whether this container should be active now: true when blue/green is off, else per the file."""
    if not blue_green_enabled(my_color):
        return True
    assert my_color is not None  # narrowed by blue_green_enabled
    return is_active(my_color, read_active_color(path))

# SPDX-License-Identifier: Apache-2.0
"""Ids derived from names: location ids, and panel ids in the UI and the config."""

from __future__ import annotations

import re

_CUT = 59  # leaves room for a "-200" suffix within the 63 characters an id allows
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def slug(name: str, fallback: str) -> str:
    """``name`` lowercased, each run outside ``a-z0-9`` a ``-``, cut to 59; ``fallback`` if empty."""
    return _NOT_SLUG.sub("-", name.lower()).strip("-")[:_CUT].strip("-") or fallback

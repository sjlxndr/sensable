# SPDX-License-Identifier: Apache-2.0
"""Text rules shared by names, titles and labels."""

from __future__ import annotations

import re

CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ufdd0-\ufdef\ufffe\uffff]")
MAX_TEXT = 60


def trim(s: str) -> str:
    """Strip what Python's ``str.strip()`` strips plus U+FEFF, a superset of JS ``trim()``."""
    i, j = 0, len(s)
    while i < j and (s[i].isspace() or s[i] == "\ufeff"):
        i += 1
    while j > i and (s[j - 1].isspace() or s[j - 1] == "\ufeff"):
        j -= 1
    return s[i:j]


def clean_text(raw: str, what: str) -> str:
    """``raw`` trimmed, or ``ValueError`` unless that is 1 to 60 characters with no control
    characters."""
    text = trim(raw)
    if not text:
        raise ValueError(f"{what} must not be empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"{what} must be at most {MAX_TEXT} characters")
    if CONTROL.search(text):
        raise ValueError(f"{what} must not contain control characters")
    return text

# SPDX-License-Identifier: Apache-2.0
import pytest

from sensable.panels.kind import installed
from tests.conftest import settings

__all__ = ["needs_chart", "settings"]

needs_chart = pytest.mark.skipif(
    "chart" not in {k.kind for k in installed()},
    reason="reads running periods through a chart panel, whose kind is not installed",
)

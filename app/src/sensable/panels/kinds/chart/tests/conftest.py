# SPDX-License-Identifier: Apache-2.0
import pytest

from sensable.designations.kind import installed
from tests.conftest import settings

__all__ = ["needs_appliance", "settings"]

needs_appliance = pytest.mark.skipif(
    "powered_appliance" not in {t.kind for t in installed()},
    reason="shades a powered_appliance designation, whose type is not installed",
)

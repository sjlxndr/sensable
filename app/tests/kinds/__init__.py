# SPDX-License-Identifier: Apache-2.0
"""Throwaway panel kinds and throwaway designation types, one of them kinded, for core tests
(docs/specs/kind-add-ons.md, "Tests and checks"). Core tests pass them to ``create_app`` and
``site_config`` explicitly; discovery never finds them."""

from .probe import KIND as PROBE
from .probe_kinded import TYPE as PROBE_KINDED
from .probe_other import KIND as PROBE_OTHER
from .probe_type import TYPE as PROBE_TYPE

__all__ = ["PROBE", "PROBE_KINDED", "PROBE_OTHER", "PROBE_TYPE"]

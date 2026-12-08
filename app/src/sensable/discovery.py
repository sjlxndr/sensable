# SPDX-License-Identifier: Apache-2.0
"""Finding add-on folders (docs/specs/kind-add-ons.md, "Where a kind lives").

Imports nothing from ``sensable``, so a kind may import any core module without a cycle; the core
calls ``discover`` on first use, never when a module is imported.
"""

from __future__ import annotations

import importlib
import pkgutil
import typing
from typing import Any


class DiscoveryError(Exception):
    pass


def _declares(model: Any, name: str) -> bool:
    fields = getattr(model, "model_fields", {})
    kind = fields.get("kind")
    if kind is None:
        return False
    ann = kind.annotation
    return typing.get_origin(ann) is typing.Literal and typing.get_args(ann) == (name,)


def discover(package: str, attr: str, models: tuple[str, ...] = ()) -> list[Any]:
    """``attr`` of each folder (subpackage) of ``package``, ordered by folder name. Fails naming
    the folder when it exports no ``attr``, when that export's ``kind`` is not the folder's name,
    or when one of its ``models`` does not declare ``kind`` as the folder's name alone."""
    pkg = importlib.import_module(package)
    found = []
    for mod in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if not mod.ispkg:
            continue
        where = f"{package}.{mod.name}"
        obj = getattr(importlib.import_module(where), attr, None)
        if obj is None:
            raise DiscoveryError(f"{where} exports no {attr}")
        if getattr(obj, "kind", None) != mod.name:
            raise DiscoveryError(
                f"{where}: its {attr}.kind is {getattr(obj, 'kind', None)!r}, "
                f"not the folder's name {mod.name!r}"
            )
        for name in models:
            if not _declares(getattr(obj, name, None), mod.name):
                raise DiscoveryError(
                    f"{where}: {attr}.{name} must declare kind: Literal[{mod.name!r}]"
                )
        found.append(obj)
    return found

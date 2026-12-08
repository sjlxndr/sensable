# SPDX-License-Identifier: Apache-2.0
"""How the core finds panel kinds and designation types, and that it names none of them
(docs/specs/kind-add-ons.md, "Where a kind lives", criteria 3, 9 and 10)."""

from __future__ import annotations

import re
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from sensable.designations.kind import installed as installed_types
from sensable.discovery import DiscoveryError, discover
from sensable.panels.kind import installed as installed_kinds

from .conftest import REPO

APP = REPO / "app"
KIND_DIRS = [
    APP / "src/sensable/panels/kinds",
    APP / "src/sensable/designations/types",
    REPO / "web/src/panels/kinds",
    REPO / "web/src/designations/types",
]

TYPE_SRC = """
from typing import Literal
from pydantic import BaseModel

class Model(BaseModel):
    kind: Literal[{model}]
    name: str

class ModelIn(BaseModel):
    kind: Literal[{model_in}]
    name: str

class Type:
    kind = {kind}
    Model = Model
    ModelIn = ModelIn

TYPE = Type()
"""


@pytest.fixture
def scratch(tmp_path: Path) -> Iterator[Path]:
    """A ``scratchkinds`` package on ``sys.path``; its imports are forgotten afterward."""
    (tmp_path / "scratchkinds").mkdir()
    (tmp_path / "scratchkinds/__init__.py").write_text("")
    sys.path.insert(0, str(tmp_path))
    yield tmp_path / "scratchkinds"
    sys.path.remove(str(tmp_path))
    for name in [m for m in sys.modules if m == "scratchkinds" or m.startswith("scratchkinds.")]:
        del sys.modules[name]


def folder(pkg: Path, name: str, src: str) -> None:
    (pkg / name).mkdir()
    (pkg / name / "__init__.py").write_text(textwrap.dedent(src))


def test_discover_imports_each_folder(scratch: Path) -> None:
    folder(scratch, "beta", "class K:\n    kind = 'beta'\nKIND = K()\n")
    folder(scratch, "alpha", "class K:\n    kind = 'alpha'\nKIND = K()\n")
    (scratch / "loose.py").write_text("KIND = None\n")
    assert [k.kind for k in discover("scratchkinds", "KIND")] == ["alpha", "beta"]


def test_discover_fails_naming_a_folder_with_no_export(scratch: Path) -> None:
    folder(scratch, "empty", "")
    with pytest.raises(DiscoveryError, match=r"scratchkinds\.empty.*KIND"):
        discover("scratchkinds", "KIND")


def test_discover_fails_naming_a_folder_whose_kind_differs(scratch: Path) -> None:
    folder(scratch, "alpha", "class K:\n    kind = 'beta'\nKIND = K()\n")
    with pytest.raises(DiscoveryError, match=r"scratchkinds\.alpha.*'beta'"):
        discover("scratchkinds", "KIND")


@pytest.mark.parametrize(
    ("model", "model_in", "bad"),
    [("'other'", "'mine'", "Model"), ("'mine'", "'mine', 'other'", "ModelIn")],
)
def test_discover_fails_naming_a_type_whose_models_do_not_declare_its_kind(
    scratch: Path, model: str, model_in: str, bad: str
) -> None:
    folder(scratch, "mine", TYPE_SRC.format(kind="'mine'", model=model, model_in=model_in))
    with pytest.raises(DiscoveryError, match=rf"scratchkinds\.mine.*{bad}"):
        discover("scratchkinds", "TYPE", models=("Model", "ModelIn"))


def test_discover_accepts_a_type_whose_models_declare_its_kind(scratch: Path) -> None:
    folder(scratch, "fine", TYPE_SRC.format(kind="'fine'", model="'fine'", model_in="'fine'"))
    (found,) = discover("scratchkinds", "TYPE", models=("Model", "ModelIn"))
    assert found.kind == "fine"


def test_discovery_imports_nothing_from_sensable() -> None:
    code = "import sys, sensable.discovery; print(sorted(m for m in sys.modules if m.startswith('sensable')))"
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "['sensable', 'sensable.discovery']"


def test_importing_the_config_discovers_nothing() -> None:
    code = (
        "import sys, sensable.config, sensable.api.app; "
        "print([m for m in sys.modules if '.kinds.' in m or '.types.' in m])"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def folders(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir() if p.is_dir() and not p.name.startswith("__"))


def test_both_sides_hold_the_same_kinds_and_types() -> None:
    assert sorted(k.kind for k in installed_kinds()) == folders(REPO / "web/src/panels/kinds")
    assert sorted(t.kind for t in installed_types()) == folders(REPO / "web/src/designations/types")


# ---------------------------------------------------------------- core names no kind
def installed_names() -> set[str]:
    return {k.kind for k in installed_kinds()} | {t.kind for t in installed_types()}


def core_files() -> list[Path]:
    """Every source file of the core: under ``app/src/sensable``, ``app/tests`` and ``web/src``,
    outside the kind and type folders, the migrations, and ``app/tests/test_migrations.py``,
    which name historical kinds as the migrations do."""
    roots = [APP / "src/sensable", APP / "tests", REPO / "web/src"]
    skip = [*KIND_DIRS, APP / "src/sensable/storage/migrations"]
    out = []
    for root in roots:
        for p in root.rglob("*"):
            if p.suffix not in (".py", ".ts", ".svelte", ".css") or not p.is_file():
                continue
            if any(p.is_relative_to(d) for d in skip) or "node_modules" in p.parts:
                continue
            if p == APP / "tests/test_migrations.py":
                continue
            out.append(p)
    return out


def kind_references(text: str, names: set[str]) -> list[str]:
    """Quoted literals equal to a name, and imports from a kind or type folder. Textual by
    nature: the property under test is what core files say."""
    found = []
    for m in re.finditer(r"([\"'`])([A-Za-z0-9_]+)\1", text):
        if m.group(2) in names:
            found.append(m.group(0))
    imports = r"(kinds[./]\w|designations[./]types[./]\w)"
    for m in re.finditer(rf"^\s*(?:from|import)\s+(?:\S*{imports}|\.+types\.\w).*$", text, re.M):
        found.append(m.group(0).strip())
    js = rf"""^\s*(?:import|export|\}})[^\n]*?from\s+["'][^"']*{imports}[^"']*["']"""
    for m in re.finditer(js, text, re.M):
        found.append(m.group(0).strip())
    return found


def test_core_names_no_kind() -> None:
    names = installed_names()
    hits = {
        str(p.relative_to(REPO)): refs
        for p in core_files()
        if (refs := kind_references(p.read_text(encoding="utf-8"), names))
    }
    assert hits == {}


@pytest.mark.parametrize(
    "src",
    [
        'KIND = "alpha"\n',
        "from sensable.panels.kinds.alpha import KIND\n",
        "from .kinds.alpha import KIND\n",
        "from .types.beta_type import TYPE\n",
        "import sensable.designations.types.beta_type\n",
        "import alpha from '../panels/kinds/alpha/index';\n",
        "import {\n  a,\n} from '../designations/types/beta_type/index';\n",
        "x = `beta_type`;\n",
    ],
)
def test_the_core_check_fails_when_a_kind_is_named(src: str) -> None:
    assert kind_references(src, {"alpha", "beta_type"})


def test_the_core_check_passes_names_that_merely_contain_a_kind() -> None:
    src = (
        "import { alpha } from '../lib/alpha';\nclass='alpha-grid'\nfrom .alpha import x\n"
        "import type { Device } from './types';\nimport types\n"
    )
    assert kind_references(src, {"alpha"}) == []

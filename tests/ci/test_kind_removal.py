# SPDX-License-Identifier: Apache-2.0
"""`.github/kind-removal`'s mechanics (docs/specs/kind-add-ons.md, "Tests and checks" and
criterion 11; docs/specs/transports.md, criterion 11), in a scratch repository with fakes of the
venv's python and of npm. The fakes record what they were run with and, at the pytest run, which
kind, type and transport folders the copy still holds."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KIND_DIRS = [
    "app/src/sensable/panels/kinds",
    "app/src/sensable/designations/types",
    "web/src/panels/kinds",
    "web/src/designations/types",
    "app/src/sensable/transports",
    "web/src/transports",
]
FAKE_PYTHON = r"""#!/usr/bin/env bash
echo "python $* | cwd=$PWD | PYTHONPATH=$PYTHONPATH" >> "$LOG"
if [[ "$1" == -c ]]; then
  echo "${FAKE_SENSABLE:-${PYTHONPATH%%:*}/sensable/__init__.py}"
  exit 0
fi
for d in app/src/sensable/panels/kinds app/src/sensable/designations/types \
  web/src/panels/kinds web/src/designations/types app/src/sensable/transports \
  web/src/transports; do
  (cd .. && find "$d" -mindepth 1 -maxdepth 1 | sort | sed 's/^/left /') >> "$LOG"
done
exit "${FAKE_PYTEST_STATUS:-0}"
"""
FAKE_NPM = r"""#!/usr/bin/env bash
echo "npm $* | cwd=$PWD" >> "$LOG"
[[ -e node_modules/pkg/index.js ]] || echo "npm: no node_modules" >> "$LOG"
"""


def executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def git_env(tmp_path: Path) -> dict[str, str]:
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\n\tname = test\n\temail = test\n[init]\n\tdefaultBranch = main\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return {**env, "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1"}


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    """A repository holding the script, one kind, one type and one transport on each side, and
    the core files beside them; a fake venv python and node_modules, untracked as in a checkout."""
    env = git_env(tmp_path)
    path = tmp_path / "repo"
    files = {
        ".github/kind-removal": (ROOT / ".github/kind-removal").read_text(),
        ".gitignore": ".venv\nnode_modules\n.tmp\n",
        "app/src/sensable/__init__.py": "",
        "app/src/sensable/panels/kinds/__init__.py": "",
        "app/src/sensable/panels/kinds/alpha/__init__.py": "KIND = 1\n",
        "app/src/sensable/panels/kinds/alpha/tests/test_alpha.py": "",
        "app/src/sensable/designations/types/__init__.py": "",
        "app/src/sensable/designations/types/beta/__init__.py": "TYPE = 1\n",
        "web/src/panels/kinds/alpha/index.ts": "export {};\n",
        "web/src/designations/types/beta/index.ts": "export {};\n",
        "app/src/sensable/transports/__init__.py": "CONTRACT = 1\n",
        "app/src/sensable/transports/gamma/__init__.py": "transport = 1\n",
        "app/src/sensable/transports/gamma/tests/test_gamma.py": "",
        "web/src/transports/gamma/index.ts": "export {};\n",
        "web/src/transport-registry.ts": "export {};\n",
        "web/src/panels/registry.ts": "export {};\n",
        "web/package.json": "{}\n",
    }
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    (path / ".github/kind-removal").chmod(0o755)
    (path / "untracked.txt").write_text("not copied\n")
    subprocess.run(["git", "init", "-q", str(path)], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "add", "-A"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "c"], env=env, check=True)
    (path / "untracked.txt").unlink()
    executable(path / ".venv/bin/python", FAKE_PYTHON)
    (path / "web/node_modules/pkg").mkdir(parents=True)
    (path / "web/node_modules/pkg/index.js").write_text("module.exports = 1;\n")
    bin_dir = tmp_path / "bin"
    executable(bin_dir / "npm", FAKE_NPM)
    log = tmp_path / "log"
    env = {**env, "PATH": f"{bin_dir}:{env['PATH']}", "LOG": str(log)}
    return path, env, log


def run(path: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(path / ".github/kind-removal")],
        cwd=path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_it_deletes_exactly_the_kind_type_and_transport_folders_then_runs_each_check(
    repo: tuple[Path, dict[str, str], Path],
) -> None:
    path, env, log = repo
    r = run(path, env)
    assert r.returncode == 0, r.stderr
    lines = log.read_text().splitlines()
    left = [x for x in lines if x.startswith("left ")]
    assert left == [
        "left app/src/sensable/panels/kinds/__init__.py",
        "left app/src/sensable/designations/types/__init__.py",
        "left app/src/sensable/transports/__init__.py",
    ]
    runs = [x for x in lines if not x.startswith("left ")]
    work = runs[0].split("PYTHONPATH=")[1].split(":")[0].removesuffix("/app/src")
    assert work != str(path) and not Path(work).exists()  # a copy, removed afterward
    assert runs[0].startswith("python -c ")
    pytest_run = runs[1]
    assert pytest_run.startswith("python -m pytest ")
    assert f"cwd={work}/app " in pytest_run
    assert f"PYTHONPATH={work}/app/src:{work}/app" in pytest_run
    for left_out in (
        "tests/test_config.py::test_example_config_is_valid",
        "tests/test_config.py::test_json_schema_in_sync",
        "tests/test_api.py::test_openapi_in_sync",
    ):
        assert f"--deselect {left_out}" in pytest_run
    assert "-m not example_config " in pytest_run  # the test_setup.py tests copying it
    assert " -n auto --maxprocesses=16" in pytest_run
    assert [x.split(" | ")[0] for x in runs[2:]] == [
        "npm run test",
        "npm run check",
        "npm run build",
    ]
    assert all(f"cwd={work}/web" in x for x in runs[2:])
    assert "npm: no node_modules" not in lines
    assert (path / "app/src/sensable/panels/kinds/alpha/__init__.py").exists()
    assert (path / "app/src/sensable/transports/gamma/__init__.py").exists()
    assert (path / "web/node_modules/pkg/index.js").read_text() == "module.exports = 1;\n"


def test_it_refuses_when_sensable_resolves_outside_the_copy(
    repo: tuple[Path, dict[str, str], Path],
) -> None:
    path, env, log = repo
    r = run(path, {**env, "FAKE_SENSABLE": str(path / "app/src/sensable/__init__.py")})
    assert r.returncode != 0
    assert "sensable imports from" in r.stderr
    assert not any(x.startswith("python -m pytest") for x in log.read_text().splitlines())


def test_a_failing_check_fails_it(repo: tuple[Path, dict[str, str], Path]) -> None:
    path, env, log = repo
    r = run(path, {**env, "FAKE_PYTEST_STATUS": "1"})
    assert r.returncode != 0
    assert not any(x.startswith("npm ") for x in log.read_text().splitlines())


def test_the_untracked_tree_is_not_copied(repo: tuple[Path, dict[str, str], Path]) -> None:
    path, env, _ = repo
    (path / "app/src/sensable/stray.py").write_text("import nothing\n")
    probe = path / ".venv/bin/python"
    probe.write_text(
        FAKE_PYTHON.replace(
            'exit "${FAKE_PYTEST_STATUS:-0}"',
            '[[ -e src/sensable/stray.py ]] && echo "stray copied" >> "$LOG"\nexit 0',
        )
    )
    r = run(path, env)
    assert r.returncode == 0, r.stderr
    assert "stray copied" not in (path.parent / "log").read_text()

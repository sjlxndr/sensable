# SPDX-License-Identifier: Apache-2.0
"""`.github/docs-only`, and the local suite's fetch of `main`, its history scan and its skip on
a docs-only head.

docs/adr/0019-local-suite-attested-before-merge.md, In scope items 4 and 6, Threat model 7 and 8
and Acceptance. Every repository here is a scratch one; the suite runs with fakes of `docker` and
`gh`, a `python3` that fails so a run going past the skip stops at its first install, and
`main`'s GitHub URL redirected to a scratch repository with git's `insteadOf`.
"""

import http.server
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MAIN_URL = "https://github.com/sjlxndr/sensable.git"
# A python3 that fails with this status: the suite's first use of it is creating the venv,
# the first step after the skip.
PAST_THE_SKIP = 3


def git_env(tmp_path: Path) -> dict[str, str]:
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\n\tname = test\n\temail = test\n[init]\n\tdefaultBranch = main\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return {**env, "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo: Path, *args: str, env: dict[str, str]) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def commit_all(repo: Path, env: dict[str, str], message: str = "c") -> str:
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "--allow-empty", "-m", message, env=env)
    return git(repo, "rev-parse", "HEAD", env=env)


@pytest.fixture
def repo(tmp_path: Path):
    """A repository whose first commit is the BASE every case compares against."""
    env = git_env(tmp_path)
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", env=env)
    (path / "README.md").write_text("readme\n")
    (path / "app.py").write_text("x = 1\n")
    (path / "notes.txt").write_text("notes\n")
    (path / "web").mkdir()
    (path / "web" / "main.ts").write_text("export {};\n")
    (path / "docs" / "api").mkdir(parents=True)
    (path / "docs" / "api" / "openapi.json").write_text("{}\n")
    (path / "docs" / "guide.md").write_text("guide\n")
    base = commit_all(path, env, "base")

    def docs_only(against: str = base) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(ROOT / ".github" / "docs-only"), against],
            cwd=path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    return path, env, base, docs_only


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def edit_readme(p: Path) -> None:
    write(p / "README.md", "changed\n")


def delete_guide(p: Path) -> None:
    (p / "docs" / "guide.md").unlink()


def rename_guide(p: Path) -> None:
    (p / "docs" / "guide.md").rename(p / "docs" / "howto.md")


def add_odd_names(p: Path) -> None:
    write(p / "docs" / "two words.md", "a\n")
    write(p / "docs" / "café.md", "b\n")


def edit_readme_and_app(p: Path) -> None:
    edit_readme(p)
    write(p / "app.py", "x = 2\n")


def rename_out_of_md(p: Path) -> None:
    (p / "docs" / "guide.md").rename(p / "docs" / "guide.txt")


def rename_into_md(p: Path) -> None:
    (p / "notes.txt").rename(p / "notes.md")


def edit_openapi(p: Path) -> None:
    write(p / "docs" / "api" / "openapi.json", '{"x": 1}\n')


def add_upper_md(p: Path) -> None:
    write(p / "docs" / "SHOUT.MD", "a\n")


def add_md_under_web(p: Path) -> None:
    write(p / "web" / "notes.md", "a\n")


@pytest.mark.parametrize(
    "change", [edit_readme, delete_guide, rename_guide, add_odd_names], ids=lambda f: f.__name__
)
def test_docs_only_accepts_markdown_changes(repo, change):
    path, env, _, docs_only = repo
    change(path)
    commit_all(path, env)
    r = docs_only()
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize(
    "change",
    [
        edit_readme_and_app,
        rename_out_of_md,
        rename_into_md,
        edit_openapi,
        add_upper_md,
        add_md_under_web,
    ],
    ids=lambda f: f.__name__,
)
def test_docs_only_refuses_any_other_change(repo, change):
    path, env, _, docs_only = repo
    change(path)
    commit_all(path, env)
    r = docs_only()
    assert r.returncode == 1, r.stderr


def test_docs_only_refuses_a_head_with_bases_tree(repo):
    path, env, _, docs_only = repo
    commit_all(path, env, "empty")
    r = docs_only()
    assert r.returncode == 1, r.stderr


def test_docs_only_refuses_a_base_ahead_in_a_non_markdown_path(repo):
    """A head behind `main`: BASE has a file the head lacks."""
    path, env, base, docs_only = repo
    write(path / "new.py", "y = 1\n")
    ahead = commit_all(path, env, "main moves on")
    git(path, "checkout", "-q", base, env=env)
    edit_readme(path)
    commit_all(path, env, "docs head")
    r = docs_only(ahead)
    assert r.returncode == 1, r.stderr


@pytest.mark.parametrize(
    "untracked",
    [False, True, "hidden"],
    ids=["modified", "untracked", "untracked-hidden-by-config"],
)
def test_docs_only_refuses_a_dirty_working_tree(repo, untracked):
    path, env, _, docs_only = repo
    edit_readme(path)
    commit_all(path, env)
    if untracked == "hidden":
        git(path, "config", "status.showUntrackedFiles", "no", env=env)
    if untracked:
        write(path / "stray.py", "z = 1\n")
    else:
        write(path / "app.py", "x = 3\n")
    r = docs_only()
    assert r.returncode == 1, r.stderr


def test_docs_only_reports_an_error_apart_from_not_docs_only(repo):
    path, env, _, docs_only = repo
    edit_readme(path)
    commit_all(path, env)
    r = docs_only("0" * 40)
    assert r.returncode not in (0, 1), r.stdout


# Fails the history scan, and only it, when FAKE_DOCKER_FAIL_HISTORY is set.
HISTORY_SCAN_FAILED = 5
FAKE_DOCKER = f"""#!/usr/bin/env bash
echo "docker $*" >>"$FAKE_LOG"
if [[ -n "${{FAKE_DOCKER_FAIL_HISTORY:-}}" && " $* " == *" git /repo "* ]]; then
  exit {HISTORY_SCAN_FAILED}
fi
"""
FAKE_PYTHON3 = f"""#!/usr/bin/env bash
echo "python3 $*" >>"$FAKE_LOG"
exit {PAST_THE_SKIP}
"""


@pytest.fixture
def suite(tmp_path: Path, request):
    """A depth-1 clone of a scratch `main` holding this branch's `.github/local-suite`,
    `.github/docs-only` and `.github/parallel`, for a test to make the head's commits on; with the parameter False, a
    full clone, as a run by hand in a dev checkout has. `merge-queue`'s own clone, a depth-1
    fetch of the head by SHA, is built by
    `test_suite_unshallows_the_heads_history_in_a_clone_made_as_merge_queue_makes_it`."""
    shallow = getattr(request, "param", True)
    env = git_env(tmp_path)
    src = tmp_path / "src"
    src.mkdir()
    git(src, "init", "-q", env=env)
    (src / ".github").mkdir()
    for name in ("local-suite", "docs-only", "parallel"):
        shutil.copy2(ROOT / ".github" / name, src / ".github" / name)
    # The suite starts the database from the image this names.
    shutil.copy2(ROOT / "compose.yaml", src / "compose.yaml")
    write(src / ".gitignore", ".tmp/\n.venv/\n")
    write(src / "README.md", "readme\n")
    write(src / "app.py", "x = 1\n")
    commit_all(src, env, "main")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(remote)], env=env, check=True)

    clone = tmp_path / "clone"
    clone.mkdir()
    git(clone, "init", "-q", env=env)
    depth = ["--depth", "1"] if shallow else []
    git(clone, "fetch", "-q", *depth, f"file://{remote}", "main", env=env)
    git(clone, "checkout", "-q", "--detach", "FETCH_HEAD", env=env)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (
        ("docker", FAKE_DOCKER),
        ("gh", "#!/usr/bin/env bash\n"),
        ("python3", FAKE_PYTHON3),
    ):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    log = tmp_path / "fake.log"

    def run(
        main_url: str = f"file://{remote}",
        extra_env: dict[str, str] | None = None,
        in_clone: Path = clone,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        log.write_text("")
        run_env = {
            **env,
            **(extra_env or {}),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "XDG_RUNTIME_DIR": str(runtime),
            "FAKE_LOG": str(log),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{main_url}.insteadOf",
            "GIT_CONFIG_VALUE_0": MAIN_URL,
        }
        r = subprocess.run(
            ["bash", str(in_clone / ".github" / "local-suite")],
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )
        return r, log.read_text()

    return clone, env, run


def gitleaks_ran(log: str) -> bool:
    return any(line.startswith("docker run") and "gitleaks" in line for line in log.splitlines())


def test_suite_skips_everything_after_gitleaks_on_a_docs_only_head(suite):
    clone, env, run = suite
    edit_readme(clone)
    commit_all(clone, env, "docs")
    r, log = run()
    assert r.returncode == 0, r.stderr
    assert "local-suite: docs only, skipped every step after gitleaks" in r.stdout
    assert gitleaks_ran(log)
    assert "python3" not in log
    started = [line for line in log.splitlines() if line.startswith("docker run")]
    assert started and all("gitleaks" in line for line in started), log


def test_suite_cleanup_removes_the_previous_tag_its_standup_leaves(suite):
    # docs/specs/standup-keeps-previous-image.md, criterion 6: the e2e run's standup tags
    # sensable:suite-<sha>-previous, which would otherwise hold the suite's image on disk.
    clone, env, run = suite
    edit_readme(clone)
    sha = commit_all(clone, env, "docs")[:12]
    r, log = run()
    assert r.returncode == 0, r.stderr
    assert f"docker image rm sensable:suite-{sha}-previous" in log.splitlines(), log


@pytest.mark.parametrize("change", [True, False], ids=["non-markdown", "mains-tree"])
def test_suite_goes_past_gitleaks_on_any_other_head(suite, change):
    clone, env, run = suite
    if change:
        write(clone / "app.py", "x = 2\n")
        commit_all(clone, env, "code")
    r, log = run()
    assert r.returncode == PAST_THE_SKIP, r.stderr
    assert gitleaks_ran(log)
    lines = log.splitlines()
    venv = next(i for i, line in enumerate(lines) if line.startswith("python3 -m venv"))
    assert any(lines.index(scan) < venv for scan in history_scans(log)), log
    timescale = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["timescale"]
    assert any(line.endswith(f" {timescale['image']}") for line in lines[:venv]), log


def test_suite_fails_before_gitleaks_when_main_cannot_be_fetched(suite, tmp_path: Path):
    clone, env, run = suite
    edit_readme(clone)
    commit_all(clone, env, "docs")
    r, log = run(main_url=f"file://{tmp_path / 'missing.git'}")
    assert r.returncode == 1
    assert "could not fetch main" in r.stderr
    assert "gh's active account" in r.stderr
    assert not gitleaks_ran(log)
    assert not (tmp_path / "runtime" / "sensable-local-suite.lock").exists()


class _Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="test"')
        self.end_headers()

    def log_message(self, *args):
        pass


def test_suite_fetch_never_prompts_for_credentials(suite, tmp_path: Path):
    _, _, run = suite
    server = http.server.HTTPServer(("127.0.0.1", 0), _Unauthorized)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    asked = tmp_path / "asked"
    askpass = tmp_path / "askpass"
    askpass.write_text(f"#!/usr/bin/env bash\necho asked >>{asked}\necho x\n")
    askpass.chmod(0o755)
    try:
        r, _ = run(
            main_url=f"http://127.0.0.1:{server.server_address[1]}/sensable.git",
            extra_env={"GIT_ASKPASS": str(askpass), "SSH_ASKPASS": str(askpass)},
        )
    finally:
        server.shutdown()
    assert r.returncode == 1
    assert "could not fetch main" in r.stderr
    assert not asked.exists()


@pytest.mark.parametrize("suite", [False], indirect=True, ids=["full-clone"])
def test_suite_fetches_main_in_full_into_a_full_clone(suite):
    clone, env, run = suite
    edit_readme(clone)
    commit_all(clone, env, "docs")
    r, _ = run()
    assert r.returncode == 0, r.stderr
    assert git(clone, "rev-parse", "--is-shallow-repository", env=env) == "false"


def test_suite_fails_when_docs_only_reports_an_error(suite):
    clone, env, run = suite
    write(clone / ".github" / "docs-only", "#!/usr/bin/env bash\nexit 7\n")
    commit_all(clone, env, "broken docs-only")
    r, log = run()
    assert r.returncode == 7
    assert ".github/docs-only failed (exit 7)" in r.stderr
    assert "python3" not in log


def history_scans(log: str) -> list[str]:
    return [
        line
        for line in log.splitlines()
        if line.startswith("docker run") and "gitleaks" in line and " git /repo " in f"{line} "
    ]


@pytest.mark.parametrize("suite", [True, False], indirect=True, ids=["shallow", "full-clone"])
def test_suite_scans_the_commits_the_head_adds_to_main(suite):
    """ADR-0019, In scope item 6 and Threat model 8: the range is main..HEAD, and a shallow
    clone is fetched in full first, so it holds those commits."""
    clone, env, run = suite
    main = git(clone, "rev-parse", "HEAD", env=env)
    write(clone / "notes.md", "a secret, later removed\n")
    commit_all(clone, env, "add")
    (clone / "notes.md").unlink()
    edit_readme(clone)
    commit_all(clone, env, "remove")
    r, log = run()
    assert r.returncode == 0, r.stderr
    assert git(clone, "rev-parse", "--is-shallow-repository", env=env) == "false"
    assert git(clone, "rev-list", "--count", f"{main}..HEAD", env=env) == "2"
    scans = history_scans(log)
    assert len(scans) == 1, log
    assert f"--log-opts={main}..HEAD" in scans[0]


def test_suite_fails_before_docs_only_when_the_history_scan_fails(suite):
    """ADR-0019, Threat model 8: on a docs-only head, which would otherwise pass."""
    clone, env, run = suite
    edit_readme(clone)
    commit_all(clone, env, "docs")
    r, log = run(extra_env={"FAKE_DOCKER_FAIL_HISTORY": "1"})
    assert r.returncode == HISTORY_SCAN_FAILED, r.stderr
    assert "docs only" not in r.stdout
    assert "python3" not in log


def test_suite_unshallows_the_heads_history_in_a_clone_made_as_merge_queue_makes_it(
    suite, tmp_path: Path
):
    """ADR-0019, In scope item 6: a depth-1 fetch of the head by SHA, so the clone's one shallow
    commit is the head, which `main` does not reach."""
    clone, env, run = suite
    main = git(clone, "rev-parse", "HEAD", env=env)
    write(clone / "notes.md", "added\n")
    commit_all(clone, env, "add")
    edit_readme(clone)
    head = commit_all(clone, env, "docs")
    remote = f"file://{tmp_path / 'remote.git'}"
    git(clone, "push", "-q", remote, "HEAD:refs/heads/head", env=env)
    mq = tmp_path / "mq"
    mq.mkdir()
    git(mq, "init", "-q", env=env)
    git(mq, "fetch", "-q", "--depth", "1", remote, head, env=env)
    git(mq, "checkout", "-q", "--detach", "FETCH_HEAD", env=env)
    r, log = run(in_clone=mq)
    assert r.returncode == 0, r.stderr
    assert git(mq, "rev-parse", "--is-shallow-repository", env=env) == "false"
    assert git(mq, "rev-list", "--count", f"{main}..HEAD", env=env) == "2"
    assert f"--log-opts={main}..HEAD" in history_scans(log)[0]

# Spec: the local suite runs its independent checks at once

Status: implemented (PR #180). Amends [ADR-0019](../adr/0019-local-suite-attested-before-merge.md) (In scope
item 6: how `.github/local-suite` runs its checks, not which).

## Audience

The owner, who asked for merges to take less time and checks that nothing the suite proved is
dropped to get there, and whoever changes `.github/local-suite` or the storage test fixture
next, who learns here which steps run side by side and what each may not share.

**Where the constraints conflict:**

* "Cut the time" against "the suite proves what it proves now". Every check stays; only their
  order and the processes they run in change. A check that cannot share the machine with
  another runs after the others rather than being dropped.
* Running steps at once against reading their output. Interleaved output from seven steps is
  unreadable, so each step writes its own log and the suite prints them one after another,
  named and timed, once all have finished.
* Running steps at once against ADR-0019's "exits non-zero on the first step that fails". A
  failing step stops itself at once, but the others in its group run to their end, so every
  failure in the group is reported in one run.
* One TimescaleDB server against parallel storage tests. The fixture resets the whole database
  before each test (docs/specs/storage-test-reset.md), so two workers on one database reset each
  other's tables. Each worker gets a database of its own on the same server.

## Problem

A merge waits for one `.github/local-suite` run per pull request, and a run takes about
22 minutes. Measured on #163's run on 2026-12-05, its log stamped line by line as it arrived:
the app's tests on SQLite took 3 min 44 s, the same tests in `.github/kind-removal` 3 min 8 s,
and the storage tests on TimescaleDB 7 min 6 s, one after another, each on one core of a
96-core host. With pytest-xdist at 16 workers the app's tests took 22 s and the storage tests on
TimescaleDB 39 s, with one database per worker. Lint (22 s), the web's checks (16 s),
`tests/ci` (14 s) and the image build and scan (about 40 s) wait for all of them, though they
need none of them. The two e2e runners take about 4 min 20 s together.

## Behavior

1. **`.github/parallel`.** A file the suite sources, defining `run_parallel DIR NAME...`: it
   runs each named shell function at once, each in a subshell under `set -euo pipefail` and in
   a process group of its own, with its output in `DIR/NAME.log`. It waits for all of them,
   then prints each log under a header naming the step and how long it took, in the order
   given. A failing step stops at its first failing command; the others run to their end.
   `run_parallel` then returns non-zero, naming each failed step. Interrupted or terminated, it
   kills every step's process group before it exits, so no step outlives the suite or holds
   its lock.
2. **The suite's order.** After gitleaks and the docs-only exit, as now, the suite starts the
   TimescaleDB container, so it initializes during the installs. A docs-only head therefore
   starts no container. After the installs and audits, as now, it runs at once, with their logs
   under the run's `.tmp` directory, which its `cleanup` removes:
   * `make lint`;
   * `make test-app` and `make test-sim`;
   * `tests/ci`;
   * `.github/kind-removal`;
   * the storage tests on TimescaleDB: waiting for the server to accept TCP connections, then
     the same file list as now;
   * the image build and grype.

   Then, one after another: `make test-web`, `tests/e2e/run.sh` and `tests/e2e/proxy.sh`. The
   web's checks wait for `.github/kind-removal` to finish: it hard-links `web/node_modules` at
   its start, and its own vitest and build run through those links until it ends, while
   vitest rewrites files under `web/node_modules/.vite`.
3. **Make targets.** `make test` is `test-app`, `test-sim` and `test-web`. `test-sim` and
   `test-web` are the commands `make test` runs now for that part; `test-app` is the app's
   pytest run as now, plus the pytest-xdist options below.
4. **pytest-xdist.** The app's tests run under pytest-xdist with `-n auto --maxprocesses=16`:
   in `make test-app`, in `.github/kind-removal` and on TimescaleDB. `pytest-xdist` joins the
   app's dev dependencies.
5. **A database per worker.** `test_database_url()` in `app/tests/conftest.py` gives the
   PostgreSQL URL a test process uses, or "" without `ZBUI_TEST_DATABASE_URL`. Under
   pytest-xdist it is the variable's URL with the worker's name appended to the database name
   (`zbui_gw0`). The function creates that database if it is missing (`CREATE DATABASE`, from
   the server's default template), and runs `CREATE EXTENSION timescaledb` in it when the
   variable's database has the extension. That needs the `CREATEDB` privilege, which the
   suite's container user and AGENTS.md's by-hand container user hold as superusers. The
   `settings` fixture, `test_storage_reset.py` and `storage_reset_sequence.py` all get their
   URL from it, so the first test a worker runs creates its database, whichever file it is in.
   A pytest that a test starts inherits the worker's name, and so its database.

## What the steps that run at once share

* **Files.** No step writes a file another reads. The image build reads `app/src`, `web/` and
  `simulator/src`; the tests write `__pycache__` there, which both `.dockerignore` files leave
  out. `.github/kind-removal` copies the tracked files into `.tmp/`, which ruff, the build
  context and git ignore. Two pytest runs work in `app/` (`make test-app` and the TimescaleDB
  run), so the TimescaleDB run passes `-p no:cacheprovider`, as `kind-removal` and `tests/ci`
  already do, leaving `app/.pytest_cache` to one writer.
* **Docker.** The TimescaleDB container's name carries the suite's PID, and its host port is
  chosen by Docker. The image build takes `zbui-e2e.lock`, which no other step in the group
  takes. `tests/ci` uses a fake `docker`.
* **The database server.** Only the TimescaleDB step connects to it. Its 16 workers stay well
  under the image's default of 100 connections: each holds a reset engine, which it disposes,
  and the app's pool.

## In scope

The above; ADR-0019's In scope item 6, amended to describe the order above; AGENTS.md's account
of the suite, its `.github/` layout row naming `parallel`, and running the storage tests;
`tests/ci/test_docs_only.py`'s `suite` fixture, which copies the suite's scripts into a scratch
clone and gains `parallel`.

## Acceptance criteria

1. `run_parallel` runs its steps at once (shown by two steps that each wait for the other),
   prints every step's log under its name in the order given, stops a step at its first
   failing command, and on any failure returns non-zero naming each failed step after the
   others have finished. Sent SIGTERM, it leaves no step's process running. Tests in
   `tests/ci`.
2. `.github/kind-removal` runs pytest with `-n auto --maxprocesses=16` (its test in `tests/ci`).
3. A docs-only head starts no container: `tests/ci/test_docs_only.py`'s suite tests pass with
   `parallel` copied, and their fake `docker` records only the gitleaks runs.
4. The app's tests pass under pytest-xdist on SQLite. The storage tests pass on TimescaleDB
   under pytest-xdist three runs in a row, `test_storage_reset.py`'s nested session included,
   as docs/specs/storage-test-reset.md asked of its own reset for issue #9's sake.
5. The suite runs every check it ran before: gitleaks, the audits, lint, the same pytest
   selections, `tests/ci`, the same TimescaleDB list, kind-removal, the image scan, the web's
   checks and both e2e runners. Shown by the suite's log on the pull request's head, which
   prints each step's output.
6. A full `.github/local-suite` run takes at most 10 minutes on this host, measured on the
   pull request's head and recorded in its description with the time before.

## Out of scope

* Running the two e2e runners at once: they share image tags and a lock (issue #135).
* Testing several pull requests in one run, and CHANGELOG entries that do not conflict: the
  other two ways to shorten merges named on 2026-12-05, each its own change.
* pytest-xdist for the simulator, whose tests take a few seconds.

## Deferred

None.

## Assumptions

* At most 16 workers: the measured gain flattens past it (34 s at 32 workers against 39 s at
  16), and each worker's database runs a TimescaleDB scheduler.
* TimescaleDB logs "out of background workers" with this many databases. Each worker's fixture
  stops its own database's jobs before each test (issue #9), and no test relies on a job
  running.
* The suite runs on a host with cores to spare, as the owner's has (96). On a smaller one,
  `-n auto` gives each of the three pytest runs a worker per core, so together they ask for
  three times the cores there are, and run slower rather than wrong.
* The suite's TimescaleDB container is new each run, so a worker's database left by an earlier
  run is never reused there; on a server reused by hand, the fixture's reset empties it.

# Spec: the local suite runs its independent checks at once

Status: draft. Amends [ADR-0019](../adr/0019-local-suite-attested-before-merge.md) (how
`.github/local-suite` runs its checks, not which).

## Audience

The owner, who asked for merges to take less time and checks that nothing the suite proved is
dropped to get there, and whoever changes `.github/local-suite` or the storage test fixture
next, who learns here which steps run side by side and what each may not share.

**Where the constraints conflict:**

* "Cut the time" against "the suite proves what it proves now". Every check stays; only their
  order and the processes they run in change. A check that cannot share the machine with
  another runs after the others rather than being dropped.
* Running steps at once against reading their output. Interleaved output from six steps is
  unreadable, so each step writes its own log and the suite prints them one after another,
  named and timed, once all have finished.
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

1. **`.github/parallel`.** A file the suite sources, defining `run_parallel NAME...`: it runs
   each named shell function at once, each in a subshell under `set -euo pipefail` with its
   output in a log of its own, waits for all of them, then prints each log under a header
   naming the step and how long it took, in the order given. It returns non-zero when any step
   failed, after every step has finished, and names each failed step.
2. **The suite's order.** The suite starts the TimescaleDB container before the installs, so it
   initializes while they run. After the installs and audits, as now, it runs at once:
   `make lint`; `make test-app`; `make test-sim`; `tests/ci`; `.github/kind-removal`; the
   storage tests on TimescaleDB; and the image build and scan. Then, one after another:
   `make test-web`, `tests/e2e/run.sh` and `tests/e2e/proxy.sh`. The web's checks wait because
   vitest rewrites files under `web/node_modules/.vite`, which `.github/kind-removal`
   hard-links at its start.
3. **Make targets.** `make test` is `test-app`, `test-sim` and `test-web`, each the commands
   `make test` runs now for that part, so the suite and a by-hand run share them.
4. **pytest-xdist.** The app's tests run under pytest-xdist with `-n auto --maxprocesses=16`:
   in `make test-app`, in `.github/kind-removal` and on TimescaleDB. `pytest-xdist` joins the
   app's dev dependencies.
5. **A database per worker.** With `ZBUI_TEST_DATABASE_URL` set, under pytest-xdist the
   `settings` fixture uses a database named after the URL's with the worker's name appended
   (`zbui_gw0`), created if missing, with the TimescaleDB extension when the URL's database has
   it. Every test file that reads the variable gets the URL from one function in
   `app/tests/conftest.py`. A pytest a test starts inherits the worker's name, and so its
   database.

## In scope

The above, and AGENTS.md's account of the suite and of running the storage tests.

## Acceptance criteria

1. `run_parallel` runs its steps at once (shown by two steps that each wait for the other),
   prints every step's log under its name in the order given, stops a step at its first
   failing command, and on any failure returns non-zero naming each failed step after the
   others have finished. Tests in `tests/ci`.
2. `.github/kind-removal` runs pytest with `-n auto --maxprocesses=16` (its test in `tests/ci`).
3. The app's tests pass under pytest-xdist on SQLite, and the storage tests on TimescaleDB,
   `test_storage_reset.py`'s nested session included.
4. The suite runs every check it ran before: lint, the same pytest selections, `tests/ci`, the
   same TimescaleDB list, kind-removal, the image scan, the web's checks and both e2e runners.
5. A full `.github/local-suite` run takes at most 10 minutes on this host, measured on the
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
  16), and each worker's database holds a TimescaleDB scheduler.
* TimescaleDB logs "out of background workers" with this many databases. The fixture stops
  every database's jobs before each test (issue #9), so no test relies on them running.
* The suite's TimescaleDB container is new each run, so a worker's database left by an earlier
  run is never reused there; on a server reused by hand, the fixture's reset empties it.

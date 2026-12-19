---
status: accepted
date: 2026-11-29
---

# Every check runs locally and is attested; CI only checks the attestation on merge

Superseded in part by [ADR-0021](0021-attestation-check-from-the-local-ci-template.md): the
check accepts the `ATTESTED_BY` login's status rather than the repository owner's, and
`merge-queue --admit` replaces `attest-by-hand`. Each item it replaces says so. Wherever else
this record names the repository's owner as the login whose status counts, or names
`attest-by-hand`, ADR-0021 applies instead.

Amended by [ADR-0035](0035-release-images-built-by-a-tag-workflow.md): a second workflow,
`release.yml`, builds and publishes the image on a release tag. It runs no check of the code,
and publishes only a commit this record's attestation covers; it scans the image it built, which
exists only in that run ([release-image-scan.md](../specs/release-image-scan.md)). The
repository has since been made public; what this record says of a private repository on the free
plan describes it as of 2026-11-29.

## Audience

The owner, who pays for the GitHub Actions minutes, merges with `merge-queue`, and needs to
know what now tests a change and what a red mark on `main` means. Whoever next changes
`.github/` or `tests/`, who needs to know why there is no pull request CI and what the one
workflow checks. A session bundling Dependabot's PRs, who needs the by-hand procedure.

## Context and Problem Statement

zbui is a private repository on GitHub's free plan, so every Actions minute counts against the
account's allowance and GitHub bills each job rounded up to a whole minute. Read from the
Actions API on 2026-11-29:

* A full run of `ci.yml` bills about 20 to 23 minutes: `images` 6 to 7 (about 250 s of it the
  amd64 and arm64 build), `e2e` 5 to 6, `storage-postgres` 2 and 3 to 4, `python` 2, `web` 1,
  `secrets` 1.
* From 2026-11-26 to that reading, `ci.yml` ran about 190 times, four fifths of them on
  pull requests, for about 40 pull requests merged into `main`.

The requirement as stated by the owner on 2026-11-29: CI triggers on merge only, and fails if
there is no attestation; all tests run locally and are attested.

## Where the constraints conflict

* **A check that fails against a merge it cannot stop.** zbui has no required checks: branch
  protection and rulesets on a private repository need a paid plan (the API answers 403). So
  a workflow on the merge can only mark `main` red after the fact. What stops an untested
  merge is `merge-queue`: it runs `.github/local-suite` in a fresh clone of the PR's head
  before it promotes, and stops if it fails (claude-config's `docs/merge-queue.md`, Local
  attestations). Settled: the workflow is the record of that, and red on `main` means the
  merged commit is not an attested head merged unchanged. Its log says which part failed:
  not a two-parent merge (a direct push, a squash or rebase merge), a tree that differs from
  the head's (`main` moved between `merge-queue`'s currency check and the merge), or no
  `local-suite` success from the owner on the head (a PR merged outside `merge-queue`, or one
  `merge-queue` did not attest). The owner reads the log and runs the suite on `main` by hand
  where the cause leaves `main` untested.
* **All tests local against `merge-queue`'s author gate.** `merge-queue` runs the local suite
  only on a head whose every commit the operator authored, outside a fork, because a run on
  the owner's computer exposes the owner's credentials to whoever wrote the code (claude-config
  `docs/product-security.md`, item 6). A Dependabot bundle carries Dependabot's commits, so it
  is never attested that way: `merge-queue` skips the run, promotes it and merges it untested,
  since nothing is required, and `attested.yml` then marks `main` red. Settled by the owner on
  2026-11-29: a session runs the suite on a bundle's head by hand, on the owner's word for
  that bundle, and posts the `local-suite` status itself before `merge-queue` is run on it.
  The owner accepts that the bundle's new upstream packages run on their computer. The Threat
  model below limits what that run accepts. Superseded by ADR-0021: `merge-queue` now stops
  rather than merging an unattested head, and the owner merges a bundle with `--admit`.
* **The e2e run against a host whose ports 80 and 443 are taken.** `tests/e2e/run.sh`
  published Pomerium on `0.0.0.0:443` and `:80`, and `tests/e2e/test_e2e.py` reached it at
  `https://zbui.localhost`. On the owner's host another stack holds both ports, and the
  published ports also exposed a stack signing in through the TEST-ONLY mock IdP on every
  interface. Settled by the owner on 2026-11-29: the e2e stack publishes Pomerium on 127.0.0.1
  only, at a free port. The public URL could not carry that port: setup then rendered a non-443
  port into the app's public URL but not into Pomerium's routes or sign-in redirect (issue #82,
  since settled by keeping every port out of setup's URLs), so a browser sent to
  `https://zbui.localhost:<port>` was redirected to `https://auth.zbui.localhost` on 443. So
  the public URL keeps 443, and Chromium maps the two hosts' port 443 to the free port.
  Superseded on the same day by the next item: Pomerium publishes no port, and Chromium
  maps the stack's names to their containers from inside the stack's network.
* **Chromium on the owner's host loses requests when another project's Docker networks
  change.** On Linux, Chromium takes a change to the host's network interfaces, such as a new
  Docker bridge network gaining its address, as a network change and fails every request in
  flight (`ERR_NETWORK_CHANGED`; the app shows `network error`). Other projects' stacks coming
  up and down on the owner's host failed `test_manage_locations_last` and other e2e tests at
  random, where CI's runner had nothing else running. Settled by the owner on 2026-11-29: the
  e2e browser runs in a container on the stack's `edge` network, whose network namespace holds
  only its own interface (In scope, items 8 and 9).
* **The owner's computer is not CI's runner.** The suite runs the app's tests on the host's
  `python3` and Node (3.14 and 25 on 2026-11-29), where CI used 3.13 and 22; the images still
  build on the versions `app/Dockerfile` pins. Accepted: `app/pyproject.toml` declares 3.12
  and up. CI's e2e job installed Chromium's system libraries with `playwright install
  --with-deps`, which needs root; the suite's browser image installs them as root inside the
  image, so the host needs neither Chromium nor its libraries.
* **CI's arm64 build needs host setup.** CI built the image for amd64 and arm64. Locally the
  arm64 half runs under QEMU, which needs an `aarch64` handler registered with the kernel's
  `binfmt_misc` after every reboot, and production runs on x86_64. Settled by the owner on
  2026-11-29: the suite builds for the host's architecture only (Out of scope).
* **Scanners on the host against scanners CI pinned.** The host's `gitleaks` is 8.16, the
  pre-commit hook pins v8.24.0, and the host has no `grype`. Settled: the suite runs both from
  their published images, pinned by tag and digest, gitleaks at the pre-commit hook's version,
  with the clone or the image archive mounted read-only and no Docker socket. grype scans the
  image, as CI's `anchore/scan-action` did, from an archive `docker save` writes.
* **A shallow clone against a history scan.** CI's gitleaks action scanned every commit of a
  pull request. `merge-queue` clones the head at depth 1, so the suite scans the files of the
  head only, and a secret added and removed again within a branch is not found. Accepted:
  the secret was exposed when it was pushed, whatever scans it later. Superseded by the owner
  on 2026-11-30 (issue #81): the suite also scans every commit the head adds to `main`, and
  fetches a shallow clone's history in full to do it (In scope, item 6), so a secret is found
  even after a later commit removes it, and can be rotated.
* **A local run against the operator's own stack and other runs.** `./zbui setup` builds the
  app image only when `zbui:local` is missing, so an e2e run on an existing image tests stale
  code, and a rebuild would replace the image the operator's dev stack uses. The e2e compose
  projects (`zbui-e2e`, `zbui-e2e-proxy`) have fixed names, and `merge-queue`'s lock does not
  cover a by-hand run. Settled: the suite builds the app image under a tag of its own,
  `zbui:suite-<sha>`, by exporting `ZBUI_IMAGE` and `ZBUI_VERSION` to setup, Compose and the
  e2e scripts, and removes it at exit; it holds a lock of its own for the whole run, so
  two runs on one host wait for each other. The simulator's tag, `zbsim:local`, is fixed in
  `compose.yaml`, so the suite rebuilds that one from the head; it is a dev-only image.
  grype's database volume `zbui-suite-grype` stays between runs, as a cache. The suite
  installs into the checkout's `.venv` and `web/node_modules`, so in a worktree whose
  dependencies are links into the primary checkout it would write there; it refuses to start
  on either link.
* **A docs-only change against running every check the removed CI ran.** `ci.yml` ran every
  job on every pull request, docs-only ones included, and claude-config's `docs/local-ci.md`
  asks a suite to run every check the removed CI ran or name what it dropped. A full run takes
  many minutes, and on PR #96 a three-line change to AGENTS.md waited behind one. Settled by
  the owner on 2026-11-29: the suite skips everything after gitleaks for a docs-only change
  (In scope, item 6). It still checks prerequisites, fetches `main`, takes its lock and runs
  gitleaks, since a secret in a Markdown file is still a secret. What a docs-only merge gives
  up is every check after gitleaks: lint, types, the tests, the dependency audits, the image
  build and its scan. An advisory published since the last full run is found at the next
  merge that is not docs-only, not at this one, and a docs-only head takes `main`'s other
  files as tested, which holds only while `main` is green.
* **The fetch of `main` against `merge-queue`'s account choice.** Deciding docs-only needs
  `main`, which neither `merge-queue`'s clone nor `attest-by-hand`'s holds, so the suite
  fetches it. `merge-queue` picks an account that can push to the repository and leaves its
  token out of the suite's environment, so the fetch authenticates as `gh`'s active account for
  github.com, which on the owner's host has at times been another account. Settled: the fetch
  is part of the prerequisite check (In scope, item 4) and fails closed. The suite never skips
  on a fetch that failed.
* **Ambient git configuration against unsetting what would make the suite test less.**
  claude-config's `docs/local-ci.md` asks a suite to unset any setting that would make it test
  less, and git's `url.<base>.insteadOf`, from `~/.gitconfig` or `GIT_CONFIG_*` in the
  environment, could point the fetch of `main` elsewhere. Settled: the suite honors it, as
  `merge-queue` and `attest-by-hand` already do when they fetch the head, which the same
  setting could redirect to any commit at all. Scrubbing it for `main` alone would close
  nothing, and the suite's test uses it to fetch from a scratch repository.
* **The owner and the operator are one account.** `check-attested` accepts a status the
  repository's owner created, and `merge-queue` and `attest-by-hand` post it as the `gh`
  login they run as. Settled: the suite is run as the owner's `gh` login; a status posted from
  another account, such as a second account on the same host, fails the check. Superseded by
  ADR-0021: the check accepts the login in the `ATTESTED_BY` repository variable.

## Threat model

What crosses the boundary on each run, on the owner's computer, with the owner's Docker and
credentials: Python and npm packages from their registries, Playwright's Chromium and the
Debian packages the e2e browser image installs, the Docker images the stack, the tests and the
scanners pull, and on a Dependabot bundle, Dependabot's commits. The suite's fetch of `main`
sends `gh`'s credentials for github.com to GitHub. On GitHub: a `local-suite` commit status,
which anyone with write access to the repository can post.

What must be refused, each with its own test:

1. `.github/check-attested` refuses a `local-suite` success that a login other than the
   repository's owner created. Superseded by ADR-0021, Threat model 1.
2. `.github/attest-by-hand` refuses a PR with a commit whose author login is neither the
   operator's nor `dependabot[bot]`, or a commit with no linked login. Superseded by ADR-0021.
3. It refuses a PR whose head branch is in a fork. Superseded by ADR-0021.
4. It refuses a PR whose head is behind `main`, since `merge-queue` would bring it current
   into a new head nobody attested. Superseded by ADR-0021.
5. `tests/e2e/run.sh` refuses to run its tests when the stack publishes a port on any address
   but 127.0.0.1, through `tests/e2e/loopback-only`.
6. `.github/attest-by-hand` refuses to run as a `gh` login other than the repository's owner,
   whose status alone `check-attested` accepts, and a PR whose commit list does not end at the
   head it read. Superseded by ADR-0021.
7. `.github/local-suite` refuses to skip its steps after gitleaks for a head that differs from
   `main` in any path that is not a lowercase `.md` outside `web/`, that does not differ from
   it at all, or whose working tree has changes; and it fails, rather than skipping, when it
   cannot fetch `main` or `.github/docs-only` reports an error.
8. `.github/local-suite` fails, on a docs-only head as on any other, when gitleaks finds a
   secret in any commit HEAD has that `main` lacks, including one a later commit removed.

Item 7's input is the head's paths, which the PR's author controls, and `.github/docs-only`
and `local-suite` come from the head itself, so a hostile head could edit either. Like every
check the suite runs, item 7 and the history scan (8) guard against a mistake, not against a
hostile head; the author gate in `merge-queue` and items 2 and 6 are what keep a hostile head
off the owner's computer.

Item 2 reads the author login GitHub links to each commit. A commit's author is a git header
anyone pushing to the branch can set, so the check holds only while the owner and Dependabot
are the only ones who can push to this repository's branches, as now.

`attest-by-hand` clones the head SHA it checked, not the branch, so a push after its checks
is not what it tests or attests; `tests/ci/` shows which SHA it fetches. The scanner images
run with no Docker socket and read-only mounts, pinned by digest, which is a property of the
command line, checked by reading the script.

Running the suite on a bundle at all is the owner's word for that bundle; no code can check
it, and AGENTS.md says so.

Scanning in CI: after this change the repository's CI runs no scanner. GitHub's Dependabot
alerts are on (the vulnerability-alerts API answers 204), which covers dependency scanning;
GitHub's secret scanning is disabled on this repository (its alerts API answers 404 saying
so). It cannot be enabled: on a private repository a personal account owns, GitHub offers
secret scanning only with GitHub Secret Protection, sold on its Team and Enterprise plans
(GitHub's docs, "About GitHub Advanced Security", read 2026-11-30). Settled by the owner on
2026-11-30 (issue #81): no secret scan runs off the owner's computer, and the suite scans the
head's commits as well as its files (In scope, item 6; Threat model 8).

## Decision Outcome

### In scope

`.github/workflows/ci.yml` is removed. `.github/workflows/attested.yml`, new:

1. It runs on a push to `main` and on nothing else, as one job, with `contents: read` and
   `statuses: read` only.
2. It passes only when the pushed commit has exactly two parents, its second parent (the PR's
   head) has the pushed commit's tree, and the newest `local-suite` status on that head is
   `success` and was created by the repository's owner. The check is `.github/check-attested
   OWNER/REPO COMMIT`, which reads all of it from the GitHub API with `gh`, so it runs the same
   by hand; the workflow checks out `.github/` only, to run it.
3. Otherwise it fails, and its log names each part that did not hold. A failed API read fails
   it.

   Items 1 to 3 are superseded by ADR-0021, In scope item 1.

`.github/local-suite`, new, the command whose success the `local-suite` status records:

4. Before anything else it checks that `docker info` and `docker compose version` answer,
   and that every other tool it runs (`git`, `gh`, `make`, `python3`, `npm`, `flock`, `jq`) is
   on `PATH`. It exits 1 naming everything missing, with what provides each. It also
   exits 1 if `.venv` or `web/node_modules` is a symbolic link. It then fetches `main` (item
   6 says how) and, if the fetch fails, exits 1 quoting git's error and saying that GitHub must
   be reachable and `gh`'s active account for github.com must be able to read the repository.
   The fetch never prompts, neither on a terminal nor through an askpass program, since
   `merge-queue` runs the suite unattended.
5. It takes the lock `$XDG_RUNTIME_DIR/zbui-local-suite.lock` for the rest of the run.
6. Run from a fresh clone's root, it then runs gitleaks v8.24.0 (`ghcr.io/gitleaks/gitleaks`)
   on the clone's files, and then on every commit HEAD has that BASE lacks (`gitleaks git`
   with `--log-opts=BASE..HEAD`), so a secret a later commit removed is still found; both run
   before anything is installed into the clone, and either failing fails the suite. On a
   docs-only head (below) it stops there: it prints `local-suite: docs only, skipped every
   step after gitleaks` and its passed line, and exits 0. Otherwise it goes on to run these in
   order, and exits non-zero on the first that fails:
   * a `.venv` with pip upgraded, then the app and the simulator, then `pip-audit
     --skip-editable`, then Playwright;
   * `npm ci` and `npm audit --audit-level=high` in `web/`;
   * at once, failing once all have finished if any failed
     ([parallel-local-suite.md](../specs/parallel-local-suite.md)): `make lint`, the app's and
     the simulator's tests, the tests in `tests/ci/`, `.github/kind-removal`, the storage tests
     on `timescale/timescaledb:2.32.1-pg17`, and the app image for the host's architecture as
     `zbui:suite-<sha>` with the simulator image, then grype v0.122.1 (`anchore/grype`) on that
     image, failing on a fixed vulnerability of high severity or above;
   * the web's svelte-check, vitest and build;
   * `tests/e2e/run.sh`, which also builds the e2e browser image, and `tests/e2e/proxy.sh`, on
     those images.

   `.github/docs-only BASE`, new, decides whether the head is docs-only. It exits 0 when all of
   these hold, 1 when one does not, and with any other status on an error, on which the suite
   fails:
   * the working tree is clean (`git status --porcelain --untracked-files=all` prints nothing,
     whatever `status.showUntrackedFiles` says), so a run by hand in a checkout with edits is
     judged on the files it would test;
   * `HEAD`'s tree differs from BASE's, so `main` itself, run by hand, is not docs-only;
   * every path that differs, as `git diff-tree -r -z --no-renames --name-only BASE HEAD`
     lists them, ends in lowercase `.md` and is not under `web/`, whose `npm run lint` runs
     Prettier on Markdown. The listing is plumbing and NUL-separated, so neither diff
     configuration nor path quoting changes it, and a rename counts on both sides.

   Nothing else that the suite or `make lint` runs lints Markdown. `ruff format` formats Python
   blocks inside `.md` files unless excluded, so each ruff configuration, `ruff.toml`,
   `app/pyproject.toml` and `simulator/pyproject.toml`, sets `extend-exclude = ["*.md"]`.
   Without it a docs-only head could merge an unformatted block that fails `make lint` for
   every later head. Python examples in the docs go unformatted; there were none when this was
   decided.

   BASE is `main` as GitHub has it, which the suite fetches from
   `https://github.com/sjlxndr/zbui.git` through `gh`'s git credentials. When the clone is
   shallow, as `merge-queue`'s is, the fetch passes `--unshallow`, which deepens every shallow
   commit the clone holds, HEAD's included, so the clone then holds the whole history of both
   and `BASE..HEAD` is exactly the commits the head adds; in a full clone it fetches `main` in
   full. A head that is not current with `main` differs from it in `main`'s newer paths too,
   so it is docs-only only if those are as well.
   `docs/architecture.md`'s security bullet names both gitleaks scans, `CHANGELOG.md` has a
   line for it under Unreleased, and the comments in `.github/local-suite` on the fetch's
   depth, on the files scan and in its header say what the suite now does.
7. Its TimescaleDB container publishes on a port Docker picks, on 127.0.0.1, under a name of
   the run's own. At exit it removes it, the `zbui:suite-<sha>` image and the image archive.

`tests/e2e/`:

8. `compose.e2e.yaml` publishes no port for Pomerium or the mock IdPs. It adds `browser`, a
   Playwright server on the `edge` network built from `tests/e2e/browser.Dockerfile` at the
   Playwright version in `.venv` (a client and its server must match), published on
   127.0.0.1 at a port Docker picks. The server runs `--unsafe`, which lets a client choose
   Chromium's arguments and executable, so whatever can reach that port can run a browser as
   the owner's uid on the stack's network; publishing it on 127.0.0.1 only keeps that to the
   owner's computer. `run.sh` builds and starts it with the stack, reads that port and passes
   it to the test as `ZBUI_E2E_BROWSER_PORT`. Before the tests it runs
   `tests/e2e/loopback-only zbui-e2e`, new, which fails naming each port a container of the
   project publishes on an address other than 127.0.0.1. `proxy.sh` starts no browser, so the
   proxy run publishes no port.
9. `test_e2e.py` keeps its origin, `https://zbui.localhost`, connects to that server, and has
   Chromium map `zbui.localhost:443` and `auth.zbui.localhost:443` to `pomerium:443` and
   `idp.zbui.localhost:9443` to `mock-idp:9443` with host resolver rules: Chromium resolves
   every `*.localhost` name to loopback itself, whatever Docker's DNS answers.

Dependabot bundles, `.github/attest-by-hand OWNER/REPO PR`, new:

10. It reads the PR, refuses it on Threat model items 2, 3, 4 and 6, fetches the head SHA it
    read, at depth 1, into a new directory under the checkout's `.tmp/`, runs `.github/local-suite`
    there, and on success posts `local-suite` as `success` on that head. It removes the clone
    at exit.
11. AGENTS.md gives the procedure: on the owner's word for that bundle, run it, then run
    `merge-queue` on that PR alone, before anything else merges. If `main` moves first, the
    bundle is brought current and attested again.

    Items 10 and 11 are superseded by ADR-0021, In scope item 3.

Docs:

12. These say that the local suite is what tests a change, that `merge-queue` runs it before
    every merge, and what `attested.yml` checks: AGENTS.md (Known tensions, Layout, Setting up a
    checkout, Which checks prove a change, Storage tests, Traps, Repo rules, Dependencies),
    CONTRIBUTING.md, `docs/architecture.md` (storage, the security bullets and the standards
    map's SBOM row), `docs/exposure.md`. Comments in
    `app/tests/conftest.py` and `tests/e2e/mock_idp.py` that name CI as what runs a test name
    the local suite instead. Where these say the suite runs every check, they also say that a
    docs-only head runs gitleaks and nothing after it (In scope, item 6): AGENTS.md (the Layout
    row for `.github/`, "Which checks prove a change", and Dependencies on `pip-audit`),
    CONTRIBUTING.md (How your pull request is checked) and `docs/architecture.md` (the image
    scan and dependency audits).

Acceptance:

* `tests/ci/`, run by pytest against a fake `gh` that answers the endpoints the scripts read
  and fails any other call:
  * `check-attested` passes on a two-parent merge whose head has its tree and an owner's
    `local-suite` success; fails, naming the cause, on one parent, on a tree that differs, on
    no `local-suite` status, on a `local-suite` failure, on a success created by another
    login (Threat model 1), and on a failed API read.
  * `attest-by-hand` refuses, before cloning anything, a PR with a commit by another login or
    with no linked login (2), one from a fork (3), one behind `main` (4), and a run as another
    login or on a commit list that ends elsewhere (6); and on a PR it accepts, it fetches
    exactly the head SHA it read, at depth 1.
  * `tests/e2e/loopback-only`, against a fake `docker`, passes on ports published on 127.0.0.1
    or none, and fails naming the port on one published on `0.0.0.0` or `[::]` (5).
  * `.github/docs-only`, on commits in a scratch repository, exits 0 for a change to Markdown
    files only, including deleting one, renaming one `.md` file to another, and names holding
    a space or a non-ASCII character. It exits 1 for a change that also touches another file;
    one where BASE has a file HEAD lacks, as for a head behind `main`; a rename into or out of
    `.md`; a change only to `docs/api/openapi.json`; one to a `.MD` file; one to a `.md` file
    under `web/`; no change at all; and a docs-only HEAD with a tracked file modified, or an
    untracked file, in the working tree, the untracked file also with
    `status.showUntrackedFiles=no`. It exits with neither 0 nor 1 for a BASE that is not
    a commit (7).
  * `ruff format --check .`, over copies of the three ruff configurations each beside a `.md`
    file holding an unformatted Python block, passes.
  * `.github/local-suite`, in a scratch clone with `XDG_RUNTIME_DIR` and `main`'s URL
    redirected into scratch directories, with fakes of `docker` and `gh` and a `python3` that
    fails. On a docs-only head it runs gitleaks and exits 0 without running `python3`. On a
    head that changes a non-Markdown file, and on one with `main`'s tree, it runs gitleaks and
    goes on to `python3`. With `main` unreachable it exits 1 before gitleaks, naming the fetch
    (7). With `main` behind a server that asks for credentials, and an askpass program in
    `GIT_ASKPASS` and `SSH_ASKPASS`, it exits 1 without calling that program. In a clone made
    as `merge-queue` makes one, a depth-1 fetch by SHA of a head that adds commits to `main`
    from a scratch repository holding both, the fetch leaves the clone not shallow and holding
    those commits, and the history scan runs with `--log-opts=<main's SHA>..HEAD`; in a full
    clone, and in a shallow clone of `main` with the head's commits made on top, the same
    range. On a head that changes a non-Markdown file the history scan runs before `python3`
    does. When the fake `docker` fails the history scan, the suite exits non-zero before
    `.github/docs-only` runs (8). The fake runs no scanner, so what gitleaks finds is shown by
    the real runs below.
* `.github/local-suite` fails at the gitleaks step in a fresh clone of a docs-only head that
  adds a Markdown file holding a fake AWS key.
* It fails at the history scan, after the files scan passes, on a docs-only head whose first
  commit adds a Markdown file holding a fake AWS key and whose second removes it (8): in a
  full clone, and in a depth-1 clone of that head from a scratch bare repository holding
  `main` and the head, with `main`'s GitHub URL redirected there by `url.<base>.insteadOf`, as
  `merge-queue`'s clone would be but without publishing the key.
* `.github/local-suite` passes in a fresh clone of this branch's head, on the owner's host
  with the other stack holding 80 and 443. Afterwards no
  container named `zbui-suite-*` and no `zbui:suite-*` image remain, and `zbui:local` has the
  image ID it had before.
* It exits non-zero in a fresh clone of a commit that breaks one unit test, and in one that
  adds a file holding a fake AWS key, at the gitleaks step.
* With one prerequisite missing (`PATH` without `jq`), it exits 1 before installing anything
  and names `jq`.
* `tests/e2e/run.sh` passes while another process creates a Docker network, runs a container
  on it and removes it, in a loop.
* After this PR merges, its own push to `main` runs `attested.yml` and passes, its head having
  been attested by `merge-queue`'s run of the suite.

### Out of scope

* Testing the app on CI's pinned Python and Node versions.
* An arm64 image build (owner, 2026-11-29: production is x86_64). `README.md`'s Raspberry Pi
  hosts are left as they are; nothing here builds for arm64.
* An SBOM. CI uploaded one as a run artifact, which no tooling here reads;
  `docs/architecture.md` listed it among CI's checks and is updated to say it is no longer made.
* A `.github/local-lint`: run beside the suite it would install the same dependencies a second
  time in its own clone, and the suite already runs `make lint`.
* Changing `merge-queue`'s author gate.
* A public HTTPS port other than 443 outside proxy mode (issue #82).
* A path filter in `merge-queue`. The skip is the suite's own, so it holds for every caller
  (`merge-queue`, `attest-by-hand`, a run by hand), and a `local-suite` status still means the
  suite exited 0 on that head.
* Telling a skipped run from a full one in the `local-suite` status: `merge-queue` and
  `attest-by-hand` write its description, and only the suite's log says `docs only`.
* Making any other step of the suite cheaper, since done by
  [parallel-local-suite.md](../specs/parallel-local-suite.md).
* A secret scan anywhere but the owner's computer, including GitHub's secret scanning, which
  this repository's plan does not offer (Threat model, Scanning in CI).
* Changing `merge-queue`, `attested.yml` or `check-attested` for the history scan: it is the
  suite's own.
* `merge-queue` naming its logs so a second run on a head keeps the first run's
  (claude-config issue #287).

### Deferred

None.

### Assumptions

* `merge-queue` merges with its default method, `merge`, which keeps the head as the second
  parent. Squash and rebase merges, which would fail the check, are disabled on the
  repository (owner, 2026-11-30).
* A Dependabot PR merged on its own, outside a bundle, fails the check like any unattested
  merge.
* Each scanner's and audit's failure stops the suite through `set -e`; the acceptance shows
  that for gitleaks and a unit test, not for every step.
* The storage test files are listed in AGENTS.md and the local suite. A pytest marker would
  make that one list; left as it is here.
* The e2e browser reaches Pomerium through Chromium's `--host-resolver-rules`, so the test
  keeps the 443 origin it had. Issue #82 settled that browsers always use 443, so setup renders
  no host port into any URL ([https-port.md](../specs/https-port.md)).
* The browser image stays on the host between runs, one tag per Playwright version. `run.sh`
  rebuilds it every run, from the layer cache unless its files changed; a new Playwright
  release costs a full build, which downloads Chromium and its libraries, and nothing removes
  the old version's image.
* The scanners' mounts and digests, and the suite's refusal of a linked `.venv` or
  `web/node_modules`, have no test of their own: the first two are properties of the command
  line, which a test could check only by parsing the script, and the third is a guard for the
  operator rather than a trust-boundary refusal.
* The suite upgrades the new venv's pip before installing: the pip a venv bundles is the host
  Python's (25.1.1 on 2026-11-29), which `pip-audit` flags, where CI's `setup-python` shipped a
  current one.
* A docs-only head is judged by path alone: no test reads a Markdown file, and the only tested
  file under `docs/`, `docs/api/openapi.json`, is not one. A test that starts reading one makes
  this wrong without failing anything.
* `main`'s URL, `https://github.com/sjlxndr/zbui.git`, is written into the suite: the URL
  `attest-by-hand` builds from its argument and `merge-queue` from the PR's repository on
  github.com. A fork running the suite fetches this repository's `main`.
* A run by hand in a dev checkout overwrites its `FETCH_HEAD`.
* The fetch's credential-helper wiring has no test of its own: the suite's test fetches from
  a local path, where no credential helper runs. Nor do the `gh` prerequisite and the fetch
  running after the prerequisite check and the link refusal: the tests run with every tool on
  `PATH` and no linked dependency directory. That the fetch runs before the lock is tested.
  So are a full clone staying full and a shallow one becoming full.
* `git fetch --unshallow` deepens every shallow commit the clone holds, not only those the
  refs it names reach, so `--unshallow main` also brings in the head's history. Read
  2026-11-30 against GitHub: a depth-1 clone of this PR's head, fetched by SHA as
  `merge-queue` fetches it, ended full with `main..HEAD` at the PR's 3 commits. The server
  must hold the head, as GitHub holds `merge-queue`'s.
* A full fetch of `main` and a head from GitHub into a new clone packs about 1.8 MiB
  (2026-11-30), so fetching the whole history costs the suite a second or two.
* `gitleaks git` in the pinned image reads the clone on its read-only mount with no git
  configuration added, and passes on an empty range (`0 commits scanned`), as on a head with
  `main`'s tree (both read 2026-11-30 with v8.24.0).
* A run by hand in a linked worktree fails the history scan: its `.git` is a file naming a
  directory outside the mount. Such a run goes through `merge-queue --attest-only` or a
  clone.
* The history scan reads each commit's added lines (`git log -p`), which for a merge commit
  are none, so a merge is scanned through the commits it brings in. A line a merge adds only
  in resolving a conflict is not in the history scan; the files scan finds it while it stays
  in the head.
* Historical ADRs and specs that say "CI runs" are left as written: they record what was true
  when they were accepted, and this ADR supersedes them on where checks run.

### Consequences

* About one billed minute per merge, and none for pull requests.
* Each merge but a docs-only one waits for the whole suite on the owner's computer, again for
  each head `merge-queue` makes by bringing a PR current. A session's `merge-queue
  --attest-only` run after its last push takes that wait off the owner's run.
* A draft gets no test until a session or `merge-queue` runs the suite on it.
* A docs-only merge waits for the fetch of `main`, the suite's lock, which another PR's full
  run may hold, and gitleaks, and gets none of the checks after gitleaks.
* A host missing any prerequisite cannot attest until it is restored.
* Every run fetches the whole history once, a few seconds.
* A secret in any of a branch's commits blocks its merge until the key is rotated and the
  branch's history is rewritten without it, which makes a new head to attest. A finding that
  is not a secret goes in `.gitleaksignore`, whose entries name the commit, so a rewrite
  that moves the commit needs the entry again.
* An arm64 build, including the Raspberry Pi hosts `README.md` lists, is not tested before a
  merge.

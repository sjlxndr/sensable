---
status: proposed
date: 2026-11-29
---

# Every check runs locally and is attested; CI only checks the attestation on merge

## Audience

The owner, who pays for the GitHub Actions minutes, merges with `merge-queue`, and needs to
know what now tests a change and what a red mark on `main` means. Whoever next changes
`.github/`, who needs to know why there is no pull request CI and what the one workflow
checks. A session bundling Dependabot's PRs, who needs the by-hand procedure.

## Context and Problem Statement

zbui is a private repository on GitHub's free plan, so every Actions minute counts against the
account's allowance and GitHub bills each job rounded up to a whole minute. Measured
2026-11-29 from the Actions API:

* A full run of `ci.yml` bills about 20 to 23 minutes: `images` 6 to 7 (254 s of it the amd64
  and arm64 build), `e2e` 5 to 6, `storage-postgres` 2 and 3 to 4, `python` 2, `web` 1,
  `secrets` 1.
* From 2026-11-26 to 2026-11-29, `ci.yml` ran 187 times for 38 pull requests merged into
  `main`: 153 runs on pull requests and 34 on pushes to `main`. Most of the pull request runs
  were on draft pushes superseded minutes later.

The requirement as stated by the owner on 2026-11-29: CI triggers on merge only, and fails if
there is no attestation; all tests run locally and are attested.

## Where the constraints conflict

* **A check that fails against a merge it cannot stop.** zbui has no required checks: branch
  protection and rulesets on a private repository need a paid plan (the API answers 403). So
  a workflow on the merge can only mark `main` red after the fact. What stops an untested
  merge is `merge-queue`: it runs `.github/local-suite` in a fresh clone of the PR's head
  before it promotes, and stops if it fails (claude-config's `docs/merge-queue.md`, Local
  attestations). Settled: the workflow is the record that every merge went through that
  path, and a red mark on `main` means one did not.
* **All tests local against `merge-queue`'s author gate.** `merge-queue` runs the local suite
  only on a head whose every commit the operator authored, outside a fork, because a run on
  the owner's computer exposes the owner's credentials to whoever wrote the code (claude-config
  `docs/product-security.md`, item 6). A Dependabot bundle carries Dependabot's commits, so it
  is never attested that way: `merge-queue` skips the run, promotes it and merges it untested,
  since nothing is required, and `attested.yml` then marks `main` red. Settled by the owner on
  2026-11-29: a session runs the suite on a bundle's head by hand, on the owner's word for
  that bundle, and posts the `local-suite` status itself before `merge-queue` is run on it
  (Dependabot bundles, below). The owner accepts that the bundle's new upstream packages run
  on their computer.
* **The owner's computer is not CI's runner.** The suite runs on the host's `python3` and Node
  (3.14 and 25 on 2026-11-29), where CI used 3.13 and 22, and nothing checks the versions CI
  pinned any more. Accepted: `app/pyproject.toml` still declares 3.12 and up.
* **The arm64 build and the image scan need host setup.** The arm64 half of the image build
  runs under QEMU, which needs an `aarch64` handler registered with the kernel's
  `binfmt_misc`, and the scan needs `syft` and `grype`. None of these were on the owner's
  host on 2026-11-29. Settled: the suite checks for all of them before it starts and names
  what is missing. The `binfmt_misc` registration does not survive a reboot, so the check
  names the command that restores it.
* **A shallow clone against a history scan.** CI's gitleaks action scanned every commit of a
  pull request. `merge-queue` clones the head at depth 1, so the suite scans the files of the
  head only, and a secret added and removed again within a branch is not found. Accepted:
  the secret was exposed when it was pushed, whatever scans it later.
* **A local run against the operator's own stack.** `./zbui setup` builds the app image only
  when `zbui:local` is missing, so an e2e run on an existing image tests stale code, and a
  rebuild would replace the image the operator's dev stack uses. Settled: the suite builds the
  app image under a tag of its own, `zbui:suite-<sha>`, and removes it at exit. The
  simulator's tag, `zbsim:local`, is fixed in `compose.yaml`, so the suite rebuilds that one
  from the head; it is a dev-only image.

## Decision Outcome

### In scope

`.github/workflows/ci.yml` is removed. `.github/workflows/attested.yml`, new:

1. It runs on a push to `main` and on nothing else, as one job.
2. It passes only when the pushed commit has exactly two parents, its second parent (the PR's
   head) carries a `local-suite` commit status whose newest state is `success`, and the
   pushed commit's tree is that parent's tree, so nothing untested entered in the merge. The
   check is `.github/check-attested OWNER/REPO COMMIT`, which reads all three from the GitHub
   API with `gh`, so it runs the same by hand; the workflow checks out `.github/` only, to run
   it.
3. Otherwise it fails, and its log names which of the three did not hold.

`.github/local-suite`, new, the command whose success the `local-suite` status records:

4. Before anything else it checks that `docker info` answers, that every tool it runs (`git`,
   `make`, `python3`, `npm`, `certutil`, `gitleaks`, `syft`, `grype`) is on `PATH`, and that
   `/proc/sys/fs/binfmt_misc/qemu-aarch64` exists. It exits 1 naming everything missing, with
   the command that provides each.
5. Run from a fresh clone's root, it then runs, in order, and exits non-zero on the first step
   that fails:
   * `gitleaks detect --no-git` on the clone, before anything is installed into it;
   * a `.venv` with the app and the simulator, then `pip-audit --skip-editable`, then
     Playwright and its Chromium;
   * `npm ci` and `npm audit --audit-level=high` in `web/`;
   * `make lint` and `make test`;
   * the storage tests on `postgres:17` and on `timescale/timescaledb:2.32.1-pg17`;
   * the app image for amd64 and arm64 on a buildx builder of its own, without loading it;
   * the app image for amd64 as `zbui:suite-<sha>`, and the simulator image;
   * a CycloneDX SBOM of that image with `syft`, and `grype` on the SBOM, failing on a fixed
     vulnerability of high severity or above;
   * `tests/e2e/run.sh` and `tests/e2e/proxy.sh` on those images.
6. Its Postgres containers publish on a port Docker picks, on 127.0.0.1, under a name of the
   run's own, and are removed at exit with the `zbui:suite-<sha>` image.

Dependabot bundles:

7. AGENTS.md gives the procedure: on the owner's word for that bundle, clone its head at
   depth 1 into a new directory under `.tmp/`, run `.github/local-suite` there, and on success
   post `local-suite` as `success` on that commit with `gh api`. `merge-queue` then finds the
   head attested and promotes it without running anything.

Docs:

8. AGENTS.md, CONTRIBUTING.md and `docs/architecture.md` say that the local suite is what
   tests a change, that `merge-queue` runs it before every merge, and what `attested.yml`
   checks. Comments in code that name CI as what runs a test name the local suite instead.

Acceptance:

* `.github/local-suite` passes in a fresh clone of this branch's head.
* It exits non-zero in a fresh clone of a commit that breaks one unit test.
* With one prerequisite missing (`PATH` without `grype`), it exits 1 before installing
  anything and names `grype`.
* `.github/check-attested`, run by hand, fails for one of today's merges, whose heads carry
  no `local-suite` status, naming the status; fails for a commit with one parent, naming the
  parent count; and fails for a merge whose tree differs from its head's, naming the tree.
* After this PR merges, its own push to `main` runs `attested.yml` and passes, its head
  having been attested by `merge-queue`'s run of the suite.

### Out of scope

* Testing on CI's pinned Python and Node versions.
* Publishing the SBOM. CI uploaded it as a run artifact; the suite makes it for the scan and
  removes it with the clone.
* A `.github/local-lint`: run beside the suite it would install the same dependencies a second
  time in its own clone, and the suite already runs `make lint`.
* Changing `merge-queue`'s author gate.

### Deferred

None.

### Assumptions

* The workflow has `statuses: read` and `contents: read` only.
* `merge-queue` merges with its default method, `merge`, which keeps the head as the second
  parent. A squash or rebase merge fails the check.
* This change crosses no trust boundary of its own beyond the one the owner settled above: the
  workflow reads GitHub's API about the repository's own commits.
* The storage test files are listed in AGENTS.md and the local suite. A pytest marker would
  make that one list; left as it is here.
* Historical ADRs and specs that say "CI runs" are left as written: they record what was true
  when they were accepted, and this ADR supersedes them on where checks run.

### Consequences

* About one billed minute per merge, and none for pull requests.
* Each merge waits for the whole suite on the owner's computer, again for each head
  `merge-queue` makes by bringing a PR current. A session's `merge-queue --attest-only` run
  after its last push takes that wait off the owner's run.
* A draft gets no test until a session or `merge-queue` runs the suite on it.
* A host that loses its `binfmt_misc` registration, or any prerequisite, cannot attest until
  it is restored.

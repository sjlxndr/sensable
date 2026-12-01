---
status: proposed
date: 2026-11-30
---

# The attestation check is claude-config's local-CI template

## Audience

The owner, who merges with `merge-queue` and reads the `Attested` run on `main`, and who needs
to know which login's statuses now count and how a Dependabot bundle is merged. Whoever next
changes `.github/`, who needs to know that `check-attested` and `attested.yml` are copies kept
in step with claude-config rather than zbui's own.

## Context and Problem Statement

[ADR-0019](0019-local-suite-attested-before-merge.md) moved every check into
`.github/local-suite` and kept one workflow, `attested.yml`, that checks the attestation on a
push to `main`. claude-config has since turned that check into a tested template,
`templates/local-ci/.github/` (spec: claude-config's `docs/local-ci.md`, PR
sjlxndr/claude-config#284), and a `merge-queue` flag, `--admit LOGIN`, for Dependabot bundles.
zbui's own copy differs from the template in two ways (issue #87):

* `check-attested` accepts a status the repository's owner created, read from the part of
  `OWNER/REPO` before the slash, where the template accepts one created by the login in the
  `ATTESTED_BY` repository variable, which is the login `merge-queue` attests as.
* It checks `local-suite` only, where the template checks each of `local-lint` and
  `local-suite` that the checkout's `.github/` holds. zbui holds `local-suite` only, so the
  template checks the same context here.

zbui also has `.github/attest-by-hand`, which runs the suite on a Dependabot bundle and posts
its status. `merge-queue --admit 'dependabot[bot]'` now does the same on the owner's word.

## Where the constraints conflict

* **A template copied unchanged against zbui's license header.** claude-config's
  `docs/local-ci.md` says `check-attested` is copied unchanged, and zbui's repo rules
  (AGENTS.md) say every source file starts with `SPDX-License-Identifier: Apache-2.0`. Settled:
  each copy carries that line as its second line, after the shebang in `check-attested` and
  as the first line of `attested.yml`, and nothing else differs. A later re-copy keeps it.
* **ADR-0019 names `attest-by-hand` as the Dependabot path.** The owner's standing
  instructions name `merge-queue --admit` for a repository holding `attested.yml`, and say a
  repository's own decision record wins where it names something else. Settled: this record
  replaces ADR-0019's Dependabot path, and `attest-by-hand` is removed rather than kept beside
  the flag.

## Threat model

What crosses the boundary: commit statuses on GitHub, which anyone with write access to the
repository can post under any context name; and, on a Dependabot bundle, Dependabot's commits,
run on the owner's computer with the owner's credentials when the owner runs `merge-queue
--admit 'dependabot[bot]'`.

What must be refused, each with its own test in `tests/ci/`:

1. `check-attested` refuses a `local-suite` success created by any login other than the one
   it is given.
2. It refuses to check anything when that login is empty, as it is when `ATTESTED_BY` is
   unset, naming the variable, before any read.

`attest-by-hand`'s refusals (ADR-0019, Threat model items 2, 3, 4 and 6) go with it. Items 2
and 3, and item 6's refusal of a commit list that does not end at the head, are
`merge-queue`'s author gate under `--admit`, tested in claude-config's `tests/merge-queue.sh`.
Item 4, a head behind `main`, no longer arises: `merge-queue` brings the branch current
before it runs the suite, and the merge commit it makes is authored by the operator. Item 6,
a run as another login, becomes item 1 above, with the login named in `ATTESTED_BY` rather
than read from the repository's name, and it moves from before the run to after the merge:
`attest-by-hand` refused to start, where `merge-queue` runs the suite, posts the status as
the login it runs as and merges, and `attested.yml` then marks `main` red. claude-config's
`docs/local-ci.md` leaves `merge-queue` reading `ATTESTED_BY` out of its scope.

Running a bundle's packages on the owner's computer is the owner's word for that run, given by
typing the line that names `--admit`; no code can tell the owner's invocation from a
session's, so a session never runs `merge-queue` with it (claude-config's `docs/local-ci.md`).

Three things the check relies on, none of which code here enforces:

* `merge-queue`'s author gate reads the login GitHub links to each commit's author email, a
  header anyone who can push to a branch can set, so it holds only while the owner and
  Dependabot are the only ones who can push to this repository's branches, as now.
* The workflow runs the merged commit's own `.github/check-attested`, so a pull request could
  weaken its own check. Accepted for the same reason.
* `ATTESTED_BY` is a repository variable, which a pull request cannot change; only an account
  with admin rights on the repository can.

## Decision Outcome

### In scope

1. `.github/check-attested` and `.github/workflows/attested.yml` are claude-config's
   `templates/local-ci/.github/check-attested` and `workflows/attested.yml` as of claude-config
   commit `2a484e0`, with the SPDX line added as above. `check-attested OWNER/REPO COMMIT
   LOGIN` and the workflow behave as that template's spec says (claude-config's
   `docs/local-ci.md`, In scope items 1 to 4). `check-attested` stays executable (mode
   100755): the workflow runs it directly. This supersedes ADR-0019, In scope items 1 to 3.
2. The repository variable `ATTESTED_BY` holds `sjlxndr`, the login `gh api user --jq .login`
   prints for the account `merge-queue` attests as, set before this change merges.
3. `.github/attest-by-hand` is removed, with its tests in `tests/ci/test_attestation_scripts.py`
   and that file's docstring's mention of it; the file keeps its `check-attested` tests, which
   pass the login as the third argument, and its `loopback-only` test. A Dependabot bundle is
   merged by the owner running `merge-queue -R sjlxndr/zbui --admit 'dependabot[bot]' <PR>`.
   A session ends on that line, does not attest the bundle ahead, and never runs
   `merge-queue` with `--admit`. This supersedes ADR-0019, In scope items 10 and 11.
4. ADR-0019 is marked superseded in part, naming this record at each item it replaces: In
   scope items 1 to 3, 10 and 11; Threat model items 1, 2, 3, 4 and 6; and its conflicts-list
   bullets "All tests local against `merge-queue`'s author gate" and "The owner and the
   operator are one account".
5. AGENTS.md, in the paragraph above "Which checks prove a change"'s table, says the check
   accepts the `ATTESTED_BY` login's status rather than the owner's, and links claude-config's
   `docs/local-ci.md`; drops `attest-by-hand` from the Layout row for `.github/` and from that
   table's row for `.github/` scripts; and gives the Dependabot procedure in item 3 in place
   of the Dependencies bullet naming `attest-by-hand`. The comment in
   `.github/local-suite` naming `attest-by-hand`'s clone no longer names it.

Acceptance:

* `.venv/bin/pytest -q tests/ci` passes, and `tests/ci/test_attestation_scripts.py` runs
  `.github/check-attested` against its fake `gh`:
  * it passes on a two-parent merge whose head has its tree and a `local-suite` success
    created by the login it is given;
  * it fails, naming the cause, on one parent, a tree that differs, no `local-suite` status,
    a newest `failure` over an older `success`, a success created by another login (Threat
    model 1), and a failed read;
  * with an empty login it exits 1 naming `ATTESTED_BY`, and calls `gh` not at all (Threat
    model 2): the fake records each call it receives, and that record is empty.
* `tests/ci/test_attestation_scripts.py` fails unless git records `.github/check-attested` with
  mode `100755`.
* Before the merge, read-only against the real API: `gh variable get ATTESTED_BY -R
  sjlxndr/zbui` prints `sjlxndr`, and the new `.github/check-attested sjlxndr/zbui 4c52bd0
  sjlxndr`, run by hand from this branch, passes on that merge of an attested head, and fails
  with another login in place of `sjlxndr`.
* No file in the repository names `attest-by-hand` except the ADRs.
* After this change merges, its own push to `main` runs `attested.yml` and passes. This is read
  after the merge, so it confirms rather than gates; the by-hand run above is the gate.

### Out of scope

* Secret scanning off the contributor's computer: issue #81. Running gitleaks in
  `attested.yml` would make zbui's copy differ from the template. Decided in ADR-0019
  (Threat model, Scanning in CI): no scan runs off the owner's computer, and the local suite
  scans the head's commits as well as its files.
* A `.github/local-lint`: ADR-0019, Out of scope, still holds.
* Disabling squash and rebase merges on the repository, which claude-config's adoption
  checklist suggests. Done by the owner on 2026-11-30, outside this change; ADR-0019's
  Assumptions record it.
* A test of `attested.yml`'s text: claude-config's `tests/local-ci.sh` tests the template's.
* A test that zbui's copies match the template: claude-config is private, and a fresh clone of
  zbui cannot read it.
* Testing the template's `local-lint` cases here: zbui holds no `local-lint`, and
  claude-config's `tests/local-ci.sh` tests them.

### Deferred

None.

### Assumptions

* No new CHANGELOG line: nothing a user or operator of zbui notices changes (AGENTS.md, Known
  tensions). The Unreleased entry for ADR-0019, which named the owner's status, is corrected.
* The workflow's action pin, `actions/checkout` at v7.0.1 by SHA, replaces zbui's `@v7`; the
  `github-actions` ecosystem in `.github/dependabot.yml` moves it from here.
* `tests/ci/` runs the copy in `.github/`, so which attestation files it checks is read from
  zbui's own `.github/`, which holds `local-suite` only.

### Consequences

* A status posted by any login but `ATTESTED_BY`'s, the repository's owner included if the
  variable ever names another account, fails the check.
* An unset or emptied `ATTESTED_BY` turns every merge red until it is set.
* A suite run as a login other than `ATTESTED_BY`'s is no longer refused before it starts:
  `merge-queue` merges it and `main` goes red afterwards.
* A change to claude-config's template reaches zbui only when someone copies it again.

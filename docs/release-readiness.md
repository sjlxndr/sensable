# Release readiness: to-do list

Everything to do before Sensable is made public and tagged `v0.1.0`, from the review of `main` at
9b3b33c (2026-12-10). Each item is a GitHub issue labelled
[`release-readiness`](https://github.com/sjlxndr/sensable/issues?q=label%3Arelease-readiness); the
tracking issue is [#266](https://github.com/sjlxndr/sensable/issues/266). The issues are the live
record: tick an item here in the PR that closes it, and delete this file when the last one is done.

Checks at 9b3b33c: `make lint` and `make test` passed (1,741 app, 50 simulator and 705 web tests),
`pip-audit` was clean, and `npm audit` showed one low, build-only advisory
([#178](https://github.com/sjlxndr/sensable/issues/178)). Not run: e2e, the TimescaleDB storage
suite and gitleaks.

> **Before the repository goes public:** [#248](https://github.com/sjlxndr/sensable/issues/248)
> and [#252](https://github.com/sjlxndr/sensable/issues/252) describe exploitable weaknesses, and
> this file repeats them. Both are fixed, #248 by PR #271 and #252 by PR #275, so what they
> describe no longer works against `main`.

## Suggested order

1. Backup and restore ([#245](https://github.com/sjlxndr/sensable/issues/245), [#246](https://github.com/sjlxndr/sensable/issues/246)).
2. Lock down lan-only ([#248](https://github.com/sjlxndr/sensable/issues/248)), then give the demo a no-login mode ([#247](https://github.com/sjlxndr/sensable/issues/247)).
3. Full-history secret scan ([#251](https://github.com/sjlxndr/sensable/issues/251)).
4. Push SSRF ([#252](https://github.com/sjlxndr/sensable/issues/252)) and `.dockerignore` ([#253](https://github.com/sjlxndr/sensable/issues/253)).
5. Contributor checks and CONTRIBUTING ([#249](https://github.com/sjlxndr/sensable/issues/249)).
6. Locked dependencies ([#254](https://github.com/sjlxndr/sensable/issues/254)); decide on prebuilt images ([#255](https://github.com/sjlxndr/sensable/issues/255)).
7. Changelog, version stamp, `v0.1.0` tag ([#257](https://github.com/sjlxndr/sensable/issues/257), with [#258](https://github.com/sjlxndr/sensable/issues/258)'s note).
8. Make the repository public, then enable private vulnerability reporting ([#250](https://github.com/sjlxndr/sensable/issues/250)).

## Checklist

### Must fix before going public

- [x] [#245](https://github.com/sjlxndr/sensable/issues/245) fix(cli): `./sensable backup` copies live database files
- [x] [#246](https://github.com/sjlxndr/sensable/issues/246) fix(cli): `./sensable restore` extracts over existing data and accepts any path
- [x] [#247](https://github.com/sjlxndr/sensable/issues/247) feat: a demo mode that needs no sign-in provider
- [x] [#248](https://github.com/sjlxndr/sensable/issues/248) fix(auth): lan-only mode trusts every request that reaches the stack
- [x] [#249](https://github.com/sjlxndr/sensable/issues/249) docs: how outside contributors' pull requests get checked
- [x] [#250](https://github.com/sjlxndr/sensable/issues/250) chore: working private vulnerability reporting
- [x] [#251](https://github.com/sjlxndr/sensable/issues/251) chore: scan the full git history for secrets before publishing

### Should fix for the first release

- [x] [#252](https://github.com/sjlxndr/sensable/issues/252) fix(push): push subscriptions let a viewer reach internal hosts (SSRF)
- [x] [#253](https://github.com/sjlxndr/sensable/issues/253) chore: keep secrets, data and backups out of the Docker build context
- [x] [#254](https://github.com/sjlxndr/sensable/issues/254) build: lock Python dependencies and pin images by digest
- [x] [#255](https://github.com/sjlxndr/sensable/issues/255) build: publish prebuilt multi-arch images
  (decided: a README note for v0.1.0; publishing is [#279](https://github.com/sjlxndr/sensable/issues/279))
- [x] [#256](https://github.com/sjlxndr/sensable/issues/256) test: Raspberry Pi / arm64 support and resource limits (decided: the README calls a Pi untested; the arm64 test is [#294](https://github.com/sjlxndr/sensable/issues/294))
- [x] [#257](https://github.com/sjlxndr/sensable/issues/257) chore: cut v0.1.0: changelog, version stamp and tag
- [x] [#258](https://github.com/sjlxndr/sensable/issues/258) docs: migration 0018 is not expand-contract; release notes must say no cutover back across it
  (forward-only note in CHANGELOG's `0.1.0` upgrade steps; `cutover` cannot cross 0018)
- [x] [#259](https://github.com/sjlxndr/sensable/issues/259) fix(app): retry the database connection at start
- [x] [#260](https://github.com/sjlxndr/sensable/issues/260) chore: license notices in the image and web bundle, and SPDX headers
- [x] [#261](https://github.com/sjlxndr/sensable/issues/261) docs: architecture.md lists transports that don't exist

### Polish

- [x] [#262](https://github.com/sjlxndr/sensable/issues/262) docs: quick start fixes (clone URL, time zone, setup step)
- [x] [#263](https://github.com/sjlxndr/sensable/issues/263) docs: README presentation and repository metadata
- [x] [#264](https://github.com/sjlxndr/sensable/issues/264) docs: a docs index for newcomers, and fix broken heading anchors
- [x] [#265](https://github.com/sjlxndr/sensable/issues/265) fix: small hardening items
  (decided: the jwt-header issuer stays optional and the app refuses a missing audience; other
  secrets in `env_file` are [#296](https://github.com/sjlxndr/sensable/issues/296))

### Existing issues that bear on the release

- [ ] [#172](https://github.com/sjlxndr/sensable/issues/172) Storage.prune: delete in batches
- [x] [#178](https://github.com/sjlxndr/sensable/issues/178) web: minimatch advisory GHSA-3924-r96c-gp9w (low) on main
  (fixed by the Dependabot bundle, PR #283)
- [ ] [#171](https://github.com/sjlxndr/sensable/issues/171) Charts: a short window older than the readings period draws nothing
- [ ] [#185](https://github.com/sjlxndr/sensable/issues/185) fix(web): the Alerts page shows an acknowledgement past its until
- [ ] [#197](https://github.com/sjlxndr/sensable/issues/197) Automation rules: a new rule's Reading defaults to the sensor's first numeric property, often Battery
- [ ] [#230](https://github.com/sjlxndr/sensable/issues/230) e2e: test_device_setting_shows_applied is flaky: the form's status stays empty after the request is applied
- [x] Merge or close the open Dependabot PRs before tagging: [#236](https://github.com/sjlxndr/sensable/issues/236), [#237](https://github.com/sjlxndr/sensable/issues/237) and [#238](https://github.com/sjlxndr/sensable/issues/238) merged with PR #283, and #288 to #291 and #293 with PR #305; [#6](https://github.com/sjlxndr/sensable/issues/6) (TypeScript 7) waits for its tools to accept it.

## Details

### Must fix before going public

#### [#245](https://github.com/sjlxndr/sensable/issues/245) fix(cli): `./sensable backup` copies live database files

##### Problem
`cmd_backup` (`sensable:199-210`) stops only `zigbee2mqtt`, then tars `data/`. That includes
`data/postgres` (TimescaleDB's PGDATA) and the app's SQLite database, which runs in WAL mode
(`app/src/sensable/storage/repo.py:116`). Both are still running and writing, so:

- a tar of a running PostgreSQL data directory is not a consistent backup;
- the SQLite `.db`, `-wal` and `-shm` files can be copied at different moments and come back torn.

Neither `backup` nor `restore` has a test (`tests/ci/test_sensable.py`, e2e).

##### Fix
- Dump the database into the archive: `pg_dump -Fc` through `docker compose exec timescale`, and
  `sqlite3 .backup` (or `VACUUM INTO`) for SQLite. Or stop `app-*` and `timescale` for the tar.
- Pause Zigbee2MQTT only around `data/z2m`, not the whole tar, to shorten the outage.
- Set `umask 077` before writing the archive (today it is written, then `chmod 600`ed).

##### Done when
A round-trip test on SQLite and TimescaleDB passes: back up a running stack, wipe, restore,
`up`, and the readings and the Zigbee network key are back.

#### [#246](https://github.com/sjlxndr/sensable/issues/246) fix(cli): `./sensable restore` extracts over existing data and accepts any path

##### Problem
`cmd_restore` (`sensable:212-219`) runs a plain `tar -xzf "$f"` in the checkout.

- It unpacks **on top of** the current `data/postgres` without clearing it. Files that are not in
  the archive (newer WAL segments, relation files) stay next to the restored ones and can corrupt
  the cluster.
- It extracts **any** member the archive holds, so a crafted or mistaken archive can overwrite
  `./sensable`, `compose.yaml` or `app/src`.
- The CLI is written to run under sudo (`sensable:20-24`); as root, tar keeps the archive's owners
  and modes, so an archive could plant setuid files.

##### Fix
- List the archive first; refuse anything outside `.env`, `config/sensable.yaml`, `secrets/` and
  `data/`, and refuse links.
- Move the current `data/` and `secrets/` aside (keep them until the restore succeeds), then
  extract only the named members with `--no-same-owner --no-same-permissions`.

##### Done when
The backup round-trip test (see the backup issue) passes, plus a test that an archive with a
member outside those paths, or a symlink, is refused and changes nothing.

#### [#247](https://github.com/sjlxndr/sensable/issues/247) feat: a demo mode that needs no sign-in provider

##### Problem
README's "Try it before the hardware arrives" (README.md) can't be completed by a stranger.

- Setup always requires `SENSABLE_IDP_CLIENT_ID` and `SENSABLE_IDP_CLIENT_SECRET` under the
  default verifier (`app/src/sensable/setup.py:239-243`).
- The defaults are `SENSABLE_DOMAIN=sensable.localhost` and `SENSABLE_IDP_PROVIDER=google`
  (`.env.example`), and `docs/idp/google.md:19` says Google rejects `*.localhost` redirect URIs.

So the simulator demo can't be signed into without first setting up a real domain and OAuth app.

##### Fix
Offer a documented demo path that needs no IdP, bound to loopback only. `lan-only` is not usable
for this until the lan-only issue is fixed (it currently trusts every request behind the ingress).

##### Done when
A fresh clone, `cp .env.example .env`, `cp config/sensable.example.yaml config/sensable.yaml`,
`./sensable up` with `COMPOSE_PROFILES=dev` reaches a working dashboard on the same machine,
and the README says exactly that.

#### [#248](https://github.com/sjlxndr/sensable/issues/248) fix(auth): lan-only mode trusts every request that reaches the stack

##### Problem
`LanOnlyVerifier` (`app/src/sensable/auth/__init__.py:117-131`) trusts `request.client.host`.
The app publishes no port; every request reaches it from the ingress container, whose Docker
bridge address is inside `172.16.0.0/12`, one of the default trusted ranges
(`app/src/sensable/config.py:493-500`; also noted in `docs/specs/blue-green-standup.md`).
uvicorn runs with `proxy_headers=False`, so the real client address is never seen.

Result: under lan-only, anyone who can reach Pomerium (published on `0.0.0.0` by default) is an
admin, as is any container on the `edge` network (zigbee2mqtt, cloudflared). Setup does not
refuse lan-only together with `SENSABLE_TLS=acme|tunnel|proxy` (`setup.py:225-259`).
`SECURITY.md` puts "lan-only exposed against the docs" out of scope, but the address check gives
false assurance.

##### Fix (any of)
- Setup refuses lan-only unless TLS is `local` and the HTTPS bind address is loopback or private.
- Check the real client address that a trusted ingress forwards, instead of the TCP peer.
- Drop lan-only from the public release.

##### Done when
A test shows that lan-only with a public bind or a public TLS mode is refused by setup, and the
docs describe what lan-only actually trusts.

#### [#249](https://github.com/sjlxndr/sensable/issues/249) docs: how outside contributors' pull requests get checked

##### Problem
CONTRIBUTING.md:7-9 requires `.github/local-suite` to pass, but an outside contributor can't
meet that:

- local-suite needs `gh auth`, Docker, grype and the ~1.4 GB e2e browser image, and fetches
  this repository.
- Only the owner's `merge-queue` can attest, as the `ATTESTED_BY` login
  (`.github/workflows/attested.yml:24-26`), and its author gate refuses other authors' commits.
- `merge-queue` and `claude-config` are private tooling (`.github/check-attested:12-13`,
  AGENTS.md), and CONTRIBUTING never explains any of this.
- CONTRIBUTING requires a CHANGELOG line on every change; AGENTS.md says dependency and CI-only
  changes go in without one. They should agree.

##### Fix
- Add a CONTRIBUTING section: what a contributor runs (`make lint test`, and the web checks), and
  that the maintainer runs the full suite before merging.
- Ideally add a minimal GitHub Actions job (lint + unit tests, no secrets) on pull requests from
  forks, so contributors get feedback without the owner's machine.

##### Done when
Someone without access to the owner's tooling can tell, from CONTRIBUTING alone, what to run and
how their PR will be checked.

#### [#250](https://github.com/sjlxndr/sensable/issues/250) chore: working private vulnerability reporting

##### Problem
`SECURITY.md:5` sends reporters to GitHub's private vulnerability reporting, but:

- it is not enabled (the API returns 404; it's only available once the repository is public);
- the link is relative (`../../security/advisories/new`), which resolves from the file view but
  not reliably from the Security → Policy tab;
- `.github/ISSUE_TEMPLATE/config.yml:5` points to GitHub's generic docs instead of this
  repository's advisory form.

##### Fix
- Use the absolute URL `https://github.com/sjlxndr/sensable/security/advisories/new` in
  SECURITY.md and the issue template config.
- Enable private vulnerability reporting right after the repository goes public.

##### Done when
A logged-in non-collaborator can open the advisory form from the Security tab.

#### [#251](https://github.com/sjlxndr/sensable/issues/251) chore: scan the full git history for secrets before publishing

##### Problem
`.github/local-suite:86-89` runs gitleaks only on the working tree and `base..HEAD`. The whole
history becomes public with the repository, and so do GitHub's `refs/pull/*`, which can't be
purged afterwards. A regex and entropy sweep of `git log --all -p` (465 commits) found nothing,
but that is not a substitute for gitleaks.

Known minor items in history, to keep or rewrite as you prefer:
- a home-directory path with the local username in `docs/plans/transports-phase2.md` (commit
  2413f3f; gone at HEAD);
- a full personal name as author of the GitHub web-merge commits;
- `CHANGELOG.md` links the old `zbui` repository name.

##### Fix
Run `gitleaks git` over the full history of a fresh mirror clone, including
`git fetch origin '+refs/pull/*:refs/remotes/pr/*'`.

##### Done when
The scan is clean (or findings are rotated and removed) and the result is noted here.

##### Result (2026-12-10)
Clean. gitleaks v8.24.0, the image `.github/local-suite` pins, ran `gitleaks git --redact` with
`--log-opts="--all --diff-merges=first-parent"` over a fresh `--mirror` clone: 38 branches and 162
`refs/pull/*`, 1077 commits, of which 1073 have a diff and were scanned (merge commits included,
against their first parent). No leaks found. The three minor items above are kept: rewriting
history could not remove them, since GitHub's `refs/pull/*` keep the old commits reachable.

### Should fix for the first release

#### [#252](https://github.com/sjlxndr/sensable/issues/252) fix(push): push subscriptions let a viewer reach internal hosts (SSRF)

##### Problem
`POST /api/v1/me/push-subscriptions` (`app/src/sensable/api/routes.py:1830`) only checks that the
endpoint is `https`. `push.py:212-222` later POSTs to whatever was registered, and
`/me/push-subscriptions/{id}/test` (`routes.py:1851-1877`) answers 202 or 502, which tells any
viewer whether an internal or LAN host answers. The app sits on `edge`, which has egress.

##### Fix
- Allow only the known push services (FCM, Mozilla autopush, Apple, WNS), or resolve the host and
  refuse private, loopback and link-local addresses at registration and at send time.
- Cap subscriptions per user.

##### Done when
Tests show that an endpoint on a private or loopback address, or an unknown host, is refused.

#### [#253](https://github.com/sjlxndr/sensable/issues/253) chore: keep secrets, data and backups out of the Docker build context

##### Problem
The app image builds from the repository root (`compose.yaml:40`), and `.dockerignore` doesn't
exclude `.env`, `secrets/`, `data/`, `backups/` or `config/sensable.yaml`. Every build sends the
secrets, the database and backup tarballs to the Docker daemon (or a remote builder). The
Dockerfile doesn't copy them into the image, but they shouldn't leave the host.

##### Fix
Add those paths to `.dockerignore`, and a `tests/ci` check that they stay there.

#### [#254](https://github.com/sjlxndr/sensable/issues/254) build: lock Python dependencies and pin images by digest

##### Problem
- `app/pyproject.toml` (and the simulator's) use only `>=` bounds and there is no lock or
  constraints file. The image build (`pip wheel`) and `pip-audit` each resolve at their own run
  time, so a stranger's image can differ from the tested one, and the audit doesn't prove what
  ships.
- Every image in `compose.yaml` and the Dockerfiles' base images (`python:3.13-slim`,
  `node:22-alpine`) is pinned by tag, not digest. local-suite already pins gitleaks by digest.

##### Fix
- Add a hashed lock or constraints file used by the image build and by `pip-audit`.
- Pin images by digest (`tag@sha256:...`); Dependabot can bump digests.

#### [#255](https://github.com/sjlxndr/sensable/issues/255) build: publish prebuilt multi-arch images

##### Problem
Every user builds the app image locally on first `up` (`sensable:184`; `compose.yaml` image tag
`local`). The build runs `npm ci`, a Vite build, an apt upgrade and pip. It takes minutes on
x86 and much longer on a Pi, and the README doesn't mention it. Nothing publishes images.

##### Fix
- Publish versioned amd64/arm64 images (e.g. GHCR) on each release tag, and default
  `SENSABLE_IMAGE`/`SENSABLE_VERSION` to them, keeping local build as an option.
- Until then, say in the README that the first `up` builds the image and roughly how long it takes.
- Document Docker Engine 23+ (BuildKit) alongside Compose 2.24: the Dockerfile uses
  `# syntax=docker/dockerfile:1.7`, `RUN --mount` and `ADD https://`.

#### [#256](https://github.com/sjlxndr/sensable/issues/256) test: Raspberry Pi / arm64 support and resource limits

##### Problem
- README.md lists Raspberry Pi 4/5 (64-bit) as supported, but ADR-0019 says nothing builds or
  tests arm64 ("production is x86_64").
- `compose.yaml` sets no `mem_limit` or `cpus` on any service. TimescaleDB with default
  `shared_buffers`, plus the decompress-everything migration 0018, can push a 2–4 GB Pi into the
  OOM killer.
- The app has no `stop_grace_period`; Docker's default 10 s may cut off a demotion or an in-flight
  write on a slow host.

##### Fix
- Build and smoke-test on arm64 once (or mark Pi "should work, untested" in the README).
- Add conservative limits (or a documented Pi overlay) and tune Postgres memory.
- Set a `stop_grace_period` for the app.

#### [#257](https://github.com/sjlxndr/sensable/issues/257) chore: cut v0.1.0: changelog, version stamp and tag

##### Problem
- Everything is 0.1.0 (`app/pyproject.toml:8`, `simulator/pyproject.toml:8`,
  `web/package.json:3`) and there are no git tags.
- Compose passes `VERSION` but never `REVISION`, so the image's revision label is `unknown`
  (`app/Dockerfile:31,37`). The bug template asks for the version from Settings → About, so every
  report will say "0.1.0". Open PR [#235](https://github.com/sjlxndr/sensable/issues/235) (version stamp in the UI) is related.
- `CHANGELOG.md` is 535 lines, all under *Unreleased*, and still names `ZBUI_*` variables,
  `config/zbui.yaml` and `./zbui sim`, none of which exist.

##### Fix
- Stamp the git commit into the image and show it next to the version.
- Replace *Unreleased* with a short `0.1.0` entry summarising what the release does; move the
  detailed history to a doc or leave it to git.
- Tag `v0.1.0`, and create a GitHub release with the notes (including the migration-0018 note
  from its own issue).

*Update:* PR [#235](https://github.com/sjlxndr/sensable/issues/235) (merged) now stamps the tag or
commit in the UI's lower-right corner, from `SENSABLE_BUILD_REF`. The label and the changelog
are done in PR #304; `v0.1.0` is tagged at a47519d, with its
[GitHub release](https://github.com/sjlxndr/sensable/releases/tag/v0.1.0).

#### [#258](https://github.com/sjlxndr/sensable/issues/258) docs: migration 0018 is not expand-contract; release notes must say no cutover back across it

##### Problem
`0018_namespaced_device_ids.py:49-56` rewrites every device ID in place (`devices.id`,
`readings`, `messages`, `alert_state.key`, audit targets, panel JSON) and deletes and re-inserts
`automation_outputs` (lines 97-110). AGENTS.md says a destructive or renaming step must not ship
in a blue/green release, yet `CHANGELOG.md:14` presents `cutover` as running "any expand-contract
migration". A `cutover` back to an image older than 0018 runs the old code against
`zigbee:`-prefixed IDs.

On a large TimescaleDB, `_decompress_readings` (0018:161-178) decompresses every chunk in one
transaction, which can exceed `SENSABLE_CUTOVER_TIMEOUT` (default 300 s, `sensable:284`); the abort
rolls the migration back, so cutover can never get through.

This mostly affects deployments that predate the first release.

##### Fix
- Release notes and README: upgrading across 0018 is forward-only (backup, then `up`); don't
  `cutover` back across it; use `up` (or a longer timeout) on a large database.
- Optionally make `cutover` refuse a target that crosses a revision flagged non-reversible.

#### [#259](https://github.com/sjlxndr/sensable/issues/259) fix(app): retry the database connection at start

##### Problem
The app depends only on Mosquitto in Compose (`compose.yaml:56-57`), not on `timescale` being
healthy, and `Storage.open` (`app/src/sensable/storage/repo.py:98-106`) has no connect retry.
On a first `up` with TimescaleDB, the app depends on crash-and-restart via
`restart: unless-stopped` until Postgres is ready, which looks like a failure in the logs.

Compose `depends_on` can't name a service in a profile that may be inactive, so the fix belongs
in the app.

##### Fix
Retry with backoff in `Storage.open` (bounded, logging each attempt), then fail clearly.

#### [#260](https://github.com/sjlxndr/sensable/issues/260) chore: license notices in the image and web bundle, and SPDX headers

##### Problem
- `app/Dockerfile` never copies `LICENSE` or `NOTICE` into the image.
- The web bundle includes uPlot, workbox and the Svelte runtime (MIT); nothing ships their
  license notices.
- `NOTICE` names zigbee-herdsman-converters (MIT) for `simulator/.../models.json` and test
  fixtures but doesn't reproduce the MIT permission notice the license requires.
- These tracked files lack the `SPDX-License-Identifier` line the repo rules require:
  `Makefile`, `ruff.toml`, `.pre-commit-config.yaml`, `config/sensable.example.yaml`,
  `web/index.html`, `.github/dependabot.yml`, `.github/ISSUE_TEMPLATE/{bug,config,device,feature}.yml`.

##### Fix
- Copy `LICENSE` and `NOTICE` into the image.
- Generate a third-party license file for the web bundle (e.g. `rollup-plugin-license`) and ship
  or serve it.
- Add the MIT text for zigbee-herdsman-converters.
- Add the headers (or state the exemptions in CONTRIBUTING), and add a test that enforces them.

#### [#261](https://github.com/sjlxndr/sensable/issues/261) docs: architecture.md lists transports that don't exist

##### Problem
`docs/architecture.md:463` (D22) lists "generic JSON, ChirpStack, The Things Network" transports,
but `app/src/sensable/transports/` and `web/src/transports/` contain only `zigbee2mqtt`.
`docs/specs/transports.md:3` still says phases 3-5 are only proposed. Issue
[#202](https://github.com/sjlxndr/sensable/issues/202) ("remove the
experimental label from ChirpStack and TTN") refers to code that isn't on `main`.

##### Fix
Mark those transports as planned in architecture.md, and re-scope
[#202](https://github.com/sjlxndr/sensable/issues/202), before any release notes
mention LoRaWAN.

### Polish

#### [#262](https://github.com/sjlxndr/sensable/issues/262) docs: quick start fixes (clone URL, time zone, setup step)

- `git clone <this repo>` (README.md) should be the real URL.
- `TZ=America/Chicago` (`.env.example:20`) and `timezone: America/Chicago`
  (`config/sensable.example.yaml:21`) are the author's zone; default to `UTC` and show a zone
  name as an example.
- `.env.example:3` says `./sensable setup && ./sensable up`; README says `up` alone (which runs
  setup). Make them agree.

#### [#263](https://github.com/sjlxndr/sensable/issues/263) docs: README presentation and repository metadata

- Add a dashboard screenshot (and perhaps a phone screenshot) near the top of the README.
- The command table omits `standup`, `cutover` and `retire`, while it already names
  `app-blue`/`app-green` without explaining blue/green. Add the verbs with a one-line explanation.
- Add `CODE_OF_CONDUCT.md` (e.g. Contributor Covenant 2.1).
- Set a repository description and topics (zigbee, zigbee2mqtt, self-hosted, pwa, ...) before
  announcing.

#### [#264](https://github.com/sjlxndr/sensable/issues/264) docs: a docs index for newcomers, and fix broken heading anchors

- `docs/` is 91 files (about 128k words of specs). Add `docs/README.md` that points newcomers to
  README → hardware-day → idp/ → exposure → local-tls, and marks `adr/`, `specs/` and `plans/`
  as design history. `docs/plans/` and the specs' "Requirements as stated by the owner" read as
  internal working notes; keep them, but label them.
- `docs/specs/blue-green-standup.md` uses `{#states}`-style heading IDs (lines 81, 167, 189, 311,
  367, 400, 577), which GitHub doesn't render; about 20 intra-doc links to them are broken.
  Use GitHub's generated slugs, or explicit `<a id>` anchors.
- Optional: rename the four ADR/spec files that still carry "zbui" in their names
  (`specs/users-in-zbui.md`, `adr/0015-pairing-from-the-zbui-ui.md`, ...), leaving stubs.

#### [#265](https://github.com/sjlxndr/sensable/issues/265) fix: small hardening items

Decided (2026-12-13, [spec](specs/hardening-items.md)): the issuer stays optional and the app
refuses `jwt-header` without an audience; Pomerium serves its JWKS whatever the Host, so the
fetch moved to the name `pomerium` with no Host header. The list below is the issue as filed.

- **`.env` permissions:** it holds the IdP client secret and tunnel token, but
  `cp .env.example .env` leaves it 0644 and setup never tightens or warns. Have setup `chmod 600`
  it, or warn.
- **Tunnel token:** `TUNNEL_TOKEN` is a plain environment variable (`compose.yaml:211`), visible
  in `docker inspect`. Use a token file if cloudflared supports one.
- **MQTT passwords on the command line:** the broker healthcheck (`compose.yaml:76`) and
  `./sensable pair` (`sensable:231-235`) pass `-P`, visible in the host's `ps`.
- **Z2M base topic:** `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` goes straight into broker ACL rules
  (`transports/zigbee2mqtt/setup.py:40, 61-77`). Refuse `#`, `+`, newlines and other characters
  that would widen access.
- **jwt-header mode:** setup requires the audience but not the issuer (`setup.py:381-384`);
  require both.
- **JWKS over HTTP in tunnel/proxy mode:** the app fetches keys from `http://<public domain>`
  (`setup.py:743-744`) relying on a Docker network alias; if the alias is missing (Pomerium
  down) the lookup goes to public DNS. Use a Docker-only name with an explicit Host header.
- **Dev-only Swagger page:** `DOCS_CSP` loads Swagger UI from jsdelivr at a floating `@5` with no
  integrity hash (`api/security.py:42-47`). Pin a version with SRI.

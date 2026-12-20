# AGENTS.md

Working notes for AI coding agents (Claude Code, Codex and similar) and the people driving them.
It covers what an agent needs to change this repo safely: where things live, which checks prove
a change, and the traps that have already cost time. Product docs live elsewhere; this file
links to them rather than repeating them.

**Read with it:** [CONTRIBUTING.md](CONTRIBUTING.md) (setup, commit and PR conventions),
[docs/architecture.md](docs/architecture.md), and the decision records in
[docs/adr/](docs/adr/).

## Known tensions

- `make test` runs the storage tests on SQLite only. `.github/local-suite` also runs them on
  TimescaleDB, so a green `make test` does not mean the suite will pass. See
  [Storage tests on TimescaleDB](#storage-tests-on-timescaledb).

## Layout

| Path | What it is |
|---|---|
| `app/` | Backend: FastAPI package `sensable` in `app/src/sensable/` (ingest, catalog, alerts, push, auth, storage, REST API), tests in `app/tests/`, `app/Dockerfile` (also builds `web/`) |
| `app/src/sensable/remote/` | Changing settings stored on devices through the device's transport ([ADR-0026](docs/adr/0026-remote-settings-behind-a-transport-interface.md)) |
| `app/src/sensable/transports/`, `web/src/transports/` | The transport contract (`transports/__init__.py`) and one folder per transport on each side, found by discovery and `import.meta.glob`; a transport's tests sit in its folder. Installed: `zigbee2mqtt` and `generic` (no web folder; [docs/transports/generic.md](docs/transports/generic.md)). `connections.py` runs each enabled transport's MQTT connection and `ingest.py` applies its events ([spec](docs/specs/transports.md)). Core code names no transport; core tests use the throwaway transports in `app/tests/transports/` |
| `app/src/sensable/storage/migrations/` | Alembic migrations; `0002_timescale` applies TimescaleDB features only when the extension exists |
| `web/` | Svelte 5 + Vite PWA, built into the app image |
| `app/src/sensable/panels/kinds/`, `app/src/sensable/designations/types/`, `web/src/panels/kinds/`, `web/src/designations/types/` | Panel kinds and designation types, one folder each on both sides, found by discovery and `import.meta.glob`; a kind's tests sit in its folder ([spec](docs/specs/kind-add-ons.md)). Core code names no kind (the migrations and `app/tests/test_migrations.py` name the historical ones); core tests use the throwaway kinds in `app/tests/kinds/` and `web/src/testing/` |
| `simulator/` | Dev-only MQTT publisher with fault injection (`./sensable sim ...`) |
| `deploy/mosquitto/` | Static broker config; `./sensable setup` generates the password and ACL files under `data/` |
| `deploy/ingress/nginx.conf.template` | The ingress nginx config, one `@@COLOR@@` marker; `setup` and `./sensable` cutover render it to `data/ingress/nginx.conf`. The app runs as `app-blue`/`app-green` behind this ingress ([ADR-0032](docs/adr/0032-blue-green-app-behind-a-controlled-ingress.md), [spec](docs/specs/blue-green-standup.md)) |
| `config/` | `sensable.example.yaml` and its JSON Schema `sensable.schema.json`. `config/sensable.yaml` is site config and is never committed |
| `sensable` | Operator CLI (`setup`, `up`, `down`, `backup`, `pair`, `sim`, and the blue/green verbs `standup`/`cutover`/`retire`/`status`, ...) |
| `compose.yaml` | The whole stack; the app image builds from the repo root, the simulator from `simulator/`. `pomerium-render` runs the app image to rewrite Pomerium's config from the users managed in Sensable (ADR-0025) |
| `compose.proxy.yaml` | Overlay for `SENSABLE_TLS=proxy`: Pomerium on a shared network behind the host's reverse proxy, no host ports |
| `compose.generic-lan.yaml` | Overlay for the generic transport: Mosquitto's plain MQTT port on `SENSABLE_GENERIC_MQTT_BIND`, through its own network `mqtt-lan` ([ADR-0036](docs/adr/0036-mqtt-on-the-network-for-generic-gateways.md)); setup refuses it without `generic` in `SENSABLE_TRANSPORTS` |
| `.github/` | `local-suite` (every check, attested before each merge; gitleaks only on a docs-only head, as `docs-only` decides), `parallel` (`run_parallel`, which runs the suite's independent steps at once), `kind-removal` (the core's tests with every kind, type and transport folder deleted), `check-attested` (run by `workflows/attested.yml`), `release-check` (run by `workflows/release.yml`, which publishes the app image on a release tag), `scan-verdict` (judges that workflow's vulnerability scan of the image); ADR-0019, ADR-0021, ADR-0035 |
| `tests/ci/` | Tests of those scripts, `tests/e2e/loopback-only` and the e2e runners' image builds, against fakes of `gh`, `git` and `docker`, and that ruff skips Markdown; `test_compose_*.py` run the real `docker compose config`, and `test_compose_hardening.py` also runs the pinned broker's healthcheck, cloudflared's token file and cloudflared's recreation on a new token on real Docker; `test_backup_roundtrip.py` backs up and restores a small stand-in stack on real Docker (the app image's Python base and the TimescaleDB image), `test_backup_restore.py` runs one restore as root in a container, `test_lan_only_pomerium.py` serves lan-only's rendered config from the Pomerium image `compose.yaml` pins, with the secret files setup writes, `test_jwt_header_pomerium.py` serves jwt-header's config from it and checks the proxy's header reaches the app and `/metrics` does not, `test_secret_files.py` recreates Pomerium on a new secret hash and `test_pgpass_timescale.py` connects to the pinned TimescaleDB through setup's password file (both on real Docker), `test_mock_idp.py` checks that the e2e mock IdP refuses a wrong client secret, `test_spdx_headers.py` checks every non-exempt tracked file's SPDX line, and `test_locked_dependencies.py` the locks, the app image's build stage built from them (on real Docker), the digests, and how the suite, `make dev-setup` and Dependabot use them; `test_resource_limits.py` checks each service's memory limit and stop grace period, and TimescaleDB's settings under its limit on real Docker; `images.py` reads, for a test, an image `compose.yaml` or `app/Dockerfile` pins |
| `tests/e2e/` | Full-stack tests: compose overrides, a TEST-ONLY mock IdP, Playwright (`run.sh`), and a test nginx with curl checks and a TEST-ONLY Zigbee2MQTT stand-in (`proxy.sh`) |
| `docs/` | An index for newcomers (`docs/README.md`), architecture, ADRs, hardware-day runbook, IdP guides, exposure, local TLS, `api/openapi.json` |

## Setting up a checkout

`make dev-setup` builds `.venv/`, runs `npm ci` in `web/` and installs pre-commit hooks. In a
fresh worktree, without hooks:

```bash
python3 -m venv .venv
.venv/bin/pip install -q --require-hashes -r app/requirements.txt -r simulator/requirements.txt
.venv/bin/pip install -q -e 'app[dev]' -e simulator
(cd web && npm ci)
```

For a change confined to `web/`, linking the primary checkout's dependencies is quicker; the
`.venv` link gives the worktree the Python tools that `make lint`, the e2e run and a local stack
use. With `<primary>` the primary checkout's absolute path, and `ln -sfn` because a bare
`ln -s` run twice writes a link inside the linked directory:

```bash
ln -sfn <primary>/web/node_modules web/node_modules
ln -sfn <primary>/.venv .venv
```

A linked `.venv` imports `sensable` and `sensable_sim` from the primary checkout's source, because
both are editable installs. A change to Python needs the worktree's own `.venv`, or pytest and
`sensable serve` run the primary checkout's code. Remove the links (`rm web/node_modules .venv`)
before installing anything in the worktree: `npm ci`, `pip install` and `make dev-setup` write
through a link, and `npm ci` empties the primary checkout's `node_modules`.

Python is 3.12+. The images build on Python 3.15 and Node 26 (`app/Dockerfile`); the local
suite runs the tests on the host's `python3` and Node.

Never run `.github/local-suite` in a checkout whose `.venv` or `web/node_modules` is a link: it
installs into both, and would write through the link into the primary checkout. It refuses to
start there. Run it through `merge-queue --attest-only`, which uses a fresh clone.

Agent worktrees go under `.claude/worktrees/<name>`, and scratch files under `.tmp/`. Both
are ignored by `.gitignore` and `.dockerignore`, as are `node_modules` and `.venv`, linked or
not.

## Which checks prove a change

There is no pull request CI ([ADR-0019](docs/adr/0019-local-suite-attested-before-merge.md)).
`.github/local-suite` runs every check below, and `merge-queue` runs it in a fresh clone of a
PR's head before it promotes the PR. On a docs-only head, one whose every path that differs
from `main` ends in `.md` and is outside `web/`, it runs gitleaks and nothing after it
(`.github/docs-only` decides; ADR-0019, In scope item 6). `.github/workflows/attested.yml`, on
every push to `main`, fails a merge unless its head carries a `local-suite` success posted by
the login in the `ATTESTED_BY` repository variable and has the merge's tree. The workflow
and `check-attested` are copies of claude-config's local-CI template (spec: claude-config's
`docs/local-ci.md`; [ADR-0021](docs/adr/0021-attestation-check-from-the-local-ci-template.md)).
A session attests its own PR ahead of the owner's merge with `merge-queue -R sjlxndr/sensable
--attest-only <PR>` after its last push. `merge-queue` runs nothing on a head branch in a fork,
so an outside contributor's PR is merged by pushing its head, once read, to a branch of this
repository and merging that with `merge-queue -R sjlxndr/sensable --admit <login> <PR>`, the
owner's line as for a Dependabot bundle; GitHub then marks the fork's PR merged. CONTRIBUTING
tells contributors what they run. The table lists the narrower checks to run while
working.

| You changed | Run | Notes |
|---|---|---|
| Python in `app/` or `simulator/` | `make lint` and `make test` | ruff, ruff format, mypy, pytest |
| Storage, ingest or alerts | the above, plus the TimescaleDB run below | The local suite runs it |
| API routes or models | `make openapi`, commit `docs/api/openapi.json` | `test_openapi_in_sync` fails otherwise |
| Config model (`SiteConfig`) | `make schema`, commit `config/sensable.schema.json` | `test_json_schema_in_sync` fails otherwise |
| Python dependencies (`pyproject.toml` in `app/` or `simulator/`) | `make lock`, commit both `requirements.txt` files with it | Needs Docker. The images build only from the locks ([spec](docs/specs/locked-dependencies.md)) |
| `web/` | `cd web && npm run lint && npm run check && npm run test && npm run build` | `check` is svelte-check with `--fail-on-warnings`; `test` is vitest: logic in `src/lib/`, and components in a file that declares `// @vitest-environment jsdom`, rendered with `@testing-library/svelte` and uPlot stubbed (`src/routes/Device.test.ts`) |
| Compose, Dockerfiles, auth, proxy wiring | `make e2e`, and `.venv/bin/pytest -q tests/ci/test_compose_*.py tests/ci/test_resource_limits.py` for `compose.yaml` | Needs Docker and the `playwright` package in `.venv`; Chromium runs in the stack's `browser` container, whose image (about 1.4 GB) the first run per Playwright version builds. Publishes only that container's server, on 127.0.0.1, so it runs where 80 and 443 are taken. It and `make e2e-proxy` wait, printing why, while another run of either by the same user, from any checkout, or the local suite's image build holds `$XDG_RUNTIME_DIR/sensable-e2e.lock`: they share their compose projects and image tags (issue #135) |
| `compose.proxy.yaml`, `SENSABLE_TLS=proxy`, `tests/e2e/proxy*` | `make e2e-proxy` | Needs Docker, git and python3; publishes no host port, so it runs where 443 is taken |
| Panel kinds, designation types or transports, or core code they plug into | the above, plus `.github/kind-removal` | It runs the app's tests, vitest, svelte-check and the build in a copy with every kind, type and transport folder deleted. Needs the checkout's own `.venv` and `web/node_modules` |
| `.github/` scripts, `tests/e2e/loopback-only`, `tests/e2e/run.sh`, `tests/e2e/proxy.sh` | `.venv/bin/pytest -q tests/ci` | `run_parallel`, `kind-removal` against a fake python and `npm`, `check-attested` and `release-check` against a fake `gh`, `scan-verdict` on Grype-shaped reports, `release.yml`'s triggers, permissions, pins and wiring, `loopback-only` and the e2e runners' image builds against a fake `docker`, `docs-only` and the suite's skip on scratch repositories |
| `.github/workflows/` | merge, and read the `Attested` run on `main`; for `release.yml`, push a pre-release tag as [docs/releasing.md](docs/releasing.md) says | The only real test of a workflow change; `tests/ci/test_release_workflow.py` checks only `release.yml`'s text |

### Storage tests on TimescaleDB

`.github/local-suite` runs `tests/test_ingest.py`, `tests/test_alerts.py`,
`tests/test_locations.py`, `tests/test_device_settings.py`, `tests/test_derived_backfill.py`,
`tests/test_panels.py`, `tests/test_migrations.py`, `tests/test_storage_reset.py`,
`tests/test_features.py`, `tests/test_alert_settings.py`, `tests/test_alert_levels.py`,
`tests/test_alert_ack.py`, `tests/test_alert_device.py`, `tests/test_site_settings.py`,
`tests/test_site_area.py`, `tests/test_users.py`, `tests/test_units_retention.py`,
`tests/test_app_name.py`, `tests/test_remote_settings.py`, `tests/test_automations.py`,
`tests/test_transports.py`, `tests/test_property_overrides.py`, `tests/test_firmware.py`,
`tests/test_push_endpoints.py`, `tests/test_device_kinds.py`,
`tests/test_automation_not_followed.py`, `tests/test_pairing_push.py` and
`tests/test_app_icons.py`, and every kind's, type's and transport's tests (the
`src/sensable/panels/kinds`, `src/sensable/designations/types` and `src/sensable/transports`
directories), against the TimescaleDB image `compose.yaml` ships.
Plain PostgreSQL is no longer tested ([storage-test-reset.md](docs/specs/storage-test-reset.md)).
A new core storage test file joins that list there and here; a kind's or transport's tests need
no entry. To
run them on their own, from `app/`:

```bash
docker run -d --rm --name sensable-ts -e POSTGRES_USER=sensable -e POSTGRES_PASSWORD=sensable \
  -e POSTGRES_DB=sensable -p 55432:5432 \
  "$(sed -n 's/^ *image: \(timescale\/timescaledb:.*\)$/\1/p' ../compose.yaml)"
SENSABLE_TEST_DATABASE_URL=postgresql+asyncpg://sensable:sensable@localhost:55432/sensable \
  ../.venv/bin/pytest -q -n auto --maxprocesses=16 tests/test_ingest.py tests/test_alerts.py \
  tests/test_locations.py \
  tests/test_device_settings.py tests/test_derived_backfill.py tests/test_panels.py \
  tests/test_migrations.py tests/test_storage_reset.py tests/test_features.py \
  tests/test_alert_settings.py tests/test_alert_levels.py tests/test_alert_ack.py \
  tests/test_alert_device.py tests/test_site_settings.py tests/test_site_area.py \
  tests/test_users.py tests/test_units_retention.py tests/test_app_name.py \
  tests/test_remote_settings.py tests/test_automations.py tests/test_transports.py \
  tests/test_property_overrides.py tests/test_firmware.py tests/test_push_endpoints.py \
  tests/test_device_kinds.py tests/test_automation_not_followed.py tests/test_pairing_push.py \
  tests/test_app_icons.py \
  src/sensable/panels/kinds src/sensable/designations/types src/sensable/transports
docker rm -f sensable-ts
```

With `SENSABLE_TEST_DATABASE_URL` set, the `settings` fixture in `app/tests/conftest.py` empties
every table before each test, and drops the `public` schema before a test marked
`empty_schema`, so never point it at a database you care about. Under pytest-xdist each worker
uses a database of its own on that server, named after the URL's with the worker appended
(`sensable_gw0`), which `test_database_url()` in that file creates when it is missing.

## Traps

- **TimescaleDB test reset.** `_postgres` in `app/tests/conftest.py` calls
  `_timescaledb_functions.stop_background_workers()` before either reset, the `TRUNCATE` or
  `DROP SCHEMA public CASCADE`. Without it, a compression-policy job from the previous test
  deadlocks with the drop in most runs (issue #9). The call needs a database owner or
  superuser.
- **A storage test that migrates for itself needs `@pytest.mark.empty_schema`.** Every other
  test starts with its tables empty and the schema the test before it left, which is usually
  at the latest revision. There Alembic treats an upgrade to an older revision as a no-op, so
  an unmarked migration test never runs the migration it tests and fails on TimescaleDB
  without naming the marker
  ([storage-test-reset.md](docs/specs/storage-test-reset.md)).
- **A failure that reproduces only on TimescaleDB** is worth reproducing against the same
  image before calling it flaky. The TimescaleDB deadlock looked flaky in CI and failed
  8 runs in 10 locally.
- **Test doubles stay in test code.** `HeaderVerifier` in `app/tests/conftest.py` and
  `tests/e2e/mock_idp.py` accept identities with no real verification. Nothing but test code may
  import them: a `tests/` directory, including a kind's own `tests/` folder, which imports
  `app/tests/conftest.py`. No build ships a test folder (`exclude` in `app/pyproject.toml`).
- **e2e works on a throwaway copy.** `tests/e2e/run.sh` copies the files `git ls-files` lists
  into a temp directory, so a new file is left out of the run until you `git add` it. The copy is
  deleted when the run ends, so a failing test's evidence is in its report: an `e2e diagnostics`
  section with each page's URL, text, console, page errors and device list
  (`tests/e2e/conftest.py`), and a screenshot in the checkout's `.tmp/e2e-failures/<time>/`, or in
  `$E2E_FAILURES` when that is set. A `merge-queue` run removes its clone, screenshot included, so
  its log holds only the text.

## Repo rules

- Every file carries `SPDX-License-Identifier: Apache-2.0` near its top, with the exemptions
  CONTRIBUTING lists (`tests/ci/test_spdx_headers.py` checks).
- Conventional Commits for commit and PR titles. Branches are prefixed `feature/`, `fix/`,
  `docs/` or `chore/`.
- Never commit `.env`, `config/sensable.yaml`, `secrets/` or `data/`. No secrets, personal hostnames
  or email addresses in code, config or tests (an item on the PR template's checklist; gitleaks
  runs in pre-commit and the local suite).
- Significant design choices get an ADR in `docs/adr/` (MADR format).
- A migration shipped in a blue/green release is expand-contract (backward compatible): it only
  adds tables, nullable or defaulted columns, and indexes. Promotion upgrades only when the database
  is behind the image and leaves a database ahead of it alone, so a `cutover` back runs the old code
  against the newer, additively-expanded schema as a real rollback. Destructive or renaming steps
  wait for a later release, after the color that needed the old shape is retired; a genuinely
  breaking release is forward-only (backup and `up` in place, no `cutover` back). See
  [ADR-0032](docs/adr/0032-blue-green-app-behind-a-controlled-ingress.md).
- A spec's `Status:` line in `docs/specs/` is set to `implemented (PR #N)`, with no branch
  name, in the PR's last commit before it is attested. Nothing updates it after the merge, and
  the branch it would name is deleted then.
- UI changes meet WCAG 2.2 AA (see CONTRIBUTING).

## Dependencies

- Dependabot opens weekly PRs for pip, npm, Docker, Compose and GitHub Actions
  (`.github/dependabot.yml`). Bundle the open ones into a single `chore/dependabot-<date>`
  branch by merging each PR's branch, so GitHub marks them merged when the bundle lands.
- A bundle carries Dependabot's commits, so `merge-queue`'s author gate refuses to run the
  local suite on it, and stops rather than merging it untested. The owner merges it with
  `merge-queue -R sjlxndr/sensable --admit 'dependabot[bot]' <PR>`: typing that line is the
  owner's word for running the bundle's new upstream packages with their credentials. A
  session ends on that line, does not attest the bundle ahead, and never runs `merge-queue`
  with `--admit` ([ADR-0021](docs/adr/0021-attestation-check-from-the-local-ci-template.md)).
- The app's and the simulator's Python dependencies are locked, with hashes, in
  `app/requirements.txt` and `simulator/requirements.txt`, which the images install from and
  nothing else ([spec](docs/specs/locked-dependencies.md)). To change a dependency, edit
  `pyproject.toml` and run `make lock`, which keeps every other pin; `make lock-upgrade` moves
  them all. The simulator's lock is compiled against the app's, so a package both need has one
  version: pip refuses two files that disagree. When a Dependabot bundle's locks no longer install
  together, run `make lock` on the bundle branch and commit the result.
- Every pulled image is pinned as `tag@sha256:<digest>` in `compose.yaml`,
  `tests/e2e/compose.proxy-e2e.yaml` and the three Dockerfiles; scripts and tests that need one
  of those images read it from there rather than naming it. Dependabot bumps them, except the
  Dockerfiles' `# syntax=` frontend and the Makefile's `PIP_TOOLS_VERSION`, which move by hand.
- On every head but a docs-only one, the local suite audits both locks with `pip-audit
  --require-hashes`, then runs `pip-audit --skip-editable` on its `.venv`, before it installs
  Playwright, and fails on any known vulnerability. `make dev-setup` also installs
  `pre-commit`, `playwright` and `pillow`, so `.venv/bin/pip-audit --skip-editable` in a dev
  checkout can flag a package the suite never sees.
- `web/package.json` pins exact versions; keep it that way (`npm install --save-exact`).
- `overrides` in `web/package.json` pins `workbox-build`'s `glob` to 15.0.0, which brings a
  patched `minimatch` with it (GHSA-3g3m-2fjr-6pw4, GHSA-c859-jr93-m5j4). `workbox-build`
  7.4.1 asks for `glob` 11, which no patched release covers; it calls only `globSync`, and the
  service worker's precache list built the same with 15.0.0, in another order. Dependabot leaves
  a nested override alone, so the pin moves only by hand. When a bundle bumps `workbox-build`,
  remove the override, run `npm install` to re-resolve the lockfile, then `npm ls glob
  minimatch` and `npm audit`: leave it out if neither advisory covers what resolves. The local
  suite's `npm audit --audit-level=high` does not fail on these moderate advisories, so only
  that manual run shows them. When an advisory names the pinned `glob`, move the pin to a
  patched release and rebuild to check that `web/dist/sw.js` precaches the same files.
- TypeScript is held at 6.x: `typescript-eslint` doesn't yet accept 7.x, and `svelte-check`
  accepts TypeScript 7 only from 7.1, past the 7.0.2 of Dependabot PR #6. Check their
  `peerDependencies` before trying again.

# AGENTS.md

Working notes for AI coding agents (Claude Code, Codex and similar) and the people driving them.
It covers what an agent needs to change this repo safely: where things live, which checks prove
a change, and the traps that have already cost time. Product docs live elsewhere; this file
links to them rather than repeating them.

**Read with it:** [CONTRIBUTING.md](CONTRIBUTING.md) (setup, commit and PR conventions),
[docs/architecture.md](docs/architecture.md), and the decision records in
[docs/adr/](docs/adr/).

## Known tensions

- `make test` runs the storage tests on SQLite only. CI also runs them on PostgreSQL and
  TimescaleDB, so a local green `make test` does not mean the `storage-postgres` jobs will
  pass. See [Storage tests on PostgreSQL and TimescaleDB](#storage-tests-on-postgresql-and-timescaledb).
- CONTRIBUTING asks for a `CHANGELOG.md` line under *Unreleased* on every change. Dependency
  bumps and CI-only changes have so far gone in without one. Add a line for anything a user
  or operator would notice.

## Layout

| Path | What it is |
|---|---|
| `app/` | Backend: FastAPI package `zbui` in `app/src/zbui/` (ingest, catalog, alerts, push, auth, storage, REST API), tests in `app/tests/`, `app/Dockerfile` (also builds `web/`) |
| `app/src/zbui/storage/migrations/` | Alembic migrations; `0002_timescale` applies TimescaleDB features only when the extension exists |
| `web/` | Svelte 5 + Vite PWA, built into the app image |
| `simulator/` | Dev-only MQTT publisher with fault injection (`./zbui sim ...`) |
| `deploy/mosquitto/` | Static broker config; `./zbui setup` generates the password and ACL files under `data/` |
| `config/` | `zbui.example.yaml` and its JSON Schema `zbui.schema.json`. `config/zbui.yaml` is site config and is never committed |
| `zbui` | Operator CLI (`setup`, `up`, `down`, `backup`, `pair`, `sim`, ...) |
| `compose.yaml` | The whole stack; the app image builds from the repo root, the simulator from `simulator/` |
| `compose.proxy.yaml` | Overlay for `ZBUI_TLS=proxy`: Pomerium on a shared network behind the host's reverse proxy, no host ports |
| `tests/e2e/` | Full-stack tests: compose overrides, a TEST-ONLY mock IdP, Playwright (`run.sh`), and a test nginx with curl checks (`proxy.sh`) |
| `docs/` | Architecture, ADRs, hardware-day runbook, IdP guides, exposure, local TLS, `api/openapi.json` |

## Setting up a checkout

`make dev-setup` builds `.venv/`, runs `npm ci` in `web/` and installs pre-commit hooks. In a
fresh worktree, without hooks:

```bash
python3 -m venv .venv && .venv/bin/pip install -q -e 'app[dev]' -e simulator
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

A linked `.venv` imports `zbui` and `zbsim` from the primary checkout's source, because both
are editable installs. A change to Python needs the worktree's own `.venv`, or pytest and
`zbui serve` run the primary checkout's code. Remove the links (`rm web/node_modules .venv`)
before installing anything in the worktree: `npm ci`, `pip install` and `make dev-setup` write
through a link, and `npm ci` empties the primary checkout's `node_modules`.

Python is 3.12+ (CI uses 3.13); CI builds the frontend on Node 22.

Agent worktrees go under `.claude/worktrees/<name>`, and scratch files under `.tmp/`. Both
are ignored by `.gitignore` and `.dockerignore`, as are `node_modules` and `.venv`, linked or
not.

## Which checks prove a change

| You changed | Run | Notes |
|---|---|---|
| Python in `app/` or `simulator/` | `make lint` and `make test` | ruff, ruff format, mypy, pytest |
| Storage, ingest or alerts | the above, plus the Postgres and TimescaleDB runs below | CI's `storage-postgres` matrix |
| API routes or models | `make openapi`, commit `docs/api/openapi.json` | `test_openapi_in_sync` fails otherwise |
| Config model (`SiteConfig`) | `make schema`, commit `config/zbui.schema.json` | `test_json_schema_in_sync` fails otherwise |
| `web/` | `cd web && npm run lint && npm run check && npm run test && npm run build` | `check` is svelte-check with `--fail-on-warnings`; `test` is vitest, for logic in `src/lib/` |
| Compose, Dockerfiles, auth, proxy wiring | `make e2e` | Needs Docker, `certutil` (`libnss3-tools`) and Playwright Chromium in `.venv` |
| `compose.proxy.yaml`, `ZBUI_TLS=proxy`, `tests/e2e/proxy*` | `make e2e-proxy` | Needs Docker, git and python3; publishes no host port, so it runs where 443 is taken |
| `.github/workflows/` | push and read the PR's CI run | The only real test of a workflow change |

### Storage tests on PostgreSQL and TimescaleDB

CI runs `tests/test_ingest.py`, `tests/test_alerts.py`, `tests/test_cycles.py`,
`tests/test_locations.py`, `tests/test_device_settings.py` and `tests/test_derived_backfill.py`
against both images in its matrix.
To do the same locally, from `app/`:

```bash
docker run -d --rm --name zbui-ts -e POSTGRES_USER=zbui -e POSTGRES_PASSWORD=zbui \
  -e POSTGRES_DB=zbui -p 55432:5432 timescale/timescaledb:2.32.1-pg17
ZBUI_TEST_DATABASE_URL=postgresql+asyncpg://zbui:zbui@localhost:55432/zbui \
  ../.venv/bin/pytest -q tests/test_ingest.py tests/test_alerts.py tests/test_cycles.py \
  tests/test_locations.py tests/test_device_settings.py tests/test_derived_backfill.py
docker rm -f zbui-ts
```

Swap in `postgres:17` for the plain-Postgres leg. With `ZBUI_TEST_DATABASE_URL` set, the
`settings` fixture in `app/tests/conftest.py` wipes the `public` schema before every test, so
never point it at a database you care about.

## Traps

- **TimescaleDB test reset.** `_reset_postgres` in `app/tests/conftest.py` calls
  `_timescaledb_functions.stop_background_workers()` before `DROP SCHEMA public CASCADE`.
  Without it, a compression-policy job from the previous test deadlocks with the drop in most
  runs (issue #9). The call needs a database owner or superuser.
- **A failure that reproduces on only one CI leg** is worth reproducing locally against the
  same image before calling it flaky. The TimescaleDB deadlock looked flaky in CI and failed
  8 runs in 10 locally.
- **Test doubles stay in tests.** `HeaderVerifier` in `app/tests/conftest.py` and
  `tests/e2e/mock_idp.py` accept identities with no real verification. Nothing outside `tests/`
  may import them.
- **e2e works on a throwaway copy.** `tests/e2e/run.sh` copies the files `git ls-files` lists
  into a temp directory, so a new file is left out of the run until you `git add` it.

## Repo rules

- Every source file starts with `SPDX-License-Identifier: Apache-2.0`.
- Conventional Commits for commit and PR titles. Branches are prefixed `feature/`, `fix/`,
  `docs/` or `chore/`.
- Never commit `.env`, `config/zbui.yaml`, `secrets/` or `data/`. No secrets, personal hostnames
  or email addresses in code, config or tests (an item on the PR template's checklist; gitleaks
  runs in pre-commit and CI).
- Significant design choices get an ADR in `docs/adr/` (MADR format).
- UI changes meet WCAG 2.2 AA (see CONTRIBUTING).

## Dependencies

- Dependabot opens weekly PRs for pip, npm, Docker, Compose and GitHub Actions
  (`.github/dependabot.yml`). Bundle the open ones into a single `chore/dependabot-<date>`
  branch by merging each PR's branch, so GitHub marks them merged when the bundle lands.
- CI's `python` job runs `pip-audit --skip-editable` and fails on any known vulnerability in what
  it installs. `.venv/bin/pip-audit --skip-editable` checks locally, but `make dev-setup` also
  installs `pre-commit`, `playwright` and `pillow`, which CI's `python` job does not, so a local
  run can flag a package CI never sees.
- `web/package.json` pins exact versions; keep it that way (`npm install --save-exact`).
- TypeScript is held at 6.x: `svelte-check` and `typescript-eslint` don't yet accept 7.x
  (Dependabot PR #6 tracks it). Check their `peerDependencies` before trying again.

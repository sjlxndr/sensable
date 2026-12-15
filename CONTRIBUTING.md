# Contributing

Thanks for helping! The short version:

1. Open an issue first for anything bigger than a bug fix, so we can agree on the approach.
   Significant design choices get an ADR in `docs/adr/` (MADR format).
2. Work on a short-lived branch and open a PR. Run `make lint test` before you push; see
   [How your pull request is checked](#how-your-pull-request-is-checked).
3. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, …).
   Add a line to `CHANGELOG.md` under *Unreleased* for anything a user or operator would notice;
   a dependency bump or a change to CI or tests alone needs none.
4. Every file carries `SPDX-License-Identifier: Apache-2.0` in its first five lines, as a
   comment in the file's own syntax. Markdown, JSON, PNG and ICO files, `LICENSE` and `NOTICE`
   are exempt; `tests/ci/test_spdx_headers.py` checks every other tracked file.

## Development setup

```bash
make dev-setup        # Python venv from the locks + npm install + pre-commit hooks
make lock             # after editing a pyproject.toml: regenerate the hashed locks (Docker)
make test             # backend, simulator and frontend checks
make lint             # ruff, mypy, svelte-check, eslint, prettier
make openapi schema   # regenerate docs/api/openapi.json and config/sensable.schema.json
make e2e              # full stack in Docker with the test-only mock IdP + Playwright
```

Frontend against a local backend without the proxy:

```bash
SENSABLE_AUTH_VERIFIER=lan-only SENSABLE_CONFIG_FILE=config/sensable.yaml SENSABLE_DATABASE_URL=sqlite+aiosqlite:///./dev.db \
  SENSABLE_STATIC_DIR= SENSABLE_API_DOCS_ENABLED=true .venv/bin/sensable serve --host 127.0.0.1 &
cd web && npm run dev
```

`SENSABLE_API_DOCS_ENABLED=true` serves Swagger UI at `http://127.0.0.1:8000/api/v1/docs`. It is for
development only: the page loads its script and stylesheet from cdn.jsdelivr.net, so that one
route gets a CSP allowing them and an inline script. Swagger's "Try it out" does not send the
`X-Requested-With: sensable` header, so writes through it fail the CSRF check.

## How your pull request is checked

There is no pull request CI ([ADR-0019](docs/adr/0019-local-suite-attested-before-merge.md)), so
nothing runs on your PR when you open it.

- **You run** `make lint test` (ruff, mypy, pytest, and the web checks: eslint, prettier,
  svelte-check, vitest and the build). If you changed the API or the config model, run
  `make openapi schema` and commit what it writes. `make e2e` runs the full stack in Docker; run
  it if you changed Compose, the Dockerfiles, authentication or the proxy wiring.
- **The maintainer** reads your PR, then runs the project's full suite on it before merging
  (`.github/local-suite`: the above plus the storage tests on TimescaleDB, dependency and secret
  scans, the image builds and the end-to-end tests; on a head that changes only Markdown outside
  `web/`, the secret scans alone). You don't need to run that suite: it needs Docker, the GitHub
  CLI and several gigabytes of images, and only the maintainer's run is recorded on the PR. If
  it fails, the maintainer says what failed on your PR.
- The maintainer may merge your commits through a branch of this repository rather than from
  your fork; GitHub then shows your PR as merged.

## Adding support for a device type

Usually nothing is needed: Sensable reads each device's `exposes` from Zigbee2MQTT. If a device
renders poorly, open an issue with the "Device support" template and attach its
`bridge/devices` entry and a sample payload (the admin-only "Show raw messages" button on the
device page).

## Conventions

- API: REST under `/api/v1`, RFC 9457 errors, RFC 3339 UTC timestamps, SI units, cursor
  pagination (`limit`, `cursor` → `next_cursor`). The OpenAPI spec is tested for drift.
- Python: ruff (lint + format), mypy. TypeScript/Svelte: svelte-check, eslint, prettier.
- UI: WCAG 2.2 AA. Check keyboard navigation, focus, contrast in both themes, and 44 px targets.
- UI: no box overflows its container, at any width. Text wraps inside its card, row or cell,
  including a long unbroken value such as a URL or JSON, and the page never scrolls sideways.
  `overflow-wrap: anywhere` on `html, body` in `web/src/app.css` lets text shrink, and the same
  file lets every fieldset shrink; a grid track sized `auto` or `max-content`, or a grid or flex
  item holding a chart, a select or other fixed-width content, still needs `minmax(0, 1fr)` or
  `min-width: 0`. A table too wide for a phone scrolls inside its box.
  `test_no_box_overflows_on_a_phone` in `tests/e2e/test_e2e.py` checks the main pages at 360 px.

# Contributing

Thanks for helping! The short version:

1. Open an issue first for anything bigger than a bug fix, so we can agree on the approach.
   Significant design choices get an ADR in `docs/adr/` (MADR format).
2. Work on a short-lived branch and open a PR. `.github/local-suite` must pass on its head (lint,
   types, tests, scans, image build; gitleaks only on a docs-only head); there is no pull
   request CI ([ADR-0019](docs/adr/0019-local-suite-attested-before-merge.md)).
3. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, …)
   and add a line to `CHANGELOG.md` under *Unreleased*.
4. Every source file starts with `SPDX-License-Identifier: Apache-2.0`.

## Development setup

```bash
make dev-setup        # Python venv + npm install + pre-commit hooks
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

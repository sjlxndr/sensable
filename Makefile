# SPDX-License-Identifier: Apache-2.0
# Developer tasks. Operators use ./sensable instead.
PY ?= .venv/bin/python

.PHONY: dev-setup test test-app test-sim test-web lint format openapi schema e2e e2e-proxy images clean

dev-setup:
	python3 -m venv .venv
	$(PY) -m pip install -q -e 'app[dev]' -e simulator pre-commit playwright pillow
	cd web && npm ci
	.venv/bin/pre-commit install

test: test-app test-sim test-web

test-app:
	cd app && ../$(PY) -m pytest -q -n auto --maxprocesses=16

test-sim:
	cd simulator && ../$(PY) -m pytest -q

test-web:
	cd web && npm run check && npm run test && npm run build

lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .
	cd app && ../.venv/bin/mypy src
	cd web && npm run lint && npm run check

format:
	.venv/bin/ruff check --fix . && .venv/bin/ruff format .
	cd web && npm run format

openapi:
	cd app && ../$(PY) -c "import json; from sensable.api.app import create_app; from sensable.config import Settings, SiteConfig; \
	from sensable.transports import installed; \
	app = create_app(Settings(database_url='sqlite+aiosqlite://', static_dir=None, transports=[t.kind for t in installed()]), SiteConfig(), background=False); \
	open('../docs/api/openapi.json','w').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"

schema:
	cd app && ../$(PY) -m sensable schema > ../config/sensable.schema.json

e2e:
	tests/e2e/run.sh

e2e-proxy:
	tests/e2e/proxy.sh

images:
	docker compose build app-blue simulator

clean:
	rm -rf web/dist .pytest_cache app/.pytest_cache

# SPDX-License-Identifier: Apache-2.0
# Developer tasks. Operators use ./sensable instead.
PY ?= .venv/bin/python
# The lock's own tool. Dependabot does not read a Makefile, so this moves by hand.
PIP_TOOLS_VERSION := 7.7.0
# pip-compile runs on the app image's runtime base, so markers resolve as they will in the image.
LOCK_IMAGE = $(shell sed -n 's/^FROM \(python:[^ ]*\)$$/\1/p' app/Dockerfile)
# Fixed options and relative paths: pip-compile writes its command line into each file's header.
PIP_COMPILE_OPTS = --quiet --generate-hashes --allow-unsafe --all-build-deps --strip-extras \
	--no-emit-index-url --output-file requirements.txt
SPDX_LINE = \# SPDX-License-Identifier: Apache-2.0

.PHONY: dev-setup lock lock-upgrade test test-app test-sim test-web lint format openapi schema e2e e2e-proxy images clean

dev-setup:
	python3 -m venv .venv
	$(PY) -m pip install -q --require-hashes -r app/requirements.txt -r simulator/requirements.txt
	$(PY) -m pip install -q -e 'app[dev]' -e simulator pre-commit playwright pillow
	cd web && npm ci
	.venv/bin/pre-commit install

# Regenerates app/requirements.txt and simulator/requirements.txt from the pyproject.toml files,
# keeping each pin that still satisfies them; lock-upgrade moves every pin to the newest that
# does. The simulator compiles against the app's lock, so a package both need has one version.
lock lock-upgrade:
	docker run --rm --user "$$(id -u):$$(id -g)" -e HOME=/tmp -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
	  -v "$(CURDIR):/repo" -w /repo $(LOCK_IMAGE) sh -euc ' \
	    pip install -q --user --no-warn-script-location pip-tools==$(PIP_TOOLS_VERSION); \
	    compile() { \
	      /tmp/.local/bin/pip-compile $(PIP_COMPILE_OPTS) $(if $(filter lock-upgrade,$@),--upgrade) \
	        "$$@" pyproject.toml; \
	      { echo "$(SPDX_LINE)"; cat requirements.txt; } >requirements.txt.new; \
	      mv requirements.txt.new requirements.txt; \
	    }; \
	    cd app; compile; \
	    cd ../simulator; compile --constraint ../app/requirements.txt'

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

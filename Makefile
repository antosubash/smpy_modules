.PHONY: install install-py install-js dev dev-api dev-ui build gen-pages sync-module-deps typecheck \
        migrate migration downgrade test test-py test-js e2e e2e-bundle e2e-parallel lint kill \
        link-framework unlink-framework new-module env \
        worker worker-imports worker-heavy worker-gpu beat

install: install-py install-js sync-module-deps

install-py:
	# Skips the anonymize extra (onnxruntime; its step downloads model weights on first
	# use). `uv sync --all-packages --all-extras` installs it.
	uv sync --all-packages --all-extras --no-extra anonymize

install-js:
	npm install

dev: gen-pages
	@echo "Starting API and UI dev servers..."
	$(MAKE) -j2 dev-api dev-ui

# Every Python entry point runs from the repo root so the root .env is the
# single source of truth for settings. `--app-dir host` puts host/main.py on
# sys.path without changing cwd.
# Overridable so a second checkout (e.g. a worktree running e2e) can boot
# beside a dev stack that already holds the default ports. E2E_* is honored
# so `make kill` after an aborted e2e run finds its orphans (while E2E_* is
# still set), and wins over SM_UI_PORT, which an e2e run overrides only
# inside its own subprocess. scripts/ports.mjs applies the guard
# playwright.config.ts and vite.config.ts share; `override` makes the guarded
# value win over an env or command-line one.
_q = '$(subst ','\'',$(1))'
_API_PORT := $(shell node scripts/ports.mjs api $(call _q,$(API_PORT)) $(call _q,$(E2E_API_PORT)))
_UI_PORT := $(shell node scripts/ports.mjs ui $(call _q,$(UI_PORT)) $(call _q,$(E2E_UI_PORT)) $(call _q,$(SM_UI_PORT)))
# Empty means node is missing or failed. Only a target that uses a port stops
# (`=` defers the error to use): an empty port would hand dev-api no --port
# and widen `make kill`'s pkill regex to every uvicorn.
_no_port = $(error node is required to resolve the $(1) port (scripts/ports.mjs))
override API_PORT = $(or $(_API_PORT),$(call _no_port,API))
override UI_PORT = $(or $(_UI_PORT),$(call _no_port,UI))

dev-api:
	uv run --project host uvicorn main:app --app-dir host --reload --port $(API_PORT)

dev-ui:
	npm run dev

build:
	npm run build

# Regenerate host/client_app/modules.{manifest.json,generated.ts,generated.css}
# from installed modules (workspace + wheel-installed).
gen-pages:
	uv run --project host python -m simple_module_hosting gen-pages --host-dir=host/client_app

# Pull JS deps shipped by wheel-installed modules into host/client_app/node_modules.
# Workspace modules under modules/* don't need this — npm hoists them automatically.
sync-module-deps:
	uv run --project host python -m simple_module_hosting sync-js-deps --host-client-app=host/client_app

# Celery worker and beat processes (images, newsletter, events, notifications, webhooks, background_tasks). Not
# started by `dev`: they need dev-services' Redis (SM_REDIS_URL) and are
# optional while SM_BG_TASKS_TASK_ALWAYS_EAGER=true runs tasks inline. `worker`
# also serves the `newsletter` queue (the hourly suppression reconcile) and the
# `events` queue (`events.publish_due`, scheduled publishing every minute; `events.run_import`, a
# slice of an `.ics` import; `events.janitor`, hourly cleanup of imports and revoked links;
# `events.reminders`, the reminder mails every minute, which also needs a mail sender that
# delivers and `beat`; `events.refresh_subscriptions`, the external calendars every minute, which
# also needs a secret key the worker can read: `SM_SECRET_KEY` or the stored one) and the
# `workflows` queue (`workflows.advance`, one run's next steps; `workflows.sweep`, the 30 s
# watchdog that wakes due, lost and stuck runs, which needs `beat`), the `notifications`
# queue (`notifications.deliver`, the email rows, kicked on commit and swept every minute by
# `beat`; `notifications.digest`, hourly; `notifications.prune`, daily at 03:00 UTC), and the
# `webhooks` queue (`webhooks.deliver`, kicked on commit and swept every minute by `beat`;
# `webhooks.prune`, daily at 03:30 UTC). Run
# from the repo root; PYTHONPATH=host makes host/worker.py importable as
# `worker`, and the root .env stays the single source of settings. One queue
# set per target, so the heavy and GPU work can run on other machines.
CELERY = PYTHONPATH=host uv run --project host celery -A worker:celery

worker:
	queues="$$(uv run --no-sync --project host python scripts/worker_queues.py)" && test -n "$$queues" && $(CELERY) worker -l info -Q "$$queues" -c 4

worker-imports:
	$(CELERY) worker -l info -Q images_imports -c 1 -n imports@%h

worker-heavy:
	$(CELERY) worker -l info -Q images_heavy -c 2 -n heavy@%h

worker-gpu:
	$(CELERY) worker -l info -Q images_gpu -c 1 -n gpu@%h

beat:
	$(CELERY) beat -l info

migrate:
	uv run --project host alembic -c host/alembic.ini upgrade heads

migration:
	@test -n "$(msg)" || (echo 'Usage: make migration msg="describe the change"' && exit 1)
	uv run --project host alembic -c host/alembic.ini revision --autogenerate -m "$(msg)"

downgrade:
	uv run --project host alembic -c host/alembic.ini downgrade -1

test: test-py test-js

# pytest-xdist workers per suite: `auto` (one per core) unless PYTEST_WORKERS
# says otherwise — `PYTEST_WORKERS=8 make test-py` on a shared machine, `0` to
# run serially; set but empty counts as unset, on the command line too (hence
# `override`: a command-line value otherwise beats this assignment). Each
# suite is still its own process, one after another.
override PYTEST_WORKERS := $(or $(PYTEST_WORKERS),auto)

test-py:
	uv run pytest -n $(PYTEST_WORKERS) host/tests scripts/tests
	@for d in modules/*/; do \
	  if [ -d "$$d/tests" ]; then echo "--- pytest $$d"; (cd "$$d" && uv run pytest -n $(PYTEST_WORKERS)) || exit 1; fi \
	done

# Unit tests for module frontend code, from the repo root — vitest.config.ts
# includes modules/**/*.test.ts(x). The e2e suite covers browser behaviour;
# this covers logic a browser test can only reach indirectly.
test-js:
	npx vitest run
	npm run --workspace host/client_app test --if-present

e2e:
	npm run test:e2e

# What CI runs: the suite against the production bundle, served by uvicorn
# without --reload (#119). gen-pages first, so the bundle carries every
# installed module's pages.
e2e-bundle: gen-pages
	npm run build
	E2E_BUNDLE=1 npm run test:e2e

# The same bundle run split across three local hosts, about a third of the
# time. See scripts/e2e_shards.mjs. E2E_SHARDS changes the count.
e2e-parallel: gen-pages
	npm run build
	node scripts/e2e_shards.mjs

# Typecheck module TSX. `npm run build` only runs tsc over host/client_app, so
# without this a module-level type error (a missing import, a dropped props
# annotation) reaches the browser with every suite green.
# The `find` guard skips a module that has a tsconfig but no sources yet —
# tsc treats an empty program as TS18003 and fails the build.
typecheck:
	@for d in modules/*/; do \
	  if [ -f "$$d/tsconfig.json" ] && [ -n "$$(find "$$d" -name '*.ts' -o -name '*.tsx' | head -1)" ]; then \
	    echo "--- tsc $$d"; npx tsc --noEmit -p "$$d/tsconfig.json" || exit 1; \
	  fi \
	done

lint:
	uv run ruff check .
	# Scope: [tool.pyright] include in pyproject.toml (contracts and their callers, #338).
	uv run basedpyright
	npx biome check .
	$(MAKE) typecheck
	uv run python scripts/check_metadata.py
	uv run python scripts/check_rules.py
	uv run python scripts/check_sibling_contracts.py
	uv run python scripts/check_ts_imports.py
	uv run python scripts/check_readmes.py
	uv run python scripts/check_hardcoded_strings.py
	uv run python scripts/check_file_size.py
	uv run python scripts/check_locales.py
	uv run python scripts/check_migration_heads.py
	uv run python scripts/bump_version.py --check-current

env:
	@test -f .env || (cp .env.example .env && \
	  python3 -c "import pathlib, secrets; p=pathlib.Path('.env'); \
	  keys=('SM_SECRET_KEY',); \
	  p.write_text(p.read_text().rstrip(chr(10)) + chr(10) * 2 + '# Generated by make env.' + chr(10) + ''.join(f'{k}={secrets.token_urlsafe(32)}' + chr(10) for k in keys))" && \
	  echo ".env created with generated secret (SM_SECRET_KEY)")

# First-party modules the host installs from PyPI that also live in the
# framework repo. Linking core/db/hosting alone is not enough when the work
# spans one of these — the host would keep running the released build and the
# change would look like it had no effect.
FRAMEWORK_MODULES ?= branding

# Develop against an unreleased framework checkout.
#   make link-framework FRAMEWORK=/path/to/simple_module_python
# FRAMEWORK is required; there is no default checkout location.
# Override the module list with e.g. FRAMEWORK_MODULES="branding users".
link-framework:
	@test -n "$(FRAMEWORK)" || (echo 'error: FRAMEWORK is not set. Usage: make link-framework FRAMEWORK=/path/to/simple_module_python' >&2 && exit 1)
	@test -d "$(FRAMEWORK)/framework/core" || (echo 'error: FRAMEWORK=$(FRAMEWORK) is not a simple_module_python checkout (no framework/core).' >&2 && exit 1)
	uv pip install -e $(FRAMEWORK)/framework/core \
	               -e $(FRAMEWORK)/framework/db \
	               -e $(FRAMEWORK)/framework/hosting \
	               $(foreach m,$(FRAMEWORK_MODULES),-e $(FRAMEWORK)/modules/$(m))
	@echo "Framework linked ($(FRAMEWORK_MODULES)). Run 'make unlink-framework' to restore PyPI versions."

unlink-framework:
	uv sync --all-packages --all-extras --no-extra anonymize --reinstall
	@echo "Restored PyPI framework versions."

new-module:
	@test -n "$(name)" || (echo 'Usage: make new-module name=orders' && exit 1)
	uv run smpy create-module $(name) --dest modules/$(name)
	@echo "Now add simple_module_$(name) to host/pyproject.toml dependencies and"
	@echo "[tool.uv.sources] simple_module_$(name) = { workspace = true }"

# Scoped to this checkout's ports so it never kills the neighboring dev
# stack the port overrides exist to coexist with.
kill:
	@-pkill -f "uvicorn main:app.*--port $(API_PORT)( |$$)" 2>/dev/null
	@-lsof -ti:$(API_PORT),$(UI_PORT) | xargs kill -9 2>/dev/null
	@echo "Ports $(API_PORT), $(UI_PORT) freed."

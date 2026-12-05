# workflows module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `modules/workflows` (`simple_module_workflows`, package `sm_workflows`): durable, replayable async workflows with step persistence, durable sleep, wait/resume tokens, a sweep watchdog and an admin UI, on the existing DB + Celery.

**Architecture:** Replay-from-top engine: each advance re-runs the workflow function; `run.step` returns stored results, `sleep`/`wait_for` raise an internal `Suspend`. Runs advance on a Celery task under a framework lease with a fence column; a 30 s sweep wakes due/lost/stuck runs per tenant.

**Tech Stack:** Python 3.12+/3.14, FastAPI, SQLModel/SQLAlchemy async, Alembic (host migrations), Celery via `background_tasks`, simple_module framework 0.0.52, React/Inertia + vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-04-workflows-design.md`. Read it first; this plan does not restate its semantics.

## Global Constraints

- Framework 0.0.52: host pins become `==0.0.52`; module floors stay ranges (`>=0.0.52,<0.1` with a `# floor:` comment, because `clock`/leases/`sm_context`/`ScheduledJob` first ship in 0.0.52). `==` is never allowed in a module.
- Python 3.12 floor; every file ≤ 300 lines (280+ warns); `make lint` must be clean (ruff incl. S, basedpyright on contracts, biome, tsc, all `scripts/check_*.py`).
- All three tables use `MultiTenantMixin`; every unique includes `tenant_id` (SM024).
- Tenancy: copy `core/tenancy/` from `modules/images` (fail-closed guard) and add it to the tenancy parity families (`scripts/tests/parity_tenancy.py`, as search did).
- Imports from framework use the new paths: `simple_module_core.runtime.datetimes.utcnow`, `simple_module_core.runtime.leases.lease`, `simple_module_core.runtime.crypto.derive_key`, `simple_module_core.runtime.context.sm_context`, `simple_module_db.tenant_context`.
- Never `pickle`, `eval`, `exec` in `sm_workflows`. Step state is JSON via `pydantic.TypeAdapter`.
- Library functions (`start_workflow`, `resume`, `cancel`, `resume_by_name`) never commit; enqueue via `background_tasks.executions.after_commit.enqueue_after_commit`.
- Locale en/de parity, every UI string via `t(keys.workflows.…)`, `ModuleMeta.i18n_audience="admin"`. Permission/page/route strings are constants in `sm_workflows/core/constants.py`.
- Queue `workflows`; task names `workflows.advance`, `workflows.sweep`; route prefixes `/api/workflows`, `/admin/workflows`; permissions `workflows.view`, `workflows.manage`, `workflows.resume`; token info label `b"simple-module/v1/workflows/resume-token"`; entry-point group `simple_module_workflows.definitions`.
- Defaults: step `retries=3`, `backoff=30s` exponential; stuck after 15 min; 5 re-advances; pending lost after 60 s; token TTL default 3 days, max 30 days; countdown dispatch only for sleeps ≤ 1 h; sweep every 30 s, `expires` 25 s.
- Tests: `PYTEST_WORKERS=8` cap; targeted tests while iterating (`cd modules/workflows && uv run pytest tests/<file> -q`); no `time.sleep`/`asyncio.sleep` with real delays in tests — use the `clock` fixture.

## Review Focus

1. Two workers advancing the same run at once (lease race / redelivered Celery message) → exactly one makes progress, no duplicate step rows. Test in Task 5 (`test_concurrent_advance_single_progress`).
2. `resume` called twice concurrently with the same token → exactly one `Delivered`, the other `NotFound`. Test in Task 6 (`test_resume_race_single_use`, runs on SQLite and Postgres).
3. Step returns a non-JSON value (datetime is fine via TypeAdapter; an arbitrary object is not) → run fails with `step_failed` and a readable error, not a crash loop. Test in Task 5 (`test_unserializable_step_output_fails_run`).
4. Definition removed/renamed after deploy while runs are in flight → `definition_missing` dead letter, sweep doesn't re-dispatch it forever. Test in Task 7 (`test_sweep_skips_terminal_definition_missing`).
5. A wait timeout and a resume arriving in the same sweep window → the delivered payload wins if consumed before the advance; never both. Test in Task 6 (`test_resume_before_timeout_advance_wins`).

---

### Task 1: Framework bump to 0.0.52

**Files:**
- Modify: `host/pyproject.toml` (all `==0.0.51` → `==0.0.52`), `uv.lock`, any module pyproject whose dev extra pins `simple_module_test` below what 0.0.52 needs; root `pyproject.toml` if it pins framework.
- Fix: any deprecation errors/behavior breaks surfaced by lint/tests.

- [ ] Step 1: bump pins; `uv lock` then `make install`.
- [ ] Step 2: `make lint`; fix failures (deprecated import paths such as `simple_module_core.datetimes` → `simple_module_core.runtime.datetimes`).
- [ ] Step 3: `~/.agents/bin/wait-for-headroom && PYTEST_WORKERS=8 make test-py`; fix failures. If >~10 unrelated modules break in non-trivial ways, stop and report (design risk: split into its own PR).
- [ ] Step 4: Commit `chore(deps): bump framework to 0.0.52`.

### Task 2: Module scaffold + registration

**Files:**
- Create via `make new-module name=workflows`, then rename package to `sm_workflows`; layout per `docs/module-layout.md` (reference `modules/search`): `pyproject.toml` (dist `simple_module_workflows`, lockstep version from `scripts/bump_version.py --check-current`, entry point `workflows = "sm_workflows.module:WorkflowsModule"`, deps core/db/hosting/inertia/background_tasks ranges ≥0.0.52, dev extra `simple_module_test`), `hatch_build.py` (byte copy), `package.json`, `tsconfig.json`, `README.md` (H1, Install, Usage, ≥500 B), `sm_workflows/{__init__,module}.py`, `core/constants.py`, `core/tenancy/` (copied from images), `locales/{en,de}.json`, `index.ts`, `ui/utils/i18n.ts` (copied from news pattern), `tests/conftest.py` (events pattern: `_default_tenant`, `_arm_database_reset`), `tests/pg_support.py`.
- Modify: root `pyproject.toml` (`testpaths`, `[tool.pyright] include` += `modules/workflows/sm_workflows/contracts`), `host/pyproject.toml` (dep + `[tool.uv.sources.simple_module_workflows] workspace = true`), `Makefile` (`worker` `-Q …,workflows,…` + comment), `scripts/tests/parity_tenancy.py`, `host/tests/*` enumerations that list modules (`test_menu_labels.py`, `test_host_boots.py`) as search did in commit 65ce9646.

**Interfaces — Produces:** `WorkflowsModule(ModuleBase)` with `meta.name="workflows"`, `register_permissions` (3 perms; `workflows.view` to admin+viewer roles as search does, manage/resume to admin), `register_menu_items` (sidebar → `/admin/workflows`), empty `register_routes` stub filled later. Constants: `MODULE_NAME, PACKAGE, DISTRIBUTION, QUEUE="workflows", TASK_ADVANCE, TASK_SWEEP, PERM_VIEW, PERM_MANAGE, PERM_RESUME, ROUTE_PREFIX_API, ADMIN_VIEW_PREFIX, PAGE_RUNS="Workflows/Runs", PAGE_RUN="Workflows/Run", TOKEN_KEY_INFO, ENTRY_POINT_GROUP`.

- [ ] Step 1: test `tests/test_module.py::test_module_registers_permissions_and_menu` (permissions present, menu url) and host boot test lists `workflows`.
- [ ] Step 2: scaffold + registrations; `make install`.
- [ ] Step 3: tests pass; `make lint` clean.
- [ ] Step 4: Commit `feat(workflows): scaffold module`.

### Task 3: Models + migration

**Files:**
- Create: `sm_workflows/models/{__init__,run,step,token}.py`, `sm_workflows/core/status.py` (`RunStatus` StrEnum: pending, running, sleeping, waiting, completed, failed, cancelled; `ACTIVE = {pending, running, sleeping, waiting}`; `StepKind`: step, sleep, wait, token; `StepStatus`: completed, failed; `ErrorCode`: step_failed, replay_mismatch, version_mismatch, stuck, definition_missing, cancelled).
- Create: `host/migrations/versions/<rev>_add_workflows.py` via `make migration msg="add workflows"`, hand-edit for `branch_labels=("workflows",)` and the partial unique index with both `sqlite_where` and `postgresql_where`.
- Test: `tests/models/test_models.py`.

Columns exactly as the spec table; JSON columns use `sqlalchemy.JSON`; datetimes tz-aware; `WorkflowRun.id` uuid4 hex string PK. Index `ix_workflows_run_status_wake (tenant_id, status, wake_at)`. Constraint names are constants.

- [ ] Step 1: tests: insert run/step/token; duplicate `(tenant_id, run_id, seq)` raises IntegrityError; duplicate active start_key raises, but same key allowed after first is `completed`; same start_key in another tenant allowed; SM024 doctor reports no issues for `sm_workflows.models` (copy pagebuilder's `test_tenancy_core.py` approach).
- [ ] Step 2: implement models + migration; `uv run --project host alembic -c host/alembic.ini upgrade heads` on a scratch SQLite DB; `scripts/check_migration_heads.py` passes.
- [ ] Step 3: tests pass. Commit `feat(workflows): tables and migration`.

### Task 4: Contracts — registry, types, serialization

**Files:**
- Create: `sm_workflows/contracts/{__init__,types,registry,serialization}.py`. Test: `tests/contracts/test_registry.py`, `tests/contracts/test_serialization.py`, `tests/test_no_unsafe_code.py`.

**Interfaces — Produces:**
- `WorkflowDef(name: str, version: int, fn: Callable[[Run, BaseModel], Awaitable[Any]], input_model: type[BaseModel], previous_versions: dict[int, Callable])` (frozen dataclass).
- `workflow(name: str, *, version: int, previous_versions: dict[int, Callable] | None = None) -> decorator`; input model inferred from the fn's second param annotation; name regex `^[a-z][a-z0-9_.-]{1,62}[a-z0-9]$`; duplicate name with a different fn raises.
- `get_definition(name) -> WorkflowDef | None`, `list_definitions() -> tuple[WorkflowDef, ...]`, `discover_definitions() -> None` (loads entry-point group once per process; failures logged, not raised), `_reset_registry()` for tests.
- Result types: `Delivered(run_id: str)`, `Pending(run_id: str)`, `NotFound()` (frozen dataclasses), `ResumeResult = Delivered | Pending | NotFound`; `Started(run_id: str, created: bool, tokens: dict[str, str])`; exceptions `WaitTimeout(name)`, `WorkflowError`; `Run` Protocol (`id, tenant_id, initiator_user_id, step, sleep, token, wait_for, now`).
- `dump_json(value: Any) -> Any` (TypeAdapter(Any)… `to_python(mode="json")`; raises `WorkflowError("unserializable")` on failure), `load_json(value, model: type[T] | None) -> T | Any`.
- `contracts/__init__` re-exports these plus `start_workflow, resume, resume_by_name, cancel` (implemented in Task 6; re-export by lazy import functions to keep contracts light).

- [ ] Step 1: tests: decorator registers and infers input model; invalid name raises; entry-point discovery loads a fake entry point (monkeypatch `importlib.metadata.entry_points`); `dump_json` round-trips a Pydantic model + datetime, rejects `object()`; `test_no_unsafe_code` greps `sm_workflows/**/*.py` for `pickle`, `eval(`, `exec(`, `marshal` → none.
- [ ] Step 2: implement; basedpyright clean on contracts.
- [ ] Step 3: Commit `feat(workflows): contracts and registry`.

### Task 5: Engine — advance, step, sleep, replay, versioning, fence (HARD)

**Files:**
- Create: `sm_workflows/engine/{__init__,context,advance,store,suspend}.py`. Tests: `tests/engine/test_replay.py`, `test_steps.py`, `test_sleep.py`, `test_versioning.py`, `test_fence.py`.

**Interfaces — Consumes:** Task 3 models, Task 4 registry/serialization. **Produces:**
- `async def advance_run(session_factory: async_sessionmaker, run_id: str, *, lease_ttl: float = 300) -> AdvanceOutcome` where `AdvanceOutcome` StrEnum: `progressed, suspended, completed, failed, busy, not_runnable, missing`.
- `RunContext` implements the `Run` protocol: `step(name, fn, *, retries=3, backoff=timedelta(seconds=30))`, `sleep(name, delta)`, `now()` (returns the advance-start time stored on the run as `heartbeat_at`; constant within one advance), `token`/`wait_for` raise `NotImplementedError` until Task 6.
- `store` helpers: `load_steps(db, run_id) -> list[WorkflowStep]`, `write_step(db, run, fence, …)`, `set_status(db, run_id, fence, status, **fields) -> bool` (UPDATE … WHERE id=… AND fence=…; returns rowcount==1).
- `schedule_advance(db, run, *, countdown: float | None = None) -> None` — after-commit Celery send of `workflows.advance` with `queue="workflows"` and tenant header (pattern `modules/images/sm_images/pipeline/advance.py::_schedule`). Lives in `engine/dispatch.py`.

Algorithm (`advance_run`):
1. Load run under `tenant_context(run.tenant_id)` (first read under `all_tenants()` only to learn tenant). If not in `{pending, running, sleeping, waiting}` → `not_runnable`. For sleeping/waiting with `wake_at > utcnow()` and no delivered payload → `not_runnable`.
2. `lease(f"workflows:run:{id}", ttl, blocking=False)`; not acquired → `busy`. Write `fence=lease.fence (or run.fence+1 if backend gives None)`, `status=running`, `heartbeat_at=utcnow()`, `attempts+=1`; commit.
3. Definition lookup: missing → fail `definition_missing`; `run.version != def.version` and not in `previous_versions` → fail `version_mismatch`.
4. Enter `sm_context.put_many({"workflow_run_id": id, "workflow": name})` and correlation id from the run; call `fn(ctx, input_model.model_validate(run.input))`.
5. `ctx.step`: cursor `seq` increments per call. If stored step at `seq` exists: name/kind differ → raise `ReplayMismatch` → fail `replay_mismatch`; completed → return `load_json(output)`. Else execute `fn` (sync via `asyncio.to_thread`? no — call it; if result awaitable, await), store completed step + commit (fenced); on exception: if attempts < retries → write step attempt count, set run `sleeping` with `wake_at = now + backoff * 2**(attempt-1)`, suspend; else fail `step_failed` with `{"code","step","message"}`.
6. `sleep`: stored → if `wake_at` passed, return; else suspend. New → store step kind `sleep` (output `{"wake_at": iso}`), set run `sleeping`, `wake_at`, schedule countdown if ≤ 1 h, suspend.
7. Return value → `completed` with `output=dump_json(result)`, `finished_at`. Any `Suspend` → `suspended`. Fence write returning False → abort quietly (`busy`).
8. Release lease in `finally`.

- [ ] Step 1: tests (use `clock` fixture; a test session factory from conftest; in-process lease backend configured via `configure_leases(InProcessLeaseBackend(clock=clock.timestamp))`):
  - `test_steps_execute_once_across_replays` (counter increments once over 3 advances with a sleep between).
  - `test_completed_run_output_stored`.
  - `test_step_retry_then_success` and `test_step_retries_exhausted_fails_run` (error code `step_failed`, wake_at backoff 30s then 60s).
  - `test_unserializable_step_output_fails_run`.
  - `test_sleep_suspends_until_wake_at` (advance returns `not_runnable` before, progresses after `clock.advance(hours=2)`).
  - `test_replay_mismatch_fails_cleanly` (re-register def with renamed step; status failed, code `replay_mismatch`, no new step rows).
  - `test_version_mismatch_and_previous_versions`.
  - `test_definition_missing`.
  - `test_stale_fence_write_rejected` (bump fence in DB mid-step; step write returns False, no row written).
  - `test_concurrent_advance_single_progress` (two `advance_run` via `asyncio.gather` → one `busy`).
  - `test_runs_under_run_tenant` (step fn sees `current_tenant_id() == run.tenant_id`, not ambient).
- [ ] Step 2: implement. Step 3: pass. Commit `feat(workflows): replay engine`.

### Task 6: Tokens, wait_for, start/resume/cancel API (HARD)

**Files:**
- Create: `sm_workflows/engine/tokens.py`, `sm_workflows/api/{__init__,start,resume,control}.py` (re-exported lazily from contracts). Tests: `tests/engine/test_tokens.py`, `tests/api/test_start.py`, `test_resume.py`, `test_control.py`.

**Interfaces — Produces:**
- `tokens.mint(run_id, name, nonce) -> str` (HMAC-SHA256 with `derive_key(secret, TOKEN_KEY_INFO)`, urlsafe b64 no padding); `tokens.hash_token(raw) -> str` (sha256 hex); secret from the framework's root secret setting (find the accessor used by `simple_module_core.runtime.signed_urls` / hosting; in workers `background_tasks` settings).
- `RunContext.token(name, *, ttl=timedelta(days=3), user_id=None, role=None) -> str` (ttl capped at 30 days → ValueError above; recorded as step kind `token`; replay recomputes raw from stored nonce).
- `RunContext.wait_for(name, *, model, timeout=None)`: recorded as step kind `wait`. If token row for `name` (created by `token()` or a claim) has `consumed_at` and payload → complete the wait step with payload, return `model.model_validate(payload)`. If none and timeout passed (`wake_at <= now`) → complete wait step with `{"timeout": true}` and raise `WaitTimeout`. Else set `waiting`, `wake_at = started + timeout`, suspend. If no token row exists for `name`, create one implicitly (no raw returned) so `resume_by_name` works.
- `start_workflow(db, name, input, *, key=None, claims=(), initiator_user_id=None) -> Started` — validates input against def; idempotent on active key (returns `created=False`, `tokens={}`); records `tenant_id` (bound tenant; raises if none), `initiator_user_id` (default current user id from context), `correlation_id` from `sm_context`; claims create token rows with default TTL and return raws; `schedule_advance` after commit.
- `resume(db, raw_token, payload, *, principal=None) -> ResumeResult` — atomic UPDATE as spec; actor check: token `user_id` must equal principal user id when set; `role` must be in principal roles when set; any failure → `NotFound()`. `Delivered` if run status `waiting` (schedule advance), else `Pending`.
- `resume_by_name(db, run_id, name, payload, *, principal) -> ResumeResult` — same, keyed by `(run_id, name)`.
- `cancel(db, run_id) -> bool` — active → `cancelled`, `error={"code":"cancelled"}`, unconsumed tokens expired (`expires_at=now`); returns False if not active.
- `retry(db, run_id) -> bool` (failed → pending, attempts 0, error None, delete trailing failed step rows, schedule), `replay_from(db, run_id, seq) -> bool` (delete steps seq ≥ n and their token rows if kind token/wait at ≥ n, set pending, schedule).

- [ ] Step 1: tests:
  - `test_wait_then_resume_delivers` (Delivered, run completes after advance with payload).
  - `test_resume_race_single_use` (two sessions concurrently; exactly one non-NotFound).
  - `test_early_claim_pending_then_consumed` (claims=("pay",) → resume → Pending → run reaches wait_for and returns payload without suspending).
  - `test_wait_timeout_raises` (clock.advance past timeout; workflow catches WaitTimeout).
  - `test_resume_before_timeout_advance_wins`.
  - `test_resume_wrong_tenant_wrong_actor_expired_consumed_all_notfound`.
  - `test_token_replay_returns_same_raw` and `test_token_ttl_capped`.
  - `test_start_idempotent_key` and `test_start_does_not_commit` (rollback → no run).
  - `test_cancel_expires_tokens`, `test_retry_resumes_from_stored_steps`, `test_replay_from_step_reexecutes_tail`.
- [ ] Step 2: implement. Step 3: pass. Commit `feat(workflows): tokens and resume`.

### Task 7: Celery tasks, sweep, scheduled job, worker runtime

**Files:**
- Create: `sm_workflows/task_config.py` (`TASK_ROUTES`, `QUEUES={"workflows"}`, `BEAT_SCHEDULE` sweep 30 s/expires 25), `sm_workflows/tasks.py` (`advance_task(run_id)`, `sweep_task()`, `worker_process_init` reset; pattern `modules/search/sm_search/tasks.py`), `sm_workflows/core/worker.py` (copy search's `run_platform`/`worker_session_factory`), `sm_workflows/engine/sweep.py`.
- Modify: `module.py` → `register_schedules(registry)` adds `ScheduledJob(name="workflows.sweep", handler=…, interval_seconds=30, scope="platform", ttl=25, timeout=20)`; startup calls `discover_definitions()`.
- Tests: `tests/engine/test_sweep.py`, `tests/test_tasks.py`.

**Interfaces — Produces:** `async def sweep(session_factory, *, now=None, stuck_after=timedelta(minutes=15), lost_after=timedelta(seconds=60), max_attempts=5) -> SweepSummary(woken: int, relaunched: int, stuck_failed: int)`. It enumerates tenants having active runs (one `all_tenants()` distinct query), then per tenant under `tenant_context` selects due rows and calls `schedule_advance` (commit per tenant). In eager/test mode the dispatch runs inline.

- [ ] Step 1: tests: wakes due sleeping/waiting; relaunches pending older than 60 s; running with stale heartbeat re-advanced, `attempts>=5` → failed `stuck`; `test_sweep_skips_terminal_definition_missing`; `captured_tasks` asserts `workflows.advance` enqueued on queue `workflows` with tenant header; the tasks' module import is light (no app build); `run_schedule(app, "workflows.sweep")` succeeds.
- [ ] Step 2: implement; Step 3: pass; Commit `feat(workflows): celery advance and sweep`.

### Task 8: Testing helpers

**Files:** `sm_workflows/testing/{__init__,runner,fake}.py`, `sm_workflows/testing/pytest_plugin.py` (registered via `[project.entry-points.pytest11] sm_workflows = "sm_workflows.testing.pytest_plugin"`) exposing `fake_workflows`. Tests: `tests/testing/test_runner.py`.

**Interfaces — Produces:**
- `WorkflowTestRunner(session_factory, clock)`: `await start(name, input, **kw) -> str`, `await run_until_idle(max_rounds=50) -> RunStatus` (advance + sweep inline, no Celery: patch `schedule_advance` to a local queue), `await advance(**timedelta_kwargs) -> RunStatus` (clock.advance then sweep + run_until_idle), `await resume(token, payload) -> ResumeResult`, `await status(run_id)`, `await steps(run_id)`.
- `FakeWorkflows`: `started: list[StartedCall(name, input, key)]`, `assert_started(name, *, input=None, count=None)`, `assert_not_started(name=None)`; fixture patches `sm_workflows.api.start.start_workflow` dispatch to record without inserting.

- [ ] Step 1: test a 3-day sleep + wait flow finishes with zero real sleeps; fake records starts. Step 2: implement. Step 3: Commit `feat(workflows): test runner and fakes`.

### Task 9: Admin API + views (backend)

**Files:** `sm_workflows/web/endpoints/{__init__,views,runs_api,actions_api}.py`, `sm_workflows/web/serializers.py`; modify `module.py::register_routes`. Tests: `tests/web/test_views.py`, `test_actions.py`.

**Interfaces — Produces:**
- Views: `GET /admin/workflows` → Inertia `Workflows/Runs` props `{runs: RunRow[], counts: Record<status,int> & {stuck:int}, filters:{status?,name?}, definitions: string[], page, pages, can:{manage, startDemo}}`; `GET /admin/workflows/{id}` → `Workflows/Run` props `{run: RunDetail, steps: StepRow[], waits: WaitRow[], can:{manage, resume:{[name]:bool}}}`. `PERM_VIEW` required; 404 for other tenant.
- JSON actions (CSRF, `PERM_MANAGE`): `POST /api/workflows/runs/{id}/cancel|retry`, `POST /api/workflows/runs/{id}/replay` body `{seq:int}`; (`PERM_RESUME` + actor check) `POST /api/workflows/runs/{id}/waits/{name}/resume` body `{approved: bool, note: str}` → `{result: "delivered"|"pending"|"not_found"}`; `POST /api/workflows/demo/start` only if `demo.approval` is registered.
- WaitRow never includes `token_hash` or nonce. Page size 25.

- [ ] Step 1: tests: viewer sees list/detail; viewer gets 403 on cancel; admin cancel/retry/replay change status; resume by bound role works, wrong role → not_found; CSRF missing → 403; serialized waits omit hash/nonce. Step 2: implement. Commit `feat(workflows): admin api and views`.

### Task 10: Admin UI pages

**Files:** `sm_workflows/pages/{Runs,Run}.tsx`, `sm_workflows/ui/components/{RunStatusBadge,StatusCounts,RunsTable,StepTimeline,WaitsPanel,RunActions,ApproveForm}.tsx`, `ui/utils/{api,types}.ts`, locales en/de keys `workflows.*`, tests `sm_workflows/ui/*.test.tsx`. Follow `modules/search/sm_search/pages/AdminIndex.tsx` and events pages for layout/components (framework UI kit).

- [ ] Step 1: vitest: Runs renders counts + rows + filter change navigates; Run renders timeline, hides actions without `can.manage`, replay asks confirmation, approve form posts and reloads. Step 2: implement; `make typecheck`, `make test-js` (module subset), biome. Commit `feat(workflows): admin ui`.

### Task 11: Host demo workflow + e2e

**Files:** `host/demo_workflows.py` (`@workflow("demo.approval", version=1)`: step `prepare` returns `{"prepared": true}`, `sleep("pause", 1 minute)`, `token("approval", role="admin")`, `wait_for("approval", model=DemoDecision, timeout=3 days)`, return decision) registered at host app import (and in `host/worker.py`); `tests/e2e/workflows.spec.ts`; host test `host/tests/test_workflows_demo.py`.

- [ ] Step 1: host test: start demo via API, runner advances past sleep with clock, waits, resume → completed. e2e: admin opens `/admin/workflows`, clicks start demo, opens run, (e2e host runs eager + uses a short demo sleep override via setting `SM_WORKFLOWS_DEMO_SLEEP_SECONDS` default 60, e2e sets 0), approves, sees `completed` and 4 timeline rows. Step 2: implement. Commit `feat(workflows): host demo and e2e`.

### Task 12: Docs, Postgres verification, changelog

**Files:** `modules/workflows/docs/{index,authoring,operations,testing}.md` (incl. SQLite low-throughput note with `busy_timeout=5000`, Postgres recommendation, at-least-once step semantics, versioning guidance), `README.md`, root `README.md` + `AGENTS.md` module list (nine → ten, add **workflows**), `.agents/rules/per-module-invariants.md` (workflows invariants: library fns never commit, fence on writes, JSON only, tokens hashed), `CHANGELOG.md` unreleased entry.

- [ ] Step 1: run workflows tests on Postgres: `scripts/pytest_modules_pg.sh workflows` (or the documented invocation) against the dev-services Postgres; fix parity issues.
- [ ] Step 2: `make lint` clean. Commit `docs(workflows): module docs and changelog`.

## Parallelism

Sequential: 1 → 2 → 3 → 4 → 5 → 6 → 7. Then 8 and 9 in parallel (disjoint files), then 10, 11, 12. Hard tasks: 1 (unknown fallout), 5, 6.

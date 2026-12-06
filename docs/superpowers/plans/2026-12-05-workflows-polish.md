# Workflows console polish — implementation plan

**Spec:** `docs/superpowers/specs/2026-12-05-workflows-polish-design.md`
Module root: `modules/workflows/sm_workflows/` (below: `M/`). Tests: `modules/workflows/tests/`.

## Global constraints

- Python 3.12 floor; 300-line file cap (`scripts/check_file_size.py`); ruff + basedpyright clean.
- Every new UI string goes in **both** `M/locales/en.json` and `de.json` (proper German).
- Strings through `t(keys.workflows.…)`; no `defaultValue` at call sites.
- No raw token is ever stored or logged.

## Task 1 — Server: names, lenient page, ellipsis (Python only)

Files: `M/web/serializers.py`, `M/web/queries.py`, `M/web/inbox.py`, `M/web/approve.py`,
`M/web/definitions.py`, `M/web/endpoints/views.py`, new `M/web/names.py`; tests in
`modules/workflows/tests/web/`.

- `M/web/names.py`: `async def user_labels(request: Request | None, db, ids: Iterable[str | None]) -> dict[str, str]`
  — `resolve_user_labels(get_user_directory(request.app), db, ids)`; returns `{}` for no request,
  the null directory, or any exception (log the class name only, inside `db.begin_nested()`).
- Props builders take an optional `names: Mapping[str, str]` (or call the helper) and add
  `initiator_name` (`run_row`, `run_detail`, approve `run`, inbox item, which also gets
  `initiator_user_id`) and `user_name` (`wait_row`). Missing → `None`.
- Views pass `request: Request`. `page: str | None = None`; `queries.page_number(raw) -> int`
  (int ≥ 1, else 1).
- `definitions._message`: append `…` when cut (keep total ≤ 200 + 1).
- Tests: names resolved with a fake directory (`set_user_directory`), id fallback, a raising
  directory leaves names `None` and the page 200; `?page=0|-1|abc` → 200, page 1 on both routes;
  ellipsis on a 300-char message.

## Task 2 — Client: shared utils + run page (TS)

Files: `M/ui/utils/i18n.ts` (useT returns `locale`), `M/ui/utils/labels.ts`
(`formatTime(value, locale)`, `intlLocale`), new `M/ui/hooks/useFormatTime.ts`, every `formatTime`
call site, `M/ui/utils/types.ts` (new fields), `M/pages/Run.tsx`, `M/ui/components/RunActions.tsx`,
`StepTimeline.tsx`, `WaitsPanel.tsx`, `ApproveForm.tsx`, `M/ui/hooks/useRunAction.ts`,
`useRunRefresh.ts`, `RunsTable.tsx`, `M/package.json` (sonner peer dep), locales; tests in `M/ui/*.test.tsx`.

- Names: initiator `initiator_name ?? initiator_user_id ?? System`; bound user `user_name ?? user_id`.
- Closed: when the run is not active (`ACTIVE_STATUSES`), a `waiting` step shows
  `step_status.closed` and an unconsumed, unexpired wait shows `waits.closed`.
- Cancel confirm via `ConfirmActionDialog` (`actions.cancel_title/description/confirm`).
- `useRunAction.perform(call, onSuccess?, successToast?)`: on ok, `toast.success(successToast)` when
  given; cancel/retry/replay pass `actions.cancelled_toast/retried_toast/replayed_toast`.
- Notes: `noteError(status)` → 422 ⇒ `waits.note_too_long`; `NoteField` component (textarea +
  `n / 2000` counter) reused by ApproveForm, InboxRow, Approve page.
- Delivered note: `useRunAction` exposes `clearNotice()`; Run clears an info notice when
  `run.status` changes.
- Steps Output cell: inner `div.max-w-xs.truncate` with `title`.
- Refresh: waiting run with no delivered answer ⇒ moving, delay `WAIT_REFRESH_MS = 15000`.

## Task 3 — Client: approve, inbox, runs, definitions (TS)

Files: `M/pages/Approve.tsx`, `M/pages/Inbox.tsx`, `M/ui/components/InboxRow.tsx`,
`M/pages/Runs.tsx`, new `M/ui/components/DemoStartedDialog.tsx`, locales, tests.

- Approve: initiator name; 422 ⇒ note-too-long notice; NotReady reload
  `router.reload({ onSuccess: () => setNotReady(false) })`.
- Inbox: "Started by" under the workflow cell; 422 ⇒ note too long; NoteField.
- Runs: after start, open `DemoStartedDialog` (link, Copy, Open approval page, View run).
- Definitions: nothing client-side (server adds the ellipsis).

## Review focus

- German catalogue completeness (`scripts/check_locales.py`).
- A user directory that raises must never fail a page.
- The 15 s poll must stop for a finished/cancelled run and a hidden tab.
- `?page=` lenient but filters still validated (status/name length caps unchanged).
- Dialog copy button without clipboard permission (fallback: select the text).

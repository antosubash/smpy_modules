# Workflows console polish — design

Closes #553, #564 (partly) and today's QA P3s on the workflows admin console.

## Scope

In:

1. **Names, not ids.** "Started by" and a wait's bound user show the user's label (full name, else
   email) on the runs list, run page, approval page and inbox. Unknown ids keep the raw id; no
   initiator stays "System".
2. **Dates in the console's language.** Every timestamp formats with `i18n.language` (via an
   `intlLocale` guard), not the browser's locale.
3. **Lenient `?page=`.** `0`, `-1`, `abc` on `/admin/workflows/` and `/admin/workflows/inbox`
   fall back to page 1 instead of a 422.
4. **A cancelled (or otherwise finished) run's open wait** shows as closed: the step badge says
   "Closed", the waits panel says "Closed", not "Waiting"/"Open".
5. **Note too long.** A 422 from any answer form (run page, inbox, approval page) says "The note is
   too long (2000 characters at most)". The note boxes show a `n / 2000` counter.
6. **Cancel run asks first**, with the same `ConfirmActionDialog` as Replay.
7. **Not-ready Reload** keeps the not-ready screen until the fresh props arrive
   (`router.reload({ onSuccess })`).
8. **Demo approval link stays reachable.** After "Start demo run" a dialog shows the approval
   link with Copy, Open approval page and View run; it stays until dismissed.
9. **Definitions:** a failure message the server cuts at 200 characters ends with `…`.
10. **Delivered note clears** once the run's status changes after the answer.
11. **Success toasts** (sonner, like billing) for cancel, retry and replay.
12. **Steps table:** the Output cell is clamped to its column (truncated, full text in `title`), so
    it never runs under Actions.
13. **Slow poll while waiting:** a run parked on a wait reloads every 15 s (2 s still while a
    delivered answer awaits its step), so an answer given elsewhere shows up.

Out (stay open on #564): Back after answering restoring the old form; repeated `t` parameter;
the expiry wording difference between page and token.

## Approach

- Server resolves names with the framework's `resolve_user_labels(get_user_directory(app), db, ids)`
  in one batch per page; a directory failure is logged and leaves names `None` (names are
  decoration). New prop fields: `initiator_name` on run rows/detail, approve `run` and inbox items
  (plus `initiator_user_id` on inbox items); `user_name` on wait rows.
- Lenient page: the `page` query parameter becomes `str | None`, parsed by one helper
  (`queries.page_number`) that returns ≥1 or 1.
- Client: `formatTime(value, locale)` takes the locale; the module's `useT()` also returns `locale`
  (as events' does). A `useFormatTime()` hook wraps both.
- Rejected: storing the raw demo token to show it on the run page (only its hash is stored, by
  design); sessionStorage hand-off (a bearer token in storage for a convenience).

## Decisions made

- Label = `DirectoryUser.label` (full name, else email), the framework's one naming rule.
- Dialog (not a sticky toast) for the demo link: copyable, no timeout, works without a Toaster.
- Wait poll interval 15 s (`WAIT_REFRESH_MS`); hidden tabs still skip.
- 422 on an answer form always means the note (the only free field); other 4xx keep their wording.
- Server-side ellipsis for the definitions message (the cut happens there).

## Testing

pytest: names resolved / fallback / directory failure, lenient page on both routes, ellipsis.
vitest: locale formatting, closed wait for a cancelled run, cancel confirm, 422 note message and
counter, not-ready reload, demo dialog, delivered-note clearing, wait polling delay, toasts.
e2e: existing workflows specs stay green. Browser QA in EN and DE.

## Risks

- The host's user directory may be the null directory in some test setups: names fall back to ids.
- Adding `sonner` as a peer dependency (billing already does).

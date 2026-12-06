# Menu structure migration implementation plan

> **For agentic workers:** Execute inline with the executing-plans skill. The user's complete brief is the approved design and authorizes implementation.

**Goal:** Adopt framework 0.0.53 menus, move administrative screens together with their navigation, and preserve access gates and old AI view links.

**Architecture:** Each module owns named menu identities and canonical groups. Static children and request providers use the framework's one-level nesting. AI uses an AdminSurface and retains its old view prefix solely for permanent redirects.

**Tech stack:** Python/FastAPI, Inertia/React, installed SimpleModule 0.0.53.

**Spec:** User brief; upstream read-only `simple_module_python/docs/superpowers/specs/2026-12-05-menu-structure-design.md`, section 10. The brief's personal menu entries take precedence.

## Constraints and review focus

- Work only in this worktree; preserve every existing permission/role gate.
- Named menu/group constants, core floors >=0.0.53,<0.1, matching locale keys, 300-line cap.
- Personal Inbox, approval links and My registrations retain their URLs and AuthenticatedLayout.
- AI redirects preserve nested path, query and non-GET methods; JSON APIs keep their URLs and guards.
- Providers must produce valid unique keys/parents; hidden parents must retain accessible children.
- No servers, e2e or full suite. Check machine headroom before test batches; at most eight pytest workers.

## Task 1: Registry structure

- [x] Add host target-layout and SM037 tests, including provider children and permission filtering; observe failures.
- [x] Update all twelve modules' menu constants/registrations, record-type providers and locale keys. Remove obsolete group explanations; keep records search source translation under a semantic key.
- [x] Update menu assertions and core floors, run `uv lock`, verify focused host/menu tests.
- [ ] Commit as `feat(menus): adopt canonical groups and nested module menus` with the requested session trailer. Blocked: common Git index is outside writable sandbox roots; changes remain in the tree.

## Task 2: Administrative screens and AI compatibility

- [x] Add AI redirect tests for root/nested paths, queries and POST; observe failures.
- [x] Move AI to AdminSurface `/admin/ai`, use a legacy view router with 308 redirects. Change AI, Search and administrative Workflows page layouts; move My registrations to AuthenticatedLayout.
- [x] Update links, tests, e2e source URLs and affected module documentation; add the root changelog entry.
- [ ] Commit as `refactor(ai): move administrative screens and preserve legacy view links` with the requested trailer. Blocked by the same read-only Git index.

## Task 3: Verification

- [x] Run `make lint`, each touched module's pytest directory separately and `host/tests`, and `make test-js`; record every outcome. Exact results, sandbox adaptations and unresolved failures are in `.superpowers/menu-structure/verification.md`.
- [x] Review the final diff for gates, provider keys, route matching, obsolete locale/group references and unrelated edits; fix concrete regressions. Independent review: zero remaining findings.
- [ ] Commit any required follow-up. Blocked by read-only Git index; return changed files and exact results instead. Do not push or open a PR.

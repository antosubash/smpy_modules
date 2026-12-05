/** Admin console writes under `/api/workflows`. `apiFetch` adds the session CSRF token. */

import { type ApiResult, apiFetch } from '@simple-module-py/ui/lib/api';

import type { RunsFilters } from './types';

const API_BASE = '/api/workflows';
export const ADMIN_BASE = '/admin/workflows';
/** The list route is mounted at the prefix's root, so it carries the slash. */
export const RUNS_URL = `${ADMIN_BASE}/`;

export const INBOX_URL = `${ADMIN_BASE}/inbox`;
export const DEFINITIONS_URL = `${ADMIN_BASE}/definitions`;

/** The runs list filtered to one workflow name. */
export const runsByNameUrl = (name: string): string =>
  `${RUNS_URL}?name=${encodeURIComponent(name)}`;

export const runUrl = (id: string): string => `${ADMIN_BASE}/${encodeURIComponent(id)}`;

export interface ControlResponse {
  ok: boolean;
  status: string | null;
}

export interface StartedDemo {
  run_id: string;
  created: boolean;
  /** The approval page for the run's wait (``contracts.approval_path``). */
  approval_path: string;
}

export type ResumeOutcome = 'delivered' | 'pending' | 'not_found' | 'not_ready';

const runPath = (id: string) => `${API_BASE}/runs/${encodeURIComponent(id)}`;

export function cancelRun(id: string): Promise<ApiResult<ControlResponse>> {
  return apiFetch<ControlResponse>(`${runPath(id)}/cancel`, { method: 'POST' });
}

export function retryRun(id: string): Promise<ApiResult<ControlResponse>> {
  return apiFetch<ControlResponse>(`${runPath(id)}/retry`, { method: 'POST' });
}

export function replayRun(id: string, seq: number): Promise<ApiResult<ControlResponse>> {
  return apiFetch<ControlResponse>(`${runPath(id)}/replay`, { method: 'POST', json: { seq } });
}

export function resumeWait(
  id: string,
  name: string,
  approved: boolean,
  note: string,
): Promise<ApiResult<{ result: ResumeOutcome }>> {
  return apiFetch<{ result: ResumeOutcome }>(
    `${runPath(id)}/waits/${encodeURIComponent(name)}/resume`,
    { method: 'POST', json: note ? { approved, note } : { approved } },
  );
}

/** Answer a wait through its emailed token (the approval page); the token goes in the body. */
export function approve(
  token: string,
  approved: boolean,
  note: string,
): Promise<ApiResult<{ result: ResumeOutcome }>> {
  return apiFetch<{ result: ResumeOutcome }>(`${API_BASE}/approve`, {
    method: 'POST',
    json: note ? { token, approved, note } : { token, approved },
  });
}

/** Answer a wait from the inbox; the server decides by the wait's actor binding. */
export function inboxResume(
  runId: string,
  wait: string,
  approved: boolean,
  note: string,
): Promise<ApiResult<{ result: ResumeOutcome }>> {
  return apiFetch<{ result: ResumeOutcome }>(
    `${API_BASE}/inbox/${encodeURIComponent(runId)}/${encodeURIComponent(wait)}/resume`,
    { method: 'POST', json: note ? { approved, note } : { approved } },
  );
}

export function startDemo(): Promise<ApiResult<StartedDemo>> {
  return apiFetch<StartedDemo>(`${API_BASE}/demo/start`, {
    method: 'POST',
  });
}

/** The list's query string: empty filters and page 1 stay out of the URL. */
export function runsQuery(filters: RunsFilters, page = 1): Record<string, string> {
  const query: Record<string, string> = {};
  if (filters.status) query.status = filters.status;
  if (filters.name) query.name = filters.name;
  if (page > 1) query.page = String(page);
  return query;
}

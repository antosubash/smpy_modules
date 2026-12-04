/** REST API client for `/api/search/*` endpoints. */

import { currentCsrfToken } from '@simple-module-py/ui/lib/csrf-token';

import type {
  AdminSearchParams,
  IndexStatus,
  PauseResponse,
  PublicSearchParams,
  ReindexResponse,
  SearchResponse,
  SearchSuggestResponse,
} from './types';

export const CSRF_HEADER = 'X-CSRF-Token';
const API_BASE = '/api/search';

export class SearchApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'SearchApiError';
    this.status = status;
  }
}

function buildCsrfHeaders(overrideToken?: string): Record<string, string> {
  const token = overrideToken ?? currentCsrfToken();
  return token ? { [CSRF_HEADER]: token } : {};
}

async function checkedJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = response.statusText || `HTTP ${response.status}`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data.detail === 'string' && data.detail) {
        detail = data.detail;
      }
    } catch {
      // Non-JSON error body; keep statusText fallback.
    }
    throw new SearchApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

function appendSources(query: URLSearchParams, sources?: string[]): void {
  if (!sources) return;
  for (const source of sources) {
    const trimmed = source.trim();
    if (trimmed) query.append('source', trimmed);
  }
}

export async function searchAdmin(
  params: AdminSearchParams,
  signal?: AbortSignal,
): Promise<SearchResponse> {
  const query = new URLSearchParams();
  if (params.q) query.set('q', params.q);
  appendSources(query, params.source);
  if (params.locale) query.set('locale', params.locale);
  if (params.status) query.set('status', params.status);
  if (params.sort) query.set('sort', params.sort);
  if (params.limit !== undefined) query.set('limit', String(params.limit));
  if (params.offset !== undefined && params.offset > 0) {
    query.set('offset', String(params.offset));
  }
  const qs = query.toString();
  const url = qs ? `${API_BASE}/admin?${qs}` : `${API_BASE}/admin`;
  return checkedJson<SearchResponse>(await fetch(url, { credentials: 'same-origin', signal }));
}

export async function searchPublic(
  params: PublicSearchParams,
  signal?: AbortSignal,
): Promise<SearchResponse> {
  const query = new URLSearchParams();
  if (params.q) query.set('q', params.q);
  appendSources(query, params.source);
  if (params.locale) query.set('locale', params.locale);
  if (params.limit !== undefined) query.set('limit', String(params.limit));
  if (params.offset !== undefined && params.offset > 0) {
    query.set('offset', String(params.offset));
  }
  const qs = query.toString();
  const url = qs ? `${API_BASE}/public?${qs}` : `${API_BASE}/public`;
  return checkedJson<SearchResponse>(await fetch(url, { credentials: 'same-origin', signal }));
}

export async function suggestPublic(
  q: string,
  locale = '',
  signal?: AbortSignal,
  limit?: number,
): Promise<SearchSuggestResponse> {
  const query = new URLSearchParams({ q });
  if (locale) query.set('locale', locale);
  if (limit !== undefined) query.set('limit', String(limit));
  const url = `${API_BASE}/public/suggest?${query.toString()}`;
  return checkedJson<SearchSuggestResponse>(
    await fetch(url, { credentials: 'same-origin', signal }),
  );
}

export async function getIndexStatus(signal?: AbortSignal): Promise<IndexStatus> {
  return checkedJson<IndexStatus>(
    await fetch(`${API_BASE}/status`, { credentials: 'same-origin', signal }),
  );
}

export async function triggerReindex(
  csrfToken?: string,
  sourceId?: string,
): Promise<ReindexResponse> {
  const body = sourceId ? { source_id: sourceId } : {};
  return checkedJson<ReindexResponse>(
    await fetch(`${API_BASE}/reindex`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...buildCsrfHeaders(csrfToken),
      },
      body: JSON.stringify(body),
    }),
  );
}

export async function setIndexingPaused(
  csrfToken: string | undefined,
  paused: boolean,
): Promise<PauseResponse> {
  return checkedJson<PauseResponse>(
    await fetch(`${API_BASE}/pause`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...buildCsrfHeaders(csrfToken),
      },
      body: JSON.stringify({ paused }),
    }),
  );
}

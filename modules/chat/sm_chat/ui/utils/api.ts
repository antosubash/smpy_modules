/** REST API client for `/api/chat/context` and `/api/ai/threads`. */

import { type ParsedAiError, parseAiError } from '@simple-module-py/ai';
import { currentCsrfToken } from '@simple-module-py/ui/lib/csrf-token';

import type {
  ChatContextData,
  ThreadCancelResponse,
  ThreadDetail,
  ThreadListResponse,
  ThreadSummary,
} from './types';

export const CSRF_HEADER = 'X-CSRF-Token';

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export class ChatApiError extends Error {
  readonly status: number;
  readonly parsed: ParsedAiError;

  constructor(status: number, parsed: ParsedAiError) {
    super(parsed.message);
    this.name = 'ChatApiError';
    this.status = status;
    this.parsed = parsed;
  }
}

export function buildCsrfHeaders(method: string, overrideToken?: string): Record<string, string> {
  if (!UNSAFE_METHODS.has(method.toUpperCase())) return {};
  const token = overrideToken ?? currentCsrfToken();
  return token ? { [CSRF_HEADER]: token } : {};
}

export async function parseResponseError(response: Response): Promise<ChatApiError> {
  const text = await response.text();
  let body: unknown = text;
  try {
    body = text ? (JSON.parse(text) as unknown) : {};
  } catch {
    body = { detail: response.statusText || `HTTP ${response.status}` };
  }
  const parsed = parseAiError({ status: response.status, body });
  return new ChatApiError(response.status, parsed);
}

async function checkedJson<T>(response: Response): Promise<T> {
  if (!response.ok) throw await parseResponseError(response);
  return (await response.json()) as T;
}

export async function fetchChatContext(): Promise<ChatContextData> {
  return checkedJson<ChatContextData>(
    await fetch('/api/chat/context', { credentials: 'same-origin' }),
  );
}

export async function listThreads(agentId: string): Promise<ThreadSummary[]> {
  const params = new URLSearchParams({ agent_id: agentId });
  const data = await checkedJson<ThreadListResponse>(
    await fetch(`/api/ai/threads?${params}`, { credentials: 'same-origin' }),
  );
  return data.threads;
}

export async function createThread(
  agentId: string,
  title = '',
  csrfToken?: string,
): Promise<ThreadSummary> {
  return checkedJson<ThreadSummary>(
    await fetch('/api/ai/threads', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...buildCsrfHeaders('POST', csrfToken),
      },
      body: JSON.stringify({ agent_id: agentId, title }),
    }),
  );
}

export async function getThread(threadId: string): Promise<ThreadDetail> {
  return checkedJson<ThreadDetail>(
    await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}`, {
      credentials: 'same-origin',
    }),
  );
}

export async function deleteThread(threadId: string, csrfToken?: string): Promise<void> {
  const response = await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
    credentials: 'same-origin',
    headers: buildCsrfHeaders('DELETE', csrfToken),
  });
  if (!response.ok && response.status !== 204) {
    throw await parseResponseError(response);
  }
}

export async function renameThread(
  threadId: string,
  title: string,
  csrfToken?: string,
): Promise<ThreadSummary> {
  return checkedJson<ThreadSummary>(
    await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}`, {
      method: 'PATCH',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...buildCsrfHeaders('PATCH', csrfToken),
      },
      body: JSON.stringify({ title }),
    }),
  );
}

export async function cancelThread(
  threadId: string,
  csrfToken?: string,
): Promise<ThreadCancelResponse> {
  return checkedJson<ThreadCancelResponse>(
    await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}/cancel`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: buildCsrfHeaders('POST', csrfToken),
    }),
  );
}

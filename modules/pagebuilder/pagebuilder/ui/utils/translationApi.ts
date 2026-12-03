/**
 * Client for the pagebuilder AI draft translation job endpoints (#393).
 *
 * Kept separate from `request.ts` so HTTP 402/503 responses preserve their
 * raw JSON envelope (`detail`, `meter`, `used`, `limit`, `resets_at`) for
 * `<AiQuotaError>` without importing `@simple-module-py/ai`.
 */

import { csrfHeaders } from './csrf';
import { BASE } from './request';

export type TranslationJobStatus = 'pending' | 'running' | 'completed' | 'failed';

export interface TranslationJobRead {
  id: number;
  page_id: number;
  source_page_id: number | null;
  source_locale: string | null;
  target_locale: string;
  status: TranslationJobStatus;
  total_chunks: number;
  completed_chunks: number;
  error_code: string | null;
  error_detail: string | null;
  model_name: string | null;
}

export interface StartTranslateDraftPayload {
  source_page_id?: number | null;
  expected_updated_at?: string | null;
}

/** Failed translation HTTP call retaining status and parsed JSON body for `parseAiError`. */
export class TranslationApiError extends Error {
  readonly status: number;
  readonly body: unknown;
  readonly code?: string;

  constructor(message: string, status: number, body: unknown, code?: string) {
    super(message);
    this.name = 'TranslationApiError';
    this.status = status;
    this.body = body;
    this.code = code;
  }
}

async function decodeError(response: Response): Promise<TranslationApiError> {
  const text = await response.text().catch(() => '');
  let body: unknown = undefined;
  let message = `Request failed (${response.status})`;
  let code: string | undefined;
  if (text) {
    try {
      body = JSON.parse(text);
      if (body && typeof body === 'object') {
        const rec = body as { detail?: unknown; code?: unknown };
        if (typeof rec.detail === 'string' && rec.detail.trim()) {
          message = rec.detail;
        }
        if (typeof rec.code === 'string') {
          code = rec.code;
        }
      }
    } catch {
      // Non-JSON response body; keep fallback message.
    }
  }
  return new TranslationApiError(message, response.status, body, code);
}

export async function startTranslateDraft(
  pageId: number,
  payload: StartTranslateDraftPayload = {},
  signal?: AbortSignal,
): Promise<TranslationJobRead> {
  const response = await fetch(`${BASE}/pages/${pageId}/translate-draft`, {
    method: 'POST',
    credentials: 'same-origin',
    signal,
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      ...csrfHeaders('POST'),
    },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw await decodeError(response);
  }
  return (await response.json()) as TranslationJobRead;
}

export async function getTranslationJob(
  pageId: number,
  jobId: number,
  signal?: AbortSignal,
): Promise<TranslationJobRead> {
  const response = await fetch(`${BASE}/pages/${pageId}/translation-jobs/${jobId}`, {
    method: 'GET',
    credentials: 'same-origin',
    signal,
    headers: {
      Accept: 'application/json',
    },
  });
  if (!response.ok) {
    throw await decodeError(response);
  }
  return (await response.json()) as TranslationJobRead;
}

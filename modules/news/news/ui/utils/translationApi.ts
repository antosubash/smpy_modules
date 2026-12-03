/**
 * Client for the news AI draft translation job endpoints (#393).
 *
 * Preserves the raw HTTP 402/503 JSON envelope (`detail`, `meter`, `used`,
 * `limit`, `resets_at`) for `<AiQuotaError>` without importing `@simple-module-py/ai`.
 */

import { csrfHeaders } from './csrf';
import { BASE } from './http';

export type ArticleTranslationJobStatus = 'pending' | 'running' | 'completed' | 'failed';

export interface ArticleTranslationJobRead {
  id: number;
  article_id: number;
  source_article_id: number | null;
  source_locale: string | null;
  target_locale: string;
  status: ArticleTranslationJobStatus;
  total_chunks: number;
  completed_chunks: number;
  error_code: string | null;
  error_detail: string | null;
  model_name: string | null;
}

export interface StartTranslateArticleDraftPayload {
  source_article_id?: number | null;
  expected_updated_at?: string | null;
}

/** Failed translation HTTP call retaining status and parsed JSON body for `parseAiError`. */
export class NewsTranslationApiError extends Error {
  readonly status: number;
  readonly body: unknown;
  readonly code?: string;

  constructor(message: string, status: number, body: unknown, code?: string) {
    super(message);
    this.name = 'NewsTranslationApiError';
    this.status = status;
    this.body = body;
    this.code = code;
  }
}

async function decodeError(response: Response): Promise<NewsTranslationApiError> {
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
  return new NewsTranslationApiError(message, response.status, body, code);
}

export async function startTranslateArticleDraft(
  articleId: number,
  payload: StartTranslateArticleDraftPayload = {},
  signal?: AbortSignal,
): Promise<ArticleTranslationJobRead> {
  const response = await fetch(`${BASE}/articles/${articleId}/translate-draft`, {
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
  return (await response.json()) as ArticleTranslationJobRead;
}

export async function getArticleTranslationJob(
  articleId: number,
  jobId: number,
  signal?: AbortSignal,
): Promise<ArticleTranslationJobRead> {
  const response = await fetch(`${BASE}/articles/${articleId}/translation-jobs/${jobId}`, {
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
  return (await response.json()) as ArticleTranslationJobRead;
}

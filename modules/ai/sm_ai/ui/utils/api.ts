/** Client for the AI settings API. */

import { csrfHeaders, isCsrfRefusal } from './csrf';
import { keys, translate } from './i18n';
import { isQuotaExceeded, quotaMessage } from './quotaError';

export type AiSlot = 'chat' | 'fast' | 'vision' | 'embedding';

export type GuardrailValues = {
  agent_max_requests: number;
  agent_max_tokens: number;
  agent_request_timeout_seconds: number;
  thread_retention_days: number;
  usage_retention_days: number;
  max_attachment_bytes: number;
  max_attachments_per_turn: number;
};

export type AiSettingsOut = {
  chat_providers: string[];
  embedding_providers: string[];
  chat_provider: string;
  chat_model: string;
  chat_base_url: string;
  has_chat_api_key: boolean;
  fast_provider: string;
  fast_model: string;
  fast_base_url: string;
  has_fast_api_key: boolean;
  vision_provider: string;
  vision_model: string;
  vision_base_url: string;
  has_vision_api_key: boolean;
  embedding_provider: string;
  embedding_model: string;
  embedding_base_url: string;
  has_embedding_api_key: boolean;
  embedding_dim: number;
  agent_max_requests: number;
  agent_max_tokens: number;
  agent_request_timeout_seconds: number;
  thread_retention_days: number;
  usage_retention_days: number;
  max_attachment_bytes: number;
  max_attachments_per_turn: number;
  allow_private_base_url: boolean;
};

/** `code` names the failure class (`probeMessage` translates it); `error` is
 * the API's fixed English text for it, never the provider's own. */
export type TestResult = {
  ok: boolean;
  model: string;
  latency_ms: number;
  error: string;
  code?: string;
  status?: number;
};

export type ModelsResult = {
  ok: boolean;
  models: string[];
  /** More were served than the API returns; the list is the first of them. */
  truncated?: boolean;
  error: string;
  code?: string;
  status?: number;
};

export type SlotValues = {
  provider: string;
  model: string;
  base_url: string;
  api_key: string; // "" = keep stored key
  clear_key: boolean;
  dim?: number;
};

/** Has no default endpoint, so its slot is unusable without a base URL. */
const OPENAI_COMPATIBLE = 'openai_compatible';

export const needsBaseUrl = (slot: SlotValues): boolean => slot.provider === OPENAI_COMPATIBLE;

/** The check the API makes on save (a 422 otherwise), made before sending. */
export const missingBaseUrl = (slot: SlotValues): boolean =>
  needsBaseUrl(slot) && slot.base_url.trim() === '';

const BASE = '/api/ai';

/** Turn a failed response into something worth showing a person — our own
 * JSON `detail` when present, the status line otherwise (never raw HTML).
 * Billing's 402 `quota_exceeded` reads as the translated quota message.
 * FastAPI 422s carry a Pydantic error array; render it as "field: message"
 * lines instead of dumping the serialized structure into a toast. */
async function errorFrom(response: Response): Promise<Error> {
  const text = await response.text();
  try {
    const body = JSON.parse(text) as Record<string, unknown>;
    // Billing's 402 for a route metered with RequiresAiRequest.
    if (isQuotaExceeded(response.status, body)) return new Error(quotaMessage(body));
    const detail = body.detail;
    if (isCsrfRefusal(response.status, detail))
      return new Error(translate(keys.ai.api.csrf_failed));
    if (typeof detail === 'string') return new Error(detail);
    if (Array.isArray(detail)) {
      const lines = detail
        .map((item) => {
          const entry = item as { loc?: unknown[]; msg?: string };
          const field = Array.isArray(entry.loc) ? String(entry.loc[entry.loc.length - 1]) : '';
          return entry.msg ? (field ? `${field}: ${entry.msg}` : entry.msg) : '';
        })
        .filter(Boolean);
      if (lines.length) return new Error(lines.join('; '));
    }
    if (detail) return new Error(JSON.stringify(detail));
  } catch {
    // Not JSON — fall through to the status line rather than echo markup.
  }
  return new Error(
    translate(keys.ai.api.request_failed, {
      status: response.status,
      statusText: response.statusText,
    }).trim(),
  );
}

async function checkedJson<T>(response: Response): Promise<T> {
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}

export async function loadSettings(): Promise<AiSettingsOut> {
  return checkedJson(await fetch(`${BASE}/settings`, { credentials: 'same-origin' }));
}

export type ExtraSettings = {
  fast?: SlotValues;
  vision?: SlotValues;
  guardrails?: GuardrailValues;
};

function appendSlot(
  payload: Record<string, unknown>,
  prefix: 'chat' | 'fast' | 'vision' | 'embedding',
  slot: SlotValues,
) {
  payload[`${prefix}_provider`] = slot.provider;
  payload[`${prefix}_model`] = slot.model;
  payload[`${prefix}_base_url`] = slot.base_url;
  if (slot.api_key) payload[`${prefix}_api_key`] = slot.api_key;
  if (slot.clear_key) payload[`clear_${prefix}_api_key`] = true;
}

export async function saveSettings(
  chat: SlotValues,
  embedding: SlotValues,
  allowPrivateBaseUrl?: boolean,
  extra?: ExtraSettings,
): Promise<AiSettingsOut> {
  const payload: Record<string, unknown> = {
    // Left out (undefined is dropped from the JSON) when the viewer cannot change
    // it; otherwise sent every time: the API asks for settings.edit only on a change.
    allow_private_base_url: allowPrivateBaseUrl,
    embedding_dim: embedding.dim ?? 0,
  };
  appendSlot(payload, 'chat', chat);
  appendSlot(payload, 'embedding', embedding);
  if (extra?.fast) appendSlot(payload, 'fast', extra.fast);
  if (extra?.vision) appendSlot(payload, 'vision', extra.vision);
  if (extra?.guardrails) Object.assign(payload, extra.guardrails);
  return checkedJson(
    await fetch(`${BASE}/settings`, {
      method: 'PUT',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...csrfHeaders('PUT') },
      body: JSON.stringify(payload),
    }),
  );
}

/** A slot action against the *saved* settings. Failure is `ok: false`, not a throw. */
async function postSlot<T>(path: string, slot: AiSlot): Promise<T> {
  return checkedJson(
    await fetch(`${BASE}/${path}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...csrfHeaders('POST') },
      body: JSON.stringify({ slot }),
    }),
  );
}

export async function testSlot(slot: AiSlot): Promise<TestResult> {
  return postSlot('test', slot);
}

export type UsageTotals = {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  error_calls: number;
  avg_latency_ms: number;
};

export type UsageSourceBucket = UsageTotals & { source: string };
export type UsageModelBucket = UsageTotals & { model_name: string; tier: string };
export type UsageTenantBucket = UsageTotals & { tenant_id: string };
export type UsageDayBucket = UsageTotals & { day: string };

export type UsageSummaryOut = UsageTotals & {
  days: number;
  by_source: UsageSourceBucket[];
  by_model: UsageModelBucket[];
  by_tenant: UsageTenantBucket[];
  by_day: UsageDayBucket[];
};

/** The model ids the slot's *saved* endpoint serves. */
export async function listModels(slot: AiSlot): Promise<ModelsResult> {
  return postSlot('models', slot);
}

/** Aggregated AI usage summary over the trailing ``days`` window. */
export async function loadUsage(days = 30): Promise<UsageSummaryOut> {
  const params = new URLSearchParams({ days: String(days) });
  return checkedJson(await fetch(`${BASE}/usage?${params}`, { credentials: 'same-origin' }));
}

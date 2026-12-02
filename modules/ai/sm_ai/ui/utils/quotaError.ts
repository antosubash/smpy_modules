/**
 * The message for billing's 402 `quota_exceeded`, which a route guarded by
 * `RequiresAiRequest` answers once the organisation's `ai.requests` allowance
 * for the period is used: `{detail, meter, limit, used, requested, resets_at}`.
 *
 * Also normalises `AiCallError` / agent failure codes (`ai_not_configured`,
 * `invalid_output`, `ai_error`) into localized user-facing messages via
 * `parseAiError`.
 *
 * A copy of billing's `utils/quotaError.ts` over this module's own catalogue:
 * billing is optional for ai and is never imported, at runtime or here. This
 * module's API client (`api.ts`) decodes every failed call through it; a
 * consumer's UI that calls a metered route can do the same.
 */

import i18next from 'i18next';

import { keys, translate } from './i18n';

export const QUOTA_EXCEEDED = 'quota_exceeded';
const AI_REQUESTS = 'ai.requests';

export type AiErrorCode =
  | 'quota_exceeded'
  | 'ai_not_configured'
  | 'invalid_output'
  | 'ai_error'
  | 'unknown';

export type ParsedAiError = {
  code: AiErrorCode;
  message: string;
  isQuota: boolean;
  meter?: string;
  used?: number;
  limit?: number;
  resetsAt?: string | null;
};

const CODE_MESSAGES: Record<Exclude<AiErrorCode, 'quota_exceeded' | 'unknown'>, string> = {
  ai_not_configured: keys.ai.errors.not_configured,
  invalid_output: keys.ai.errors.invalid_output,
  ai_error: keys.ai.errors.ai_error,
};

/** Whether a failed response's status and JSON body are billing's quota refusal. */
export function isQuotaExceeded(status: number, body: unknown): boolean {
  return (
    status === 402 &&
    typeof body === 'object' &&
    body !== null &&
    (body as { detail?: unknown }).detail === QUOTA_EXCEEDED
  );
}

/** `locale` as a tag `Intl` accepts; a blank or malformed one is English. */
function intlLocale(locale: string | null | undefined): string {
  const tag = (locale ?? '').trim().replace(/_/g, '-');
  try {
    return (tag && Intl.getCanonicalLocales(tag)[0]) || 'en';
  } catch {
    return 'en';
  }
}

function resetDate(iso: unknown, locale: string | undefined): string {
  if (typeof iso !== 'string' || !iso) return '';
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return '';
  return new Intl.DateTimeFormat(intlLocale(locale), { dateStyle: 'medium' }).format(when);
}

export function quotaMessage(body: Record<string, unknown>, locale?: string): string {
  const meter = String(body.meter ?? '');
  const params = {
    meter: meter === AI_REQUESTS ? translate(keys.ai.meters.requests) : meter,
    used: body.used,
    limit: body.limit,
  };
  // The console's language, not the browser's.
  const date = resetDate(body.resets_at, locale ?? i18next.language);
  if (!date) return translate(keys.ai.quota.exceeded_no_reset, params);
  return translate(keys.ai.quota.exceeded, { ...params, date });
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null;
}

function parseCode(value: unknown): Exclude<AiErrorCode, 'unknown'> | null {
  if (
    value === 'quota_exceeded' ||
    value === 'ai_not_configured' ||
    value === 'invalid_output' ||
    value === 'ai_error'
  ) {
    return value;
  }
  return null;
}

function quotaResult(body: Record<string, unknown>, locale?: string): ParsedAiError {
  const hasCounts = body.limit !== undefined && body.used !== undefined;
  const meter = typeof body.meter === 'string' ? body.meter : undefined;
  const used = typeof body.used === 'number' ? body.used : undefined;
  const limit = typeof body.limit === 'number' ? body.limit : undefined;
  const resetsAt =
    typeof body.resets_at === 'string' || body.resets_at === null ? body.resets_at : undefined;
  return {
    code: 'quota_exceeded',
    message: hasCounts ? quotaMessage(body, locale) : translate(keys.ai.errors.quota_exceeded),
    isQuota: true,
    meter,
    used,
    limit,
    resetsAt,
  };
}

/**
 * Parse a failed AI response, JSON body, `Error`, or error code string into a
 * structured, localized `ParsedAiError`.
 */
export function parseAiError(input: unknown, locale?: string): ParsedAiError {
  if (typeof input === 'string') {
    const code = parseCode(input.trim());
    if (code === 'quota_exceeded') {
      return {
        code,
        message: translate(keys.ai.errors.quota_exceeded),
        isQuota: true,
      };
    }
    if (code) {
      return { code, message: translate(CODE_MESSAGES[code]), isQuota: false };
    }
    const text = input.trim();
    return {
      code: 'unknown',
      message: text || translate(keys.ai.errors.ai_error),
      isQuota: false,
    };
  }

  const rec = asRecord(input);
  if (rec) {
    const status = typeof rec.status === 'number' ? rec.status : undefined;
    const body = asRecord(rec.body) ?? rec;

    if (
      (status === 402 && body.detail === QUOTA_EXCEEDED) ||
      (status === undefined && (body.detail === QUOTA_EXCEEDED || body.code === QUOTA_EXCEEDED))
    ) {
      return quotaResult(body, locale);
    }

    const code = parseCode(body.code) ?? parseCode(body.detail) ?? parseCode(rec.code);
    if (code === 'quota_exceeded') return quotaResult(body, locale);
    if (code) {
      return { code, message: translate(CODE_MESSAGES[code]), isQuota: false };
    }

    if (input instanceof Error) {
      const msgCode = parseCode(input.message.trim());
      if (msgCode === 'quota_exceeded') {
        return {
          code: msgCode,
          message: translate(keys.ai.errors.quota_exceeded),
          isQuota: true,
        };
      }
      if (msgCode) {
        return { code: msgCode, message: translate(CODE_MESSAGES[msgCode]), isQuota: false };
      }
      return {
        code: 'unknown',
        message: input.message.trim() || translate(keys.ai.errors.ai_error),
        isQuota: false,
      };
    }

    if (typeof body.detail === 'string' && body.detail.trim()) {
      return { code: 'unknown', message: body.detail.trim(), isQuota: false };
    }
  }

  return {
    code: 'unknown',
    message: translate(keys.ai.errors.ai_error),
    isQuota: false,
  };
}

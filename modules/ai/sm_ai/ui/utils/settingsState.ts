/** Pure state helpers for the AI Settings page. */

import type { AiSettingsOut, AiSlot, GuardrailValues, SlotValues, TestResult } from './api';

export const SLOT_ORDER: readonly AiSlot[] = ['chat', 'fast', 'vision', 'embedding'];

export const emptySlot = (): SlotValues => ({
  provider: '',
  model: '',
  base_url: '',
  api_key: '',
  clear_key: false,
});

export const emptySlots = (): Record<AiSlot, SlotValues> => ({
  chat: emptySlot(),
  fast: emptySlot(),
  vision: emptySlot(),
  embedding: emptySlot(),
});

export const emptyTests = (): Record<AiSlot, TestResult | null> => ({
  chat: null,
  fast: null,
  vision: null,
  embedding: null,
});

export const defaultGuardrails = (): GuardrailValues => ({
  agent_max_requests: 12,
  agent_max_tokens: 32000,
  agent_request_timeout_seconds: 120,
  thread_retention_days: 90,
  usage_retention_days: 90,
  max_attachment_bytes: 4 * 1024 * 1024,
  max_attachments_per_turn: 4,
});

const slotFrom = (provider: string, model: string, base_url: string, dim?: number): SlotValues => ({
  provider,
  model,
  base_url,
  api_key: '',
  clear_key: false,
  ...(dim !== undefined ? { dim } : {}),
});

export function fromSettings(s: AiSettingsOut): {
  slots: Record<AiSlot, SlotValues>;
  guardrails: GuardrailValues;
} {
  return {
    slots: {
      chat: slotFrom(s.chat_provider, s.chat_model, s.chat_base_url),
      fast: slotFrom(s.fast_provider, s.fast_model, s.fast_base_url),
      vision: slotFrom(s.vision_provider, s.vision_model, s.vision_base_url),
      embedding: slotFrom(
        s.embedding_provider,
        s.embedding_model,
        s.embedding_base_url,
        s.embedding_dim,
      ),
    },
    guardrails: {
      agent_max_requests: s.agent_max_requests,
      agent_max_tokens: s.agent_max_tokens,
      agent_request_timeout_seconds: s.agent_request_timeout_seconds,
      thread_retention_days: s.thread_retention_days,
      usage_retention_days: s.usage_retention_days,
      max_attachment_bytes: s.max_attachment_bytes,
      max_attachments_per_turn: s.max_attachments_per_turn,
    },
  };
}

// Field-by-field, not JSON.stringify: serialized equality is key-order and
// missing-vs-undefined sensitive (chat slots carry no `dim`).
export const isDirty = (slot: SlotValues, saved: SlotValues): boolean =>
  slot.provider !== saved.provider ||
  slot.model !== saved.model ||
  slot.base_url !== saved.base_url ||
  slot.api_key !== '' ||
  slot.clear_key ||
  (slot.dim ?? 0) !== (saved.dim ?? 0);

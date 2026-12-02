import { usePage } from '@inertiajs/react';

/** Configured model slots exposed via Inertia's `ai` shared prop. */
export type AiSlotName = 'chat' | 'fast' | 'vision' | 'embedding';

/** Conversational / structured generation tiers (all slots except `embedding`). */
export type AiTierName = 'chat' | 'fast' | 'vision';

/**
 * Shape of the `ai` Inertia shared prop emitted by `sm_ai.web.shared_props`.
 *
 * Server-side `sm_ai.contracts.status()` already resolves fallback to `chat`
 * for `fast` and `vision`, so each boolean reflects effective availability.
 */
export type AiStatusProps = Record<AiSlotName, boolean>;

const DEFAULT_STATUS: AiStatusProps = {
  chat: false,
  fast: false,
  vision: false,
  embedding: false,
};

/**
 * Read the `ai` Inertia shared prop safely.
 *
 * Returns all-false defaults when the prop is absent (for example on public
 * pages or when `simple_module_ai` is not installed).
 */
export function useAiStatus(): AiStatusProps {
  const { props } = usePage<{ ai?: Partial<AiStatusProps> }>();
  const raw = props?.ai;
  if (!raw || typeof raw !== 'object') return DEFAULT_STATUS;
  return {
    chat: Boolean(raw.chat),
    fast: Boolean(raw.fast),
    vision: Boolean(raw.vision),
    embedding: Boolean(raw.embedding),
  };
}

/**
 * The public frontend surface of `@simple-module-py/ai` (#388).
 *
 * Consuming modules import these primitives from `@simple-module-py/ai`
 * (never deep paths inside `sm_ai/ui/`, enforced by `scripts/check_ts_imports.py`).
 * Keep this file light: nothing here may import the settings page or its API client.
 */

export type { AiAssistButtonProps } from './ui/components/AiAssistButton';
export { AiAssistButton } from './ui/components/AiAssistButton';
export type { AiQuotaErrorProps } from './ui/components/AiQuotaError';
export { AiQuotaError } from './ui/components/AiQuotaError';
export type { AiSuggestionDialogProps } from './ui/components/AiSuggestionDialog';
export { AiSuggestionDialog } from './ui/components/AiSuggestionDialog';
export type { AiSlotName, AiStatusProps, AiTierName } from './ui/hooks/useAiStatus';
export { useAiStatus } from './ui/hooks/useAiStatus';
export type { AiErrorCode, ParsedAiError } from './ui/utils/quotaError';
export {
  isQuotaExceeded,
  parseAiError,
  QUOTA_EXCEEDED,
  quotaMessage,
} from './ui/utils/quotaError';

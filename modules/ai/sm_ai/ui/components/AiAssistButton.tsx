import { Button } from '@simple-module-py/ui/components/ui/button';
import { Loader2, Sparkles } from 'lucide-react';
import type React from 'react';

import { type AiTierName, useAiStatus } from '../hooks/useAiStatus';
import { keys, useT } from '../utils/i18n';

export type AiAssistButtonProps = {
  /** Model tier required for this action (default: `'chat'`). */
  tier?: AiTierName;
  /** Behaviour when the requested slot is unconfigured (default: `'hide'`). */
  whenUnavailable?: 'hide' | 'disable';
  /** Shows a spinner and disables clicks while an AI request is in flight. */
  loading?: boolean;
  /** Disables the button independently of AI slot availability. */
  disabled?: boolean;
  /** Button label; defaults to the localized "AI assist" string. */
  label?: string;
  /** Tooltip/title shown when unavailable; defaults to the localized message. */
  unavailableTitle?: string;
  size?: React.ComponentProps<typeof Button>['size'];
  variant?: React.ComponentProps<typeof Button>['variant'];
  className?: string;
  title?: string;
  onClick?: React.MouseEventHandler<HTMLButtonElement>;
  'data-testid'?: string;
};

/**
 * Trigger button for AI-assisted actions in consuming modules.
 *
 * Reads the `ai` Inertia shared prop via `useAiStatus()` (where the server
 * already resolves `fast` / `vision` fallback to `chat`) and either hides or
 * disables itself with an explanatory title when the slot is unconfigured.
 */
export function AiAssistButton({
  tier = 'chat',
  whenUnavailable = 'hide',
  loading = false,
  disabled = false,
  label,
  unavailableTitle,
  size = 'sm',
  variant = 'outline',
  className,
  title,
  onClick,
  'data-testid': testId,
}: AiAssistButtonProps) {
  const { t } = useT();
  const status = useAiStatus();
  const available = status[tier];

  if (!available && whenUnavailable === 'hide') {
    return null;
  }

  const resolvedTitle = !available ? (unavailableTitle ?? t(keys.ai.assist.unavailable)) : title;

  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      className={className}
      disabled={disabled || loading || !available}
      aria-busy={loading || undefined}
      title={resolvedTitle}
      onClick={onClick}
      data-testid={testId}
    >
      {loading ? (
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
      ) : (
        <Sparkles className="size-4" aria-hidden="true" />
      )}
      <span>{label ?? t(keys.ai.assist.label)}</span>
    </Button>
  );
}

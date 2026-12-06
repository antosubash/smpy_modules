import { Alert, AlertDescription, AlertTitle } from '@simple-module-py/ui/components/ui/alert';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AlertCircle, X } from 'lucide-react';
import type React from 'react';

import { keys, useT } from '../utils/i18n';
import { parseAiError } from '../utils/quotaError';

export type AiQuotaErrorProps = {
  /** Raw error from an AI call: `Error`, `{ status, body }`, JSON body, or code string. */
  error: unknown;
  /** Optional custom heading; defaults to a localized title based on error type. */
  title?: string;
  /** Optional trailing action (for example a link to `/admin/ai/` or billing). */
  action?: React.ReactNode;
  /** Optional dismiss handler; shows a dismiss button when provided. */
  onDismiss?: () => void;
  className?: string;
  'data-testid'?: string;
};

/**
 * Accessible alert banner rendering a parsed AI error — including HTTP 402
 * `quota_exceeded` envelopes and `AiCallError` codes.
 */
export function AiQuotaError({
  error,
  title,
  action,
  onDismiss,
  className,
  'data-testid': testId,
}: AiQuotaErrorProps) {
  const { t } = useT();
  if (error === null || error === undefined || error === '') return null;

  const parsed = parseAiError(error);
  const heading = title ?? t(parsed.isQuota ? keys.ai.errors.quota_title : keys.ai.errors.title);

  return (
    <Alert
      variant="destructive"
      className={className}
      data-testid={testId}
      data-ai-error-code={parsed.code}
    >
      <AlertCircle aria-hidden="true" />
      <AlertTitle className="flex items-center justify-between gap-2">
        <span>{heading}</span>
        {onDismiss && (
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            onClick={onDismiss}
            aria-label={t(keys.ai.errors.dismiss)}
          >
            <X className="size-3.5" aria-hidden="true" />
          </Button>
        )}
      </AlertTitle>
      <AlertDescription>
        <p>{parsed.message}</p>
        {action && <div className="mt-2">{action}</div>}
      </AlertDescription>
    </Alert>
  );
}

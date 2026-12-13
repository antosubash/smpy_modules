/** Copy-once banner displaying a newly created or rotated webhook signing secret. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { useState } from 'react';

import { keys, useT } from '../utils/i18n';

interface SecretOnceBannerProps {
  secret: string;
  onDismiss: () => void;
}

export function SecretOnceBanner({ secret, onDismiss }: SecretOnceBannerProps) {
  const { t } = useT();
  const copy = keys.webhooks.secret_banner;
  const [copiedSecret, setCopiedSecret] = useState<string | null>(null);
  const [failedSecret, setFailedSecret] = useState<string | null>(null);

  const copied = copiedSecret === secret;
  const copyFailed = failedSecret === secret;

  async function handleCopy() {
    if (!navigator.clipboard?.writeText) {
      setCopiedSecret(null);
      setFailedSecret(secret);
      return;
    }
    try {
      await navigator.clipboard.writeText(secret);
      setCopiedSecret(secret);
      setFailedSecret(null);
    } catch {
      setCopiedSecret(null);
      setFailedSecret(secret);
    }
  }

  return (
    <div
      data-testid="secret-once-banner"
      role="status"
      className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="font-semibold">{t(copy.title)}</p>
          <p className="text-xs opacity-90">{t(copy.description)}</p>
          <code
            data-testid="signing-secret-value"
            className="mt-2 block break-all rounded bg-background/80 px-2.5 py-1.5 font-mono text-xs text-foreground"
          >
            {secret}
          </code>
          {copyFailed && (
            <p role="alert" className="text-xs font-medium text-destructive">
              {t(copy.copy_failed)}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button type="button" size="sm" variant="outline" onClick={() => void handleCopy()}>
            {copied ? t(copy.copied) : t(copy.copy)}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={onDismiss}>
            {t(copy.dismiss)}
          </Button>
        </div>
      </div>
    </div>
  );
}

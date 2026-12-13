/** Modal displaying payload JSON and response details for one webhook delivery. */

import { Button } from '@simple-module-py/ui/components/ui/button';

import { keys, useT } from '../utils/i18n';
import type { DeliveryDetail } from '../utils/types';

interface DeliveryDetailModalProps {
  detail: DeliveryDetail | null;
  onClose: () => void;
}

export function DeliveryDetailModal({ detail, onClose }: DeliveryDetailModalProps) {
  const { t } = useT();
  const copy = keys.webhooks.deliveries;

  if (!detail) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      data-testid="delivery-detail-modal"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
    >
      <div className="w-full max-w-2xl rounded-lg border bg-background p-6 shadow-lg">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">{t(copy.detail_title)}</h2>
          <Button type="button" size="sm" variant="ghost" onClick={onClose}>
            {t(copy.detail_close)}
          </Button>
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
          <div>
            <dt className="text-xs text-muted-foreground">{t(copy.detail_event_id)}</dt>
            <dd className="font-mono text-xs">{detail.event_id}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">{t(copy.detail_error_code)}</dt>
            <dd className="font-mono text-xs">{detail.error_code ?? '—'}</dd>
          </div>
        </dl>

        {detail.response_snippet && (
          <div className="mt-4 space-y-1">
            <p className="text-xs font-medium text-muted-foreground">{t(copy.detail_response)}</p>
            <pre className="max-h-32 overflow-auto rounded bg-muted p-2.5 font-mono text-xs">
              {detail.response_snippet}
            </pre>
          </div>
        )}

        <div className="mt-4 space-y-1">
          <p className="text-xs font-medium text-muted-foreground">{t(copy.detail_payload)}</p>
          <pre className="max-h-64 overflow-auto rounded bg-muted p-2.5 font-mono text-xs">
            {JSON.stringify(detail.payload, null, 2)}
          </pre>
        </div>
      </div>
    </div>
  );
}

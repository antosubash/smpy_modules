/** Modal displaying payload JSON and response details for one webhook delivery. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@simple-module-py/ui/components/ui/dialog';

import { keys, useT } from '../utils/i18n';
import type { DeliveryDetail } from '../utils/types';

interface DeliveryDetailModalProps {
  detail: DeliveryDetail | null;
  onClose: () => void;
}

export function DeliveryDetailModal({ detail, onClose }: DeliveryDetailModalProps) {
  const { t } = useT();
  const copy = keys.webhooks.deliveries;

  return (
    <Dialog
      open={detail !== null}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
    >
      <DialogContent data-testid="delivery-detail-modal" className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t(copy.detail_title)}</DialogTitle>
        </DialogHeader>

        {detail && (
          <>
            <dl className="grid grid-cols-2 gap-3 text-sm">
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
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">
                  {t(copy.detail_response)}
                </p>
                <pre className="max-h-32 overflow-auto rounded bg-muted p-2.5 font-mono text-xs">
                  {detail.response_snippet}
                </pre>
              </div>
            )}

            <div className="space-y-1">
              <p className="text-xs font-medium text-muted-foreground">{t(copy.detail_payload)}</p>
              <pre className="max-h-64 overflow-auto rounded bg-muted p-2.5 font-mono text-xs">
                {JSON.stringify(detail.payload, null, 2)}
              </pre>
            </div>
          </>
        )}

        <DialogFooter>
          <Button type="button" size="sm" variant="outline" onClick={onClose}>
            {t(copy.detail_close)}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

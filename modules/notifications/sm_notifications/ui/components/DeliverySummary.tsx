/** Status count cards and skipped-reason breakdown for the delivery dashboard. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@simple-module-py/ui/components/ui/card';

import { keys, useT } from '../utils/i18n';
import type { DeliveryStatus, DeliveryStatusCounts, SkippedReasonCount } from '../utils/types';

const STATUS_ORDER: readonly DeliveryStatus[] = ['pending', 'digest', 'sent', 'failed', 'skipped'];

const STATUS_KEYS: Record<DeliveryStatus, string> = {
  pending: keys.notifications.deliveries.status.pending,
  digest: keys.notifications.deliveries.status.digest,
  sent: keys.notifications.deliveries.status.sent,
  failed: keys.notifications.deliveries.status.failed,
  skipped: keys.notifications.deliveries.status.skipped,
};

const STATUS_TONE: Record<DeliveryStatus, string> = {
  pending: 'text-foreground',
  digest: 'text-foreground',
  sent: 'text-emerald-600 dark:text-emerald-400',
  failed: 'text-destructive',
  skipped: 'text-muted-foreground',
};

interface DeliverySummaryProps {
  counts: DeliveryStatusCounts;
  skippedReasons: SkippedReasonCount[];
}

export function DeliverySummary({ counts, skippedReasons }: DeliverySummaryProps) {
  const { t } = useT();
  const copy = keys.notifications.deliveries;

  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {STATUS_ORDER.map((status) => (
          <Card key={status} data-status-card={status}>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">
                {t(STATUS_KEYS[status])}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className={`text-2xl font-semibold tabular-nums ${STATUS_TONE[status]}`}>
                {counts[status]}
              </p>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">{t(copy.skipped_title)}</CardTitle>
        </CardHeader>
        <CardContent>
          {skippedReasons.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t(copy.skipped_empty)}</p>
          ) : (
            <ul className="flex flex-wrap gap-2" data-testid="skipped-reasons">
              {skippedReasons.map((item) => (
                <li key={item.reason} data-skipped-reason={item.reason}>
                  <Badge variant="secondary" className="gap-2 px-2.5 py-1 text-xs font-normal">
                    <span className="font-mono">{item.reason}</span>
                    <span className="font-semibold tabular-nums">{item.count}</span>
                  </Badge>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

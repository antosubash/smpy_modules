/** Admin delivery dashboard (`/admin/notifications/deliveries`, `Notifications/Deliveries`). */

import { Head, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { useRef, useState } from 'react';
import { toast } from 'sonner';

import { DeliverySummary } from '../ui/components/DeliverySummary';
import { FailedDeliveriesTable } from '../ui/components/FailedDeliveriesTable';
import { retryDelivery } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { DeliveriesProps } from '../ui/utils/types';

function Deliveries({
  counts,
  skipped_reasons: skippedReasons,
  recent_failures: recentFailures,
  can_retry: canRetry,
}: DeliveriesProps) {
  const { t } = useT();
  const copy = keys.notifications.deliveries;
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);

  function releaseRetry() {
    inFlight.current = false;
    setRetryingId(null);
  }

  function handleRefresh() {
    setError(null);
    router.reload();
  }

  async function handleRetry(id: string) {
    if (!canRetry || inFlight.current) return;
    inFlight.current = true;
    setRetryingId(id);
    setError(null);
    let result: Awaited<ReturnType<typeof retryDelivery>>;
    try {
      result = await retryDelivery(id);
    } catch {
      releaseRetry();
      setError(t(copy.retry_failed));
      return;
    }
    if (result.ok) {
      toast.success(t(copy.retry_queued));
      router.reload({
        only: ['counts', 'skipped_reasons', 'recent_failures', 'can_retry'],
        onFinish: releaseRetry,
      });
    } else {
      releaseRetry();
      if (result.status === 409) {
        setError(t(copy.retry_not_failed));
      } else if (result.status === 404) {
        setError(t(copy.retry_not_found));
      } else {
        setError(t(copy.retry_failed));
      }
    }
  }

  return (
    <>
      <Head title={t(keys.notifications.page.deliveries_title)} />
      <PageShell
        title={t(keys.notifications.page.deliveries_title)}
        description={t(keys.notifications.page.deliveries_subtitle)}
        actions={
          <div className="flex items-center gap-2">
            {!canRetry && (
              <Badge variant="secondary" data-testid="read-only-badge">
                {t(copy.read_only)}
              </Badge>
            )}
            <Button type="button" variant="outline" size="sm" onClick={handleRefresh}>
              {t(copy.refresh)}
            </Button>
          </div>
        }
      >
        <div className="space-y-6">
          <DeliverySummary counts={counts} skippedReasons={skippedReasons} />
          <FailedDeliveriesTable
            failures={recentFailures}
            canRetry={canRetry}
            retryingId={retryingId}
            error={error}
            onRetry={(id) => void handleRetry(id)}
          />
        </div>
      </PageShell>
    </>
  );
}

Deliveries.layout = [AdminLayout];
export default Deliveries;

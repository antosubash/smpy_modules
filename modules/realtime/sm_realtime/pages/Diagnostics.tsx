import { Head, usePage } from '@inertiajs/react';
import { useT } from '@simple-module-py/i18n';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { useState } from 'react';

import { realtimeHeaders, useRealtime } from '../index';
import { type DiagnosticsStats, StatsCard } from '../ui/components/StatsCard';
import { keys } from '../ui/utils/i18n';

interface DiagnosticsProps {
  pings: number;
  stats: DiagnosticsStats;
}

const copy = keys.realtime.diagnostics;

function Diagnostics({ pings, stats }: DiagnosticsProps) {
  const { t } = useT();
  const { csrfToken } = usePage<{ csrfToken?: string }>().props;
  const { status } = useRealtime({
    channel: 'realtime.diagnostics',
    only: ['pings', 'stats'],
  });
  const [sending, setSending] = useState(false);
  const [sendFailed, setSendFailed] = useState(false);

  async function sendTestEvent() {
    if (!csrfToken) return;
    setSending(true);
    setSendFailed(false);
    try {
      const response = await fetch('/api/realtime/test', {
        method: 'POST',
        headers: { ...realtimeHeaders(), 'X-CSRF-Token': csrfToken },
      });
      setSendFailed(!response.ok);
    } catch {
      setSendFailed(true);
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <Head title={t(copy.title)} />
      <main className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:px-6">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">{t(copy.title)}</h1>
          <Badge
            data-testid="realtime-status"
            data-status={status}
            role="status"
            variant={status === 'open' ? 'default' : 'secondary'}
          >
            {t(copy.status[status])}
          </Badge>
        </header>
        <div className="flex flex-wrap items-center gap-4">
          <Button
            data-testid="realtime-send"
            disabled={status !== 'open' || sending || !csrfToken}
            onClick={sendTestEvent}
          >
            {t(copy.send)}
          </Button>
          <div className="text-sm">
            {t(copy.pings)}{' '}
            <output className="font-medium tabular-nums" data-testid="realtime-pings">
              {pings}
            </output>
          </div>
          {sendFailed && <p role="alert">{t(copy.send_failed)}</p>}
        </div>
        <StatsCard stats={stats} />
      </main>
    </>
  );
}

Diagnostics.layout = [AdminLayout];
export default Diagnostics;

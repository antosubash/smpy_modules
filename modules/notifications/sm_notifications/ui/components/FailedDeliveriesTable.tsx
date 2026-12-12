/** Recent failed deliveries table with optional per-row Retry action. */

import { activeLocale } from '@simple-module-py/i18n';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@simple-module-py/ui/components/ui/card';
import { useMemo } from 'react';

import { keys, useT } from '../utils/i18n';
import type { FailedDelivery } from '../utils/types';

function formatTimestamp(iso: string, formatter: Intl.DateTimeFormat): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return formatter.format(date);
}

interface FailedDeliveriesTableProps {
  failures: FailedDelivery[];
  canRetry: boolean;
  retryingId: string | null;
  error: string | null;
  onRetry: (id: string) => void;
}

export function FailedDeliveriesTable({
  failures,
  canRetry,
  retryingId,
  error,
  onRetry,
}: FailedDeliveriesTableProps) {
  const { t } = useT();
  const locale = activeLocale();
  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat(locale, {
        dateStyle: 'medium',
        timeStyle: 'short',
      }),
    [locale],
  );
  const copy = keys.notifications.deliveries;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">{t(copy.failures_title)}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {failures.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t(copy.failures_empty)}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b text-xs text-muted-foreground">
                  <th className="py-2 pr-4 font-medium">{t(copy.col_kind)}</th>
                  <th className="py-2 pr-4 font-medium">{t(copy.col_channel)}</th>
                  <th className="py-2 pr-4 font-medium">{t(copy.col_error)}</th>
                  <th className="py-2 pr-4 font-medium">{t(copy.col_attempts)}</th>
                  <th className="py-2 pr-4 font-medium">{t(copy.col_last_attempt)}</th>
                  {canRetry && (
                    <th className="py-2 text-right font-medium">{t(copy.col_actions)}</th>
                  )}
                </tr>
              </thead>
              <tbody className="divide-y">
                {failures.map((item) => {
                  const busy = retryingId === item.id;
                  return (
                    <tr key={item.id} data-failure-row={item.id}>
                      <td className="py-2.5 pr-4 font-mono text-xs">
                        {item.kind ?? t(copy.unknown_kind)}
                      </td>
                      <td className="py-2.5 pr-4">{item.channel}</td>
                      <td className="py-2.5 pr-4">
                        <Badge variant="destructive" className="font-mono text-xs font-normal">
                          {item.error_code}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-4 tabular-nums">{item.attempts}</td>
                      <td className="py-2.5 pr-4 whitespace-nowrap text-muted-foreground">
                        <time dateTime={item.last_attempt_at}>
                          {formatTimestamp(item.last_attempt_at, formatter)}
                        </time>
                      </td>
                      {canRetry && (
                        <td className="py-2.5 text-right">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={retryingId !== null}
                            aria-busy={busy}
                            onClick={() => onRetry(item.id)}
                          >
                            {busy ? t(copy.retrying) : t(copy.retry)}
                          </Button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Delivery log table with endpoint/status filters, inspect modal, and redeliver action. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';

import { keys, useT } from '../utils/i18n';
import type { DeliveryItem, DeliveryStatus, EndpointItem } from '../utils/types';

interface DeliveriesTableProps {
  deliveries: DeliveryItem[];
  total: number;
  offset: number;
  pageSize: number;
  endpoints: EndpointItem[];
  endpointFilter: string;
  statusFilter: string;
  canManage: boolean;
  redeliveringId: string | null;
  error: string | null;
  onEndpointFilterChange: (value: string) => void;
  onStatusFilterChange: (value: string) => void;
  onPageChange: (nextOffset: number) => void;
  onInspect: (id: string) => void;
  onRedeliver: (id: string) => void;
}

const ALL_STATUSES: DeliveryStatus[] = ['pending', 'delivering', 'delivered', 'failed', 'dead'];

const STATUS_KEYS: Record<DeliveryStatus, string> = {
  pending: keys.webhooks.deliveries.status_pending,
  delivering: keys.webhooks.deliveries.status_delivering,
  delivered: keys.webhooks.deliveries.status_delivered,
  failed: keys.webhooks.deliveries.status_failed,
  dead: keys.webhooks.deliveries.status_dead,
};

export function DeliveriesTable({
  deliveries,
  total,
  offset,
  pageSize,
  endpoints,
  endpointFilter,
  statusFilter,
  canManage,
  redeliveringId,
  error,
  onEndpointFilterChange,
  onStatusFilterChange,
  onPageChange,
  onInspect,
  onRedeliver,
}: DeliveriesTableProps) {
  const { t } = useT();
  const copy = keys.webhooks.deliveries;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">{t(copy.filter_endpoint)}</span>
          <select
            aria-label={t(copy.filter_endpoint)}
            value={endpointFilter}
            onChange={(e) => onEndpointFilterChange(e.target.value)}
            className="rounded-md border bg-background px-2.5 py-1.5 text-sm"
          >
            <option value="">{t(copy.filter_all_endpoints)}</option>
            {endpoints.map((ep) => (
              <option key={ep.id} value={ep.id}>
                {ep.name}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">{t(copy.filter_status)}</span>
          <select
            aria-label={t(copy.filter_status)}
            value={statusFilter}
            onChange={(e) => onStatusFilterChange(e.target.value)}
            className="rounded-md border bg-background px-2.5 py-1.5 text-sm"
          >
            <option value="">{t(copy.filter_all_statuses)}</option>
            {ALL_STATUSES.map((st) => (
              <option key={st} value={st}>
                {t(STATUS_KEYS[st])}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {deliveries.length === 0 ? (
        <div
          data-testid="deliveries-empty"
          className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground"
        >
          {t(copy.empty)}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-left text-sm">
            <thead className="border-b bg-muted/40 text-xs uppercase text-muted-foreground">
              <tr>
                <th className="px-4 py-2.5">{t(copy.col_event)}</th>
                <th className="px-4 py-2.5">{t(copy.col_endpoint)}</th>
                <th className="px-4 py-2.5">{t(copy.col_status)}</th>
                <th className="px-4 py-2.5">{t(copy.col_http)}</th>
                <th className="px-4 py-2.5">{t(copy.col_attempts)}</th>
                <th className="px-4 py-2.5">{t(copy.col_created)}</th>
                <th className="px-4 py-2.5 text-right">{t(copy.col_actions)}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {deliveries.map((d) => {
                const canRedeliver = canManage && (d.status === 'failed' || d.status === 'dead');
                const busy = redeliveringId === d.id;
                return (
                  <tr key={d.id} data-delivery-row={d.id}>
                    <td className="px-4 py-3 font-mono text-xs">{d.event_name}</td>
                    <td className="px-4 py-3">{d.endpoint_name ?? d.endpoint_id}</td>
                    <td className="px-4 py-3">
                      <Badge variant={d.status === 'delivered' ? 'default' : 'secondary'}>
                        {t(STATUS_KEYS[d.status])}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs">
                      {d.http_status ?? d.error_code ?? '—'}
                    </td>
                    <td className="px-4 py-3 tabular-nums">{d.attempts}</td>
                    <td className="px-4 py-3 text-xs text-muted-foreground">{d.created_at}</td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex justify-end gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => onInspect(d.id)}
                        >
                          {t(copy.inspect)}
                        </Button>
                        {canRedeliver && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={busy}
                            onClick={() => onRedeliver(d.id)}
                          >
                            {busy ? t(copy.redelivering) : t(copy.redeliver)}
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {total > 0 && (
        <div
          data-testid="deliveries-pagination"
          className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"
        >
          <span>
            {t(copy.pagination_summary, {
              from: deliveries.length > 0 ? offset + 1 : 0,
              to: offset + deliveries.length,
              total,
            })}
          </span>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={offset <= 0}
              onClick={() => onPageChange(Math.max(0, offset - pageSize))}
            >
              {t(copy.previous)}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={offset + pageSize >= total}
              onClick={() => onPageChange(offset + pageSize)}
            >
              {t(copy.next)}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

/** Table of configured webhook endpoints with management actions. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';

import { keys, useT } from '../utils/i18n';
import type { EndpointItem } from '../utils/types';

interface EndpointsTableProps {
  endpoints: EndpointItem[];
  canManage: boolean;
  busyId: string | null;
  onEdit: (endpoint: EndpointItem) => void;
  onToggle: (endpoint: EndpointItem) => void;
  onRotate: (endpoint: EndpointItem) => void;
  onTest: (endpoint: EndpointItem) => void;
  onDelete: (endpoint: EndpointItem) => void;
}

export function EndpointsTable({
  endpoints,
  canManage,
  busyId,
  onEdit,
  onToggle,
  onRotate,
  onTest,
  onDelete,
}: EndpointsTableProps) {
  const { t } = useT();
  const copy = keys.webhooks.endpoints;

  if (endpoints.length === 0) {
    return (
      <div
        data-testid="endpoints-empty"
        className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground"
      >
        {t(copy.empty)}
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full text-left text-sm">
        <thead className="border-b bg-muted/40 text-xs uppercase text-muted-foreground">
          <tr>
            <th className="px-4 py-2.5">{t(copy.col_name)}</th>
            <th className="px-4 py-2.5">{t(copy.col_url)}</th>
            <th className="px-4 py-2.5">{t(copy.col_events)}</th>
            <th className="px-4 py-2.5">{t(copy.col_status)}</th>
            <th className="px-4 py-2.5">{t(copy.col_failures)}</th>
            {canManage && <th className="px-4 py-2.5 text-right">{t(copy.col_actions)}</th>}
          </tr>
        </thead>
        <tbody className="divide-y">
          {endpoints.map((ep) => {
            const busy = busyId === ep.id;
            return (
              <tr key={ep.id} data-endpoint-row={ep.id}>
                <td className="px-4 py-3 font-medium">
                  <div>{ep.name}</div>
                  {ep.has_previous_secret && (
                    <Badge variant="outline" className="mt-1 text-xs">
                      {t(copy.rotation_active)}
                    </Badge>
                  )}
                </td>
                <td className="max-w-xs truncate px-4 py-3 font-mono text-xs text-muted-foreground">
                  {ep.url}
                </td>
                <td className="px-4 py-3">
                  <div className="flex flex-wrap gap-1">
                    {ep.events.map((ev) => (
                      <Badge key={ev} variant="secondary" className="font-mono text-xs">
                        {ev}
                      </Badge>
                    ))}
                  </div>
                </td>
                <td className="px-4 py-3">
                  <Badge variant={ep.enabled ? 'default' : 'secondary'}>
                    {ep.enabled ? t(copy.status_enabled) : t(copy.status_disabled)}
                  </Badge>
                  {ep.disabled_reason === 'max_consecutive_failures' && (
                    <p className="mt-1 text-xs text-destructive">{t(copy.auto_disabled)}</p>
                  )}
                  {ep.disabled_reason === 'secret_unreadable' && (
                    <p className="mt-1 text-xs text-destructive">{t(copy.secret_unreadable)}</p>
                  )}
                </td>
                <td className="px-4 py-3 tabular-nums">{ep.consecutive_failures}</td>
                {canManage && (
                  <td className="px-4 py-3 text-right">
                    <div className="flex flex-wrap justify-end gap-1.5">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy || !ep.enabled}
                        onClick={() => onTest(ep)}
                      >
                        {t(copy.action_test)}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => onRotate(ep)}
                      >
                        {t(copy.action_rotate)}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => onToggle(ep)}
                      >
                        {ep.enabled ? t(copy.action_disable) : t(copy.action_enable)}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => onEdit(ep)}
                      >
                        {t(copy.action_edit)}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="destructive"
                        disabled={busy}
                        onClick={() => onDelete(ep)}
                      >
                        {t(copy.action_delete)}
                      </Button>
                    </div>
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

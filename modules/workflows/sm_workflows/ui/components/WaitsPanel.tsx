import { Badge } from '@simple-module-py/ui/components/ui/badge';

import type { RunAction } from '../hooks/useRunAction';
import { keys, useT } from '../utils/i18n';
import { formatTime } from '../utils/labels';
import type { WaitRow } from '../utils/types';
import { ApproveForm } from './ApproveForm';

interface WaitsPanelProps {
  runId: string;
  waits: WaitRow[];
  /** Per wait name: may this viewer answer it (permission, binding, still open). */
  resume: Record<string, boolean>;
  action: RunAction;
}

/** Token metadata only: the raw token and its hash never reach the page. */
export function WaitsPanel({ runId, waits, resume, action }: WaitsPanelProps) {
  const { t } = useT();
  const copy = keys.workflows.waits;
  return (
    <section className="space-y-2" data-testid="waits-panel">
      <h2 className="text-sm font-semibold">{t(copy.title)}</h2>
      {waits.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t(copy.empty)}</p>
      ) : (
        <ul className="space-y-3">
          {waits.map((wait) => {
            const bound = wait.user_id
              ? t(copy.bound_user, { user: wait.user_id })
              : wait.role
                ? t(copy.bound_role, { role: wait.role })
                : t(copy.bound_anyone);
            const state = wait.consumed_at
              ? t(copy.consumed, { at: formatTime(wait.consumed_at) })
              : wait.expired
                ? t(copy.expired)
                : t(copy.open);
            return (
              <li key={wait.name} className="rounded-lg border p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-sm font-medium">{wait.name}</span>
                  <Badge variant={wait.expired ? 'destructive' : 'outline'}>{state}</Badge>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">
                  {bound} ·{' '}
                  {wait.expires_at
                    ? t(copy.expires, { at: formatTime(wait.expires_at) })
                    : t(copy.no_deadline)}
                </p>
                {resume[wait.name] && (
                  <ApproveForm runId={runId} wait={wait.name} action={action} />
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

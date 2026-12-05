/** Admin detail of one workflow run (`/admin/workflows/{id}`, Inertia page `Workflows/Run`). */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { cn } from '@simple-module-py/ui/lib/utils';

import { JsonBlock } from '../ui/components/JsonBlock';
import { RunActions } from '../ui/components/RunActions';
import { RunStatusBadge } from '../ui/components/RunStatusBadge';
import { StepTimeline } from '../ui/components/StepTimeline';
import { WaitsPanel } from '../ui/components/WaitsPanel';
import { useRunAction } from '../ui/hooks/useRunAction';
import { useRunRefresh } from '../ui/hooks/useRunRefresh';
import { DEFINITIONS_URL, RUNS_URL } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { ERROR_CODE_LABEL, formatTime, isKnownErrorCode } from '../ui/utils/labels';
import type { RunProps } from '../ui/utils/types';

function Run({ run, steps, waits, can }: RunProps) {
  const { t } = useT();
  const copy = keys.workflows.run;
  const action = useRunAction();
  useRunRefresh(run, steps, waits);

  const meta: [string, string][] = [
    [t(copy.id), run.id],
    [t(copy.attempts), String(run.attempts)],
    [t(copy.initiator), run.initiator_user_id ?? t(keys.workflows.runs.system)],
    [t(copy.started), formatTime(run.created_at)],
    [t(copy.updated), formatTime(run.updated_at)],
    [t(copy.finished), formatTime(run.finished_at)],
    [t(copy.wakes), formatTime(run.wake_at)],
    [t(copy.correlation), run.correlation_id ?? ''],
  ];
  const errorLabel = run.error
    ? isKnownErrorCode(run.error.code)
      ? t(ERROR_CODE_LABEL[run.error.code])
      : t(keys.workflows.error_code.unknown, { code: run.error.code })
    : null;

  return (
    <>
      <Head title={`${t(keys.workflows.page.run_title)}: ${run.name}`} />
      <PageShell
        title={run.name}
        titleClassName="font-mono"
        mono
        back={RUNS_URL}
        section={RUNS_URL}
        description={
          <>
            {t(copy.version, { version: run.version })}
            {' · '}
            <Link href={DEFINITIONS_URL} className="underline underline-offset-2">
              {t(copy.definition_link, { name: run.name })}
            </Link>
          </>
        }
        badge={<RunStatusBadge status={run.status} stuck={run.stuck} />}
        actions={<RunActions run={run} canManage={can.manage} action={action} />}
      >
        <div className="space-y-6">
          {action.notice && (
            <p
              role={action.notice.tone === 'error' ? 'alert' : 'status'}
              className={cn(
                'rounded-md border p-3 text-sm',
                action.notice.tone === 'error'
                  ? 'border-destructive/40 bg-destructive/10 text-destructive'
                  : 'border-primary/30 bg-primary/5',
              )}
            >
              {action.notice.text}
            </p>
          )}
          {!run.definition_registered && (
            <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
              {t(copy.unregistered)}
            </p>
          )}
          <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
            {meta
              .filter(([, value]) => value !== '')
              .map(([label, value]) => (
                <div key={label} className="min-w-0">
                  <dt className="text-xs text-muted-foreground">{label}</dt>
                  <dd className="font-mono text-xs [overflow-wrap:anywhere]">{value}</dd>
                </div>
              ))}
          </dl>
          {run.error && (
            <section className="space-y-1.5 rounded-lg border border-red-200 p-4">
              <h2 className="text-sm font-semibold text-destructive">{errorLabel}</h2>
              <JsonBlock label={t(copy.error)} value={run.error} />
            </section>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <JsonBlock label={t(copy.input)} value={run.input} />
            <JsonBlock label={t(copy.output)} value={run.output} />
          </div>
          <StepTimeline
            runId={run.id}
            steps={steps}
            canReplay={can.manage && run.status !== 'running' && run.status !== 'cancelled'}
            action={action}
          />
          <WaitsPanel runId={run.id} waits={waits} resume={can.resume} action={action} />
        </div>
      </PageShell>
    </>
  );
}

Run.layout = [AuthenticatedLayout];
export default Run;

/** Admin detail of one workflow run (`/admin/workflows/{id}`, Inertia page `Workflows/Run`). */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { useEffect, useRef } from 'react';

import { JsonBlock } from '../ui/components/JsonBlock';
import { NoticeBanner } from '../ui/components/NoticeBanner';
import { RunActions } from '../ui/components/RunActions';
import { RunStatusBadge } from '../ui/components/RunStatusBadge';
import { StepTimeline } from '../ui/components/StepTimeline';
import { WaitsPanel } from '../ui/components/WaitsPanel';
import { useFormatTime } from '../ui/hooks/useFormatTime';
import { useRunAction } from '../ui/hooks/useRunAction';
import { useRunRefresh } from '../ui/hooks/useRunRefresh';
import { DEFINITIONS_URL, RUNS_URL } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { ERROR_CODE_LABEL, isKnownErrorCode } from '../ui/utils/labels';
import { ACTIVE_STATUSES, type RunProps } from '../ui/utils/types';

function Run({ run, steps, waits, can }: RunProps) {
  const { t } = useT();
  const copy = keys.workflows.run;
  const formatTime = useFormatTime();
  const action = useRunAction();
  useRunRefresh(run, steps, waits);
  const runActive = ACTIVE_STATUSES.has(run.status);

  // A delivered-answer notice describes the status it arrived under: drop it once the run moves on.
  // An error notice stays: a 409's "the run moved on" arrives together with the new status.
  const { clearNotice } = action;
  const shownStatus = useRef(run.status);
  useEffect(() => {
    if (shownStatus.current === run.status) return;
    shownStatus.current = run.status;
    clearNotice('info');
  }, [run.status, clearNotice]);

  const meta: [string, string][] = [
    [t(copy.id), run.id],
    [t(copy.attempts), String(run.attempts)],
    [
      t(copy.initiator),
      run.initiator_name ?? run.initiator_user_id ?? t(keys.workflows.runs.system),
    ],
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
          {action.notice && <NoticeBanner notice={action.notice} />}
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
            runActive={runActive}
            canReplay={can.manage && run.status !== 'running' && run.status !== 'cancelled'}
            action={action}
          />
          <WaitsPanel
            runId={run.id}
            waits={waits}
            resume={can.resume}
            action={action}
            runActive={runActive}
          />
        </div>
      </PageShell>
    </>
  );
}

Run.layout = [AdminLayout];
export default Run;

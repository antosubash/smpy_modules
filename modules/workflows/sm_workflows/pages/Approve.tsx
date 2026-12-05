/**
 * The page an emailed approval link opens (`/admin/workflows/approve?t=…`, Inertia page
 * `Workflows/Approve`). Any signed-in user may open it: the server shows the request only
 * when the token is open and its binding allows this user.
 */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { cn } from '@simple-module-py/ui/lib/utils';
import { useId, useRef, useState } from 'react';

import { MAX_NOTE_LENGTH } from '../ui/components/ApproveForm';
import { JsonBlock } from '../ui/components/JsonBlock';
import { approve, INBOX_URL, runUrl } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { formatTime } from '../ui/utils/labels';
import type { ApproveProps } from '../ui/utils/types';

type Valid = Extract<ApproveProps, { valid: true }>;
type Outcome = { tone: 'info' | 'error'; text: string };

function Details({ wait, run }: Pick<Valid, 'wait' | 'run'>) {
  const { t } = useT();
  const copy = keys.workflows.approve;
  const waits = keys.workflows.waits;
  const assigned = wait.binding.role
    ? t(waits.bound_role, { role: wait.binding.role })
    : wait.binding.user
      ? t(copy.assigned_you)
      : t(waits.bound_anyone);
  const rows: [string, string][] = [
    [
      t(copy.workflow),
      `${run.name} ${t(keys.workflows.run.version_short, { version: run.version })}`,
    ],
    [t(copy.wait), wait.name],
    [t(copy.started), formatTime(run.created_at)],
    [t(copy.initiator), run.initiator_user_id ?? t(keys.workflows.runs.system)],
    [t(copy.expires), wait.expires_at ? formatTime(wait.expires_at) : t(waits.no_deadline)],
    [t(copy.assigned), assigned],
  ];
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-muted-foreground">{label}</dt>
          <dd className="font-mono text-xs [overflow-wrap:anywhere]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Request({ token, wait, run, can }: Valid) {
  const { t } = useT();
  const id = useId();
  const waits = keys.workflows.waits;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [done, setDone] = useState(false);
  const inFlight = useRef(false); // a second click before the re-render disables the buttons

  async function answer(approved: boolean) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setOutcome(null);
    const result = await approve(token, approved, note.trim());
    inFlight.current = false;
    setBusy(false);
    if (!result.ok) {
      setOutcome({ tone: 'error', text: t(keys.workflows.actions.failed) });
      return;
    }
    if (result.data.result === 'not_found') {
      setOutcome({ tone: 'error', text: t(keys.workflows.actions.wait_closed) });
      return;
    }
    // No reload: the token is spent, so the page would only say "no longer valid".
    setOutcome({
      tone: 'info',
      text: t(result.data.result === 'delivered' ? waits.delivered : waits.pending),
    });
    setDone(true);
  }

  return (
    <div className="space-y-6">
      {outcome && (
        <p
          role={outcome.tone === 'error' ? 'alert' : 'status'}
          className={cn(
            'rounded-md border p-3 text-sm',
            outcome.tone === 'error'
              ? 'border-destructive/40 bg-destructive/10 text-destructive'
              : 'border-primary/30 bg-primary/5',
          )}
        >
          {outcome.text}
        </p>
      )}
      <Details wait={wait} run={run} />
      <JsonBlock label={t(keys.workflows.run.input)} value={run.input} />
      {!done && (
        <div className="space-y-2">
          <Label htmlFor={id}>{t(waits.note)}</Label>
          <Textarea
            id={id}
            value={note}
            maxLength={MAX_NOTE_LENGTH}
            onChange={(e) => setNote(e.target.value)}
            rows={3}
          />
          <div className="flex gap-2">
            <Button type="button" disabled={busy} onClick={() => answer(true)}>
              {t(waits.approve)}
            </Button>
            <Button type="button" variant="outline" disabled={busy} onClick={() => answer(false)}>
              {t(waits.reject)}
            </Button>
          </div>
        </div>
      )}
      {can.view && (
        <Link href={runUrl(run.id)} className="text-sm underline">
          {t(keys.workflows.approve.view_run)}
        </Link>
      )}
    </div>
  );
}

function Approve(props: ApproveProps) {
  const { t } = useT();
  const copy = keys.workflows.approve;
  return (
    <>
      <Head title={t(keys.workflows.page.approve_title)} />
      {props.valid ? (
        <PageShell title={props.run.name} titleClassName="font-mono" mono>
          <Request {...props} />
        </PageShell>
      ) : (
        <PageShell title={t(copy.invalid_title)} description={t(copy.invalid_body)}>
          <Link href={INBOX_URL} className="text-sm underline">
            {t(copy.inbox_link)}
          </Link>
        </PageShell>
      )}
    </>
  );
}

Approve.layout = [AuthenticatedLayout];
export default Approve;

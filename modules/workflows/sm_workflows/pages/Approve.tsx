/**
 * The page an emailed approval link opens (`/admin/workflows/approve?t=…`, Inertia page
 * `Workflows/Approve`). Any signed-in user may open it: the server shows the request only
 * when the token is open and its binding allows this user.
 */

import { Head, Link, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useId, useRef, useState } from 'react';

import { MAX_NOTE_LENGTH, outcomeNotice } from '../ui/components/ApproveForm';
import { JsonBlock } from '../ui/components/JsonBlock';
import { NoticeBanner } from '../ui/components/NoticeBanner';
import type { Notice } from '../ui/hooks/useRunAction';
import { approve, INBOX_URL, runUrl } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { formatTime } from '../ui/utils/labels';
import type { ApproveProps } from '../ui/utils/types';

type Valid = Extract<ApproveProps, { ready: true }>;

function Details({ wait, run, answered }: Pick<Valid, 'wait' | 'run'> & { answered: boolean }) {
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
    [t(answered ? copy.answered : copy.wait), wait.name],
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
  const [outcome, setOutcome] = useState<Notice | null>(null);
  const [done, setDone] = useState(false);
  const [notReady, setNotReady] = useState(false);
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
    // No reload: the token is spent, so the page would only say "no longer valid". A closed
    // wait can never be answered either, so the form is done in both cases.
    if (result.data.result === 'not_ready') {
      setNotReady(true);
      return;
    }
    setOutcome(outcomeNotice(result.data));
    setDone(true);
  }

  if (notReady) {
    // Request stays mounted across the reload, so clear the flag or fresh props would never show.
    return (
      <NotReady
        onReload={() => {
          setNotReady(false);
          router.reload();
        }}
      />
    );
  }

  return (
    <div className="space-y-6">
      {outcome && <NoticeBanner notice={outcome} />}
      <Details wait={wait} run={run} answered={done} />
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

function NotReady({ onReload = () => router.reload() }: { onReload?: () => void }) {
  const { t } = useT();
  const copy = keys.workflows.approve;
  return (
    <PageShell title={t(copy.not_ready_title)} description={t(copy.not_ready_body)}>
      <Button type="button" variant="outline" onClick={onReload}>
        {t(copy.reload)}
      </Button>
    </PageShell>
  );
}

function Approve(props: ApproveProps) {
  const { t } = useT();
  const copy = keys.workflows.approve;
  return (
    <>
      <Head title={t(keys.workflows.page.approve_title)} />
      {!props.valid ? (
        <PageShell title={t(copy.invalid_title)} description={t(copy.invalid_body)}>
          <Link href={INBOX_URL} className="text-sm underline">
            {t(copy.inbox_link)}
          </Link>
        </PageShell>
      ) : !props.ready ? (
        <NotReady />
      ) : (
        <PageShell title={props.run.name} titleClassName="font-mono" mono>
          <Request {...props} />
        </PageShell>
      )}
    </>
  );
}

Approve.layout = [AuthenticatedLayout];
export default Approve;

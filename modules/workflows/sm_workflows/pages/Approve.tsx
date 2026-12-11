/**
 * The page an emailed approval link opens (`/admin/workflows/approve?t=…`, Inertia page
 * `Workflows/Approve`). Any signed-in user may open it: the server shows the request only
 * when the token is open and its binding allows this user.
 */

import { Head, Link, router, useRemember } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useEffect, useRef, useState } from 'react';

import { outcomeNotice } from '../ui/components/ApproveForm';
import { JsonBlock } from '../ui/components/JsonBlock';
import { NoteField } from '../ui/components/NoteField';
import { NoticeBanner } from '../ui/components/NoticeBanner';
import { useFormatTime } from '../ui/hooks/useFormatTime';
import type { Notice } from '../ui/hooks/useRunAction';
import { approve, INBOX_URL, runUrl } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { answerErrorKey, assignedLabel, MAX_NOTE_LENGTH } from '../ui/utils/labels';
import type { ApproveProps } from '../ui/utils/types';

type Valid = Extract<ApproveProps, { ready: true }>;

function Details({ wait, run, answered }: Pick<Valid, 'wait' | 'run'> & { answered: boolean }) {
  const { t } = useT();
  const formatTime = useFormatTime();
  const copy = keys.workflows.approve;
  const waits = keys.workflows.waits;
  const rows: [string, string][] = [
    [
      t(copy.workflow),
      `${run.name} ${t(keys.workflows.run.version_short, { version: run.version })}`,
    ],
    [t(answered ? copy.answered : copy.wait), wait.name],
    [t(copy.started), formatTime(run.created_at)],
    [
      t(copy.initiator),
      run.initiator_name ?? run.initiator_user_id ?? t(keys.workflows.runs.system),
    ],
    [t(copy.expires), wait.expires_at ? formatTime(wait.expires_at) : t(waits.no_deadline)],
    [t(copy.assigned), assignedLabel(t, wait.binding)],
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
  const waits = keys.workflows.waits;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  // Persisted in Inertia's history state so navigating away (e.g. "View run") and going Back
  // restores the answered state instead of the old form. Keyed by token so a state-preserving
  // visit to a different approval never inherits a previous token's confirmation.
  const [answered, setAnswered] = useRemember<Notice | null>(null, `workflows:approve:${token}`);
  const [error, setError] = useState<Notice | null>(null);
  const [notReady, setNotReady] = useState(false);
  const inFlight = useRef(false); // a second click before the re-render disables the buttons
  const done = answered !== null;
  const outcome = answered ?? error;

  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted && !done && !notReady) router.reload();
    };
    window.addEventListener('pageshow', onPageShow);
    return () => window.removeEventListener('pageshow', onPageShow);
  }, [done, notReady]);

  async function answer(approved: boolean) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    const result = await approve(token, approved, note.trim());
    inFlight.current = false;
    setBusy(false);
    if (!result.ok) {
      setError({
        tone: 'error',
        text: t(answerErrorKey(result.status), { max: MAX_NOTE_LENGTH }),
      });
      return;
    }
    // No reload: the token is spent, so the page would only say "no longer valid". A closed
    // wait can never be answered either, so the form is done in both cases.
    if (result.data.result === 'not_ready') {
      setNotReady(true);
      return;
    }
    setAnswered(outcomeNotice(result.data));
  }

  if (notReady) {
    // Request stays mounted across the reload: the not-ready screen stays until fresh props
    // arrive, then the flag clears so they show.
    return <NotReady onReload={() => router.reload({ onSuccess: () => setNotReady(false) })} />;
  }

  return (
    <div className="space-y-6">
      {outcome && <NoticeBanner notice={outcome} />}
      <Details wait={wait} run={run} answered={done} />
      <JsonBlock label={t(keys.workflows.run.input)} value={run.input} />
      {!done && (
        <div className="space-y-2">
          <NoteField value={note} onChange={setNote} rows={3} />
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
  const reloadRef = useRef(onReload);
  reloadRef.current = onReload;
  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) reloadRef.current();
    };
    window.addEventListener('pageshow', onPageShow);
    return () => window.removeEventListener('pageshow', onPageShow);
  }, []);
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
          <Request key={props.token} {...props} />
        </PageShell>
      )}
    </>
  );
}

Approve.layout = [AuthenticatedLayout];
export default Approve;

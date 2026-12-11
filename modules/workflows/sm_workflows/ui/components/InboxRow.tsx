import { Link } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { TableCell, TableRow } from '@simple-module-py/ui/components/ui/table';
import { useState } from 'react';
import { useFormatTime } from '../hooks/useFormatTime';
import { runUrl } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { assignedLabel } from '../utils/labels';
import type { InboxItem } from '../utils/types';
import { NoteField } from './NoteField';

interface InboxRowProps {
  item: InboxItem;
  canView: boolean;
  busy: boolean;
  /** Inline error for this row when submitting its answer failed. */
  error?: string | null;
  /** Send the answer; the page owns the in-flight guard and the notice. */
  onAnswer: (item: InboxItem, approved: boolean, note: string) => void;
}

/** One open wait: its details, a compact note box and Approve / Reject. */
export function InboxRow({ item, canView, busy, error = null, onAnswer }: InboxRowProps) {
  const { t } = useT();
  const formatTime = useFormatTime();
  const waits = keys.workflows.waits;
  const [note, setNote] = useState('');
  return (
    <TableRow>
      <TableCell className="min-w-[10rem] align-top whitespace-normal">
        <span className="font-mono font-medium break-words">{item.workflow}</span>
        <span className="ml-1.5 text-xs text-muted-foreground">
          {t(keys.workflows.run.version_short, { version: item.version })}
        </span>
        <div className="text-xs text-muted-foreground break-words">
          {t(keys.workflows.inbox.started_by, {
            name: item.initiator_name ?? item.initiator_user_id ?? t(keys.workflows.runs.system),
          })}
        </div>
        {canView && (
          <div>
            <Link href={runUrl(item.run_id)} className="text-xs underline">
              {t(keys.workflows.approve.view_run)}
            </Link>
          </div>
        )}
      </TableCell>
      <TableCell className="align-top font-mono text-xs whitespace-normal break-words">
        {item.wait}
      </TableCell>
      <TableCell className="align-top text-sm whitespace-normal">
        {formatTime(item.created_at)}
      </TableCell>
      <TableCell className="align-top text-sm whitespace-normal">
        {item.expires_at ? formatTime(item.expires_at) : t(waits.no_deadline)}
      </TableCell>
      <TableCell className="align-top text-sm whitespace-normal">
        {assignedLabel(t, item.binding)}
      </TableCell>
      <TableCell className="w-64 min-w-[14rem] align-top whitespace-normal">
        <div className="min-w-0 space-y-2">
          <NoteField value={note} onChange={setNote} showLabel={false} />
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              disabled={busy}
              onClick={() => onAnswer(item, true, note.trim())}
            >
              {t(waits.approve)}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => onAnswer(item, false, note.trim())}
            >
              {t(waits.reject)}
            </Button>
          </div>
          {error && (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive"
            >
              {error}
            </p>
          )}
        </div>
      </TableCell>
    </TableRow>
  );
}

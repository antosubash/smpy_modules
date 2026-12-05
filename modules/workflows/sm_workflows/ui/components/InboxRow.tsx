import { Link } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { TableCell, TableRow } from '@simple-module-py/ui/components/ui/table';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { useId, useState } from 'react';

import { runUrl } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { formatTime } from '../utils/labels';
import type { InboxItem } from '../utils/types';
import { MAX_NOTE_LENGTH } from './ApproveForm';

interface InboxRowProps {
  item: InboxItem;
  canView: boolean;
  busy: boolean;
  /** Send the answer; the page owns the in-flight guard and the notice. */
  onAnswer: (item: InboxItem, approved: boolean, note: string) => void;
}

/** One open wait: its details, a compact note box and Approve / Reject. */
export function InboxRow({ item, canView, busy, onAnswer }: InboxRowProps) {
  const { t } = useT();
  const id = useId();
  const waits = keys.workflows.waits;
  const [note, setNote] = useState('');
  const assigned = item.binding.role
    ? t(waits.bound_role, { role: item.binding.role })
    : item.binding.user
      ? t(keys.workflows.approve.assigned_you)
      : t(waits.bound_anyone);
  return (
    <TableRow>
      <TableCell className="align-top">
        <span className="font-mono font-medium">{item.workflow}</span>
        <span className="ml-1.5 text-xs text-muted-foreground">
          {t(keys.workflows.run.version_short, { version: item.version })}
        </span>
        {canView && (
          <div>
            <Link href={runUrl(item.run_id)} className="text-xs underline">
              {t(keys.workflows.approve.view_run)}
            </Link>
          </div>
        )}
      </TableCell>
      <TableCell className="align-top font-mono text-xs">{item.wait}</TableCell>
      <TableCell className="align-top text-sm">{formatTime(item.created_at)}</TableCell>
      <TableCell className="align-top text-sm">
        {item.expires_at ? formatTime(item.expires_at) : t(waits.no_deadline)}
      </TableCell>
      <TableCell className="align-top text-sm">{assigned}</TableCell>
      <TableCell className="align-top">
        <div className="space-y-2">
          <Textarea
            id={id}
            aria-label={t(waits.note)}
            value={note}
            maxLength={MAX_NOTE_LENGTH}
            onChange={(e) => setNote(e.target.value)}
            rows={2}
          />
          <div className="flex gap-2">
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
        </div>
      </TableCell>
    </TableRow>
  );
}

import { Button } from '@simple-module-py/ui/components/ui/button';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { useId, useState } from 'react';

import type { Notice, RunAction } from '../hooks/useRunAction';
import { type ResumeOutcome, resumeWait } from '../utils/api';
import { keys, translate, useT } from '../utils/i18n';

/** The server caps a resume note at this many characters. */
export const MAX_NOTE_LENGTH = 2000;

const copy = keys.workflows.waits;

export function outcomeNotice({ result }: { result: ResumeOutcome }): Notice {
  if (result === 'not_found') {
    return { tone: 'error', text: translate(keys.workflows.actions.wait_closed) };
  }
  if (result === 'not_ready') {
    return { tone: 'info', text: translate(keys.workflows.approve.not_ready_title) };
  }
  return { tone: 'info', text: translate(result === 'delivered' ? copy.delivered : copy.pending) };
}

interface ApproveFormProps {
  runId: string;
  wait: string;
  action: RunAction;
}

/** Approve or reject one human wait, with an optional note. */
export function ApproveForm({ runId, wait, action }: ApproveFormProps) {
  const { t } = useT();
  const id = useId();
  const [note, setNote] = useState('');

  const answer = (approved: boolean) =>
    action.perform(() => resumeWait(runId, wait, approved, note.trim()), outcomeNotice);

  return (
    <div className="mt-3 space-y-2">
      <Label htmlFor={id}>{t(copy.note)}</Label>
      <Textarea
        id={id}
        value={note}
        maxLength={MAX_NOTE_LENGTH}
        onChange={(e) => setNote(e.target.value)}
        rows={2}
      />
      <div className="flex gap-2">
        <Button type="button" disabled={action.busy} onClick={() => answer(true)}>
          {t(copy.approve)}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={action.busy}
          onClick={() => answer(false)}
        >
          {t(copy.reject)}
        </Button>
      </div>
    </div>
  );
}

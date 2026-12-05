import { Label } from '@simple-module-py/ui/components/ui/label';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { useId } from 'react';

import { keys, useT } from '../utils/i18n';
import { MAX_NOTE_LENGTH } from '../utils/labels';

export { MAX_NOTE_LENGTH };

interface NoteFieldProps {
  value: string;
  onChange: (value: string) => void;
  /** Show the visible label (the inbox row keeps it as an `aria-label` only). */
  showLabel?: boolean;
  rows?: number;
  className?: string;
}

/** The optional note on an answer: a textarea with a `n / 2000` counter. */
export function NoteField({
  value,
  onChange,
  showLabel = true,
  rows = 2,
  className,
}: NoteFieldProps) {
  const { t } = useT();
  const id = useId();
  const copy = keys.workflows.waits;
  return (
    <div className={className}>
      {showLabel && <Label htmlFor={id}>{t(copy.note)}</Label>}
      <Textarea
        id={id}
        aria-label={showLabel ? undefined : t(copy.note)}
        value={value}
        maxLength={MAX_NOTE_LENGTH}
        onChange={(e) => onChange(e.target.value)}
        rows={rows}
      />
      <p className="mt-1 text-right text-xs tabular-nums text-muted-foreground">
        {t(copy.note_count, { count: value.length, max: MAX_NOTE_LENGTH })}
      </p>
    </div>
  );
}

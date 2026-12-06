import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { cn } from '@simple-module-py/ui/lib/utils';

import { useT } from '../utils/i18n';
import { STATUS_LABEL, STATUS_TONE, type Tone } from '../utils/labels';
import type { RunStatus } from '../utils/types';

const TONE_CLASS: Record<Tone, string> = {
  neutral: 'border-border bg-muted text-muted-foreground',
  active: 'border-blue-200 bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300',
  good: 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300',
  bad: 'border-red-200 bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300',
};

/** The amber "Stuck" badge; `count` appends how many runs are stuck. */
export function StuckBadge({ count }: { count?: number }) {
  const { t } = useT();
  return (
    <Badge
      variant="outline"
      className="border-amber-300 bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
    >
      {t(STATUS_LABEL.stuck)}
      {count === undefined ? '' : ` ${count}`}
    </Badge>
  );
}

export function RunStatusBadge({ status, stuck = false }: { status: RunStatus; stuck?: boolean }) {
  const { t } = useT();
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Badge variant="outline" className={cn(TONE_CLASS[STATUS_TONE[status]])}>
        {t(STATUS_LABEL[status])}
      </Badge>
      {stuck && <StuckBadge />}
    </span>
  );
}

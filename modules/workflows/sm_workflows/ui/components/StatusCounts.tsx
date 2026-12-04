import { cn } from '@simple-module-py/ui/lib/utils';

import { keys, useT } from '../utils/i18n';
import { STATUS_LABEL } from '../utils/labels';
import { RUN_STATUSES, type RunCounts, type StatusFilter } from '../utils/types';

const FILTERS: readonly StatusFilter[] = [...RUN_STATUSES, 'stuck'];

interface StatusCountsProps {
  counts: RunCounts;
  active: StatusFilter | null;
  onSelect: (status: StatusFilter | null) => void;
}

/** One card per status; clicking filters the list, clicking the active card clears it. */
export function StatusCounts({ counts, active, onSelect }: StatusCountsProps) {
  const { t } = useT();
  return (
    <section
      aria-label={t(keys.workflows.runs.counts_label)}
      data-testid="run-counts"
      className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8"
    >
      {FILTERS.map((status) => {
        const selected = active === status;
        const warn = status === 'stuck' || status === 'failed';
        return (
          <button
            key={status}
            type="button"
            data-status={status}
            aria-pressed={selected}
            onClick={() => onSelect(selected ? null : status)}
            className={cn(
              'rounded-lg border bg-card px-3 py-2.5 text-left transition-colors hover:bg-accent',
              selected && 'border-primary ring-2 ring-primary/30',
              warn && counts[status] > 0 && 'border-amber-300',
            )}
          >
            <span className="block text-xs font-medium text-muted-foreground">
              {t(STATUS_LABEL[status])}
            </span>
            <span className="mt-1 block text-2xl font-semibold tabular-nums">{counts[status]}</span>
          </button>
        );
      })}
    </section>
  );
}

import { keys, useT } from '../utils/i18n';
import { RUN_STATUSES, type RunStatus } from '../utils/types';
import { RunStatusBadge, StuckBadge } from './RunStatusBadge';

/** The non-zero status counts of one workflow, plus how many are stuck. */
export function DefinitionCounts({
  counts,
  stuck,
}: {
  counts: Partial<Record<RunStatus, number>>;
  stuck: number;
}) {
  const { t } = useT();
  const present = RUN_STATUSES.filter((status) => (counts[status] ?? 0) > 0);
  if (present.length === 0) {
    return <span className="text-muted-foreground">{t(keys.workflows.definitions.no_runs)}</span>;
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {present.map((status) => (
        <span key={status} className="inline-flex items-center gap-1">
          <RunStatusBadge status={status} />
          <span className="text-xs tabular-nums">{counts[status]}</span>
        </span>
      ))}
      {stuck > 0 && <StuckBadge count={stuck} />}
    </span>
  );
}

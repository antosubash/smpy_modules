import { Link } from '@inertiajs/react';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@simple-module-py/ui/components/ui/table';
import { useFormatTime } from '../hooks/useFormatTime';
import { runUrl } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { RunRow } from '../utils/types';
import { RunStatusBadge } from './RunStatusBadge';

export function RunsTable({ runs }: { runs: RunRow[] }) {
  const { t } = useT();
  const formatTime = useFormatTime();
  const copy = keys.workflows.runs;
  return (
    <div className="max-w-full overflow-x-auto rounded-lg border">
      <Table aria-label={t(keys.workflows.page.runs_title)}>
        <TableHeader>
          <TableRow>
            <TableHead>{t(copy.col_name)}</TableHead>
            <TableHead>{t(copy.col_status)}</TableHead>
            <TableHead>{t(copy.col_started)}</TableHead>
            <TableHead>{t(copy.col_updated)}</TableHead>
            <TableHead>{t(copy.col_initiator)}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.length === 0 ? (
            <TableRow>
              <TableCell colSpan={5} className="py-8 text-center text-muted-foreground">
                {t(copy.empty)}
              </TableCell>
            </TableRow>
          ) : (
            runs.map((run) => (
              <TableRow key={run.id}>
                <TableCell>
                  <Link href={runUrl(run.id)} className="font-mono font-medium hover:underline">
                    {run.name}
                  </Link>
                  <span className="ml-1.5 text-xs text-muted-foreground">
                    {t(keys.workflows.run.version_short, { version: run.version })}
                  </span>
                </TableCell>
                <TableCell>
                  <RunStatusBadge status={run.status} stuck={run.stuck} />
                </TableCell>
                <TableCell className="text-sm">{formatTime(run.created_at)}</TableCell>
                <TableCell className="text-sm">{formatTime(run.updated_at)}</TableCell>
                <TableCell className="font-mono text-xs">
                  {run.initiator_name ?? run.initiator_user_id ?? t(copy.system)}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </div>
  );
}

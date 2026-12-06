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
import { runsByNameUrl, runUrl } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { DefinitionRow } from '../utils/types';
import { DefinitionCounts } from './DefinitionCounts';

export function DefinitionsTable({ rows }: { rows: DefinitionRow[] }) {
  const { t } = useT();
  const formatTime = useFormatTime();
  const copy = keys.workflows.definitions;
  return (
    <div className="max-w-full overflow-x-auto rounded-lg border">
      <Table aria-label={t(copy.title)}>
        <TableHeader>
          <TableRow>
            <TableHead>{t(copy.col_name)}</TableHead>
            <TableHead>{t(copy.col_version)}</TableHead>
            <TableHead>{t(copy.col_previous)}</TableHead>
            <TableHead>{t(copy.col_input)}</TableHead>
            <TableHead>{t(copy.col_runs)}</TableHead>
            <TableHead>{t(copy.col_last_failure)}</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.name}>
              <TableCell className="font-mono text-sm">{row.name}</TableCell>
              <TableCell>{t(keys.workflows.run.version_short, { version: row.version })}</TableCell>
              <TableCell>
                {row.previous_versions.length > 0
                  ? row.previous_versions
                      .map((v) => t(keys.workflows.run.version_short, { version: v }))
                      .join(', ')
                  : t(copy.no_previous)}
              </TableCell>
              <TableCell className="font-mono text-xs">{row.input_model}</TableCell>
              <TableCell>
                <DefinitionCounts counts={row.counts} stuck={row.stuck} />
              </TableCell>
              <TableCell className="max-w-xs text-sm">
                {row.last_failure ? (
                  <Link
                    href={runUrl(row.last_failure.run_id)}
                    className="block underline underline-offset-2"
                  >
                    <span className="block truncate">{row.last_failure.message}</span>
                    <span className="text-xs text-muted-foreground">
                      {formatTime(row.last_failure.at)}
                    </span>
                  </Link>
                ) : (
                  <span className="text-muted-foreground">{t(copy.no_failure)}</span>
                )}
              </TableCell>
              <TableCell>
                <Link
                  href={runsByNameUrl(row.name)}
                  className="text-sm underline underline-offset-2"
                >
                  {t(copy.view_runs)}
                </Link>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

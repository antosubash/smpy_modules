/**
 * Workflow definitions (`/admin/workflows/definitions`, Inertia page `Workflows/Definitions`):
 * each registered workflow with this workspace's run counts, and the names that have runs but
 * no registered definition.
 */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@simple-module-py/ui/components/ui/table';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';

import { DefinitionCounts } from '../ui/components/DefinitionCounts';
import { DefinitionsTable } from '../ui/components/DefinitionsTable';
import { runsByNameUrl } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { DefinitionsProps } from '../ui/utils/types';

function Definitions({ definitions, orphans }: DefinitionsProps) {
  const { t } = useT();
  const copy = keys.workflows.definitions;
  return (
    <>
      <Head title={t(keys.workflows.page.definitions_title)} />
      <PageShell title={t(copy.title)} description={t(copy.subtitle)}>
        <div className="space-y-8">
          {definitions.length === 0 ? (
            <p className="rounded-lg border p-8 text-center text-sm text-muted-foreground">
              {t(copy.empty)}
            </p>
          ) : (
            <DefinitionsTable rows={definitions} />
          )}
          {orphans.length > 0 && (
            <section className="space-y-2">
              <h2 className="text-base font-semibold">{t(copy.orphans_title)}</h2>
              <p className="text-sm text-muted-foreground">{t(copy.orphans_hint)}</p>
              <div className="max-w-full overflow-x-auto rounded-lg border">
                <Table aria-label={t(copy.orphans_title)}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t(copy.col_name)}</TableHead>
                      <TableHead>{t(copy.col_runs)}</TableHead>
                      <TableHead />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {orphans.map((row) => (
                      <TableRow key={row.name}>
                        <TableCell className="font-mono text-sm">{row.name}</TableCell>
                        <TableCell>
                          <DefinitionCounts counts={row.counts} stuck={row.stuck} />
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
            </section>
          )}
        </div>
      </PageShell>
    </>
  );
}

Definitions.layout = [AuthenticatedLayout];
export default Definitions;

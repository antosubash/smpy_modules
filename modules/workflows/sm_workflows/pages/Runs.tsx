/** Admin list of workflow runs (`/admin/workflows/`, Inertia page `Workflows/Runs`). */

import { Head, Link, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { useRef, useState } from 'react';

import { DemoStartedDialog } from '../ui/components/DemoStartedDialog';
import { RunsFilterBar } from '../ui/components/RunsFilterBar';
import { RunsTable } from '../ui/components/RunsTable';
import { StatusCounts } from '../ui/components/StatusCounts';
import { DEFINITIONS_URL, RUNS_URL, runsQuery, type StartedDemo, startDemo } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { RunsFilters, RunsProps } from '../ui/utils/types';

function visit(filters: RunsFilters, page = 1): void {
  router.get(RUNS_URL, runsQuery(filters, page), { preserveScroll: true });
}

function Runs({ runs, counts, filters, definitions, page, pages, total, can }: RunsProps) {
  const { t } = useT();
  const copy = keys.workflows.runs;
  const [starting, setStarting] = useState(false);
  const [started, setStarted] = useState<StartedDemo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false); // a second click before the re-render disables the button

  async function onStartDemo() {
    if (inFlight.current) return;
    inFlight.current = true;
    setStarting(true);
    setError(null);
    const result = await startDemo();
    inFlight.current = false;
    setStarting(false);
    if (result.ok) {
      // Stay here: the link is what the person needs. Refresh the list behind the dialog.
      setStarted(result.data);
      router.reload();
    } else setError(t(copy.start_demo_failed));
  }

  return (
    <>
      <Head title={t(keys.workflows.page.runs_title)} />
      <PageShell
        title={t(keys.workflows.page.runs_title)}
        description={t(keys.workflows.page.runs_subtitle)}
        actions={
          <div className="flex items-center gap-2">
            <Button asChild variant="outline">
              <Link href={DEFINITIONS_URL}>{t(copy.definitions_link)}</Link>
            </Button>
            {can.startDemo && (
              <Button type="button" onClick={onStartDemo} disabled={starting}>
                {t(copy.start_demo)}
              </Button>
            )}
          </div>
        }
      >
        <div className="space-y-5">
          {error && (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
            >
              {error}
            </p>
          )}
          <StatusCounts
            counts={counts}
            active={filters.status}
            onSelect={(status) => visit({ ...filters, status })}
          />
          <RunsFilterBar filters={filters} definitions={definitions} onChange={visit} />
          <RunsTable runs={runs} />
          <div className="flex items-center justify-between gap-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => visit(filters, page - 1)}
            >
              {t(copy.prev_page)}
            </Button>
            <span className="text-xs text-muted-foreground">
              {t(copy.page_indicator, { page, pages, total })}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page >= pages}
              onClick={() => visit(filters, page + 1)}
            >
              {t(copy.next_page)}
            </Button>
          </div>
        </div>
      </PageShell>
      {started && (
        <DemoStartedDialog
          runId={started.run_id}
          approvalPath={started.approval_path}
          onClose={() => setStarted(null)}
        />
      )}
    </>
  );
}

Runs.layout = [AdminLayout];
export default Runs;

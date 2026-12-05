/**
 * "My approvals" (`/admin/workflows/inbox`, Inertia page `Workflows/Inbox`): the open waits
 * this user may answer. Any signed-in user may open it; the server lists only their waits.
 */

import { Head, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@simple-module-py/ui/components/ui/table';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { cn } from '@simple-module-py/ui/lib/utils';
import { useRef, useState } from 'react';

import { InboxRow } from '../ui/components/InboxRow';
import { INBOX_URL, inboxResume } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { InboxItem, InboxProps } from '../ui/utils/types';

type Notice = { tone: 'info' | 'error'; text: string };

/** What a reload refreshes: the list, not the layout or the page chrome. */
const LIST_PROPS = ['items', 'page', 'pages', 'total'];

function visit(page: number): void {
  router.get(INBOX_URL, { page: String(page) }, { preserveScroll: true });
}

function Inbox({ items, page, pages, total, can }: InboxProps) {
  const { t } = useT();
  const copy = keys.workflows.inbox;
  const waits = keys.workflows.waits;
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const inFlight = useRef(false); // a second click before the re-render disables the buttons

  async function answer(item: InboxItem, approved: boolean, note: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    const result = await inboxResume(item.run_id, item.wait, approved, note);
    inFlight.current = false;
    setBusy(false);
    if (!result.ok) {
      setNotice({ tone: 'error', text: t(keys.workflows.actions.failed) });
      return;
    }
    if (result.data.result === 'not_found') {
      setNotice({ tone: 'error', text: t(keys.workflows.actions.wait_closed) });
    } else {
      setNotice({
        tone: 'info',
        text: t(result.data.result === 'delivered' ? waits.delivered : waits.pending),
      });
    }
    // The answered row leaves the list (a closed wait too): refresh it either way.
    router.reload({ only: LIST_PROPS });
  }

  return (
    <>
      <Head title={t(keys.workflows.page.inbox_title)} />
      <PageShell title={t(copy.title)} description={t(copy.subtitle)}>
        <div className="space-y-5">
          {notice && (
            <p
              role={notice.tone === 'error' ? 'alert' : 'status'}
              className={cn(
                'rounded-md border p-3 text-sm',
                notice.tone === 'error'
                  ? 'border-destructive/40 bg-destructive/10 text-destructive'
                  : 'border-primary/30 bg-primary/5',
              )}
            >
              {notice.text}
            </p>
          )}
          <div className="max-w-full overflow-x-auto rounded-lg border">
            <Table aria-label={t(copy.title)}>
              <TableHeader>
                <TableRow>
                  <TableHead>{t(copy.col_workflow)}</TableHead>
                  <TableHead>{t(copy.col_wait)}</TableHead>
                  <TableHead>{t(copy.col_started)}</TableHead>
                  <TableHead>{t(copy.col_expires)}</TableHead>
                  <TableHead>{t(copy.col_assigned)}</TableHead>
                  <TableHead>{t(copy.col_answer)}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={6} className="py-8 text-center text-muted-foreground">
                      {t(copy.empty)}
                    </TableCell>
                  </TableRow>
                ) : (
                  items.map((item) => (
                    <InboxRow
                      key={`${item.run_id}/${item.wait}`}
                      item={item}
                      canView={can.view}
                      busy={busy}
                      onAnswer={answer}
                    />
                  ))
                )}
              </TableBody>
            </Table>
          </div>
          <div className="flex items-center justify-between gap-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => visit(page - 1)}
            >
              {t(keys.workflows.runs.prev_page)}
            </Button>
            <span className="text-xs text-muted-foreground">
              {t(copy.page_indicator, { page, pages, total })}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page >= pages}
              onClick={() => visit(page + 1)}
            >
              {t(keys.workflows.runs.next_page)}
            </Button>
          </div>
        </div>
      </PageShell>
    </>
  );
}

Inbox.layout = [AuthenticatedLayout];
export default Inbox;

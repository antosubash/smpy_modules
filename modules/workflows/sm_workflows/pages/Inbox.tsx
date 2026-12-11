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
import { useEffect, useRef, useState } from 'react';

import { outcomeNotice } from '../ui/components/ApproveForm';
import { InboxRow } from '../ui/components/InboxRow';
import { NoticeBanner } from '../ui/components/NoticeBanner';
import type { Notice } from '../ui/hooks/useRunAction';
import { INBOX_URL, inboxResume } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import { answerErrorKey, MAX_NOTE_LENGTH } from '../ui/utils/labels';
import type { InboxItem, InboxProps } from '../ui/utils/types';

/** What a reload refreshes: the list, not the layout or the page chrome. */
const LIST_PROPS = ['items', 'page', 'pages', 'total'];

function rowKey(item: InboxItem): string {
  return `${item.run_id}/${item.wait}`;
}

function visit(page: number): void {
  router.get(INBOX_URL, { page: String(page) }, { preserveScroll: true });
}

function Inbox({ items, page, pages, total, can }: InboxProps) {
  const { t } = useT();
  const copy = keys.workflows.inbox;
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [rowError, setRowError] = useState<{ key: string; text: string } | null>(null);
  const inFlight = useRef(false); // a second click before the re-render disables the buttons
  const listGen = useRef(0);

  // Clear stale row errors and ignore in-flight failures from an older list snapshot.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset whenever the server delivers a new items array
  useEffect(() => {
    listGen.current += 1;
    setRowError(null);
  }, [items]);

  async function answer(item: InboxItem, approved: boolean, note: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    const gen = listGen.current;
    setBusy(true);
    setNotice(null);
    setRowError(null);
    const result = await inboxResume(item.run_id, item.wait, approved, note);
    inFlight.current = false;
    setBusy(false);
    if (!result.ok) {
      if (listGen.current === gen) {
        setRowError({
          key: rowKey(item),
          text: t(answerErrorKey(result.status), { max: MAX_NOTE_LENGTH }),
        });
      }
      return;
    }
    setNotice(outcomeNotice({ result: result.data.result }));
    // The answered row leaves the list (a closed wait too): refresh it either way.
    router.reload({ only: LIST_PROPS });
  }

  return (
    <>
      <Head title={t(keys.workflows.page.inbox_title)} />
      <PageShell title={t(copy.title)} description={t(copy.subtitle)}>
        <div className="space-y-5">
          {notice && <NoticeBanner notice={notice} />}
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
                  items.map((item) => {
                    const key = rowKey(item);
                    return (
                      <InboxRow
                        key={key}
                        item={item}
                        canView={can.view}
                        busy={busy}
                        error={rowError?.key === key ? rowError.text : null}
                        onAnswer={answer}
                      />
                    );
                  })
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

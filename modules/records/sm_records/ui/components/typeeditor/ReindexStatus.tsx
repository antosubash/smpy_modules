import { router } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { useEffect, useRef, useState } from 'react';
import {
  RECORDS_TYPE_CHANNEL,
  useFallbackPoll,
  useRecordsRealtime,
} from '../../hooks/useRecordsRealtime';
import { reindexType } from '../../utils/api';
import { keys, useT } from '../../utils/i18n';
import type { TypeRead } from '../../utils/types';
import { formatDateTime } from '../../utils/values';
import { pendingEntries, type ReindexPendingEntry, shouldPoll } from './reindexPending';

const REINDEX_ONLY = ['type'];

/**
 * `type.reindex_pending` as a live notice (design §8.5/§8.9): a schema
 * change that moved an indexed field between index tables, or changed
 * `display_field`, leaves that field (or `"*"` — the whole type)
 * unfilterable until the background reindex finishes. Subscribes to the
 * type's realtime invalidation channel while anything is pending and falls
 * back to a slow `router.reload({ only: ['type'] })` poll when realtime is
 * unavailable or disconnected — stopping the moment `reindex_pending` clears.
 *
 * `type` is the caller's own up-to-date snapshot, not a copy frozen at
 * mount: `router.reload` only refreshes the Inertia prop upstream, so
 * `TypeEditor` keeps its `current` state (what it passes here) in sync with
 * that prop (F4) — otherwise `entries` never empties and the banner outlives
 * the rebuild.
 */
export function ReindexStatus({ type }: { type: TypeRead }) {
  const entries = pendingEntries(type.reindex_pending);
  if (!shouldPoll(entries)) return null;
  return <ActiveReindexStatus type={type} entries={entries} />;
}

function ActiveReindexStatus({
  type,
  entries,
}: {
  type: TypeRead;
  entries: ReindexPendingEntry[];
}) {
  const { t, locale } = useT();
  const [pending, setPending] = useState(false);
  const isRealtimeOpen = useRecordsRealtime(RECORDS_TYPE_CHANNEL, type.key, REINDEX_ONLY);
  const reconciledRef = useRef(false);

  // Reconcile once when the stream first opens: a fast deferred rebuild can
  // finish between the initial SSR snapshot and the SSE subscription handshake.
  useEffect(() => {
    if (!isRealtimeOpen || reconciledRef.current) return;
    reconciledRef.current = true;
    router.reload({ only: REINDEX_ONLY });
  }, [isRealtimeOpen]);

  useFallbackPoll(true, isRealtimeOpen, () => {
    router.reload({ only: REINDEX_ONLY });
  });

  const triggerReindex = async () => {
    setPending(true);
    try {
      await reindexType(type.key);
      router.reload({ only: REINDEX_ONLY });
    } finally {
      setPending(false);
    }
  };

  return (
    <div
      data-testid="records-reindex-status"
      className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-blue-500/50 bg-blue-500/10 p-3 text-sm"
    >
      <div>
        <p className="font-medium">{t(keys.records.type_editor.reindex.notice)}</p>
        <ul className="mt-1 space-y-0.5">
          {entries.map((entry) => (
            <li key={entry.key}>
              {entry.wholeType ? t(keys.records.type_editor.reindex.whole_type) : entry.key}
              {' — '}
              {t(keys.records.type_editor.reindex.since, {
                // The raw ISO string used to be printed here while every
                // other timestamp in the module goes through the viewer's
                // own locale (R11).
                time: formatDateTime(entry.since, locale),
              })}
            </li>
          ))}
        </ul>
      </div>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={pending}
        onClick={() => void triggerReindex()}
      >
        {pending
          ? t(keys.records.type_editor.reindex.scheduling)
          : t(keys.records.type_editor.reindex.reindex_now)}
      </Button>
    </div>
  );
}

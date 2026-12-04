/** Collapsible admin-only panel showing index stats, outbox depth, and reindex/pause controls. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { ChevronDown, ChevronRight, Pause, Play, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';

import { getIndexStatus, setIndexingPaused, triggerReindex } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { IndexStatus } from '../utils/types';

export interface IndexStatusPanelProps {
  csrfToken?: string;
  initialPaused: boolean;
  initialSemanticEnabled: boolean;
  onStatusRefresh?: () => void;
}

export function IndexStatusPanel({
  csrfToken,
  initialPaused,
  initialSemanticEnabled,
  onStatusRefresh,
}: IndexStatusPanelProps) {
  const { t } = useT();
  const copy = keys.search.admin;
  const [open, setOpen] = useState(true);
  const [status, setStatus] = useState<IndexStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [busyReindex, setBusyReindex] = useState(false);
  const [busyPause, setBusyPause] = useState(false);

  const loadStatus = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const data = await getIndexStatus(signal);
        setStatus(data);
        setError(null);
      } catch (err) {
        if ((err as { name?: string })?.name === 'AbortError') return;
        setError(t(copy.status_error));
      }
    },
    [copy.status_error, t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadStatus(controller.signal);
    return () => controller.abort();
  }, [loadStatus]);

  const paused = status ? status.indexing_paused : initialPaused;
  const semanticEnabled = status ? status.semantic_enabled : initialSemanticEnabled;

  const handleTogglePause = async () => {
    setBusyPause(true);
    setFeedback(null);
    setError(null);
    try {
      const res = await setIndexingPaused(csrfToken, !paused);
      setStatus((prev) => (prev ? { ...prev, indexing_paused: res.indexing_paused } : prev));
      void loadStatus();
    } catch {
      setError(t(copy.pause_error));
    } finally {
      setBusyPause(false);
    }
  };

  const handleReindex = async () => {
    setBusyReindex(true);
    setFeedback(null);
    setError(null);
    try {
      await triggerReindex(csrfToken);
      setFeedback(t(copy.reindex_queued));
      await loadStatus();
      onStatusRefresh?.();
    } catch {
      setError(t(copy.reindex_error));
    } finally {
      setBusyReindex(false);
    }
  };

  return (
    <section
      className="rounded-lg border bg-card text-card-foreground"
      data-testid="search-index-status-panel"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <button
          type="button"
          className="flex items-center gap-2 text-sm font-medium"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
        >
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          <span>{t(copy.index_status_title)}</span>
        </button>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
              paused
                ? 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200'
                : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200'
            }`}
          >
            {paused ? t(copy.indexing_paused) : t(copy.indexing_active)}
          </span>
          <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs text-muted-foreground">
            {semanticEnabled ? t(copy.semantic_on) : t(copy.semantic_off)}
          </span>
        </div>
      </div>

      {open && (
        <div className="space-y-4 border-t px-4 py-4">
          {error && (
            <p className="text-sm text-destructive" role="alert">
              {error}
            </p>
          )}
          {feedback && (
            <p className="text-sm text-emerald-700 dark:text-emerald-300" role="status">
              {feedback}
            </p>
          )}

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <Metric label={t(copy.total_docs)} value={status?.total_documents ?? 0} />
            <Metric label={t(copy.public_docs)} value={status?.public_documents ?? 0} />
            <Metric label={t(copy.embedded_docs)} value={status?.embedded_documents ?? 0} />
            <Metric label={t(copy.pending_outbox)} value={status?.pending_outbox ?? 0} />
            <Metric label={t(copy.failed_outbox)} value={status?.failed_outbox ?? 0} />
          </div>

          {status && status.sources.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {status.sources.map((src) => (
                <span
                  key={src.source_id}
                  className="inline-flex items-center gap-1.5 rounded-md border bg-muted/40 px-2.5 py-1 text-xs"
                >
                  <span className="font-medium">{src.label}</span>
                  <span className="text-muted-foreground">{src.count}</span>
                </span>
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">{t(copy.no_sources)}</p>
          )}

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busyPause}
              onClick={() => void handleTogglePause()}
              data-testid="search-pause-toggle"
            >
              {paused ? (
                <Play className="mr-1.5 h-3.5 w-3.5" />
              ) : (
                <Pause className="mr-1.5 h-3.5 w-3.5" />
              )}
              {paused ? t(copy.resume_indexing) : t(copy.pause_indexing)}
            </Button>

            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busyReindex}
              onClick={() => void handleReindex()}
              data-testid="search-reindex-button"
            >
              <RefreshCw className={`mr-1.5 h-3.5 w-3.5 ${busyReindex ? 'animate-spin' : ''}`} />
              {busyReindex ? t(copy.reindexing) : t(copy.reindex_all)}
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-md border bg-background px-3 py-2">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-lg font-semibold tabular-nums">{value}</div>
    </div>
  );
}

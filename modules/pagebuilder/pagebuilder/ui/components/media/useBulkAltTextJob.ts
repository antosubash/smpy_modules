import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';

import { useBulkAltTextRealtime } from '../../hooks/useBulkAltTextRealtime';
import { keys, useT } from '../../utils/i18n';
import {
  type BulkAltTextJobRead,
  getBulkSuggestAltText,
  startBulkSuggestAltText,
  updateAsset,
} from '../../utils/mediaApi';
import { type EditableAltTextItem, toAiErrorInput, toEditableItems } from './aiBulkAltTextList';

const POLL_INTERVAL_MS = 1500;

export function useBulkAltTextJob(
  defaultLocale: string,
  folder: string | null | undefined,
  onApplied: () => void,
) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [locale, setLocale] = useState(defaultLocale);
  const [job, setJob] = useState<BulkAltTextJobRead | null>(null);
  const [items, setItems] = useState<EditableAltTextItem[]>([]);
  const [starting, setStarting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [pollFailed, setPollFailed] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const sessionRef = useRef(0);
  const isRealtimeOpenRef = useRef(false);

  const activeJobId =
    job && (job.status === 'queued' || job.status === 'running') ? job.job_id : null;

  useEffect(() => {
    setLocale(defaultLocale);
  }, [defaultLocale]);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const stopPolling = useCallback(() => {
    clearPollTimer();
    abortRef.current?.abort();
    abortRef.current = null;
  }, [clearPollTimer]);

  useEffect(
    () => () => {
      sessionRef.current += 1;
      stopPolling();
    },
    [stopPolling],
  );

  const pollJob = useCallback(
    async (jobId: string, session: number) => {
      clearPollTimer();
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setPollFailed(false);
      try {
        const next = await getBulkSuggestAltText(jobId, controller.signal);
        if (controller.signal.aborted || sessionRef.current !== session) return;
        setJob(next);
        if (next.status === 'queued' || next.status === 'running') {
          if (!isRealtimeOpenRef.current) {
            pollTimerRef.current = setTimeout(() => void pollJob(jobId, session), POLL_INTERVAL_MS);
          }
        } else {
          setItems(toEditableItems(next.suggestions));
          if (next.error) setError(next.error);
        }
      } catch (err) {
        if (controller.signal.aborted || sessionRef.current !== session) return;
        setPollFailed(true);
        setError(toAiErrorInput(err));
      }
    },
    [clearPollTimer],
  );

  const isRealtimeOpen = useBulkAltTextRealtime(activeJobId, () => {
    if (activeJobId) void pollJob(activeJobId, sessionRef.current);
  });
  isRealtimeOpenRef.current = isRealtimeOpen;

  useEffect(() => {
    if (!activeJobId || pollFailed) return;
    if (isRealtimeOpen) {
      clearPollTimer();
      return;
    }
    if (pollTimerRef.current === null) {
      const session = sessionRef.current;
      pollTimerRef.current = setTimeout(() => void pollJob(activeJobId, session), POLL_INTERVAL_MS);
    }
  }, [activeJobId, isRealtimeOpen, pollFailed, clearPollTimer, pollJob]);

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      sessionRef.current += 1;
      stopPolling();
      setJob(null);
      setItems([]);
      setError(null);
      setPollFailed(false);
      setStarting(false);
      setSaving(false);
    }
    setOpen(next);
  };

  const handleStart = async () => {
    stopPolling();
    const session = ++sessionRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setStarting(true);
    setPollFailed(false);
    setError(null);
    setItems([]);
    try {
      const started = await startBulkSuggestAltText(
        { locale, folder: folder === null ? undefined : folder },
        controller.signal,
      );
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setJob(started);
      if (started.status === 'queued' || started.status === 'running') {
        if (!isRealtimeOpenRef.current) {
          pollTimerRef.current = setTimeout(
            () => void pollJob(started.job_id, session),
            POLL_INTERVAL_MS,
          );
        }
      } else {
        setItems(toEditableItems(started.suggestions));
        if (started.error) setError(started.error);
      }
    } catch (err) {
      if (controller.signal.aborted || sessionRef.current !== session) return;
      setError(toAiErrorInput(err));
    } finally {
      if (sessionRef.current === session) setStarting(false);
    }
  };

  const handleRetryPoll = () => {
    if (!job) return;
    setError(null);
    void pollJob(job.job_id, sessionRef.current);
  };

  const selectedItems = items.filter((it) => it.selected && it.draft.trim().length > 0);

  const handleApplySelected = async () => {
    if (selectedItems.length === 0) return;
    const session = sessionRef.current;
    setSaving(true);
    setError(null);
    let saved = 0;
    try {
      for (const item of selectedItems) {
        await updateAsset(item.asset_id, { alt_text: item.draft.trim() });
        saved += 1;
      }
      if (sessionRef.current !== session) return;
      toast.success(t(keys.pagebuilder.media_ai.saved_toast, { count: saved }));
      onApplied();
      handleOpenChange(false);
    } catch {
      if (sessionRef.current !== session) return;
      setError(t(keys.pagebuilder.media_ai.save_failed));
      if (saved > 0) onApplied();
    } finally {
      if (sessionRef.current === session) setSaving(false);
    }
  };

  return {
    open,
    setOpen,
    locale,
    setLocale,
    job,
    items,
    setItems,
    starting,
    saving,
    pollFailed,
    error,
    selectedItems,
    handleOpenChange,
    handleStart,
    handleRetryPoll,
    handleApplySelected,
  };
}

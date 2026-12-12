import { useCallback, useEffect, useRef, useState } from 'react';

import type { ArticleTranslateDraftSlotProps } from '../utils/aiSlots';
import { keys, useT } from '../utils/i18n';
import {
  type ArticleTranslationJobRead,
  getArticleTranslationJob,
  NewsTranslationApiError,
  startTranslateArticleDraft,
} from '../utils/translationApi';
import { REALTIME_RECONCILE_MS, useTranslationJobRealtime } from './useTranslationJobRealtime';

const DEFAULT_TRANSLATION_POLL_MS = 1000;

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === 'AbortError'
    : err instanceof Error && err.name === 'AbortError';
}

function toAiErrorInput(err: unknown, publishedMessage: string): unknown {
  if (err instanceof NewsTranslationApiError) {
    if (err.status === 409 && err.message === 'published_target') {
      return publishedMessage;
    }
    if (err.body && typeof err.body === 'object') {
      return { status: err.status, body: err.body };
    }
    return { status: err.status, detail: err.message, code: err.code };
  }
  return err;
}

export type UseArticleTranslationJobOptions = Omit<ArticleTranslateDraftSlotProps, 'targetLocale'>;

export function useArticleTranslationJob({
  articleId,
  sourceArticleId,
  expectedUpdatedAt,
  disabled = false,
  dirty = false,
  onTranslated,
  pollIntervalMs = DEFAULT_TRANSLATION_POLL_MS,
}: UseArticleTranslationJobOptions) {
  const { t } = useT();
  const copy = keys.news.translations;
  const [starting, setStarting] = useState(false);
  const [job, setJob] = useState<ArticleTranslationJobRead | null>(null);
  const [pollError, setPollError] = useState(false);
  const [readyToReload, setReadyToReload] = useState(false);
  const [aiError, setAiError] = useState<unknown>(null);

  const sessionRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlightRef = useRef(false);
  const isRealtimeOpenRef = useRef(false);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const onTranslatedRef = useRef(onTranslated);
  onTranslatedRef.current = onTranslated;

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const invalidate = useCallback(() => {
    sessionRef.current += 1;
    inFlightRef.current = false;
    clearTimer();
    abortRef.current?.abort();
    abortRef.current = null;
  }, [clearTimer]);

  // Invalidate any in-flight start/poll when the article changes or the component unmounts.
  // biome-ignore lint/correctness/useExhaustiveDependencies: articleId change must reset session state
  useEffect(() => {
    invalidate();
    setStarting(false);
    setJob(null);
    setPollError(false);
    setReadyToReload(false);
    setAiError(null);
    return () => invalidate();
  }, [articleId, invalidate]);

  const mapJobFailure = useCallback(
    (code: string | null, detail: string | null) => {
      if (code === 'conflict') return t(copy.ai_conflict);
      if (code === 'published_target') return t(copy.ai_published_target);
      return code ?? detail ?? 'ai_error';
    },
    [copy.ai_conflict, copy.ai_published_target, t],
  );

  const handleCompleted = useCallback(() => {
    if (dirtyRef.current) {
      setReadyToReload(true);
    } else {
      onTranslatedRef.current();
    }
  }, []);

  const pollDelay = useCallback(
    () =>
      isRealtimeOpenRef.current
        ? Math.max(pollIntervalMs * 10, REALTIME_RECONCILE_MS)
        : pollIntervalMs,
    [pollIntervalMs],
  );

  const pollOnce = useCallback(
    async (jobId: number, session: number) => {
      if (session !== sessionRef.current) return;
      clearTimer();
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      inFlightRef.current = true;
      try {
        const next = await getArticleTranslationJob(articleId, jobId, controller.signal);
        if (controller.signal.aborted || session !== sessionRef.current) return;
        setPollError(false);
        if (next.status === 'completed') {
          sessionRef.current += 1;
          setJob(null);
          setStarting(false);
          handleCompleted();
          return;
        }
        if (next.status === 'failed') {
          sessionRef.current += 1;
          setJob(null);
          setStarting(false);
          setAiError(mapJobFailure(next.error_code, next.error_detail));
          return;
        }
        setJob(next);
        clearTimer();
        timerRef.current = setTimeout(() => {
          timerRef.current = null;
          void pollOnce(jobId, session);
        }, pollDelay());
      } catch (err) {
        if (controller.signal.aborted || session !== sessionRef.current || isAbortError(err)) {
          return;
        }
        if (err instanceof NewsTranslationApiError && (err.status === 402 || err.status === 503)) {
          sessionRef.current += 1;
          setJob(null);
          setStarting(false);
          setAiError(toAiErrorInput(err, t(copy.ai_published_target)));
          return;
        }
        setPollError(true);
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
          inFlightRef.current = false;
        }
      }
    },
    [articleId, clearTimer, copy.ai_published_target, handleCompleted, mapJobFailure, pollDelay, t],
  );

  const activeJobId = job ? job.id : null;
  const isRealtimeOpen = useTranslationJobRealtime(activeJobId, () => {
    if (activeJobId !== null) void pollOnce(activeJobId, sessionRef.current);
  });
  isRealtimeOpenRef.current = isRealtimeOpen;

  useEffect(() => {
    if (activeJobId === null || pollError) {
      clearTimer();
      return;
    }
    if (inFlightRef.current) return;
    clearTimer();
    const session = sessionRef.current;
    const delay = isRealtimeOpen
      ? Math.max(pollIntervalMs * 10, REALTIME_RECONCILE_MS)
      : pollIntervalMs;
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      void pollOnce(activeJobId, session);
    }, delay);
  }, [activeJobId, isRealtimeOpen, pollError, clearTimer, pollIntervalMs, pollOnce]);

  const handleStart = async () => {
    if (disabled || dirty || starting || job !== null) return;
    invalidate();
    const session = sessionRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setStarting(true);
    setPollError(false);
    setReadyToReload(false);
    setAiError(null);

    try {
      const created = await startTranslateArticleDraft(
        articleId,
        {
          ...(sourceArticleId != null ? { source_article_id: sourceArticleId } : {}),
          ...(expectedUpdatedAt !== undefined ? { expected_updated_at: expectedUpdatedAt } : {}),
        },
        controller.signal,
      );
      if (controller.signal.aborted || session !== sessionRef.current) return;
      setStarting(false);
      if (created.status === 'completed') {
        sessionRef.current += 1;
        handleCompleted();
        return;
      }
      if (created.status === 'failed') {
        sessionRef.current += 1;
        setAiError(mapJobFailure(created.error_code, created.error_detail));
        return;
      }
      setJob(created);
    } catch (err) {
      if (controller.signal.aborted || session !== sessionRef.current || isAbortError(err)) return;
      setStarting(false);
      setAiError(toAiErrorInput(err, t(copy.ai_published_target)));
    }
  };

  const handleRetryPoll = () => {
    if (!job) return;
    clearTimer();
    inFlightRef.current = true;
    setPollError(false);
    void pollOnce(job.id, sessionRef.current);
  };

  return {
    starting,
    job,
    pollError,
    readyToReload,
    setReadyToReload,
    aiError,
    setAiError,
    handleStart,
    handleRetryPoll,
  };
}

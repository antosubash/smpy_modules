import { AiAssistButton, AiQuotaError, useAiStatus } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import type { PageTranslateDraftSlotProps } from '../../utils/aiSlots';
import { keys, useT } from '../../utils/i18n';
import {
  getTranslationJob,
  startTranslateDraft,
  TranslationApiError,
  type TranslationJobRead,
} from '../../utils/translationApi';

const DEFAULT_POLL_MS = 1000;

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === 'AbortError'
    : err instanceof Error && err.name === 'AbortError';
}

function toAiErrorInput(err: unknown, publishedMessage: string): unknown {
  if (err instanceof TranslationApiError) {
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

/**
 * Optional AI "Translate draft" control for PageBuilder sibling pages (#393).
 *
 * Registered into `aiSlots` by `pagebuilder/ai-extensions.ts` only when
 * `@simple-module-py/ai` is installed. Never auto-publishes and never discards
 * unsaved local edits.
 */
export function TranslateDraftControl({
  pageId,
  sourcePageId,
  expectedUpdatedAt,
  disabled = false,
  dirty = false,
  onTranslated,
  pollIntervalMs = DEFAULT_POLL_MS,
}: PageTranslateDraftSlotProps) {
  const { t } = useT();
  const copy = keys.pagebuilder.translations;
  const aiStatus = useAiStatus();
  const [starting, setStarting] = useState(false);
  const [job, setJob] = useState<TranslationJobRead | null>(null);
  const [pollError, setPollError] = useState(false);
  const [readyToReload, setReadyToReload] = useState(false);
  const [aiError, setAiError] = useState<unknown>(null);

  const sessionRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;

  const invalidate = useCallback(() => {
    sessionRef.current += 1;
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  // Invalidate any in-flight start/poll when the page changes or the panel closes/unmounts.
  // biome-ignore lint/correctness/useExhaustiveDependencies: pageId change must reset session state
  useEffect(() => {
    invalidate();
    setStarting(false);
    setJob(null);
    setPollError(false);
    setReadyToReload(false);
    setAiError(null);
    return () => invalidate();
  }, [pageId, invalidate]);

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
      onTranslated();
    }
  }, [onTranslated]);

  const pollOnce = useCallback(
    async (jobId: number, session: number) => {
      if (session !== sessionRef.current) return;
      const controller = new AbortController();
      abortRef.current = controller;
      try {
        const next = await getTranslationJob(pageId, jobId, controller.signal);
        if (session !== sessionRef.current) return;
        setPollError(false);
        if (next.status === 'completed') {
          setJob(null);
          setStarting(false);
          handleCompleted();
          return;
        }
        if (next.status === 'failed') {
          setJob(null);
          setStarting(false);
          setAiError(mapJobFailure(next.error_code, next.error_detail));
          return;
        }
        setJob(next);
        timerRef.current = setTimeout(() => {
          timerRef.current = null;
          void pollOnce(jobId, session);
        }, pollIntervalMs);
      } catch (err) {
        if (session !== sessionRef.current || isAbortError(err)) return;
        if (err instanceof TranslationApiError && (err.status === 402 || err.status === 503)) {
          setJob(null);
          setStarting(false);
          setAiError(toAiErrorInput(err, t(copy.ai_published_target)));
          return;
        }
        setPollError(true);
      }
    },
    [copy.ai_published_target, handleCompleted, mapJobFailure, pageId, pollIntervalMs, t],
  );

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
      const created = await startTranslateDraft(
        pageId,
        {
          ...(sourcePageId != null ? { source_page_id: sourcePageId } : {}),
          ...(expectedUpdatedAt !== undefined ? { expected_updated_at: expectedUpdatedAt } : {}),
        },
        controller.signal,
      );
      if (session !== sessionRef.current) return;
      setStarting(false);
      if (created.status === 'completed') {
        handleCompleted();
        return;
      }
      if (created.status === 'failed') {
        setAiError(mapJobFailure(created.error_code, created.error_detail));
        return;
      }
      setJob(created);
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        void pollOnce(created.id, session);
      }, pollIntervalMs);
    } catch (err) {
      if (session !== sessionRef.current || isAbortError(err)) return;
      setStarting(false);
      setAiError(toAiErrorInput(err, t(copy.ai_published_target)));
    }
  };

  const handleRetryPoll = () => {
    if (!job) return;
    setPollError(false);
    void pollOnce(job.id, sessionRef.current);
  };

  if (!aiStatus.chat) return null;

  const isRunning = starting || job !== null;
  const progressText = starting
    ? t(copy.ai_starting)
    : job
      ? t(copy.ai_progress, { completed: job.completed_chunks, total: job.total_chunks })
      : null;

  return (
    <div
      className="mt-3 space-y-2 rounded-md border bg-background p-3"
      data-testid="translate-draft-control"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          {dirty && !isRunning ? t(copy.ai_save_first) : t(copy.ai_draft_note)}
        </p>
        <AiAssistButton
          tier="chat"
          loading={isRunning}
          disabled={disabled || dirty}
          label={t(copy.ai_translate_draft)}
          onClick={() => void handleStart()}
          data-testid="translate-draft-button"
        />
      </div>

      {progressText && !pollError && (
        <p
          className="text-xs text-muted-foreground"
          role="status"
          aria-live="polite"
          data-testid="translate-draft-progress"
        >
          {progressText}
        </p>
      )}

      {readyToReload && (
        <div
          className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-2.5 py-2 text-xs"
          role="status"
          data-testid="translate-draft-ready"
        >
          <span>{t(copy.ai_ready_reload)}</span>
          <button
            type="button"
            className="shrink-0 rounded border px-2 py-0.5 font-medium hover:bg-muted"
            onClick={() => {
              setReadyToReload(false);
              onTranslated();
            }}
            data-testid="translate-draft-reload"
          >
            {t(copy.ai_reload_button)}
          </button>
        </div>
      )}

      {pollError && job && (
        <div
          className="flex items-center justify-between gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-2.5 py-2 text-xs text-destructive"
          role="alert"
          data-testid="translate-draft-poll-error"
        >
          <span>{t(copy.ai_poll_error)}</span>
          <button
            type="button"
            className="shrink-0 rounded border border-destructive/40 px-2 py-0.5 font-medium hover:bg-destructive/10"
            onClick={handleRetryPoll}
            data-testid="translate-draft-retry"
          >
            {t(copy.ai_retry)}
          </button>
        </div>
      )}

      {aiError !== null && (
        <AiQuotaError
          error={aiError}
          onDismiss={() => setAiError(null)}
          data-testid="translate-draft-error"
        />
      )}
    </div>
  );
}

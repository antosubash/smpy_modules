import { AiAssistButton, AiQuotaError, useAiStatus } from '@simple-module-py/ai';

import {
  DEFAULT_TRANSLATION_POLL_MS,
  useArticleTranslationJob,
} from '../../hooks/useArticleTranslationJob';
import type { ArticleTranslateDraftSlotProps } from '../../utils/aiSlots';
import { keys, useT } from '../../utils/i18n';

/**
 * Optional AI "Translate draft" control for News sibling articles (#393).
 *
 * Registered into `aiSlots` by `news/ai-extensions.ts` only when
 * `@simple-module-py/ai` is installed. Never auto-publishes and never discards
 * unsaved local edits.
 */
export function TranslateArticleDraftControl({
  articleId,
  sourceArticleId,
  expectedUpdatedAt,
  disabled = false,
  dirty = false,
  onTranslated,
  pollIntervalMs = DEFAULT_TRANSLATION_POLL_MS,
}: ArticleTranslateDraftSlotProps) {
  const { t } = useT();
  const copy = keys.news.translations;
  const aiStatus = useAiStatus();
  const {
    starting,
    job,
    pollError,
    readyToReload,
    setReadyToReload,
    aiError,
    setAiError,
    handleStart,
    handleRetryPoll,
  } = useArticleTranslationJob({
    articleId,
    sourceArticleId,
    expectedUpdatedAt,
    disabled,
    dirty,
    onTranslated,
    pollIntervalMs,
  });

  if (!aiStatus.chat) return null;

  const isRunning = starting || job !== null;
  const progressText = starting
    ? t(copy.ai_starting)
    : job
      ? t(copy.ai_progress, { completed: job.completed_chunks, total: job.total_chunks })
      : null;

  return (
    <div
      className="mt-3 space-y-2 rounded-lg border bg-card p-3"
      data-testid="article-translate-draft-control"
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
          data-testid="article-translate-draft-button"
        />
      </div>

      {progressText && !pollError && (
        <p
          className="text-xs text-muted-foreground"
          role="status"
          aria-live="polite"
          data-testid="article-translate-draft-progress"
        >
          {progressText}
        </p>
      )}

      {readyToReload && (
        <div
          className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-2.5 py-2 text-xs"
          role="status"
          data-testid="article-translate-draft-ready"
        >
          <span>{t(copy.ai_ready_reload)}</span>
          <button
            type="button"
            className="shrink-0 rounded border px-2 py-0.5 font-medium hover:bg-muted"
            onClick={() => {
              setReadyToReload(false);
              onTranslated();
            }}
            data-testid="article-translate-draft-reload"
          >
            {t(copy.ai_reload_button)}
          </button>
        </div>
      )}

      {pollError && job && (
        <div
          className="flex items-center justify-between gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-2.5 py-2 text-xs text-destructive"
          role="alert"
          data-testid="article-translate-draft-poll-error"
        >
          <span>{t(copy.ai_poll_error)}</span>
          <button
            type="button"
            className="shrink-0 rounded border border-destructive/40 px-2 py-0.5 font-medium hover:bg-destructive/10"
            onClick={handleRetryPoll}
            data-testid="article-translate-draft-retry"
          >
            {t(copy.ai_retry)}
          </button>
        </div>
      )}

      {aiError !== null && (
        <AiQuotaError
          error={aiError}
          onDismiss={() => setAiError(null)}
          data-testid="article-translate-draft-error"
        />
      )}
    </div>
  );
}

/**
 * AI-backed "Suggest" button + review dialog for news SEO title, meta description,
 * and excerpt fields (#392).
 *
 * Loaded ONLY via `news/ai-extensions.ts` (globbed by `sm_ai/puck-blocks.ts`),
 * so news never pulls `@simple-module-py/ai` into hosts that omit the AI extra.
 */

import { AiAssistButton, AiSuggestionDialog } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import { suggestArticleSeo } from '../../utils/api';
import { HttpError } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import type { NewsSeoAiAssistProps, NewsSeoAiField } from './seoAiSlot';

const MAX_LENGTH: Record<NewsSeoAiField, number> = {
  seo_title: 200,
  meta_description: 500,
  excerpt: 500,
};

function normalizeSingleLine(raw: string, maxLength: number): string {
  const withoutControls = Array.from(raw, (ch) => {
    const code = ch.charCodeAt(0);
    return code < 32 || code === 127 ? ' ' : ch;
  }).join('');
  return withoutControls.replace(/\s+/g, ' ').trim().slice(0, maxLength).trimEnd();
}

function toAiErrorInput(err: unknown): unknown {
  if (err instanceof HttpError && err.data && typeof err.data === 'object') {
    return { status: err.status, body: err.data };
  }
  return err;
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError';
}

export function NewsSeoAiAssist({
  articleId,
  field,
  title,
  label,
  disabled = false,
  onApply,
}: NewsSeoAiAssistProps) {
  const { t } = useT();
  const s = keys.news.seo;
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState('');
  const [error, setError] = useState<unknown>(null);
  const abortRef = useRef<AbortController | null>(null);

  const cancelInFlight = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  // Abort in-flight requests and reset dialog state if the edited article changes or unmounts.
  useEffect(() => {
    void articleId;
    cancelInFlight();
    setOpen(false);
    setLoading(false);
    setSuggestion('');
    setError(null);
    return cancelInFlight;
  }, [articleId, cancelInFlight]);

  const runSuggest = useCallback(async () => {
    cancelInFlight();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setSuggestion('');
    setError(null);

    try {
      const result = await suggestArticleSeo(
        articleId,
        { field, ...(title !== undefined ? { title } : {}) },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setSuggestion(result.suggestion);
    } catch (err) {
      if (controller.signal.aborted || isAbortError(err)) return;
      setError(toAiErrorInput(err));
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
        setLoading(false);
      }
    }
  }, [articleId, cancelInFlight, field, title]);

  const handleOpen = () => {
    setOpen(true);
    void runSuggest();
  };

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      cancelInFlight();
      setLoading(false);
    }
    setOpen(next);
  };

  const handleAccept = (edited: string) => {
    const normalized = normalizeSingleLine(edited, MAX_LENGTH[field]);
    if (!normalized) return;
    onApply(normalized);
    setOpen(false);
  };

  const fieldLabel =
    field === 'seo_title' ? t(keys.news.inspector.headline_label) : t(s.summary_label);
  const dialogTitle =
    field === 'seo_title'
      ? t(s.suggest_title_heading)
      : field === 'meta_description'
        ? t(s.suggest_meta_description_heading)
        : t(s.suggest_excerpt_heading);

  return (
    <>
      <AiAssistButton
        tier="fast"
        whenUnavailable="hide"
        size="xs"
        variant="ghost"
        label={label ?? t(s.suggest)}
        disabled={disabled}
        loading={loading}
        onClick={handleOpen}
        data-testid={`ai-suggest-${field}`}
      />
      <AiSuggestionDialog
        open={open}
        onOpenChange={handleOpenChange}
        suggestion={suggestion}
        loading={loading}
        error={error}
        title={dialogTitle}
        description={t(s.suggest_description)}
        fieldLabel={fieldLabel}
        rows={field === 'seo_title' ? 2 : 4}
        onRegenerate={() => void runSuggest()}
        onAccept={handleAccept}
        onDiscard={cancelInFlight}
      />
    </>
  );
}

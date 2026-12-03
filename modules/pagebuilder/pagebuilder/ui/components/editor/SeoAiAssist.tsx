/**
 * AI-backed "Suggest" button + review dialog for pagebuilder SEO fields (#392).
 *
 * Loaded ONLY via `pagebuilder/ai-extensions.ts` (globbed by `sm_ai/puck-blocks.ts`),
 * so pagebuilder never pulls `@simple-module-py/ai` into hosts that omit the AI extra.
 */

import { AiAssistButton, AiSuggestionDialog } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import { keys, useT } from '../../utils/i18n';
import { suggestPageSeo } from '../../utils/pagesApi';
import { HttpError } from '../../utils/request';
import type { SeoAiAssistProps, SeoAiField } from './seoAiSlot';

const MAX_LENGTH: Record<SeoAiField, number> = {
  meta_title: 200,
  meta_description: 500,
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

export function SeoAiAssist({
  field,
  pageId,
  title,
  locale,
  draftData,
  disabled = false,
  onApply,
}: SeoAiAssistProps) {
  const { t } = useT();
  const s = keys.pagebuilder.seo;
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState('');
  const [error, setError] = useState<unknown>(null);
  const abortRef = useRef<AbortController | null>(null);

  const cancelInFlight = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  // Abort in-flight requests and reset dialog state if the edited page changes or unmounts.
  useEffect(() => {
    void pageId;
    cancelInFlight();
    setOpen(false);
    setLoading(false);
    setSuggestion('');
    setError(null);
    return cancelInFlight;
  }, [pageId, cancelInFlight]);

  const runSuggest = useCallback(async () => {
    cancelInFlight();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setSuggestion('');
    setError(null);

    try {
      const result = await suggestPageSeo(
        {
          field,
          page_id: pageId,
          title,
          locale,
          draft_data: draftData,
        },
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
  }, [cancelInFlight, draftData, field, locale, pageId, title]);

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

  const fieldLabel = field === 'meta_title' ? t(s.meta_title) : t(s.meta_description);
  const dialogTitle =
    field === 'meta_title'
      ? t(s.suggest_meta_title_heading)
      : t(s.suggest_meta_description_heading);

  return (
    <>
      <AiAssistButton
        tier="fast"
        whenUnavailable="hide"
        size="xs"
        variant="ghost"
        label={t(s.suggest)}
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
        rows={field === 'meta_title' ? 2 : 4}
        onRegenerate={() => void runSuggest()}
        onAccept={handleAccept}
        onDiscard={cancelInFlight}
      />
    </>
  );
}

/**
 * "Suggest" button + review dialog for campaign Subject and Preheader (#394).
 *
 * Uses `@simple-module-py/ai`'s `AiAssistButton`, `AiSuggestionDialog` and
 * `useAiStatus`. Loaded only via `sm_newsletter/ai-extensions.ts`.
 */

import { AiAssistButton, AiSuggestionDialog, useAiStatus } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../../../utils/api';
import { keys, useT } from '../../../utils/i18n';
import type { SuggestFieldSlotProps } from '../aiRegistry';
import { hasBodyText } from './draftBlocks';

const copy = keys.newsletter.editor.ai;

export function SuggestFieldAssist({
  field,
  body,
  subject,
  preheader,
  disabled,
  onApply,
}: SuggestFieldSlotProps) {
  const { t } = useT();
  const status = useAiStatus();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState('');
  const [error, setError] = useState<unknown>(null);
  const abortRef = useRef<AbortController | null>(null);

  const cancelInFlight = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(() => cancelInFlight, [cancelInFlight]);

  const generate = useCallback(async () => {
    cancelInFlight();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setSuggestion('');
    setError(null);
    try {
      const result = await api.suggestSubject({ body, subject, preheader }, controller.signal);
      if (controller.signal.aborted) return;
      setSuggestion(field === 'subject' ? result.subject : result.preheader);
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [body, cancelInFlight, field, preheader, subject]);

  if (!status.fast) return null;

  const hasText = hasBodyText(body);
  const isSubject = field === 'subject';

  const handleTrigger = () => {
    setSuggestion('');
    setError(null);
    setOpen(true);
    void generate();
  };

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      cancelInFlight();
      setSuggestion('');
      setError(null);
    }
    setOpen(next);
  };

  return (
    <>
      <AiAssistButton
        tier="fast"
        size="xs"
        variant="ghost"
        label={t(copy.suggest)}
        disabled={disabled || !hasText}
        title={!hasText ? t(copy.suggest_empty_body) : undefined}
        onClick={handleTrigger}
        data-testid={`ai-suggest-${field}`}
      />
      <AiSuggestionDialog
        open={open}
        onOpenChange={handleOpenChange}
        suggestion={suggestion}
        loading={loading}
        error={error}
        title={t(isSubject ? copy.suggest_subject_title : copy.suggest_preheader_title)}
        description={t(
          isSubject ? copy.suggest_subject_description : copy.suggest_preheader_description,
        )}
        fieldLabel={t(isSubject ? copy.suggest_subject_field : copy.suggest_preheader_field)}
        rows={isSubject ? 2 : 3}
        onRegenerate={() => void generate()}
        onAccept={(value) => {
          onApply(value.trim());
          setOpen(false);
        }}
      />
    </>
  );
}

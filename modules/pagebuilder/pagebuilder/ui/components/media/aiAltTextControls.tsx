/**
 * Single-asset AI alt-text suggestion control for the media detail screen.
 *
 * Loaded only through `pagebuilder/ai-extensions.ts` (globbed by `sm_ai`).
 * Never saves automatically: accepting copies the edited text into the parent
 * form's draft so the editor still explicitly clicks Save.
 */

import { AiAssistButton, AiSuggestionDialog } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import { keys, useT } from '../../utils/i18n';
import { suggestMediaAltText } from '../../utils/mediaApi';
import { HttpError } from '../../utils/request';
import type { SingleAltTextSuggestProps } from './aiAltTextRegistry';

const RASTER_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp', 'image/gif']);

function toAiErrorInput(err: unknown): unknown {
  if (err instanceof HttpError) {
    return {
      status: err.status,
      body: err.data ?? { detail: err.message, code: err.code },
    };
  }
  return err;
}

export function SingleAltTextSuggest({
  assetId,
  contentType,
  locales,
  defaultLocale,
  disabled = false,
  onApply,
}: SingleAltTextSuggestProps) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [selectedLocale, setSelectedLocale] = useState(defaultLocale);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setSelectedLocale(defaultLocale);
  }, [defaultLocale]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const runSuggest = useCallback(
    async (locale: string) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const res = await suggestMediaAltText(assetId, { locale }, controller.signal);
        if (controller.signal.aborted) return;
        setSuggestion(res.alt_text);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(toAiErrorInput(err));
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [assetId],
  );

  if (!RASTER_TYPES.has(contentType)) {
    return null;
  }

  const handleOpen = () => {
    setSuggestion('');
    setError(null);
    setOpen(true);
    void runSuggest(selectedLocale);
  };

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      abortRef.current?.abort();
      setLoading(false);
    }
    setOpen(next);
  };

  const handleAccept = (value: string) => {
    onApply(value.trim());
    setOpen(false);
  };

  return (
    <>
      <div className="flex items-center gap-1.5">
        {locales.length > 1 && (
          <select
            aria-label={t(keys.pagebuilder.media_ai.language)}
            value={selectedLocale}
            disabled={disabled || loading}
            onChange={(e) => setSelectedLocale(e.target.value)}
            className="h-8 rounded-md border bg-background px-2 text-xs"
            data-testid="suggest-alt-locale"
          >
            {locales.map((loc) => (
              <option key={loc} value={loc}>
                {loc}
              </option>
            ))}
          </select>
        )}
        <AiAssistButton
          tier="vision"
          whenUnavailable="hide"
          size="sm"
          variant="outline"
          disabled={disabled}
          loading={loading && !open}
          label={t(keys.pagebuilder.asset.suggest_alt)}
          onClick={handleOpen}
          data-testid="suggest-alt-button"
        />
      </div>

      <AiSuggestionDialog
        open={open}
        onOpenChange={handleOpenChange}
        suggestion={suggestion}
        loading={loading}
        error={error}
        onAccept={handleAccept}
        onRegenerate={() => void runSuggest(selectedLocale)}
        title={t(keys.pagebuilder.asset.suggest_alt_title)}
        description={t(keys.pagebuilder.asset.suggest_alt_description)}
        fieldLabel={t(keys.pagebuilder.asset.alt_text)}
        rows={3}
      />
    </>
  );
}

/** Step 1 of "Draft from articles": search and pick published news articles. */

import { AiQuotaError } from '@simple-module-py/ai';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { DialogFooter } from '@simple-module-py/ui/components/ui/dialog';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Loader2, X } from 'lucide-react';
import { useEffect, useId, useState } from 'react';

import { SEARCH_DEBOUNCE_MS } from '../../../hooks/useCampaignList';
import { api, errorMessage } from '../../../utils/api';
import { keys, useT } from '../../../utils/i18n';
import type { ArticleCardHit } from '../../../utils/types';

export const MAX_DRAFT_ARTICLES = 10;

const copy = keys.newsletter.editor.ai;
const cardCopy = keys.newsletter.editor.card;

interface ArticleSelectStepProps {
  open: boolean;
  selected: ArticleCardHit[];
  onToggle: (hit: ArticleCardHit) => void;
  onRemove: (sourceId: number) => void;
  tone: string;
  onToneChange: (value: string) => void;
  loading: boolean;
  error: unknown;
  onCancel: () => void;
  onGenerate: () => void;
}

export function ArticleSelectStep({
  open,
  selected,
  onToggle,
  onRemove,
  tone,
  onToneChange,
  loading,
  error,
  onCancel,
  onGenerate,
}: ArticleSelectStepProps) {
  const { t } = useT();
  const toneId = useId();
  const [q, setQ] = useState('');
  const [hits, setHits] = useState<ArticleCardHit[] | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setHits(null);
      api
        .searchCards('article', q, controller.signal)
        .then((found) => {
          setSearchError(null);
          setHits(found as ArticleCardHit[]);
        })
        .catch((err) => {
          if (!controller.signal.aborted) setSearchError(errorMessage(err, t));
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [open, q, t]);

  const selectedIds = new Set(selected.map((a) => a.source_id));
  const atLimit = selected.length >= MAX_DRAFT_ARTICLES;

  return (
    <div className="space-y-4">
      {error !== null && error !== undefined && <AiQuotaError error={error} />}

      {selected.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-muted-foreground">
            {t(copy.draft_selected_count, { count: selected.length })}
          </p>
          <ul className="flex flex-wrap gap-1.5">
            {selected.map((item) => (
              <li
                key={item.source_id}
                className="inline-flex items-center gap-1 rounded-md border bg-muted/50 px-2 py-1 text-xs"
              >
                <span className="max-w-48 truncate">{item.title}</span>
                <button
                  type="button"
                  aria-label={t(copy.draft_remove, { title: item.title })}
                  disabled={loading}
                  onClick={() => onRemove(item.source_id)}
                  className="text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          {atLimit && (
            <p className="text-xs text-muted-foreground">
              {t(copy.draft_max_selected, { max: MAX_DRAFT_ARTICLES })}
            </p>
          )}
        </div>
      )}

      <div className="space-y-2">
        <Input
          type="search"
          aria-label={t(copy.draft_search_label)}
          placeholder={t(copy.draft_search_placeholder)}
          value={q}
          disabled={loading}
          onChange={(e) => setQ(e.target.value)}
        />
        {searchError && (
          <p role="alert" className="text-xs text-destructive">
            {searchError}
          </p>
        )}
        {!searchError && hits === null && (
          <p className="text-xs text-muted-foreground">{t(cardCopy.searching)}</p>
        )}
        {!searchError && hits !== null && hits.length === 0 && (
          <p className="text-xs text-muted-foreground">{t(cardCopy.no_results)}</p>
        )}
        {!searchError && hits !== null && hits.length > 0 && (
          <ul className="max-h-56 space-y-1 overflow-y-auto pr-1">
            {hits.map((hit) => {
              const checked = selectedIds.has(hit.source_id);
              const isDisabled = loading || (!checked && atLimit);
              return (
                <li key={hit.source_id}>
                  <label
                    className={`flex w-full cursor-pointer items-start gap-2 rounded border p-2 text-left text-sm transition-colors ${
                      checked ? 'border-primary bg-primary/5' : 'hover:bg-muted'
                    } ${isDisabled ? 'cursor-not-allowed opacity-50' : ''}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={isDisabled}
                      onChange={() => onToggle(hit)}
                      className="mt-0.5 size-4 shrink-0"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block font-medium">{hit.title}</span>
                      {hit.excerpt && (
                        <span className="line-clamp-2 block text-xs text-muted-foreground">
                          {hit.excerpt}
                        </span>
                      )}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="space-y-1.5">
        <Label htmlFor={toneId}>{t(copy.draft_tone_label)}</Label>
        <Input
          id={toneId}
          value={tone}
          maxLength={200}
          disabled={loading}
          placeholder={t(copy.draft_tone_placeholder)}
          onChange={(e) => onToneChange(e.target.value)}
        />
      </div>

      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel}>
          {t(copy.draft_discard)}
        </Button>
        <Button type="button" disabled={loading || selected.length === 0} onClick={onGenerate}>
          {loading && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
          <span>{loading ? t(copy.draft_generating) : t(copy.draft_generate)}</span>
        </Button>
      </DialogFooter>
    </div>
  );
}

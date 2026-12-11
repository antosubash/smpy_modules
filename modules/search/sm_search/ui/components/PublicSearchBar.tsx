/** Public search bar with debounced autocomplete suggestions dropdown. */

import { Search, X } from 'lucide-react';
import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';

import { suggestPublic } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { SearchSuggestion } from '../utils/types';

export interface PublicSearchBarProps {
  value: string;
  locale: string;
  onChange: (value: string) => void;
  onSubmit: (value: string) => void;
}

const SUGGEST_DEBOUNCE_MS = 220;

export function PublicSearchBar({ value, locale, onChange, onSubmit }: PublicSearchBarProps) {
  const { t } = useT();
  const copy = keys.search.public;
  const [suggestions, setSuggestions] = useState<SearchSuggestion[]>([]);
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLFormElement>(null);
  const suggestTimerRef = useRef<number | null>(null);
  const suggestControllerRef = useRef<AbortController | null>(null);

  const cancelPendingSuggest = useCallback(() => {
    if (suggestTimerRef.current !== null) {
      window.clearTimeout(suggestTimerRef.current);
      suggestTimerRef.current = null;
    }
    suggestControllerRef.current?.abort();
    suggestControllerRef.current = null;
  }, []);

  const handleContainerBlur = (event: React.FocusEvent) => {
    if (!containerRef.current?.contains(event.relatedTarget as Node | null)) {
      setOpen(false);
    }
  };

  useEffect(() => {
    const trimmed = value.trim();
    if (trimmed.length < 2) {
      setSuggestions([]);
      return;
    }
    const controller = new AbortController();
    suggestControllerRef.current = controller;
    suggestTimerRef.current = window.setTimeout(() => {
      suggestTimerRef.current = null;
      void suggestPublic(trimmed, locale, controller.signal)
        .then((res) => {
          setSuggestions(res.suggestions);
        })
        .catch(() => {
          // Suggestions are optional progressive enhancement.
        });
    }, SUGGEST_DEBOUNCE_MS);
    return () => {
      cancelPendingSuggest();
    };
  }, [cancelPendingSuggest, locale, value]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    cancelPendingSuggest();
    setOpen(false);
    onSubmit(value);
  };

  return (
    <search className="relative block">
      <form ref={containerRef} onSubmit={handleSubmit} onBlur={handleContainerBlur}>
        <div className="flex gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <input
              type="search"
              value={value}
              onFocus={() => setOpen(true)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setOpen(false);
              }}
              onChange={(e) => {
                onChange(e.target.value);
                setOpen(true);
              }}
              placeholder={t(copy.search_placeholder)}
              aria-label={t(copy.search_placeholder)}
              className="h-11 w-full rounded-md border bg-background pl-9 pr-9 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
              data-testid="public-search-input"
            />
            {value && (
              <button
                type="button"
                onClick={() => {
                  onChange('');
                  onSubmit('');
                  setSuggestions([]);
                }}
                aria-label={t(copy.clear)}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <button
            type="submit"
            className="h-11 rounded-md bg-primary px-5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
            data-testid="public-search-submit"
          >
            {t(copy.search_button)}
          </button>
        </div>

        {open && suggestions.length > 0 && (
          <ul
            aria-label={t(copy.suggestions_label)}
            className="absolute left-0 right-0 z-20 mt-1 max-h-60 overflow-auto rounded-md border bg-popover p-1 shadow-md"
            data-testid="public-search-suggestions"
          >
            {suggestions.map((item) => (
              <li key={`${item.source_id}:${item.doc_id}:${item.url || item.title}`}>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    onChange(item.title);
                    setOpen(false);
                    onSubmit(item.title);
                  }}
                  className="flex w-full items-center gap-2 rounded px-3 py-2 text-left text-sm hover:bg-accent"
                >
                  <Search className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>{item.title}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </form>
    </search>
  );
}

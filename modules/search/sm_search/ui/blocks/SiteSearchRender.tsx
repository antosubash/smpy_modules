/** Render component for the `SiteSearch` PageBuilder Puck block. */

import { usePage } from '@inertiajs/react';
import { safeHref } from '@simple-module-py/pagebuilder';
import { Search } from 'lucide-react';
import type React from 'react';
import { useEffect, useState } from 'react';

import { searchPublic } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { SearchResponse } from '../utils/types';

export type SiteSearchMode = 'redirect' | 'inline';

export interface SiteSearchProps {
  mode: SiteSearchMode;
  placeholder: string;
  maxResults: number;
  showSourceFilter: boolean;
}

const MIN_RESULTS = 1;
const MAX_RESULTS = 20;
const DEBOUNCE_MS = 220;

export function clampMaxResults(value: unknown): number {
  const parsed = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(parsed)) return 5;
  return Math.max(MIN_RESULTS, Math.min(MAX_RESULTS, Math.round(parsed)));
}

interface SearchSharedPageProps {
  search?: {
    public_route_prefix?: string;
  };
}

function normalizePrefix(raw: unknown): string {
  if (typeof raw !== 'string') return '/search';
  const cleaned = `/${raw.trim().replace(/^\/+|\/+$/g, '')}`;
  return cleaned === '/' ? '/search' : cleaned;
}

function usePublicSearchPrefix(): string {
  const page = usePage() as { props?: SearchSharedPageProps } | undefined;
  return normalizePrefix(page?.props?.search?.public_route_prefix);
}

export function SiteSearchRender({
  mode = 'redirect',
  placeholder,
  maxResults = 5,
  showSourceFilter = false,
}: SiteSearchProps) {
  const { t } = useT();
  const copy = keys.search.block;
  const searchPrefix = usePublicSearchPrefix();
  const [query, setQuery] = useState('');
  const [selectedSource, setSelectedSource] = useState('');
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const effectiveLimit = clampMaxResults(maxResults);
  const resolvedPlaceholder = placeholder?.trim() || t(copy.placeholder_default);

  useEffect(() => {
    if (mode !== 'inline') return;
    const trimmed = query.trim();
    if (!trimmed) {
      setResponse(null);
      setLoading(false);
      setError(null);
      return;
    }

    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      const docLang = typeof document !== 'undefined' ? document.documentElement.lang || '' : '';
      void searchPublic(
        {
          q: trimmed,
          source: selectedSource ? [selectedSource] : undefined,
          locale: docLang || undefined,
          limit: effectiveLimit,
        },
        controller.signal,
      )
        .then((res) => {
          setResponse(res);
        })
        .catch((err) => {
          if ((err as { name?: string })?.name === 'AbortError') return;
          setError(t(copy.error_loading));
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, DEBOUNCE_MS);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [copy.error_loading, effectiveLimit, mode, query, selectedSource, t]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (mode === 'redirect') {
      const target = trimmed ? `${searchPrefix}?q=${encodeURIComponent(trimmed)}` : searchPrefix;
      if (typeof window !== 'undefined') {
        window.location.assign(target);
      }
    }
  };

  return (
    <search className="block w-full" data-testid="site-search-block">
      <form onSubmit={handleSubmit} className="flex items-center gap-2">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={resolvedPlaceholder}
            aria-label={resolvedPlaceholder}
            className="h-10 w-full rounded-md border bg-background pl-9 pr-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
          />
        </div>
        {mode === 'redirect' && (
          <button
            type="submit"
            className="h-10 rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            {t(copy.submit_button)}
          </button>
        )}
      </form>

      {mode === 'inline' && showSourceFilter && response && response.facets.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setSelectedSource('')}
            className={`rounded-full px-2.5 py-0.5 text-xs ${
              selectedSource === ''
                ? 'bg-primary text-primary-foreground'
                : 'bg-muted text-muted-foreground'
            }`}
          >
            {t(copy.all_sources)}
          </button>
          {response.facets.map((facet) => (
            <button
              key={facet.source_id}
              type="button"
              onClick={() => setSelectedSource(facet.source_id)}
              className={`rounded-full px-2.5 py-0.5 text-xs ${
                selectedSource === facet.source_id
                  ? 'bg-primary text-primary-foreground'
                  : 'bg-muted text-muted-foreground'
              }`}
            >
              {facet.label} ({facet.count})
            </button>
          ))}
        </div>
      )}

      {mode === 'inline' && query.trim() && (
        <div className="mt-3">
          {loading && <p className="text-xs text-muted-foreground">{t(copy.loading)}</p>}
          {error && <p className="text-xs text-destructive">{error}</p>}
          {!loading && response && response.hits.length === 0 && (
            <p className="text-xs text-muted-foreground">{t(copy.no_results)}</p>
          )}
          {!loading && response && response.hits.length > 0 && (
            <div className="space-y-2 rounded-md border bg-card p-3">
              <ul className="space-y-2">
                {response.hits.map((hit) => {
                  const href = safeHref(hit.url);
                  return (
                    <li key={`${hit.source_id}:${hit.doc_id}:${hit.locale}`}>
                      {href ? (
                        <a href={href} className="text-sm font-medium hover:underline">
                          {hit.title}
                        </a>
                      ) : (
                        <span className="text-sm font-medium">{hit.title}</span>
                      )}
                      {hit.snippet && (
                        <p className="line-clamp-2 text-xs text-muted-foreground">{hit.snippet}</p>
                      )}
                    </li>
                  );
                })}
              </ul>
              {response.total > response.hits.length && (
                <a
                  href={`${searchPrefix}?q=${encodeURIComponent(query.trim())}`}
                  className="inline-block pt-1 text-xs font-medium text-primary hover:underline"
                >
                  {t(copy.view_all_results)}
                </a>
              )}
            </div>
          )}
        </div>
      )}
    </search>
  );
}

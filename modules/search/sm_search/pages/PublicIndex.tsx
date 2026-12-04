/** Public site search page (`/search/` and `/{locale}/search/`). */

import { Head } from '@inertiajs/react';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { PublicSearchBar } from '../ui/components/PublicSearchBar';
import { searchPublic } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { SearchResponse, SearchSourceInfo, SourceFacet } from '../ui/utils/types';

export interface PublicIndexProps {
  initialQuery?: string;
  locale?: string;
  sources?: SearchSourceInfo[];
}

const PAGE_SIZE = 20;

function readInitialSource(): string {
  if (typeof window === 'undefined') return '';
  return new URLSearchParams(window.location.search).get('source')?.trim() ?? '';
}

function syncPublicUrl(query: string, source: string): void {
  if (typeof window === 'undefined') return;
  const url = new URL(window.location.href);
  if (query.trim()) url.searchParams.set('q', query.trim());
  else url.searchParams.delete('q');
  if (source) url.searchParams.set('source', source);
  else url.searchParams.delete('source');
  window.history.replaceState(window.history.state, '', url.toString());
}

function safePublicHref(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return trimmed;
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return null;
}

export default function PublicIndex({
  initialQuery = '',
  locale = '',
  sources = [],
}: PublicIndexProps) {
  const { t } = useT();
  const copy = keys.search.public;

  const [draftQuery, setDraftQuery] = useState(initialQuery);
  const [activeQuery, setActiveQuery] = useState(initialQuery);
  const [selectedSource, setSelectedSource] = useState<string>(readInitialSource);
  const [offset, setOffset] = useState(0);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runSearch = useCallback(
    async (signal: AbortSignal) => {
      if (!activeQuery.trim()) {
        setResponse(null);
        setLoading(false);
        setError(null);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const res = await searchPublic(
          {
            q: activeQuery.trim(),
            source: selectedSource ? [selectedSource] : undefined,
            locale: locale || undefined,
            limit: PAGE_SIZE,
            offset,
          },
          signal,
        );
        setResponse(res);
      } catch (err) {
        if ((err as { name?: string })?.name === 'AbortError') return;
        setError(t(copy.error_loading));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    },
    [activeQuery, copy.error_loading, locale, offset, selectedSource, t],
  );

  useEffect(() => {
    const controller = new AbortController();
    void runSearch(controller.signal);
    return () => controller.abort();
  }, [runSearch]);

  const handleSubmit = (nextQuery: string) => {
    const trimmed = nextQuery.trim();
    setActiveQuery(trimmed);
    setOffset(0);
    syncPublicUrl(trimmed, selectedSource);
  };

  const handleSelectSource = (sourceId: string) => {
    setSelectedSource(sourceId);
    setOffset(0);
    syncPublicUrl(activeQuery, sourceId);
  };

  const sourceLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of sources) map.set(s.id, s.label);
    for (const f of response?.facets ?? []) map.set(f.source_id, f.label);
    return map;
  }, [response?.facets, sources]);

  const pills: SourceFacet[] = useMemo(() => {
    if (response && response.facets.length > 0) return response.facets;
    return sources.map((s) => ({
      source_id: s.id,
      label: s.label,
      label_key: s.label_key,
      count: 0,
    }));
  }, [response, sources]);

  const totalPages = response ? Math.max(1, Math.ceil(response.total / PAGE_SIZE)) : 1;
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <>
      <Head title={t(keys.search.page.public_title)} />
      <main className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <header className="mb-8">
          <h1 className="text-3xl font-semibold tracking-tight">{t(copy.title)}</h1>
          <p className="mt-2 text-sm text-muted-foreground">{t(copy.subtitle)}</p>
        </header>

        <PublicSearchBar
          value={draftQuery}
          locale={locale}
          onChange={setDraftQuery}
          onSubmit={handleSubmit}
        />

        {pills.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-2" data-testid="public-source-pills">
            <button
              type="button"
              onClick={() => handleSelectSource('')}
              className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                selectedSource === ''
                  ? 'bg-primary text-primary-foreground'
                  : 'bg-muted text-muted-foreground hover:text-foreground'
              }`}
            >
              {t(copy.all_sources)}
            </button>
            {pills.map((facet) => (
              <button
                key={facet.source_id}
                type="button"
                onClick={() => handleSelectSource(facet.source_id)}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                  selectedSource === facet.source_id
                    ? 'bg-primary text-primary-foreground'
                    : 'bg-muted text-muted-foreground hover:text-foreground'
                }`}
              >
                {facet.label}
                {response ? ` (${facet.count})` : ''}
              </button>
            ))}
          </div>
        )}

        <div className="mt-8">
          {error && (
            <p className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              {error}
            </p>
          )}

          {loading && <p className="text-sm text-muted-foreground">{t(copy.loading)}</p>}

          {!loading && !activeQuery.trim() && (
            <p className="text-sm text-muted-foreground" data-testid="public-search-empty">
              {t(copy.empty_prompt)}
            </p>
          )}

          {!loading && response && (
            <div className="space-y-4">
              <div className="text-xs text-muted-foreground">
                {t(copy.results_count, { count: response.total })}
              </div>

              {response.hits.length === 0 ? (
                <p className="text-sm text-muted-foreground" data-testid="public-search-no-results">
                  {t(copy.no_results, { query: activeQuery.trim() })}
                </p>
              ) : (
                <ol className="space-y-4" data-testid="public-search-results">
                  {response.hits.map((hit) => {
                    const href = safePublicHref(hit.url);
                    const badge = sourceLabelMap.get(hit.source_id) ?? hit.source_id;
                    return (
                      <li
                        key={`${hit.source_id}:${hit.doc_id}:${hit.locale}`}
                        className="rounded-lg border p-4"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          {href ? (
                            <a
                              href={href}
                              className="text-base font-semibold text-foreground hover:underline"
                            >
                              {hit.title}
                            </a>
                          ) : (
                            <span className="text-base font-semibold">{hit.title}</span>
                          )}
                          <span className="rounded bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                            {badge}
                          </span>
                        </div>
                        {hit.snippet && (
                          <p className="mt-1.5 text-sm text-muted-foreground">{hit.snippet}</p>
                        )}
                      </li>
                    );
                  })}
                </ol>
              )}

              {totalPages > 1 && (
                <nav className="flex items-center justify-between pt-4">
                  <button
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                    className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50"
                  >
                    {t(copy.prev_page)}
                  </button>
                  <span className="text-xs text-muted-foreground">
                    {t(copy.page_indicator, { page: currentPage, pages: totalPages })}
                  </span>
                  <button
                    type="button"
                    disabled={offset + PAGE_SIZE >= response.total}
                    onClick={() => setOffset(offset + PAGE_SIZE)}
                    className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50"
                  >
                    {t(copy.next_page)}
                  </button>
                </nav>
              )}
            </div>
          )}
        </div>
      </main>
    </>
  );
}
